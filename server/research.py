"""Versioned, paired research episodes with frozen evaluation protocols."""
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from .data_paths import data_path
import random
import re
import tempfile
from threading import RLock
import time

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .artifacts import get_method, verify_method
from .runlog import RunLog, run_folder, list_runs
from .run_management import primary_models
from .telemetry import batch_timing, enter_recorded_run
from .scenes import SCENES, TASKS
from .simulation import MODELS
from .simulators import validate_selection, backend_identity, supported_catalog, RUNTIMES

ROOT = Path(__file__).resolve().parents[1]
PROTOCOLS = data_path('protocols')
REGISTRY = data_path('methods', 'registry.json')
PROTOCOL_ID = re.compile(r'^protocol-[0-9a-f]{24}$')
_REGISTRY_LOCK = RLock()


def _write_json_atomic(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            out.write(payload)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            try: os.unlink(temp_name)
            except OSError: pass


def evaluation_contract(engine_id='mujoco'):
    """Evaluator and physical environment are outside the candidate search space."""
    contract = {'input_condition': 'three_rgb_proprioception',
                'inference_timing': 'physics_paused', 'success_denominator': 'all_assigned_episodes'}
    if engine_id in RUNTIMES:
        from .simulators import runtime_info
        try:
            engine_version = runtime_info(engine_id).get('version')
        except (ValueError, OSError):
            engine_version = None
        paths = [f'server/backends/{RUNTIMES[engine_id][2]}.py', 'server/backends/runtime.py', 'server/simulators.py', 'server/task_verification.py', 'server/actions.py']
        if engine_id == 'libero': paths.append('server/backends/libero_catalog.py')
        if engine_id == 'robocasa365': paths.append('server/backends/robocasa_catalog.py')
        if engine_id == 'omnigibson': paths.extend(['server/backends/omnigibson_native.py', 'server/backends/omnigibson_catalog.py', 'server/omnigibson.py'])
        if engine_id in ('ai2thor', 'alfworld_thor'): paths.append('server/backends/alfworld_backend.py')
        if engine_id == 'alfworld_thor': paths.extend(['server/backends/thor_backend.py', 'server/backends/alfworld_thor_assets.py'])
        contract['backend'] = backend_identity(engine_id, engine_version)
        contract['files'] = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in paths}
        if engine_id == 'omnigibson':
            contract.update(input_condition='native_rgb_depth_proprioception', action_condition='whole_body_native',
                            evaluation_condition='bddl_physical_q_separate_from_success')
        if engine_id in ('alfworld','alfworld_thor','ai2thor'):
            contract.update(input_condition='native_text' if engine_id=='alfworld' else 'native_rgb_visible_metadata',
                            inference_timing='turn_based', time_unit='environment_step')
        return contract
    import mujoco
    paths = ['server/scenes.py', 'server/simulation.py', 'server/task_verification.py', 'server/task_graph.py',
             'server/robot_assets.py', 'server/multiarm.py', 'server/control.py', 'server/actions.py']
    contract['mujoco'] = mujoco.__version__
    contract['files'] = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in paths}
    return contract


def _require_continuous_research(engine_id):
    if backend_identity(engine_id)['action_mode'] != 'tcp_pose':
        raise ValueError('研究组合与配对评测目前只支持连续机械臂动作；此环境请使用普通 Agent 接管或原生环境动作。')
    if 'restore' not in backend_identity(engine_id)['capabilities']:
        raise ValueError('此环境尚不支持恢复完整物理初态，不能执行保证相同初态的配对评测；请使用单次 Agent、策略或组合实验，以及官方评测流程。')


