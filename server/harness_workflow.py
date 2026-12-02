"""Robot Harness assembly, isolated execution, and version-bound evidence."""
import asyncio
from copy import deepcopy
import random
from threading import Event
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field

from .artifacts import get_method, list_methods, register_method
from .harness_workflow_execution import BIAS_M, ENVIRONMENT, check_environment, run_episode
from .harness_workflow_graph import FORMULA_EXAMPLE, FORMULA_INPUTS, MODULES, PORTS, HarnessGraph, Strict, check_graph
from .harness_workflow_library import REFERENCES, TEMPLATES
from .harness_workbench import (KIND as WORKBENCH_KIND, SELECTED_MODEL, WorkbenchRun, configuration_id, run_workbench,
                                validate_workbench_access, workbench_configuration, workbench_run_spec,
                                workbench_model_targets, workbench_selection)
from .lab_store import Store, digest, now
from .research import ResearchProtocol, aggregate_rows
from .scenes import TASKS
from .simulators import validate_selection


STAGES = (
    ('structure', '结构与能力'), ('contract', '接口与物理语义'),
    ('environment', '依赖与环境'), ('isolated', '模块隔离测试'),
    ('smoke', '原生仿真冒烟'), ('tasks', '任务与扰动'),
)
METHOD_ID = r'^method-[0-9a-f]{24}$'
ACTIVE = {'running', 'stopping'}


class SaveVersion(Strict):
    name: str = Field(min_length=1, max_length=120, pattern=r'^[^\x00-\x1f\x7f]+$')
    graph: HarnessGraph
    parent_id: str | None = Field(default=None, pattern=METHOD_ID)
    change_summary: str = Field(default='', max_length=1000)


class RunVersion(Strict):
    version_id: str = Field(pattern=METHOD_ID)
    baseline_id: str | None = Field(default=None, pattern=METHOD_ID)
    split: Literal['smoke', 'validation', 'test'] = 'smoke'
    video: bool = False


class Promotion(Strict):
    report_id: str = Field(pattern=r'^job-[0-9a-f]{32}$')


def protocol():
    return ResearchProtocol(name='Panda 末端定位 · 受控实验', robot=ENVIRONMENT['robot'],
                            scene_id=ENVIRONMENT['scene'], task_id=ENVIRONMENT['task'],
                            max_wall_time_s=25, max_sim_time_s=14, max_steps=8,
                            validation_seeds=[53, 54, 55], test_seeds=[58, 59, 60],
                            min_pairs=3, schedule_seed=71)


def condition_rows(methods, split, limits):
    seeds = limits.development_seeds if split == 'smoke' else getattr(limits, split+'_seeds')
    rng = random.Random(limits.schedule_seed)
    rows = []
    for seed in seeds:
        conditions = ['nominal'] if split == 'smoke' else ['nominal', 'bias']
        for condition in conditions:
            order = list(methods)
            rng.shuffle(order)
            for method in order:
                rows.append({'method_id': method['id'], 'method_name': method['recipe']['name'],
                             'seed': seed, 'disturbance': condition, 'status': 'queued'})
    return rows


def preflight(graph):
    problems, _, _ = check_graph(graph)
    try:
        contract = check_environment()
    except (ValueError, OSError, ImportError, RuntimeError) as exc:
        contract = None
        problems.append({'stage': 'environment', 'status': 'blocked', 'message': str(exc)[:400]})
    notes = {'structure': '从观测至动作回执的闭环具备所需能力。',
             'contract': '端口类型、坐标系、单位与动作语义匹配。',
             'environment': '已核对 MuJoCo / Panda 和任务目录，初始化在冒烟试验中确认。',
             'isolated': '自定义表达式通过正常、边界与反馈三组输入检查。'}
    rows = []
    for key, label in STAGES:
        errors = [row for row in problems if row['stage'] == key]
        if errors:
            status, detail = 'blocked', errors[0]['message']
        elif key in ('smoke', 'tasks'):
            status, detail = 'unverified', '等待运行证据。'
        elif key == 'isolated' and not any(n.module == 'formula_goal' for n in graph.nodes):
            status, detail = ('passed', '内置模块已按声明检查。')
        else:
            status, detail = 'passed', notes[key]
        rows.append({'id': key, 'label': label, 'status': status, 'message': detail, 'issues': errors})
    return {'runnable': not problems, 'stages': rows, 'contract': contract}


