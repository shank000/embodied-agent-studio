"""Frozen catalog evaluation plans and workspace-owned execution adapters."""
import asyncio
from copy import deepcopy
import json
import inspect
import math
import time
from typing import Annotated, Literal
from fastapi import HTTPException
from pydantic import Field, model_validator, SecretStr
from .lab_training import Strict
from .lab_store import digest


RepeatCount = Annotated[int, Field(strict=True, ge=1, le=50)]
EVALUATION_FEATURES = {'task_repeats': True, 'uni_robot_agent_libero': True, 'qwen_code_router': True, 'model_router_strategies': True, 'retest_merge': True, 'direct_token_price': True}
RepeatOverrides = Annotated[dict[Annotated[str, Field(min_length=1, max_length=512)], RepeatCount], Field(max_length=2000)]


class BenchSpec(Strict):
    backend: str = Field(min_length=1, max_length=64)
    robot: str = Field(min_length=1, max_length=64)
    method_id: str | None = Field(default=None, pattern=r'^method-[0-9a-f]{24}$')
    method_ids: list[str] | None = Field(default=None, min_length=1, max_length=16)
    protocol: Literal['platform-catalog','official-protocol','libero-agent'] = 'platform-catalog'
    # Missing on historical plans: preserve their task/seed/method ordering.
    execution_order: Literal['method_first','task_first'] = 'task_first'
    official_adapters: dict = Field(default_factory=dict)

    @model_validator(mode='after')
    def methods(self):
        import re
        ids=self.method_ids or ([self.method_id] if self.method_id else [])
        if not ids or len(set(ids))!=len(ids) or any(not re.fullmatch(r'method-[a-f0-9]{24}',x) for x in ids):
            raise ValueError('请选择无重复的已登记方法版本。')
        if self.method_id and self.method_id!=ids[0]: raise ValueError('method_id 必须与首个 method_ids 一致。')
        self.method_id=ids[0]; self.method_ids=ids
        return self
    tasks: list[str] | None = Field(default=None, min_length=1, max_length=2000)
    seeds: list[int] = Field(default_factory=lambda:[42], min_length=1, max_length=20)
    repeats: RepeatCount = 1
    task_repeats: RepeatOverrides = Field(default_factory=dict)

    @model_validator(mode='before')
    @classmethod
    def strict_seeds(cls, value):
        if isinstance(value, dict) and 'seeds' in value:
            seeds=value['seeds']
            if not isinstance(seeds,list) or any(type(seed) is not int or not 0<=seed<2**32 for seed in seeds):
                raise ValueError('seed 必须是无重复的非负 32 位整数。')
            if len(set(seeds))!=len(seeds):
                raise ValueError('seed 不能重复。')
        return value
    max_steps: int = Field(default=30, ge=1)
    max_sim_time_s: float = Field(default=60, ge=1, le=7200)
    max_wall_time_s: float = Field(default=3600, ge=1, le=7200)
    record_video: bool = True


class WallClockLimitReached(TimeoutError):
    """The frozen task budget ended; this is not an execution failure."""
    def __init__(self, limit_s=None):
        self.limit_s=limit_s
        super().__init__('单任务墙钟预算已耗尽。')


class WallClockBudget:
    """Monotonic execution budget; loading and admission waits are not charged."""
    def __init__(self, seconds, loading):
        self.seconds=float(seconds); self.loading=loading; self.started=time.monotonic()
        tracker=self.loading()
        self._wait_seen=float(tracker.waiting_seconds()) if tracker is not None else 0.
        self._wait_waived=0.

    def restart(self):
        """Begin a fresh execution window after a confirmed environment load."""
        self.started=time.monotonic()
        tracker=self.loading()
        self._wait_seen=float(tracker.waiting_seconds()) if tracker is not None else 0.
        self._wait_waived=0.

    def elapsed(self):
        tracker=self.loading()
        waited=float(tracker.waiting_seconds()) if tracker is not None else 0.
        if waited>=self._wait_seen: self._wait_waived+=waited-self._wait_seen
        else: self._wait_waived+=waited
        self._wait_seen=waited
        return max(0.,time.monotonic()-self.started-self._wait_waived)

    def remaining(self):
        value=self.seconds-self.elapsed()
        if value<=0: raise WallClockLimitReached(self.seconds)
        return value


class EnvironmentLoadBudget(WallClockBudget):
    def remaining(self):
        try:
            return super().remaining()
        except WallClockLimitReached as exc:
            raise RuntimeError(f'仿真环境初始化超过 {self.seconds:g} 秒，未启动模型；请检查仿真服务。') from exc