def native_split_validation(spec, checkpoint):
    """Check the complete registered split using one native LIBERO pool load."""
    result = {'version': 'native-split-validation-v1', 'engine_id': spec.get('engine_id', 'mujoco'),
              'task_id': spec['task_id'], 'status': 'not_applicable', 'conflicts': [], 'splits': {}}
    if result['engine_id'] != 'libero':
        result['message'] = '此后端不使用 LIBERO 固定初态池；本检查不代表其他后端已验证语义划分。'
        return result
    origin = checkpoint.get('native_initial_state')
    count = origin.get('state_count') if isinstance(origin, dict) else None
    hashes = origin.get('state_sha256_by_index') if isinstance(origin, dict) else None
    def digest(value): return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None
    if (not isinstance(origin, dict) or origin.get('schema_version') != 'libero-native-initial-state-v1'
            or origin.get('status') != 'verified' or type(count) is not int or count < 1
            or not isinstance(hashes, list) or len(hashes) != count or not all(digest(value) for value in hashes)
            or not digest(origin.get('file_sha256')) or origin.get('seed_mapping') != 'seed_mod_state_count'):
        return {**result, 'status': 'unverified', 'message': 'LIBERO 检查点缺少有效原生初态目录；请更新并重新加载环境，旧记录不能证明开发/验证/测试独立。'}
    if (checkpoint.get('task_id') != spec['task_id'] or origin.get('task_id') != spec['task_id']
            or checkpoint.get('scene_id') != spec['scene_id'] or origin.get('scene_id') != spec['scene_id']):
        return {**result, 'status': 'unverified', 'message': 'LIBERO 原生初态目录属于其他任务，不能用于此协议。'}
    seed = checkpoint.get('seed')
    if (type(seed) is not int or type(origin.get('state_index')) is not int or origin['state_index'] != seed % count
            or origin.get('state_sha256') != hashes[seed % count]):
        return {**result, 'status': 'unverified', 'message': 'LIBERO 当前种子、原生编号和内容标识不一致。'}
    pool_id = f"{spec['task_id']}:{origin['file_sha256']}"
    result.update(pool_id=pool_id, source_file=origin.get('file'), state_count=count,
                  identity_basis='task_and_pool_and_state_content')
    seen = {}
    for split in ('development', 'validation', 'test'):
        mapped = []
        for assigned_seed in spec[split + '_seeds']:
            index = assigned_seed % count
            identity = f'{pool_id}:{hashes[index]}'
            row = {'seed': assigned_seed, 'index': index, 'native_initial_state_id': identity}
            mapped.append(row)
            if identity in seen:
                result['conflicts'].append({'first': seen[identity], 'second': {'split': split, **row}})
            else: seen[identity] = {'split': split, **row}
        result['splits'][split] = mapped
    result['status'] = 'conflict' if result['conflicts'] else 'passed'
    result['message'] = ('不同种子映射到相同 LIBERO 原生初态；请重新划分种子，不能将别名作为独立条件。'
                         if result['conflicts'] else '开发、验证和测试的原生初态内容身份互不重叠。')
    return result


class ResearchProtocol(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False, validate_default=True)
    name: str = Field(min_length=1, max_length=120)
    engine_id: str = 'mujoco'
    robot: str = 'so101'
    scene_id: str = 'tabletop'
    task_id: str = 'lift_red'
    development_seeds: list[int] = Field(default_factory=lambda: [42], min_length=1, max_length=100)
    validation_seeds: list[int] = Field(default_factory=lambda: [43, 44, 45], min_length=1, max_length=100)
    test_seeds: list[int] = Field(default_factory=lambda: [46, 47, 48], min_length=1, max_length=100)
    max_sim_time_s: float = Field(default=10, ge=1, le=300)
    max_wall_time_s: float = Field(default=120, ge=1, le=1800)
    max_steps: int = Field(default=20, ge=1, le=600)
    schedule_seed: int = Field(default=0, ge=0, le=2**32 - 1)
    min_success_delta: float = Field(default=0, ge=0, le=1)
    max_error_increase: int = Field(default=0, ge=0, le=100)
    min_pairs: int = Field(default=3, ge=2, le=100)

    @model_validator(mode='after')
    def validate_protocol(self):
        validate_selection(self.engine_id, self.robot, self.scene_id, self.task_id)
        seen = set()
        for name in ('development_seeds', 'validation_seeds', 'test_seeds'):
            seeds = getattr(self, name)
            if len(set(seeds)) != len(seeds) or any(seed < 0 or seed > 2**32 - 1 for seed in seeds):
                raise ValueError('种子必须是不重复的 0–4294967295 整数。')
            if seen.intersection(seeds):
                raise ValueError('开发、验证和测试种子必须互不重叠。')
            seen.update(seeds)
        return self