def verified(row):
    return row.get('status') == 'verified' and (row.get('metrics') or {}).get('success') is True


def comparison(report):
    """Require full physical pairs and distinct initial state contents per seed."""
    base, candidate = report.get('baseline_id'), report['version_id']
    if not base:
        return {'status': 'unverified', 'message': '选择基线版本可进行配对比较。'}
    groups = {key: {} for key in (base, candidate)}
    limits = report['protocol']
    required = {(seed, condition) for seed in limits[report['split']+'_seeds'] for condition in ('nominal', 'bias')}
    for row in report['rows']:
        group = groups[row['method_id']]
        key = (row['seed'], row['disturbance'])
        if key in group:
            return {'status': 'unverified', 'message': '证据有重复的版本、初态与扰动组合。'}
        group[key] = row
    if any(set(group) != required for group in groups.values()):
        return {'status': 'unverified', 'message': '配对运行尚未覆盖冻结的条件。'}
    baseline, variant = groups[base], groups[candidate]
    states = {}
    deltas = []
    for key in sorted(required):
        left, right = baseline[key], variant[key]
        if not left.get('initial_state_id') or left['initial_state_id'] != right.get('initial_state_id'):
            return {'status': 'unverified', 'message': '部分方法没有共享同一物理初态。'}
        previous = states.setdefault(key[0], left['initial_state_id'])
        if previous != left['initial_state_id']:
            return {'status': 'unverified', 'message': '同一种子的扰动组物理初态不一致。'}
        deltas.append(int(verified(right))-int(verified(left)))
    if len(set(states.values())) < limits['min_pairs'] or len(set(states.values())) != len(states):
        return {'status': 'unverified', 'message': '独立物理初态数量不足。'}
    if any(row['status'] in ('queued', 'running', 'stopped', 'interrupted') for row in report['rows']):
        return {'status': 'unverified', 'message': '部分配对未完成，不能晋升。'}
    gain = sum(deltas)/len(deltas)
    errors = {version: sum(row['status'] in ('error', 'limit') for row in group.values())
              for version, group in groups.items()}
    passed = gain > limits['min_success_delta'] and errors[candidate] - errors[base] <= limits['max_error_increase']
    return {'status': 'passed' if passed else 'unverified', 'pairs': len(deltas),
            'independent_initial_states': len(set(states.values())), 'success_rate_delta': gain,
            'errors': errors, 'scope': '固定初态与扰动的探索性对比',
            'message': '在这组条件中超过基线。' if passed else '本次对比未达到预先登记的收益门槛。'}


def finished_evidence(report, candidate):
    rows = [row for row in report['rows'] if row['method_id'] == candidate['id']]
    smoke_passed = any(row.get('simulation_smoke') for row in rows)
    outcomes = [row for row in rows if row['status'] in ('verified', 'unverified')]
    complete = report['status'] == 'complete'
    result = comparison(report) if report['baseline_id'] else {
        'status': 'unverified', 'message': '选择基线版本可进行配对比较。'}
    tasks_passed = complete and len(outcomes) == len(rows) and all(verified(row) for row in rows)
    promotion = (complete and report['split'] == 'validation' and smoke_passed and tasks_passed
                 and result['status'] == 'passed' and candidate['recipe']['parent_id'] == report['baseline_id'])
    return {'structure': 'passed', 'simulation': 'passed' if smoke_passed else 'unverified',
            'task': {'status': 'passed' if tasks_passed else 'unverified', 'successes': sum(verified(row) for row in rows),
                     'assigned': len(rows), 'native_verdicts': len(outcomes)},
            'comparison': result, 'promotion': 'eligible' if promotion else 'unverified'}