def freeze_plan(spec, catalog, method, config_hash=None):
    spec=BenchSpec.model_validate(spec)
    if len(set(spec.seeds))!=len(spec.seeds) or any(type(s) is not int or not 0<=s<2**32 for s in spec.seeds):
        raise ValueError('seed 必须是无重复的非负 32 位整数。')
    if spec.robot not in catalog['models']: raise ValueError('机器人不属于所选后端。')
    all_items=catalog['items']; lookup={r['key']:r for r in all_items}
    selected=list(lookup) if spec.tasks is None else spec.tasks
    if not selected or len(set(selected))!=len(selected) or any(k not in lookup for k in selected):
        raise ValueError('任务集合为空、重复或不属于当前目录。')
    if not set(spec.task_repeats).issubset(selected):
        raise ValueError('单项重复次数只能配置给已选中的任务。')
    methods=deepcopy(method if isinstance(method,list) else [method])
    if len(methods)!=len(spec.method_ids): raise ValueError('方法版本数量不匹配。')
    if any(m['recipe']['mode']=='subtask_router' for m in methods):
        from .subtask_routing import PROFILE
        if spec.protocol!='platform-catalog' or (spec.backend,spec.robot)!=(PROFILE['backend'],PROFILE['robot']):
            raise ValueError('此子任务路由方法绑定 RoboDojo 平台目录的双 ARX X5。')
    if spec.protocol == 'official-protocol':
        for method_version in methods:
            agent = method_version['recipe'].get('agent') or {}
            if agent.get('harness') == 'qwen_code' and (agent.get('router') or {}).get('enabled'):
                raise ValueError('Qwen Code 概率 Router 适用于平台目录评测，请为官方协议使用独立适配器。')
    repetitions = {key: spec.task_repeats.get(key, spec.repeats) for key in selected}
    if sum(repetitions.values()) * len(spec.seeds) * len(methods) > 10000:
        raise ValueError('单作业最多 10000 次计划尝试，请减少任务、种子、方法或重复次数。')
    sequence=((k,seed,mid) for mid in spec.method_ids for k in selected for seed in spec.seeds) if spec.execution_order=='method_first' else (
        (k,seed,mid) for k in selected for seed in spec.seeds for mid in spec.method_ids)
    attempts=[{**deepcopy(lookup[k]),'seed':seed,'method_id':mid,'repeat_index':index,'repeat_count':repetitions[k],
               'status':'not_run','success':None,'evaluation_valid':False,'error':None}
              for k,seed,mid in sequence for index in range(1, repetitions[k] + 1)]
    if spec.protocol=='official-protocol':
        from .lab_official import prepare_attempts
        official_proto = (catalog.get('protocols') or {}).get('official-protocol')
        runtime_info = (official_proto if isinstance(official_proto, dict) and 'runnable' in official_proto else None)
        prepare_attempts(spec, attempts, runtime=runtime_info)
    elif spec.protocol == 'libero-agent':
        from .lab_libero_agent import prepare_attempts
        prepare_attempts(spec, attempts, methods, catalog['protocols'][spec.protocol])
    return {'schema_version':'tieract-bench-plan-v2','suite':spec.protocol,
        'official_benchmark':spec.protocol=='official-protocol','benchmark_equivalent':False,
        'protocols':deepcopy(catalog.get('protocols') or {}),
        'catalog_hash':digest(catalog_contract(catalog)),'runtime_identity':runtime_identity(catalog),'catalog_count':len(all_items),'selected_count':len(selected),
        'coverage':'all_catalog' if len(selected)==len(all_items) else 'subset',
        'spec':spec.model_dump(),'method':methods[0],'method_hash':digest(methods[0]),
        'methods':dict(zip(spec.method_ids,methods)), 'method_hashes':{k:digest(v) for k,v in zip(spec.method_ids,methods)},
        'workbench_config_hash':config_hash,'runtime':catalog.get('runtime'), 'attempts':attempts}


def plan_methods(plan):
    return plan.get('methods') or {plan['spec']['method_id']:plan['method']}


def attempt_identity(item, default_method_id=None):
    return item.get('method_id', default_method_id), item.get('key'), item.get('seed'), item.get('repeat_index', 1)


def attempt_contract(item):
    # Old frozen plans predate the two repetition fields. Normalize only for
    # contract checks. Their stored snapshot and content hash stay untouched.
    return {**item, 'repeat_index': item.get('repeat_index', 1), 'repeat_count': item.get('repeat_count', 1)}