def register_protocol(spec):
    spec = spec if isinstance(spec, ResearchProtocol) else ResearchProtocol.model_validate(spec)
    # Keep the schema readable for existing records; reject unsupported new
    # experiments before writing an unusable protocol to the registry.
    _require_continuous_research(spec.engine_id)
    content = {'spec': spec.model_dump(), 'contract': evaluation_contract(spec.engine_id),
               'task': supported_catalog(spec.engine_id)[2][spec.task_id], 'schema_version': 'embodied-protocol-v2'}
    encoded = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    protocol_id = 'protocol-' + hashlib.sha256(encoded).hexdigest()[:24]
    PROTOCOLS.mkdir(parents=True, exist_ok=True)
    path = PROTOCOLS / (protocol_id + '.json')
    with _REGISTRY_LOCK:
        if path.exists():
            return get_protocol(protocol_id)
        result = {**content, 'protocol_id': protocol_id, 'created_at': datetime.now(timezone.utc).isoformat()}
        _write_json_atomic(path, result)
        return result


def get_protocol(protocol_id):
    if not PROTOCOL_ID.fullmatch(protocol_id):
        raise ValueError('无效的评测协议编号。')
    path = PROTOCOLS / (protocol_id + '.json')
    if not path.is_file():
        raise ValueError('评测协议不存在。')
    manifest = json.loads(path.read_text(encoding='utf-8'))
    spec = ResearchProtocol.model_validate(manifest['spec']).model_dump()
    if manifest['schema_version'] == 'embodied-protocol-v1': spec.pop('engine_id')
    elif manifest['schema_version'] != 'embodied-protocol-v2': raise ValueError('不支持的评测协议版本。')
    content = {'spec': spec, 'contract': manifest['contract'], 'task': manifest['task'],
               'schema_version': manifest['schema_version']}
    encoded = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    identity = 'protocol-' + hashlib.sha256(encoded).hexdigest()[:24]
    if manifest.get('protocol_id') != protocol_id or identity != protocol_id:
        raise ValueError('评测协议内容与登记编号不一致，请登记新协议。')
    return manifest


def list_protocols():
    if not PROTOCOLS.exists():
        return []
    protocols = []
    for path in sorted(PROTOCOLS.glob('protocol-*.json')):
        try:
            protocols.append(get_protocol(path.stem))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return protocols


class ResearchExperiment(BaseModel):
    model_config = ConfigDict(extra='forbid')
    protocol_id: str
    method_ids: list[str] = Field(min_length=2, max_length=8)
    split: str = 'development'
    record_video: bool = False

    @model_validator(mode='after')
    def validate_selection(self):
        if self.split not in ('development', 'validation', 'test'):
            raise ValueError('请选择 development、validation 或 test。')
        if len(set(self.method_ids)) != len(self.method_ids):
            raise ValueError('不能重复选择同一版本。')
        return self


def aggregate_rows(rows, method_ids):
    result = []
    for method_id in method_ids:
        group = [row for row in rows if row['method_id'] == method_id]
        completed = [row for row in group if row['status'] not in ('queued', 'running')]
        successes = sum(bool((row.get('metrics') or {}).get('success')) and
                        row['status'] not in ('error', 'stopped', 'queued', 'running') for row in group)
        result.append({'method_id': method_id, 'name': group[0]['method_name'] if group else method_id,
                       'assigned': len(group), 'completed': len(completed), 'successes': successes,
                       'success_rate': successes / len(group) if group else 0,
                       'errors': sum(row['status'] == 'error' for row in group),
                       'stopped': sum(row['status'] == 'stopped' for row in group),
                       'wall_time_s': sum((row.get('metrics') or {}).get('wall_time_s', 0) for row in group)})
    return result