class RobotWorkflow:
    def __init__(self, root, lock, authorize, lab_active, *, workbench_agent=None, worker_factory=None,
                 workbench_busy=lambda: False):
        from .harness_runtimes import HarnessRuntimes
        self.store = Store(root)
        self.lock = lock
        self.authorize = authorize
        self.lab_active = lab_active
        self.task = None
        self.cancel = Event()
        self.current = None
        self.closing = False
        self.workbench_agent = workbench_agent
        self.worker_factory = worker_factory
        self.runtimes = HarnessRuntimes(lock, lambda: self.closing or self.active or lab_active() or workbench_busy())

    @property
    def active(self):
        return self.task is not None and not self.task.done()

    @staticmethod
    def version(key):
        method = get_method(key)
        if method['recipe']['mode'] != 'robot_harness':
            raise FileNotFoundError('Robot Harness 版本不存在。')
        return method

    @staticmethod
    def cards():
        return [{
            'id': row['id'], 'name': row['recipe']['name'], 'parent_id': row['recipe']['parent_id'],
            'generation': row['recipe']['evolution_generation'], 'created_at': row['created_at'],
            'graph': row['recipe']['harness_graph'],
        } for row in list_methods(limit=None, include_harness=True) if row['recipe']['mode'] == 'robot_harness']

    def publish(self):
        self.store.put('jobs', self.current, self.current['id'])

    def recover(self):
        for row in self.store.list('jobs'):
            if row.get('status') in ACTIVE:
                row.update(status='interrupted', ended_at=now())
                if row.get('kind') == WORKBENCH_KIND:
                    row['result'] = {'status': 'interrupted', 'run_id': row.get('progress', {}).get('run_id'),
                                     'success': None, 'evaluation_valid': False, 'evaluation': None,
                                     'message': '工作区重启，本次运行已中断。'}
                for attempt in row.get('rows', []):
                    if attempt['status'] in ('queued', 'running'):
                        attempt.update(status='interrupted', message='工作区重启。')
                self.store.put('jobs', row, row['id'])

    def report(self, key):
        if self.current and self.current['id'] == key:
            return deepcopy(self.current)
        return {**self.store.get('jobs', key), 'id': key}

    def recent(self):
        return [{k: row.get(k) for k in ('id', 'version_id', 'baseline_id', 'split', 'status', 'created_at',
                                         'ended_at', 'evidence')} for row in self.store.list('jobs')
                if row.get('kind') != WORKBENCH_KIND][:40]

    def workbench_preview(self):
        active_report = self.current['id'] if self.active and self.current['kind'] == WORKBENCH_KIND else None
        recent_report = next((row['id'] for row in self.store.list('jobs') if row.get('kind') == WORKBENCH_KIND), None)
        busy = self.closing or self.active or self.lab_active()
        if self.workbench_agent is None or self.worker_factory is None:
            return {'available': False, 'busy': busy, 'reason': '工作台运行入口未连接。',
                    'configuration_id': None, 'model': None, 'selection': None, 'options': [],
                    'active_report': active_report, 'recent_report': recent_report, 'model_choices': []}
        selection, options = workbench_selection(self.workbench_agent)
        model_choices = []
        for choice in (SELECTED_MODEL, *workbench_model_targets(self.workbench_agent)):
            reason = None
            model = config_id = None
            try:
                settings, credentials, model = workbench_configuration(self.workbench_agent, choice)
                config_id = configuration_id(settings, choice)
                validate_workbench_access(settings, credentials)
            except ValueError as exc:
                reason = str(exc)
            model_choices.append({'id': choice, 'model': model, 'available': reason is None, 'reason': reason,
                                  'configuration_id': config_id})
        primary = {key: value for key, value in model_choices[0].items() if key != 'id'}
        return {**primary, 'busy': busy, 'model_choices': model_choices,
                'selection': selection, 'options': options,
                'active_report': active_report, 'recent_report': recent_report}

    async def start_workbench(self, body):
        if self.closing or self.active or self.lab_active():
            raise ValueError('工作区已有评测实验，结束后可运行视觉闭环。')
        if self.workbench_agent is None or self.worker_factory is None:
            raise ValueError('工作台运行入口未连接。')
        settings, credentials, model = workbench_configuration(self.workbench_agent, body.model_choice)
        if body.configuration_id != configuration_id(settings, body.model_choice):
            raise ValueError('工作台模型配置已变更，请刷新后重新确认。')
        validate_workbench_access(settings, credentials)
        selection = {'engine': ENVIRONMENT['engine'], 'robot': ENVIRONMENT['robot'],
                     **body.model_dump(include={'scene', 'task', 'seed'})}
        validate_selection(selection['engine'], selection['robot'], body.scene, body.task)
        plan = workbench_run_spec(body, selection, settings)
        self.cancel = Event()
        self.current = {'kind': WORKBENCH_KIND, 'status': 'running', 'created_at': now(),
                        'selection': selection, 'model': model, 'model_choice': body.model_choice,
                        'progress': {'phase': 'loading'}, 'result': None,
                        'budget': body.model_dump(include={'max_steps', 'max_sim_time_s', 'max_wall_time_s', 'video'})}
        self.current['id'] = self.store.put('jobs', self.current)
        self.task = asyncio.create_task(self._execute_workbench(plan, selection, credentials))
        return self.report(self.current['id'])

    async def _execute_workbench(self, plan, selection, credentials):
        row = self.current

        def progress(update):
            last = row['progress']
            details = {key: value for key, value in update.items() if value is not None}
            changed = any(key in details and last.get(key) != details[key] for key in ('phase', 'round', 'run_id'))
            last.update(details)
            if changed:
                self.publish()

        try:
            result = await run_workbench(self.worker_factory, plan, selection, credentials, self.cancel.is_set, progress)
        except Exception as exc:
            result = {'status': 'error', 'run_id': row['progress'].get('run_id'),
                      'success': None, 'evaluation_valid': False, 'evaluation': None,
                      'message': f'视觉闭环运行或清理失败：{type(exc).__name__}。'}
        row.update(status=result['status'], ended_at=now(), result=result)
        self.publish()

    def registry(self):
        key = 'plan-' + '0' * 32
        try:
            return key, self.store.get('plans', key)
        except FileNotFoundError:
            return key, {'active_id': None, 'history': []}

    async def start(self, body):
        if self.closing or self.active or self.lab_active():
            raise ValueError('工作区已有评测实验，结束后可执行此 Harness。')
        candidate = self.version(body.version_id)
        graph = HarnessGraph.model_validate(candidate['recipe']['harness_graph'])
        if body.baseline_id == body.version_id or (body.baseline_id and body.split == 'smoke'):
            raise ValueError('请选择不同的对比版本并使用验证集。')
        if body.split == 'test' and self.registry()[1]['active_id'] != body.version_id:
            raise ValueError('请先冻结并晋升候选，随后运行封存测试。')
        methods = [candidate, self.version(body.baseline_id)] if body.baseline_id else [candidate]
        check = preflight(graph)
        if not check['runnable']:
            raise ValueError('请先处理验证报告中的阻断项。')
        if any(check_graph(HarnessGraph.model_validate(m['recipe']['harness_graph']))[0] for m in methods):
            raise ValueError('对比版本存在接口或模块阻断项。')
        limits = protocol()
        rows = condition_rows(methods, body.split, limits)
        self.cancel = Event()
        self.current = {**body.model_dump(), 'protocol': limits.model_dump(), 'contract': check['contract'],
                        'kind': 'robot_harness', 'rows': rows, 'status': 'running', 'created_at': now(),
                        'preflight': check, 'progress': {}, 'events': []}
        self.current['id'] = self.store.put('jobs', self.current)
        self.task = asyncio.create_task(self._execute(methods, limits))
        return self.report(self.current['id'])

    def _apply_progress(self, update):
        self.current['progress'].update({k: v for k, v in update.items() if k != 'event'})
        if 'event' in update:
            self.current['events'].append(update['event'])
            self.current['events'] = self.current['events'][-30:]

    async def _execute(self, methods, limits):
        loop = asyncio.get_running_loop()
        row = self.current
        by_id = {method['id']: method for method in methods}
        try:
            for index, attempt in enumerate(row['rows']):
                if self.cancel.is_set():
                    break
                attempt['status'] = 'running'
                row.update(progress={'index': index, 'seed': attempt['seed'], 'method_id': attempt['method_id']}, events=[])
                self.publish()
                try:
                    result = await asyncio.to_thread(
                        run_episode, by_id[attempt['method_id']], attempt['seed'], attempt['disturbance'], limits,
                        self.cancel, lambda update: loop.call_soon_threadsafe(self._apply_progress, update),
                        video=row['video'],
                    )
                    attempt.update(result)
                except (ValueError, OSError, RuntimeError) as exc:
                    attempt.update(status='error', message=str(exc)[:400])
                self.publish()
            row['status'] = 'stopped' if self.cancel.is_set() else 'complete'
        except Exception as exc:
            row.update(status='error', error=f'运行记录写入失败或运行器中断：{type(exc).__name__}')
        finally:
            for pending in row['rows']:
                if pending['status'] in ('running', 'queued'):
                    pending.update(status='stopped' if self.cancel.is_set() else 'interrupted')
            row.update(ended_at=now(), evidence=finished_evidence(row, methods[0]),
                       aggregate=aggregate_rows(row['rows'], [m['id'] for m in methods]))
            row['progress']['node'] = None
            self.publish()

    def stop(self):
        if self.active:
            self.cancel.set()
            self.current['status'] = 'stopping'
            self.publish()
        return self.current

    async def close(self):
        self.closing = True
        await self.runtimes.close()
        self.stop()
        if self.active:
            await asyncio.shield(self.task)

    def promote(self, key):
        report = self.report(key)
        if report.get('split') != 'validation' or report.get('status') != 'complete':
            raise ValueError('晋升需要一份已完成的独立验证集报告。')
        candidate = self.version(report['version_id'])
        current = check_environment()
        if current != report.get('contract') or finished_evidence(report, candidate)['promotion'] != 'eligible':
            raise ValueError('证据未达到晋升门槛或执行环境已变化。')
        parent = self.version(report['baseline_id'])
        registry_key, state = self.registry()
        if state['active_id'] not in (None, parent['id']):
            raise ValueError('请以当前已晋升版本为父代比较，再提交候选。')
        state['history'].append({'action': 'promote', 'version_id': candidate['id'], 'previous_id': parent['id'],
                                 'report_id': key, 'created_at': now()})
        state['active_id'] = candidate['id']
        self.store.put('plans', state, registry_key)
        return state

    def rollback(self):
        registry_key, state = self.registry()
        current = state['active_id']
        entry = next((item for item in reversed(state['history'])
                      if item['action'] == 'promote' and item['version_id'] == current), None)
        if not entry:
            raise ValueError('当前版本没有可回退的晋升记录。')
        target = self.version(entry['previous_id'])['id']
        state['history'].append({'action': 'rollback', 'version_id': target, 'previous_id': current, 'created_at': now()})
        state['active_id'] = target
        self.store.put('plans', state, registry_key)
        return state

    def mount(self):
        from .harness_runtimes import mount_harness_runtimes
        api = APIRouter(prefix='/api/robot-harness')
        mount_harness_runtimes(api, self.runtimes, self.authorize)

        def error(exc):
            return HTTPException(404 if isinstance(exc, FileNotFoundError) else 400, str(exc))

        @api.get('/catalog')
        async def catalog():
            return {'modules': MODULES, 'ports': PORTS, 'references': REFERENCES, 'templates': TEMPLATES,
                    'environment': ENVIRONMENT, 'task': TASKS[ENVIRONMENT['task']],
                    'formula': {'inputs': FORMULA_INPUTS, 'example': FORMULA_EXAMPLE},
                    'protocol': protocol().model_dump(), 'bias_m': BIAS_M}

        @api.get('/versions')
        async def versions():
            return {'versions': await asyncio.to_thread(self.cards), 'registry': self.registry()[1]}

        @api.get('/versions/{key}')
        async def read_version(key: str):
            try:
                row = self.version(key)
                return {'id': key, 'created_at': row['created_at'], 'recipe': row['recipe']}
            except (ValueError, FileNotFoundError) as exc:
                raise error(exc)

        @api.post('/versions')
        async def save(body: SaveVersion, request: Request):
            self.authorize(request)
            try:
                if not body.name.strip():
                    raise ValueError('请输入版本名称。')
                row = await asyncio.to_thread(register_method, {
                    'name': body.name.strip(), 'mode': 'robot_harness', 'parent_id': body.parent_id,
                    'change_summary': body.change_summary, 'harness_graph': body.graph.model_dump(),
                }, workflow='harness')
                return {'id': row['id'], 'recipe': row['recipe'], 'created_at': row['created_at']}
            except (ValueError, FileNotFoundError) as exc:
                raise error(exc)

        @api.post('/validate')
        async def validate(body: HarnessGraph, request: Request):
            self.authorize(request)
            return await asyncio.to_thread(preflight, body)

        @api.get('/workbench')
        async def workbench():
            return self.workbench_preview()

        @api.post('/workbench')
        async def start_workbench(body: WorkbenchRun, request: Request):
            self.authorize(request)
            async with self.lock:
                try:
                    return await self.start_workbench(body)
                except ValueError as exc:
                    raise error(exc)

        @api.post('/workbench/{key}/stop')
        async def stop_workbench(key: str, request: Request):
            self.authorize(request)
            async with self.lock:
                if not self.active or self.current['kind'] != WORKBENCH_KIND or self.current['id'] != key:
                    raise HTTPException(409, '这次视觉闭环当前没有运行。')
                return self.stop()

        @api.get('/reports')
        async def reports():
            active = self.current['id'] if self.active and self.current['kind'] != WORKBENCH_KIND else None
            return {'active': active, 'reports': self.recent()}

        @api.get('/reports/{key}')
        async def report(key: str):
            try:
                return self.report(key)
            except (ValueError, FileNotFoundError) as exc:
                raise error(exc)

        @api.post('/run')
        async def run(body: RunVersion, request: Request):
            self.authorize(request)
            async with self.lock:
                try:
                    return await self.start(body)
                except (ValueError, FileNotFoundError) as exc:
                    raise error(exc)

        @api.post('/stop')
        async def stop(request: Request):
            self.authorize(request)
            async with self.lock:
                if self.current and self.current['kind'] == WORKBENCH_KIND:
                    return None
                return self.stop()

        @api.post('/promote')
        async def promote(body: Promotion, request: Request):
            self.authorize(request)
            async with self.lock:
                try:
                    return self.promote(body.report_id)
                except (ValueError, FileNotFoundError) as exc:
                    raise error(exc)

        @api.post('/rollback')
        async def rollback(request: Request):
            self.authorize(request)
            async with self.lock:
                try:
                    return self.rollback()
                except (ValueError, FileNotFoundError) as exc:
                    raise error(exc)

        return api