def no_runnable_attempts(plan):
    """Return an actionable error when a frozen plan cannot run at all."""
    attempts=plan.get('attempts') or []
    if not attempts: return '计划没有评测尝试。请重新选择任务、种子和方法。'
    if any(item.get('supported',True) for item in attempts): return None
    reasons=[]
    for item in attempts:
        reason=(item.get('reason') or '').strip().rstrip('。；;. ')
        if reason and reason not in reasons: reasons.append(reason)
    protocol=plan.get('suite') or (plan.get('spec') or {}).get('protocol') or 'platform-catalog'
    message=f'计划的 {len(attempts)} 次尝试均不满足运行条件。'
    if reasons: message+='原因：'+'；'.join(reasons[:3])+'。'
    if protocol=='official-protocol':
        message+=(' 当前请求是官方协议评测；平台不会自动改写为平台目录评测。'
                  '请切换评测协议，或按文档配置官方 5.1 运行时并为每个方法声明官方适配器。')
    else:
        message+=' 请检查运行时依赖和任务兼容性后重新冻结计划。'
    return message


def catalog_contract(catalog):
    # Runtime validation timestamps/last error are not a different scientific catalog.
    return {k:catalog.get(k) for k in ('backend','models','items','scope','protocol','seed_label')}|{'runtime':runtime_identity(catalog)}


def runtime_identity(catalog):
    runtime=catalog.get('runtime') or {}
    return {**{k:runtime.get(k) for k in ('id','version','profile','source_commit','isaacsim_version','benchmark_equivalent')},
            'fingerprint':(runtime.get('runtime_validation') or {}).get('fingerprint')}


def task_aggregates(attempts):
    groups={}
    for item in attempts: groups.setdefault((item.get('method_id'),item['key']),[]).append(item)
    return [{'method_id':method,'key':key,**aggregate(items)} for (method,key),items in groups.items()]


def aggregate(attempts):
    terminal_statuses={'completed','failed','timed_out','cancelled','interrupted'}
    completed=[a for a in attempts if a['status']=='completed']
    valid=[a for a in attempts if a.get('evaluation_valid') is True and type(a.get('success')) is bool]
    successes=sum(a['success'] for a in valid)
    native_valid=[a for a in attempts if a.get('evaluation_valid') is True]
    statuses={k:sum(a['status']==k for a in attempts) for k in sorted({a['status'] for a in attempts})}
    executed=[a for a in attempts if a.get('started_at') or a['status'] not in ('not_run','blocked')]
    terminal=bool(attempts) and bool(valid) and len(executed)==len(attempts) and all(a['status'] in terminal_statuses for a in attempts)
    archived=[past for item in attempts for past in item.get('previous_attempts',[])]
    resource_attempts=executed+archived
    known=[]; fully_priced=0
    for a in resource_attempts:
        cost=a.get('cost') or {}
        if cost.get('status')=='complete' and type(cost.get('amount_usd')) in (int,float):
            known.append(cost['amount_usd']); fully_priced+=1
        elif cost.get('known_amount_available') is True and type(cost.get('known_amount_usd')) in (int,float):
            known.append(cost['known_amount_usd'])
    tokens={}
    for key in ('input_tokens','output_tokens','total_tokens'):
        values=[a.get('usage',{}).get(key) for a in resource_attempts if isinstance(a.get('usage'),dict)]
        measured=[v for v in values if type(v) in (int,float)]
        tokens[key]={'known':sum(measured) if measured else None,'missing_attempts':len(resource_attempts)-len(measured)}
    calls=[(a.get('timing') or {}).get('inference_calls') for a in resource_attempts]
    recorded_calls=[x for x in calls if type(x) is int]
    native={}
    for a in attempts:
        if not a.get('native_score_definition'): continue
        key=(a.get('method_id'),a['native_score_definition'])
        row=native.setdefault(key,{'method_id':key[0],'definition':key[1],'planned_episodes':0,'valid_episodes':0,'successes':0,'score_sum':0})
        expected=a.get('native_expected_episodes')
        row['planned_episodes']=row['planned_episodes']+expected if row['planned_episodes'] is not None and type(expected) is int else None
        m=a.get('native_metrics') or {}
        for k in ('valid_episodes','successes','score_sum'): row[k]+=m.get(k,0)
    for row in native.values():
        row['mean_score']=row['score_sum']/row['valid_episodes'] if row['valid_episodes'] else None
        row['completed_episode_success_rate']=row['successes']/row['valid_episodes'] if row['valid_episodes'] else None
    scores={}
    for a in attempts:
        if a.get('evaluation_valid') is True and type(a.get('score')) in (float,int) and a.get('score_definition'):
            scores.setdefault(a['score_definition'],[]).append(a['score'])
    return {'planned':len(attempts),'executed':len(executed),'completed':len(completed),'valid_evaluations':len(native_valid),'successes':successes,
        'coverage_rate':len(executed)/len(attempts) if attempts else None,
        'success_rate':successes/len(attempts) if terminal else None,
        'final_success_rate':successes/len(attempts) if terminal else None,
        'completed_success_rate':successes/len(valid) if valid else None,
        'unexecuted':len(attempts)-len(executed),'unfinished':sum(a['status'] not in terminal_statuses for a in attempts),
        'request_records':{'known':sum(recorded_calls) if recorded_calls else None,'missing_attempts':len(resource_attempts)-len(recorded_calls),'scope':'记录调用，可能含 CLI 会话汇总；不是动作轮数'},'statuses':statuses,'cost_known_attempts':len(known),'cost_unknown_attempts':len(resource_attempts)-fully_priced,'cost_known_usd':sum(known) if known else None,
        'cost_complete':terminal and fully_priced==len(resource_attempts), 'archived_executions':len(archived),'tokens':tokens,
        'official_episode_groups':list(native.values()),'native_scores':[{'definition':k,'count':len(v),'mean':sum(v)/len(v)} for k,v in scores.items()],
        'elapsed_s':sum(v for a in attempts+archived if type(v:=a.get('elapsed_s')) in (int,float) and math.isfinite(v))}