class ResearchController:
    def __init__(self, worker, runner):
        self.worker, self.runner = worker, runner
        self.task = None
        self._active_trial = None
        self.state = {'active': False, 'status': 'idle', 'message': '登记方法版本后开始配对评测。', 'rows': [], 'aggregates': []}

    def snapshot(self):
        children = []
        trial = self._active_trial
        if trial and self.runner.task is not None and self.runner.task is not trial['previous_task']:
            child = self.runner.snapshot()
            if child.get('run_id') and child['run_id'] != trial['previous_run_id']:
                trial['row']['run_id'] = child['run_id']
                children.append(child)
        return batch_timing(self.state, getattr(self, 'run_log', None), children)

    async def start(self, request):
        if self.state['active'] or self.runner.snapshot().get('active'):
            raise ValueError('请先停止正在运行的研究任务。')
        request = request if isinstance(request, ResearchExperiment) else ResearchExperiment.model_validate(request)
        protocol = get_protocol(request.protocol_id)
        engine_id = protocol['spec'].get('engine_id', 'mujoco')
        # Composition uses settle, physical checkpoints and TCP candidates.
        # A saved discrete protocol must fail before taking control or logging
        # an experiment that cannot execute even its initialization sequence.
        _require_continuous_research(engine_id)
        if protocol['contract'] != evaluation_contract(engine_id):
            raise ValueError('物理环境或评价器已变化，请登记新的评测协议。')
        with self.worker.lock: current_engine = (self.worker.snapshot.get('backend') or {}).get('engine_id', 'mujoco')
        if current_engine != engine_id: raise ValueError('请先切换到此协议指定的仿真后端。')
        methods = {key: verify_method(key) for key in request.method_ids}
        if any((method['recipe'].get('agent') or {}).get('harness_mode') == 'autonomous' for method in methods.values()):
            raise ValueError('当前研究配方使用单步组合控制器；自主工具编排请从 Agent 接管或方法对比启动。')
        spec = protocol['spec']
        seeds = spec[request.split + '_seeds']
        rows = [{'method_id': method_id, 'method_name': methods[method_id]['recipe']['name'],
                 'seed': seed, 'status': 'queued', 'message': '等待运行。', 'metrics': None}
                for seed in seeds for method_id in request.method_ids]
        self.state = {'active': True, 'status': 'preparing', 'message': '按冻结协议准备配对初态。',
                      'request': request.model_dump(), 'protocol_id': request.protocol_id, 'split': request.split,
                      'rows': rows, 'aggregates': aggregate_rows(rows, request.method_ids)}
        self.task = asyncio.create_task(self.run(request, protocol))
        await enter_recorded_run(self.task, self.state)
        return self.state

    async def stop(self):
        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        self.task = None
        if self.state.get('active'):
            self.state.update(active=False, status='stopped', message='研究实验已停止。')
            for row in self.state.get('rows', []):
                if row['status'] in ('queued', 'running'): row.update(status='stopped', message='实验尚未开始执行该试验。')

    async def run(self, request, protocol):
        with self.worker.lock: backend = self.worker.snapshot.get('backend')
        log = RunLog('research_experiment', {'task': protocol['task']['instruction'],
                     'backend': backend,
                     'protocol': protocol, 'settings': request.model_dump(), 'rows': self.state['rows'],
                     'primary_models': [model for method_id in request.method_ids
                                        for model in primary_models(get_method(method_id))]})
        self.run_log = log
        log.snapshot_provider = self.snapshot
        self.state.update(run_id=log.id, experiment_id=log.id)
        spec = protocol['spec']
        rng = random.Random(spec['schedule_seed'])
        started = time.monotonic()
        try:
            seeds = list(spec[request.split + '_seeds'])
            rng.shuffle(seeds)
            for seed in seeds:
                await self.worker.execute({'action': 'load', 'model': spec['robot'], 'scene_id': spec['scene_id'],
                                           'task_id': spec['task_id'], 'seed': seed})
                await self.worker.execute({'action': 'settle'})
                with self.worker.lock:
                    ep_instruction = (self.worker.snapshot.get('evaluation') or {}).get('instruction') or protocol['task']['instruction']
                checkpoint = await self.worker.execute({'action': 'checkpoint'})
                log.write('initial_state', checkpoint)
                split_check = native_split_validation(spec, checkpoint)
                previous_check = self.state.get('native_split_validation')
                if previous_check and previous_check.get('pool_id') != split_check.get('pool_id'):
                    split_check.update(status='unverified', message='研究运行期间 LIBERO 原生初态目录发生变化，请固定资产后重新运行。')
                self.state['native_split_validation'] = split_check
                if not previous_check or previous_check != split_check: log.write('native_split_validation', split_check)
                if split_check['status'] in ('conflict', 'unverified'):
                    raise ValueError(split_check['message'])
                order = list(request.method_ids)
                rng.shuffle(order)
                for method_id in order:
                    row = next(row for row in self.state['rows'] if row['seed'] == seed and row['method_id'] == method_id)
                    row.update(status='running', initial_state_id=checkpoint['state_id'])
                    if split_check['status'] == 'passed':
                        row['native_initial_state_id'] = next(item['native_initial_state_id']
                            for item in split_check['splits'][request.split] if item['seed'] == seed)
                    self.state.update(status='running', message=f'种子 {seed} · {row["method_name"]}')
                    previous_run_id = self.runner.snapshot().get('run_id')
                    self._active_trial = {'row': row, 'previous_task': self.runner.task,
                                          'previous_run_id': previous_run_id}
                    try:
                        await self.worker.execute({'action': 'restore', 'checkpoint': checkpoint})
                        await self.runner.start({'method_id': method_id, 'task': ep_instruction,
                            'max_sim_time_s': spec['max_sim_time_s'], 'max_wall_time_s': spec['max_wall_time_s'],
                            'max_steps': spec['max_steps'], 'one_step': False, 'record_video': request.record_video})
                        await self.runner.task
                        outcome = self.runner.snapshot()
                        row.update(status=outcome['status'], message=outcome.get('message', ''),
                                   run_id=outcome.get('run_id'), metrics=outcome.get('metrics'), video=outcome.get('video'),
                                   video_views=outcome.get('video_views'))
                    except asyncio.CancelledError:
                        await self.runner.stop()
                        outcome = self.runner.snapshot()
                        if outcome.get('run_id') and outcome['run_id'] != previous_run_id:
                            row.update(status='stopped', message=outcome.get('message', '用户停止。'),
                                       run_id=outcome['run_id'], metrics=outcome.get('metrics'), video=outcome.get('video'),
                                       video_views=outcome.get('video_views'))
                            log.write('trial_result', row)
                        raise
                    except Exception as exc:
                        row.update(status='error', message=str(getattr(exc, 'detail', exc)), metrics={'success': False})
                    log.write('trial_result', row)
                    self._active_trial = None
                    self.state['aggregates'] = aggregate_rows(self.state['rows'], request.method_ids)
            self.state.update(status='complete', message='全部分配试验已结束；成功率分母包含错误、停止和未达成试验。')
        except asyncio.CancelledError:
            self.state.update(status='stopped', message='实验已停止，所有已分配试验保留在分母中。')
            raise
        except Exception as exc:
            self.state.update(status='error', message=str(getattr(exc, 'detail', exc)))
            log.write('error', {'message': self.state['message']})
        finally:
            await self.runner.stop()
            for row in self.state['rows']:
                if row['status'] in ('queued', 'running'):
                    row.update(status='stopped' if self.state['status'] == 'stopped' else 'error',
                               message='实验中断；未完成该次试验。')
            self.state['active'] = False
            self._active_trial = None
            self.state['aggregates'] = aggregate_rows(self.state['rows'], request.method_ids)
            log.finish({**self.state, 'timing': self.snapshot()['timing'],
                        'wall_time_s': round(time.monotonic() - started, 3)})


