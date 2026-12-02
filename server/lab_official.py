"""Narrow bridges to existing official runners, never to the generic Worker."""
import asyncio
from pathlib import Path
from pydantic import Field
from .lab_training import Strict
from .lab_store import digest


class Adapter(Strict):
    policy_name: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_]{0,63}$')
    policy_host: str = '127.0.0.1'
    policy_port: int = Field(default=9999,ge=1,le=65535,strict=True)
    action_type: str = 'ee'
    declaration: str = Field(min_length=1,max_length=600)


def official_runtime_status(engine):
    """Describe whether the selected official runner can be used as-is.

    This is intentionally independent from method-specific adapters: the
    catalog must be able to explain a runtime-level block before the user
    chooses a method.  The Isaac Sim 6.2 research profile is not a substitute
    for the official 5.1 benchmark and must never be silently re-labelled.
    """
    status={'runnable':False,'planning_available':False,'benchmark_equivalent':False,
            'profile':None,'reason':None}
    if engine=='robodojo':
        from . import robodojo
        try: config=robodojo.runtime_config() or {}
        except (OSError,ValueError) as exc:
            status['reason']=str(exc)
            return status
        profile=config.get('profile','official-5.1')
        status.update(profile=profile)
        if profile=='isaacsim62-research':
            status['reason']='Isaac Sim 6.2 research 不等价官方 5.1；请配置官方运行时。'
            return status
        try: ready=robodojo.readiness()
        except (OSError,ValueError) as exc:
            status.update(planning_available=True,reason=str(exc))
            return status
        if not ready.get('ready'):
            status.update(planning_available=True,
                          reason=ready.get('message') or '固定版本 RoboDojo 官方运行时未就绪。')
            return status
        status.update(runnable=True,planning_available=True,benchmark_equivalent=True)
        return status
    if engine=='omnigibson':
        from . import behavior_benchmark as behavior
        status['profile']='behavior-public-test'
        try: ready=behavior.readiness()
        except (OSError,ValueError) as exc:
            status.update(planning_available=True,reason=str(exc))
            return status
        if not ready.get('ready'):
            status.update(planning_available=True,
                          reason=ready.get('message') or '固定版本 BEHAVIOR 官方运行时未就绪。')
            return status
        status.update(runnable=True,planning_available=True,benchmark_equivalent=True)
        return status
    status['reason']='未接入该基准官方策略 runner；可使用平台目录路径，不能冒充官方协议。'
    return status


def official_catalog(engine, *, runtime=None):
    from .lab_evaluation import platform_catalog
    runtime = official_runtime_status(engine) if runtime is None else runtime
    base=platform_catalog(engine, official=runtime)
    base.update(protocol='official-protocol',scope='固定版本官方 runner；本地结果未经官方认证。',seed_label='种子')
    if engine=='robodojo':
        from .robodojo_catalog import catalog
        meta=catalog()
        base['models']=['arx_x5']
        base['items']=[{'key':t['id'],'task_id':t['id'],'scene_id':t['id'],'name':t['id'],
                        'suite':t.get('dimension','RoboDojo'),'supported':True,'native_episodes':t['native_episodes']} for t in meta['tasks']]
        base['scope']='RoboDojo 固定版本 54 配置 / 42 基础任务；每任务 seed 使用原生回合数，五维总分不以任务均值替代。'
    elif engine=='omnigibson':
        from .behavior_benchmark import _task_names
        from .omnigibson import runtime_config
        base['models']=['r1pro']; base['seed_label']='公开实例索引（不是随机种子）'
        try:
            og_tasks=_task_names(runtime_config())
        except (OSError,ValueError,KeyError) as exc:
            og_tasks=[]
            base['error']=f'BEHAVIOR 运行配置读取失败：{exc}'
        base['items']=[{'key':t,'task_id':t,'scene_id':'official-instance','name':t,'suite':'BEHAVIOR public_test','supported':True} for t in og_tasks]
        base['scope']='BEHAVIOR 固定版本 public_test：索引 0–19 映射 301–320，每实例一回合；不等于 2026 隐藏实例协议。'
        if not base['items'] and not base.get('error'): base['error']='官方 B100 任务 metadata 未安装；不能生成完整任务目录。'
    else:
        for item in base['items']: item.update(supported=False,reason='未接入该基准官方策略 runner；可使用平台目录路径，不能冒充官方协议。')
    if not runtime['runnable']:
        for item in base['items']:
            if item.get('supported',True): item.update(supported=False,reason=runtime['reason'])
    official_items=base['items']
    protocols=base.get('protocols') or {}
    protocols['official-protocol']={
        **protocols.get('official-protocol',{}),**runtime,
        'label':'官方协议评测','available':runtime['runnable'] and any(x.get('supported',True) for x in official_items),
        'planning_available':runtime['planning_available'] and bool(official_items),
        'runnable_items':sum(x.get('supported',True) is not False for x in official_items),
        'total_items':len(official_items),
    }
    base['protocols']=protocols
    return base