def evaluation_catalog(engine, protocol):
    if protocol == 'official-protocol':
        from .lab_official import official_catalog
        return official_catalog(engine)
    if protocol == 'libero-agent':
        from .lab_libero_agent import catalog
        return catalog(engine)
    if protocol == 'platform-catalog':
        return platform_catalog(engine)
    raise ValueError('未知评测协议。')


def platform_catalog(engine, *, official=None):
    from .simulators import supported_catalog, EVALUATORS, catalog
    if engine not in EVALUATORS: raise ValueError('未知后端。')
    models,scenes,tasks=supported_catalog(engine)
    items=[]
    for scene_id,scene in scenes.items():
        for task_id in scene.get('tasks',[]):
            task=tasks[task_id]
            items.append({'key':scene_id+'/'+task_id,'scene_id':scene_id,'task_id':task_id,
                'suite':scene.get('suite') or scene_id,'scene_name':scene.get('name',scene_id),'name':task.get('name',task_id), 'instruction':task.get('instruction') or task.get('description'),
                'supported':scene.get('supported',True) and task.get('supported',True),
                'reason':scene.get('reason') or task.get('reason')})
    # No SDK start: dependency and prior runtime evidence only.
    rows=catalog()
    rows=rows.get('backends',[]) if isinstance(rows,dict) else rows
    runtime=next((x for x in rows if x.get('id')==engine),{})
    if runtime.get('dependencies_ready') is False or runtime.get('status')=='unsupported':
        for item in items: item.update(supported=False,reason=runtime.get('error') or runtime.get('requirements') or '依赖未就绪。')
    runnable=sum(item.get('supported',True) is not False for item in items)
    platform_reason=None
    if not runnable:
        platform_reason=next((item.get('reason') for item in items if item.get('reason')),None)
        platform_reason=platform_reason or runtime.get('error') or runtime.get('requirements') or '当前运行时没有可运行任务。'
    if official is None:
        from .lab_official import official_runtime_status
        official=official_runtime_status(engine)
    protocols={
        'platform-catalog':{'label':'平台目录评测','available':runnable>0,'planning_available':bool(items),
            'benchmark_equivalent':False,'runnable_items':runnable,'total_items':len(items),
            'reason':platform_reason,'requires_method_adapter':False},
        'official-protocol':{'label':'官方协议评测','available':official['runnable'] and bool(items),
            'planning_available':official['planning_available'] and bool(items),
            'benchmark_equivalent':official['benchmark_equivalent'],'profile':official.get('profile'),
            'reason':official.get('reason'),'requires_method_adapter':True},
    }
    if engine == 'libero':
        from .lab_libero_agent import PROTOCOL, protocol_status
        protocols[PROTOCOL], _ = protocol_status()
    return {'backend':engine,'protocol':'platform-catalog','models':list(models),'items':items,'runtime':runtime,
            'protocols':protocols,'benchmark_equivalent':False,'scope':'平台已接入目录；不是官方全量基准。'}