def read_registry():
    if not REGISTRY.exists():
        return {'active_method_id': None, 'history': []}
    return json.loads(REGISTRY.read_text(encoding='utf-8'))


def write_registry(registry):
    with _REGISTRY_LOCK:
        _write_json_atomic(REGISTRY, registry)
    return registry


def experiment_summaries():
    return [run for run in list_runs(1000) if run.get('kind') == 'research_experiment']


def promote(experiment_id, candidate_id, parent_id):
    candidate, parent = get_method(candidate_id), get_method(parent_id)
    if candidate['recipe'].get('parent_id') != parent_id:
        raise ValueError('候选必须登记为所选父代的直接子版本。')
    path = run_folder(experiment_id) / 'summary.json'
    if not path.is_file():
        raise ValueError('实验尚未结束。')
    result = json.loads(path.read_text(encoding='utf-8'))
    if result.get('kind') != 'research_experiment' or result.get('status') != 'complete' or result.get('split') != 'validation':
        raise ValueError('只有完整结束的验证集配对实验可用于晋升；测试集结果不得用于选版本。')
    protocol = get_protocol(result['protocol_id'])
    if protocol['spec'].get('engine_id') == 'libero' and (result.get('native_split_validation') or {}).get('status') != 'passed':
        raise ValueError('此 LIBERO 实验没有通过原生初态划分检查；旧结果保留可读，但不能用于方法晋升。')
    if protocol['contract'] != evaluation_contract(protocol['spec'].get('engine_id', 'mujoco')):
        raise ValueError('评价环境已变化，旧实验不能用于当前晋升。')
    rows = result['rows']
    groups = {key: [row for row in rows if row['method_id'] == key] for key in (parent_id, candidate_id)}
    if any(len(group) != len({row['seed'] for row in group}) for group in groups.values()):
        raise ValueError('验证结果含重复的版本／种子配对，不能晋升。')
    selected = {key: {row['seed']: row for row in group} for key, group in groups.items()}
    seeds = protocol['spec']['validation_seeds']
    if len(seeds) < protocol['spec']['min_pairs'] or any(set(selected[key]) != set(seeds) for key in selected):
        raise ValueError('验证集完整配对数不足，不能晋升。')
    if any(not selected[parent_id][seed].get('initial_state_id') or
           selected[parent_id][seed]['initial_state_id'] != selected[candidate_id][seed].get('initial_state_id')
           for seed in seeds):
        raise ValueError('父代与子代未共享相同物理初态，不能晋升。')
    if any(row['status'] in ('queued', 'running', 'stopped') for group in selected.values() for row in group.values()):
        raise ValueError('验证配对有未完成试验，不能晋升。')
    def succeeded(row):
        return row['status'] != 'error' and bool((row.get('metrics') or {}).get('success'))
    deltas = np.asarray([int(succeeded(selected[candidate_id][seed])) - int(succeeded(selected[parent_id][seed])) for seed in seeds])
    delta = float(deltas.mean())
    errors = {key: sum(row['status'] == 'error' for row in group.values()) for key, group in selected.items()}
    if delta <= protocol['spec']['min_success_delta'] or errors[candidate_id] - errors[parent_id] > protocol['spec']['max_error_increase']:
        raise ValueError(f'未达到预先登记的晋升门槛：成功率差 {delta:+.3f}，运行错误 {errors[candidate_id]} / 父代 {errors[parent_id]}。')
    rng = np.random.default_rng(protocol['spec']['schedule_seed'])
    bootstrap = rng.choice(deltas, size=(2000, len(deltas)), replace=True).mean(axis=1)
    with _REGISTRY_LOCK:
        registry = read_registry()
        record = {'action': 'promote', 'method_id': candidate_id, 'parent_id': parent_id,
                  'previous_method_id': registry['active_method_id'], 'experiment_id': experiment_id,
                  'protocol_id': result['protocol_id'], 'paired_success_delta': delta,
                  'paired_bootstrap_ci95': np.quantile(bootstrap, [.025, .975]).tolist(),
                  'acceptance_status': 'exploratory', 'message': '达到登记的经验门槛；置信区间不作为独立确认性检验。',
                  'timestamp': datetime.now(timezone.utc).isoformat()}
        registry['history'].append(record)
        registry['active_method_id'] = candidate_id
        with (run_folder(experiment_id) / 'selection.jsonl').open('a', encoding='utf-8') as file:
            file.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + '\n')
        return write_registry(registry)


def rollback():
    with _REGISTRY_LOCK:
        registry = read_registry()
        current = registry['active_method_id']
        if not current:
            raise ValueError('尚无已晋升版本。')
        promotion = next((item for item in reversed(registry['history'])
                          if item['action'] == 'promote' and item['method_id'] == current), None)
        if not promotion:
            raise ValueError('找不到可回退的晋升记录。')
        target = promotion.get('previous_method_id') or promotion['parent_id']
        get_method(target)
        registry['history'].append({'action': 'rollback', 'method_id': target, 'previous_method_id': current,
                                    'timestamp': datetime.now(timezone.utc).isoformat()})
        registry['active_method_id'] = target
        return write_registry(registry)