def prepare_attempts(spec, attempts, *, runtime=None):
    engine=spec.backend
    from .artifacts import reject_secrets
    reject_secrets(spec.official_adapters)
    adapters={k:Adapter.model_validate(v) for k,v in spec.official_adapters.items()}
    if any(k not in spec.method_ids for k in adapters): raise ValueError('适配器对应的方法不在计划中。')
    runtime = official_runtime_status(engine) if runtime is None else runtime
    reason=None if runtime['runnable'] else runtime['reason']
    config={}
    if engine=='robodojo':
        from . import robodojo
        try: config=robodojo.runtime_config() or {}
        except (OSError,ValueError) as exc: reason=reason or str(exc)
        if any(s not in (0,1,2) for s in spec.seeds): raise ValueError('RoboDojo 官方种子只能为 0、1、2。')
    elif engine=='omnigibson':
        from . import behavior_benchmark as behavior
        if any(s not in range(20) for s in spec.seeds): raise ValueError('BEHAVIOR public_test 实例索引只能为 0–19。')
    elif not reason: reason='未接入该基准的官方策略 runner。'
    for item in attempts:
        adapter=adapters.get(item['method_id'])
        issue=reason or (None if adapter else '未声明此方法的官方协议适配器；HTTP/CLI 方法不会自动转换为原生 WebSocket。')
        if adapter:
            if engine=='robodojo':
                if int(spec.max_wall_time_s) < 10:
                    raise ValueError('RoboDojo 官方协议单任务墙钟预算至少需要 10 秒。')
                args={'task_ids':[item['task_id']],'seeds':[item['seed']],'episodes':'native','mode':'benchmark','embodiment':spec.robot,
                      'copy_videos':spec.record_video,'max_wall_time_s':int(spec.max_wall_time_s),**adapter.model_dump(exclude={'declaration'})}
                args=robodojo.EvaluationPlan.model_validate(args).model_dump()
                if not (Path(config.get('source_root',''))/'XPolicyLab/policy'/adapter.policy_name/'deploy.py').is_file():
                    issue=issue or '该策略缺少 XPolicyLab deploy.py。'
            elif engine=='omnigibson':
                args=behavior.BehaviorBenchmarkSpec.model_validate({'task_name':item['task_id'],'instance_indices':[item['seed']],
                    'mode':'public_test','policy_name':adapter.policy_name,'policy_host':adapter.policy_host,'policy_port':adapter.policy_port,
                    'num_rollouts':1,'max_steps':spec.max_steps,'record_video':spec.record_video,'max_wall_time_s':int(spec.max_wall_time_s)}).model_dump()
            else: args=None
            item['official_request']=args; item['adapter_declaration']=adapter.declaration
        if issue: item.update(supported=False,reason=issue)
        item['native_expected_episodes']=item.get('native_episodes') if engine=='robodojo' else 1
        item['native_score_definition']=engine+'/'+item['task_id']+('/reward (0–1)' if engine=='robodojo' else '/Q (0–1)')
        item['attempt_unit']='task_seed_native_batch' if engine=='robodojo' else 'task_public_instance'


class OfficialExecutor:
    def __init__(self,cancelled=lambda:False): self.cancelled=cancelled; self.controller=None
    async def close(self):
        if self.controller: await self.controller.stop()
    async def run(self,plan,item,update):
        if self.cancelled(): raise InterruptedError('启动前已停止。')
        if plan['spec']['backend']=='robodojo':
            from .robodojo import RoboDojoController
            self.controller=RoboDojoController()
        elif plan['spec']['backend']=='omnigibson':
            from .behavior_benchmark import BehaviorBenchmarkController
            self.controller=BehaviorBenchmarkController()
        else: raise ValueError('未接入官方 runner。')
        await self.controller.start(item['official_request'])
        while self.controller.snapshot().get('active'):
            update('running',self.controller.snapshot()); await asyncio.sleep(.25)
        task=self.controller.task
        if task:
            try: await asyncio.shield(task)
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling(): raise
                if not self.cancelled(): raise RuntimeError('官方 runner 意外取消。')
        state=self.controller.snapshot()
        metrics=native_metrics(plan['spec']['backend'],item,state.get('rows',[]))
        # Native batch metrics retain their episode denominator; no fake Boolean success per batch.
        return {'status':'completed' if state['status'] in ('complete','completed') else 'failed',
                'evaluation_valid':False,'success':None,'run_id':state.get('run_id'),
                'error':None if state['status'] in ('complete','completed') else state.get('message'),
                'native_metrics':metrics,'official_results':state.get('rows',[]),'official_metrics':state.get('metrics'),
                'usage':None,'cost':{},'protocol_identity':digest(item['official_request'])}


def native_metrics(engine,item,rows):
    if engine=='robodojo':
        episodes=[e for row in rows for e in row.get('benchmark',{}).get('episodes',[])]
        successes=sum(e['native_success'] is True for e in episodes)
        scores=[e['score'] for e in episodes]
    else:
        episodes=[r['result'] for r in rows if 'result' in r]
        successes=sum(e['success'] is True for e in episodes)
        scores=[e['q_score']['final'] for e in episodes]
    return {'valid_episodes':len(episodes),'successes':successes,'score_sum':sum(scores),
            'definition':item.get('native_score_definition'),'planned_episodes':item.get('native_expected_episodes'),
            'native_assigned_denominator':'see original benchmark denominator; do not infer excluded layouts as zero'}