class NativeExecutor:
    """Separate Worker and controllers; never execute on the interactive worker."""
    def __init__(self, worker_factory, credentials, cancelled=lambda:False, *, retain_local_service=False):
        self.worker_factory=worker_factory; self.credentials=deepcopy(credentials)
        self.worker=None; self.controller=None; self.cancelled=cancelled
        self.retain_local_service=bool(retain_local_service)
        self._retained_local_service=False
        self._worker_key=None

    @staticmethod
    def _requires_native_rebuild(engine, snapshot):
        return (engine in ('robodojo', 'omnigibson')
                and (snapshot.get('backend') or {}).get('profile') == 'isaacsim62-research')

    def can_reuse_worker(self, engine, robot):
        worker = self.worker
        if worker is None or self._worker_key != (engine, robot):
            return False
        if worker.failure or worker.shutdown.is_set() or not worker.ready.is_set():
            return False
        with worker.lock:
            snapshot = dict(worker.snapshot)
        if snapshot.get('ready') is not True:
            return False
        if self._requires_native_rebuild(engine, snapshot):
            return False
        return True

    def cancel_wait(self):
        # Existing admission handshake decides whether cancellation or launch won.
        # Never terminate/retry an SDK that has already been granted and launched.
        if not self.cancelled() or self.worker is None: return False
        loading=getattr(self.worker,'loading',None)
        state=loading.snapshot() if loading is not None else None
        if not state or not state.get('resource_wait'): return False
        try: loading.cancel_resource(state['id'])
        except ValueError: return False  # launch committed while reading the state
        return True

    async def _shutdown_worker(self):
        if self.worker is not None:
            self.worker.shutdown.set()
            wake = getattr(self.worker, 'wake', None)
            if wake is not None:
                wake.set()
            while self.worker.thread.is_alive():
                await asyncio.to_thread(self.worker.thread.join, .5)
        self.worker = None
        self._worker_key = None

    async def release_attempt(self, *, keep_worker=False):
        """Stop the attempt controller; keep the warm Worker only when safe."""
        try:
            if self.controller is not None:
                await self.controller.stop()
        finally:
            self.controller = None
            if (not keep_worker or self.cancelled() or self.worker is None
                    or self.worker.failure or self.worker.shutdown.is_set()):
                await self._shutdown_worker()

    async def close(self):
        try:
            if self.controller is not None: await self.controller.stop()
        finally:
            # Even failed controller/video finalization must release our Worker.
            # Propagate the original error so the job cannot claim clean success.
            self.controller = None
            try:
                await self._shutdown_worker()
            finally:
                if self._retained_local_service:
                    self._retained_local_service = False
                    from .policy import release_local_service
                    await release_local_service()

    async def _within_budget(self, awaitable, budget, *, cancel_on_timeout=False):
        """Check the active phase budget before scheduling any new operation."""
        try:
            remaining=budget.remaining()
        except BaseException:
            # A coroutine object has not yet run. Do not schedule physical work
            # after the deadline, or leave an un-awaited coroutine behind.
            if inspect.iscoroutine(awaitable): awaitable.close()
            raise
        try:
            # A controller start is cancellable setup. Leaving it shielded can
            # start inference after stop() has already run on an idle controller.
            operation = awaitable if cancel_on_timeout else asyncio.shield(awaitable)
            return await asyncio.wait_for(operation, timeout=remaining)
        except TimeoutError as exc:
            limit_reached=isinstance(exc,WallClockLimitReached)
            if not limit_reached:
                try: budget.remaining()
                except WallClockLimitReached: limit_reached=True
            if self.controller is not None:
                # The operation is shielded so native finalization is not silently
                # abandoned. Give controller.stop a bounded cleanup window before
                # the caller's close() releases the Worker unconditionally.
                try: await asyncio.wait_for(self.controller.stop(), timeout=30)
                except Exception: pass
            if limit_reached:
                if isinstance(exc,WallClockLimitReached): raise
                raise WallClockLimitReached(getattr(budget,'seconds',None)) from exc
            raise

    async def run(self, plan, item, update):
        from .composition import CompositionController
        from .agent import AgentController, AgentConfig, AgentStart, validate_agent_access
        from .task_verification import trusted_evaluation
        from .runlog import run_folder
        spec=plan['spec']; recipe=plan['method']['recipe']; engine=spec['backend']
        budget=EnvironmentLoadBudget(660,lambda:getattr(self.worker,'loading',None))
        credentials=self.credentials.get(spec['method_id'],self.credentials)
        from .lab_methods import agent_config
        from .policy import PolicyConfig, PolicyController, PolicyStart
        agent_runtime_config = policy_runtime_config = autonomy_policy_config = None
        if recipe['mode']=='agent':
            # Validate the frozen method before starting a heavyweight SDK.
            agent_runtime_config=agent_config(recipe['agent'],credentials)
            agent_runtime_config.max_rounds=min(agent_runtime_config.max_rounds or spec['max_steps'],spec['max_steps'])
            if agent_runtime_config.provider and agent_runtime_config.model:
                validate_agent_access(agent_runtime_config)
            from .autonomy_native import validate_adapter_contract
            validate_adapter_contract(agent_runtime_config)
            if recipe.get('policy'):
                autonomy_policy_config=PolicyConfig(**{**recipe['policy'],'api_key':SecretStr(credentials.get('policy_api_key',''))})
        elif recipe['mode']=='policy':
            policy_runtime_config=PolicyConfig(**{**recipe['policy'],'api_key':SecretStr(credentials.get('policy_api_key',''))})
            policy_runtime_config.max_chunks=min(policy_runtime_config.max_chunks,spec['max_steps'])
        worker_load_started=time.perf_counter()
        selection={'model_id':spec['robot'],'scene_id':item['scene_id'],'task_id':item['task_id'],'seed':item['seed']}
        reused = self.can_reuse_worker(engine, spec['robot'])
        wait_baseline = 0.
        if reused:
            tracker = getattr(self.worker, 'loading', None)
            wait_baseline = float(tracker.waiting_seconds()) if tracker is not None else 0.
        else:
            if self.worker is not None:
                await self._shutdown_worker()
            self.worker=self.worker_factory(); self.worker.initial_engine_id=engine
            if engine == 'mujoco':
                self.worker.initial_pause = True
                self.worker.initial_selection = selection
            else:
                try:
                    from .backends.runtime import validate_initial_selection
                    validate_initial_selection(engine, selection)
                except (ImportError, ValueError):
                    pass
                else:
                    self.worker.initial_selection = selection
            self.worker.thread.start()
            while not self.worker.ready.is_set():
                if self.worker.failure: raise ValueError(self.worker.failure)
                self.cancel_wait()
                budget.remaining()
                update('loading', self.worker.loading.snapshot())
                await asyncio.sleep(min(.25,budget.remaining()))
            if self.worker.failure: raise ValueError(self.worker.failure)
            self._worker_key = (engine, spec['robot'])
        # Loading has its own bounded window, including a non-initial scene
        # selection below; it must not consume a short evaluation's task budget.
        with self.worker.lock: started_state=deepcopy(self.worker.snapshot)
        started_selection=(not reused
            and started_state.get('model')==selection['model_id']
            and started_state.get('scene_id')==selection['scene_id']
            and (started_state.get('evaluation') or {}).get('task_id')==selection['task_id']
            and started_state.get('seed')==selection['seed'])
        if not started_selection:
            load_cmd = {'action':'load','model':selection['model_id'],
                        'scene_id':selection['scene_id'],'task_id':selection['task_id'],'seed':selection['seed']}
            if engine == 'mujoco':
                load_cmd['paused'] = True
            await self._within_budget(self.worker.execute(load_cmd),budget)
        await self._within_budget(self.worker.execute({'action':'pause','value':True}),budget)
        with self.worker.lock: snapshot=deepcopy(self.worker.snapshot)
        ev=snapshot.get('evaluation') or {}
        load_timing=(ev.get('initial_state') or {}).get('load_timing') or {}
        if ev.get('task_id')!=item['task_id'] or snapshot.get('scene_id')!=item['scene_id'] or snapshot.get('seed')!=item['seed']:
            raise ValueError('实际环境 task/scene/seed 与冻结计划不一致。')
        if (snapshot.get('ready') is not True or snapshot.get('model')!=spec['robot']
                or snapshot.get('backend',{}).get('engine_id')!=engine or not trusted_evaluation(ev,snapshot)):
            raise ValueError('初始机器人/后端/原生评价无效，未启动控制器。')
        if not self.worker.jpeg: raise ValueError('原生主视图为空。')
        # Headless evaluation workers have no interactive preview viewers; suspend
        # redundant 30 Hz UI preview rendering after verifying the initial frame.
        try:
            await self._within_budget(self.worker.execute({'action':'render_suspend','value':True}),budget)
        except (ValueError, HTTPException):
            pass
        load_wall_s=time.perf_counter()-worker_load_started
        tracker=getattr(self.worker,'loading',None)
        wait_after_load=float(tracker.waiting_seconds()) if tracker is not None else 0.
        wait_s=max(0.,wait_after_load-wait_baseline)
        boot_s=max(0.,load_wall_s-wait_s)
        load_timing['worker_ready_s']=load_wall_s
        load_timing['boot_s']=round(boot_s,4)
        load_timing['wait_s']=round(wait_s,4)
        load_timing['worker_reused']=reused
        if self.cancelled(): raise InterruptedError('初始化后停止，未启动控制器。')
        if 'training_provenance' in item:
            from .training_plan_provenance import match_initial
            checkpoint = await self._within_budget(self.worker.execute({'action':'checkpoint'}), budget)
            item['training_initial_state'] = match_initial(checkpoint, snapshot, item, spec)
            if self.cancelled():
                raise InterruptedError('初态证据采集后停止，未启动控制器。')
        evidence_schema = 'robodojo-native-physics-v1'
        if engine == 'robodojo' and recipe.get('controller', {}).get('initial_state_evidence') == evidence_schema:
            # Only explicitly selected research methods require this extra read.
            # Evidence stays on the persisted attempt, outside the controller.
            unavailable = {'schema_version': evidence_schema, 'status': 'unavailable', 'reason': 'unsupported_reader'}
            try:
                evidence = await self._within_budget(
                    self.worker.execute({'action': 'evaluation_initial_state'}), budget)
            except (ValueError, HTTPException):
                evidence = None
            if not isinstance(evidence, dict) or evidence.get('schema_version') != evidence_schema:
                evidence = unavailable
            item['initial_state_evidence'] = evidence
            if self.cancelled():
                raise InterruptedError('初态证据采集后停止，未启动控制器。')
        # A non-initial load may also have rebuilt the scene. Start the
        # execution window only after the selected environment is confirmed.
        budget=WallClockBudget(spec['max_wall_time_s'],lambda:getattr(self.worker,'loading',None))
        exec_started=time.perf_counter()
        task=snapshot.get('task_instruction') or ev.get('instruction') or item.get('instruction')
        if not task:
            task=(snapshot.get('task') or {}).get('instruction') if isinstance(snapshot.get('task'),dict) else None
        if not task: raise ValueError('目录未提供任务指令，不能凭任务名生成指令。')
        if snapshot.get('backend',{}).get('action_mode') in ('text','discrete') and recipe['mode']!='agent':
            raise ValueError('文字/离散环境需要原生 Agent 动作方法。')
        if recipe['mode']=='subtask_router':
            from .subtask_episode import RoutedEpisode
            self.controller=RoutedEpisode(self.worker,recipe['subtask_route'],credentials,spec,task,item,self.cancelled)
            await self._within_budget(self.controller.start(),budget,cancel_on_timeout=True)
        elif recipe['mode']=='agent':
            self.controller=AgentController(self.worker)
            config=agent_runtime_config
            if config.harness_mode=='autonomous':
                # The frozen plan owns the per-attempt wall clock. A saved
                # interactive session limit must not preempt that budget.
                config.autonomy_timeout_s=max(config.autonomy_timeout_s,math.ceil(budget.remaining()))
            self.controller.config=config
            if recipe.get('policy'):
                pc=autonomy_policy_config
                self.controller.policy_config_resolver=lambda kind:pc if kind==pc.kind else (_ for _ in ()).throw(ValueError('方法未包含该策略配置。'))
            await self._within_budget(self.controller.start(AgentStart(task=task,max_sim_time_s=spec['max_sim_time_s'],
                max_environment_steps=spec['max_steps'],record_video=spec['record_video'])),budget,cancel_on_timeout=True)
        elif recipe['mode']=='policy':
            self.controller=PolicyController(self.worker)
            config=policy_runtime_config
            if self.retain_local_service and config.kind in ('smolvla', 'lerobot'):
                self.controller.retain_local_service = True
                self._retained_local_service = True
            self.controller.configure(config)
            await self._within_budget(self.controller.start(PolicyStart(kind=config.kind,task=task,max_sim_time_s=spec['max_sim_time_s'],record_video=spec['record_video'])),budget,cancel_on_timeout=True)
        else:
            self.controller=CompositionController(self.worker,method_resolver=lambda _:deepcopy(plan['method']),
                runtime_credentials={spec['method_id']:credentials},agent_config_resolver=agent_config)
            await self._within_budget(self.controller.start({k:spec[k] for k in ('method_id','max_sim_time_s','max_wall_time_s','max_steps','record_video')}|{'task':task}),budget,cancel_on_timeout=True)
        while self.controller.snapshot().get('active'):
            update('running', self.controller.snapshot())
            budget.remaining()
            await asyncio.sleep(min(.25,budget.remaining()))
        task=getattr(self.controller,'task',None)
        if task is not None:
            # A terminal state can precede video/log finalization. Keep ownership until it finishes.
            if not task.done():
                try:
                    await self._within_budget(asyncio.shield(task),budget)
                except asyncio.CancelledError:
                    # Controller.stop cancels its own task after its finally block.
                    # Do not confuse that with cancellation of this executor itself.
                    if asyncio.current_task().cancelling(): raise
                    if not (task.done() and task.cancelled() and self.cancelled()):
                        raise RuntimeError('控制器任务意外取消，未确认本次执行结果。')
                    exec_s=max(0.,time.perf_counter()-exec_started)
                    wait_total=max(wait_s,(float(tracker.waiting_seconds())-wait_baseline) if tracker is not None else wait_s)
                    load_timing['exec_s']=round(exec_s,4); load_timing['wait_s']=round(wait_total,4)
                    return {'status':'cancelled','success':None,'run_id':self.controller.snapshot().get('run_id'),
                            'error':'作业已停止，控制器已完成收尾。','initial_evaluation':ev,'load_timing':load_timing,
                            'boot_s':round(boot_s,4),'wait_s':round(wait_total,4),'exec_s':round(exec_s,4),'worker_reused':reused}
            else:
                # Finalization may have crossed the budget while completing. Its
                # terminal evidence takes precedence over a late budget check.
                try: await task
                except asyncio.CancelledError:
                    if asyncio.current_task().cancelling(): raise
                    if not (task.cancelled() and self.cancelled()):
                        raise RuntimeError('控制器任务意外取消，未确认本次执行结果。')
                    exec_s=max(0.,time.perf_counter()-exec_started)
                    wait_total=max(wait_s,(float(tracker.waiting_seconds())-wait_baseline) if tracker is not None else wait_s)
                    load_timing['exec_s']=round(exec_s,4); load_timing['wait_s']=round(wait_total,4)
                    return {'status':'cancelled','success':None,'run_id':self.controller.snapshot().get('run_id'),
                            'error':'作业已停止，控制器已完成收尾。','initial_evaluation':ev,'load_timing':load_timing,
                            'boot_s':round(boot_s,4),'wait_s':round(wait_total,4),'exec_s':round(exec_s,4),'worker_reused':reused}
        exec_s=max(0.,time.perf_counter()-exec_started)
        wait_total=max(wait_s,(float(tracker.waiting_seconds())-wait_baseline) if tracker is not None else wait_s)
        load_timing['exec_s']=round(exec_s,4); load_timing['wait_s']=round(wait_total,4)
        phase_timings={'boot_s':round(boot_s,4),'wait_s':round(wait_total,4),'exec_s':round(exec_s,4),'worker_reused':reused}
        state=self.controller.snapshot()
        with self.worker.lock: final=deepcopy(self.worker.snapshot)
        evaluation=final.get('evaluation') or {}
        valid=(final.get('ready') is True and final.get('model')==spec['robot']
               and (final.get('backend') or {}).get('engine_id')==engine and trusted_evaluation(evaluation,final)
               and evaluation.get('task_id')==item['task_id'] and final.get('scene_id')==item['scene_id']
               and final.get('seed')==item['seed'])
        controller_failed=state.get('status') in ('error','interrupted','stopped')
        if not valid and not controller_failed:
            raise ValueError('结束时原生评价无效，不能按旧评价统计成功。')
        run_id=state.get('run_id'); summary={}
        if run_id:
            path=run_folder(run_id)/'summary.json'
            if path.exists():
                try:
                    summary=json.loads(path.read_text(encoding='utf-8'))
                    if not isinstance(summary, dict):
                        raise ValueError('运行摘要格式无效。')
                except (OSError, ValueError):
                    if not controller_failed:
                        raise
        if controller_failed:
            return {'status':'failed','success':None,'error':state.get('message') or '控制器异常终止。',
                    'run_id':run_id,'evaluation_valid':valid,'evaluation':evaluation if valid else None,
                    'initial_evaluation':ev,'load_timing':load_timing,**phase_timings,
                    'usage':summary.get('usage') or state.get('usage'), 'cost':summary.get('cost') or {}}
        return {'status':'completed','success':evaluation.get('success') is True,'evaluation_valid':True,'evaluation':evaluation,
            'timing':summary.get('timing'),'score_definition':engine+'/'+item['task_id']+'/'+str(evaluation.get('source')),
            'score':evaluation.get('score'),'initial_evaluation':ev,'load_timing':load_timing,**phase_timings,'run_id':run_id,
            'usage':summary.get('usage') or state.get('usage'),'cost':summary.get('cost') or {}}
