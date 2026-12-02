"""TierAct batch 2 isolated collector using native, paused simulation ticks."""

import asyncio
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

CONTROL_HZ = 20
TEACHER_TASK = 'tabletop/reach_up'
ROLE_NAMES = {'validation', 'development'}
ENVIRONMENT = 'mujoco'
REQUIRED_CAMERAS = ('front', 'side', 'wrist')


@dataclass(frozen=True)
class CollectionRequest:
    project_id: str
    draft_id: str
    revision: str
    backend: str
    task_id: str
    split: str
    seeds: tuple[int, ...]
    steps_per_episode: int = 4
    collection_id: str | None = None
    source_provenance: dict | None = None

    def validate(self):
        for value in (self.project_id, self.draft_id, self.revision):
            if not isinstance(value, str) or not re.fullmatch(r'[a-zA-Z0-9_.:-]{1,160}', value):
                raise ValueError('缺少有效的项目、草稿或确认版本。')
        if self.collection_id is not None and not re.fullmatch(r'collection-[a-f0-9]{32}', self.collection_id):
            raise ValueError('采集批次编号不合法。')
        if self.backend != ENVIRONMENT or self.task_id != TEACHER_TASK:
            raise ValueError('演示教师当前仅支持 MuJoCo/SO-101 的 tabletop/reach_up。')
        if self.split not in ROLE_NAMES:
            raise ValueError('采集草稿只能来自开发或验证分区。')
        if not 1 <= len(self.seeds) <= 4 or len(set(self.seeds)) != len(self.seeds):
            raise ValueError('小批采集需要 1 至 4 个无重复初态。')
        if any(type(seed) is not int or not 0 <= seed <= 2**32-1 for seed in self.seeds):
            raise ValueError('初态种子超出范围。')
        if type(self.steps_per_episode) is not int or not 1 <= self.steps_per_episode <= 100:
            raise ValueError('小批采集每回合需要 1 至 100 个控制采样点。')


def atomic_json(path, payload):
    import os
    tmp = path.with_name(path.name+'.tmp')
    with tmp.open('x', encoding='utf-8') as out:
        json.dump(payload, out, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


async def capture(root, request):
    """Run the development draft in a dedicated worker with its own exclusive lease."""
    import fcntl

    request.validate()
    root = Path(root).resolve(strict=True)
    draft_name = request.project_id + '/' + request.draft_id
    with (root/'capture.lock').open('a+b') as lease:
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('当前采集执行器已有控制租约。') from None
        if (root/'cleanup-required').exists():
            raise ValueError('上一次独立执行器清理尚未确认。')
        from server.app import Worker

        worker = Worker()
        worker.initial_pause = True
        collection = root / (request.collection_id or 'collection-' + uuid4().hex)
        collection.mkdir(mode=0o700)
        runs = collection/'runs'
        runs.mkdir(mode=0o700)
        report = {
            'id': collection.name, 'project_id': request.project_id, 'draft_id': request.draft_id,
            'draft_revision': request.revision, 'source': draft_name, 'split': request.split,
            'task_key': request.task_id, 'planned_episodes': len(request.seeds),
            'teacher': 'scripted-so101-motion-smoke', 'fps': CONTROL_HZ, 'episodes': [], 'status': 'running',
            **({'source_provenance': request.source_provenance} if request.source_provenance else {}),
        }
        atomic_json(collection/'collection.json', report)
        worker.thread.start()
        try:
            if not await asyncio.to_thread(worker.ready.wait, 25) or worker.failure:
                raise RuntimeError('独立仿真启动失败。')
            for seed in request.seeds:
                finished = await capture_episode(worker, request, seed, runs)
                report['episodes'].append(finished)
                atomic_json(collection/'collection.json', report)
            report.update(status='completed')
        except asyncio.CancelledError:
            report.update(status='cancelled')
            raise
        except Exception:
            report.update(status='failed')
            raise
        finally:
            worker.shutdown.set()
            worker.wake.set()
            await asyncio.to_thread(worker.thread.join, 5)
            if worker.thread.is_alive():
                report.update(status='cleanup_pending')
                atomic_json(root/'cleanup-required', {'collection_id':collection.name})
            atomic_json(collection/'collection.json', report)
        return collection


async def capture_episode(worker, request, seed, runs):
    from server.runlog import RunLog
    from server.simulators import supported_catalog

    scene, task_id = request.task_id.split('/')
    _, _, tasks = supported_catalog(request.backend)
    task = tasks[task_id].get('instruction') or tasks[task_id]['description']
    await worker.execute({
        'action':'load', 'model':'so101', 'scene_id':scene, 'task_id':task_id, 'seed':seed, 'paused': True,
    })
    await worker.execute({'action':'pause','value':True})
    initial = await worker.execute({'action':'checkpoint'})
    observed = await worker.execute({'action':'observe'})
    assert_paused_worker(worker, observed)
    timestep = worker.snapshot['timestep']
    ticks = round(1/(timestep*CONTROL_HZ))
    if ticks < 1 or not math.isclose(ticks*timestep, 1/CONTROL_HZ, abs_tol=1e-10):
        raise ValueError('仿真步长无法对应固定采样周期。')
    log = RunLog('collection', {
        'scene_id':scene, 'task_id':task_id, 'task':task, 'seed':seed, 'robot':observed['robot'],
        'backend':observed['backend'], 'settings':{
            'teacher':'scripted-so101-motion-smoke', 'sample_hz':CONTROL_HZ, 'data_role':request.split,
            'project_id':request.project_id, 'draft_id':request.draft_id, 'draft_revision':request.revision,
            **({'source_provenance': request.source_provenance} if request.source_provenance else {}),
        }}, directory=runs)
    log.save_checkpoint(initial)
    closed = False
    status = 'failed'
    evaluation = {}
    count = 0
    try:
        await worker.execute({'action':'record_start','log':log})
        for number in range(1,request.steps_per_episode+1):
            before = await worker.execute({'action':'observe'})
            assert_paused_worker(worker, before)
            log.write('observation',{'round':number,'observation':log.save_observation(before,number)})
            axes = before['actuators']
            targets = [axis['target'] for axis in axes]
            targets[1] = min(axes[1]['max'], max(axes[1]['min'], targets[1]+0.018))
            log.write('policy_action', {'round':number,'output':{
                'action_type':'actuator_targets','joint_names':[axis['name'] for axis in axes],
                'actions':[targets],'dt_s':1/CONTROL_HZ,
            }})
            previous_steps = worker.snapshot['steps']
            for index,target in enumerate(targets):
                await worker.execute({'action':'control','index':index,'value':target})
            for _ in range(ticks):
                await worker.execute({'action':'step'})
            after = await worker.execute({'action':'observe'})
            assert_paused_worker(worker, after)
            state = worker.snapshot
            duration = after['time'] - before['time']
            advanced = state['steps'] - previous_steps
            applied = [axis['target'] for axis in after['actuators']]
            if (after['generation'] != before['generation'] or advanced != ticks
                    or not math.isclose(duration,1/CONTROL_HZ,abs_tol=1e-8)
                    or any(not math.isclose(a,b,abs_tol=1e-8) for a,b in zip(applied,targets,strict=True))):
                raise RuntimeError('固定控制时钟或执行回执异常。')
            tick = await worker.execute({'action':'checkpoint'})
            log.write_trajectory({
                'index':worker.record_frames,'time':after['time'],'backend':state['backend'],
                'active_robot':tick['active_robot'],'integration_state':tick['state'],
                'evaluation':state['evaluation'],'evaluator_state':tick['evaluator_state'],
            })
            worker.record_frames += 1
            log.write('execution', {
                'round':number,'execution':{'applied_targets':[applied],'control_steps':advanced,'time_delta_s':duration},
                'evaluation':state['evaluation'],'physics_confirmed':True,
            })
            log.write('observation_after',{'round':number,'observation':log.save_observation(after,number,phase='after')})
            count += 1
        evaluation = await worker.execute({'action':'verify_task','generation':observed['generation']})
        log.write('environment_verification',{'evaluation':evaluation})
        status = 'collected'
    except asyncio.CancelledError:
        status = 'cancelled'
        raise
    finally:
        try:
            if worker.recorder is log:
                await worker.execute({'action':'record_stop'})
            await worker.execute({'action':'stop'})
            closed = True
        finally:
            if not closed and status == 'collected':
                status = 'failed'
            log.finish({'status':status,'task_id':task_id,'task':task,'evaluation':evaluation,
                        'native_success':evaluation.get('success'),'metrics':{'transitions':count}})
    return {'run_id':log.id,'state_id':initial['state_id'],'seed':seed,'transitions':count,'native_success':evaluation.get('success')}


def assert_paused_worker(worker, observation):
    names = [camera['name'] for camera in observation.get('cameras', [])]
    state = worker.snapshot
    if (not state.get('paused') or state.get('generation') != observation.get('generation')
            or observation.get('backend',{}).get('engine_id') != ENVIRONMENT
            or observation.get('robot') != 'so101' or len(observation.get('actuators',[])) != 6
            or tuple(names) != REQUIRED_CAMERAS):
        raise RuntimeError('独立采集执行器状态、机器人或原生相机不符合契约。')
