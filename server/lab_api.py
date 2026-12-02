"""Lab API mounted in the existing authenticated workspace backend."""
import asyncio
from copy import deepcopy
import csv
import io
import json
import math
from typing import Annotated, Literal
from uuid import uuid4
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import Field, SecretStr, StringConstraints, ValidationError
from .lab_store import Store, digest, now
from .lab_training import Dataset, TrainSpec, Strict, from_runs, predict, Context
from .lab_evaluation import BenchSpec, EVALUATION_FEATURES, RepeatCount, attempt_contract, attempt_identity, freeze_plan, evaluation_catalog, NativeExecutor, plan_methods
from .lab_preflight import inspect_plan
from .lab_jobs import LabJobs, ACTIVE, evaluation_display_name
from .lab_methods import method_detail
from .lab_method_workflow import LabRoute, LabMethodInput, Keys, LabMethodKeys, lab_recipe, bound_keys, credential_flags, referenced_methods, validate_hybrid_reviewer, isolate_catalog_keys
from .lab_remote import RemoteTrainer, RemoteConfig, RemoteSpec
from .harness_workflow import RobotWorkflow


class RunImport(Strict):
    run_ids: list[str] = Field(min_length=1,max_length=1000)
class PredictRequest(Strict):
    context: Context
    actions: list[str] = Field(min_length=1,max_length=64)
class AdoptRequest(PredictRequest):
    method_id: str = Field(pattern=r'^method-[0-9a-f]{24}$')
    router_hash: str = Field(min_length=64,max_length=64)
EvaluationTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80,
                                                   pattern=r'^[^\x00-\x1f\x7f]+$')]


class PlanStart(Strict):
    plan_id: str
    name: EvaluationTitle | None = None


class RenameEvaluation(Strict):
    name: EvaluationTitle
    expected_name: str | None = Field(default=None, max_length=80)


def _retest_name(job):
    original = job.get('display_name') or evaluation_display_name(job.get('frozen_plan') or job)
    suffix = ' · 重测'
    return original[:80-len(suffix)] + suffix


class RetestTask(Strict):
    method_id: str = Field(pattern=r'^method-[0-9a-f]{24}$')
    task_key: str = Field(min_length=1, max_length=512)
    seed: int | None = Field(default=None, strict=True, ge=0, lt=2**32)
    repeats: RepeatCount = 1
    source_attempt_index: int | None = Field(default=None, strict=True, ge=0, lt=10000)


class DeleteJobs(Strict):
    job_ids: list[str] = Field(min_length=1,max_length=100)


class DeleteMethods(Strict):
    method_ids: list[str] = Field(min_length=1,max_length=100)


def job_record_summary(row):
    def fields(value, *keys):
        return {key: value[key] for key in keys if key in value} if isinstance(value, dict) else {}

    def method_name(method):
        name = fields(method, 'name')
        if isinstance(method, dict) and isinstance(method.get('recipe'), dict):
            recipe = fields(method['recipe'], 'name')
            if isinstance(method['recipe'].get('controller'), dict):
                controller = fields(method['recipe']['controller'],
                                    'training_job_id', 'training_policy_id', 'verified_policy_artifact')
                if controller:
                    recipe['controller'] = controller
            name['recipe'] = recipe
        return name

    def title_fields(source, target):
        if isinstance(source.get('spec'), dict):
            target['spec'] = fields(source['spec'], 'backend', 'model', 'training_type', 'dataset_id', 'dataset_ref')
        if isinstance(source.get('methods'), dict):
            target['methods'] = {key: method_name(method) for key, method in source['methods'].items()}
        if isinstance(source.get('method'), dict):
            target['method'] = method_name(source['method'])

    result = fields(row, 'id', 'kind', 'status', 'created_at', 'name', 'display_name', 'renamed_at',
                    'artifact_ref', 'dataset_id', 'policy_artifact_id',
                    'retest_origin_job_id', 'retest_merge_status', 'retest_merged_attempt_count', 'retest_merged_at')
    if isinstance(row.get('aggregate'), dict):
        result['aggregate'] = fields(
            row['aggregate'],
            'planned', 'statuses', 'final_success_rate', 'completed_success_rate',
            'success_rate', 'official_episode_groups', 'native_scores',
            'elapsed_s', 'cost_known_usd', 'cost_unknown_attempts',
        )
    title_fields(row, result)
    if isinstance(row.get('frozen_plan'), dict):
        plan = row['frozen_plan']
        result['frozen_plan'] = fields(plan, 'display_name')
        title_fields(plan, result['frozen_plan'])
    return result


def _limit_reason(label, value, unit):
    if (type(value) is int and value > 0
            or type(value) is float and math.isfinite(value) and value > 0):
        number = str(value) if type(value) is int else f'{value:g}'
        return f'达到{label}（{number} {unit}），任务未完成。'
    return f'达到{label}，任务未完成。'


def _run_outcome_summary(run_id):
    from .runlog import safe_artifact_path
    try:
        path = safe_artifact_path(run_id, 'summary.json')
        with path.open('rb') as stream:
            data = stream.read(256 * 1024 + 1)
        if len(data) <= 256 * 1024:
            summary = json.loads(data)
            if isinstance(summary, dict):
                return summary
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def _unfinished_attempt_reason(attempt, spec):
    status = attempt.get('status')
    if (status == 'timed_out' and attempt.get('limit_reached') == 'max_wall_time'
            and attempt.get('success') is not True):
        return _limit_reason('测评墙钟时限', attempt.get('limit_s') or spec.get('max_wall_time_s'), '秒')
    if (status != 'completed' or attempt.get('success') is not False
            or attempt.get('evaluation_valid') is not True):
        return None

    summary = _run_outcome_summary(attempt.get('run_id'))
    if summary.get('status') == 'limit':
        message = summary.get('message')
        settings = summary.get('settings')
        settings = settings if isinstance(settings, dict) else {}
        if message == '已达到自主工具交互次数上限。':
            rounds = settings.get('max_rounds')
            if rounds is None and attempt.get('round') == spec.get('max_steps'):
                rounds = spec.get('max_steps')
            budget = f' {rounds} 次' if type(rounds) is int and rounds > 0 else ''
            return f'达到{budget}自主工具交互上限，环境验收尚未通过。'
        if message in ('已达到本次任务的仿真时间上限。', '已达到仿真时间上限。'):
            return _limit_reason('仿真时间上限', settings.get('max_sim_time_s') or spec.get('max_sim_time_s'), '秒')
        if message == '已达到本次任务的环境步数上限。':
            return _limit_reason('环境步数上限', settings.get('max_environment_steps') or spec.get('max_steps'), '步')
        if message == '已达到本次任务的环境执行预算。':
            return '达到环境执行预算，任务未完成。'
        if message == '已达到轮数上限，环境未确认任务完成。':
            return _limit_reason('决策轮数上限', settings.get('max_rounds'), '轮')

    from .task_verification import trusted_evaluation
    evaluation = attempt.get('evaluation')
    if isinstance(evaluation, dict) and trusted_evaluation(evaluation, {'backend': {'engine_id': spec.get('backend')}}):
        if evaluation.get('truncated') is True:
            return '达到环境回合上限，任务未完成。'
        checks = evaluation.get('checks')
        failures = sum(isinstance(check, dict) and check.get('passed') is False
                       for check in checks) if isinstance(checks, list) else 0
        if failures:
            return f'环境验收有 {failures} 项条件未通过。'
    return '环境未确认任务完成。'


def job_attempt_outcomes(job):
    if job.get('kind') not in ('evaluation', 'benchmark'):
        return {}
    frozen = job.get('frozen_plan')
    spec = frozen.get('spec') if isinstance(frozen, dict) else None
    if not isinstance(spec, dict):
        spec = job.get('spec')
    if not isinstance(spec, dict):
        spec = {}
    attempts = job.get('attempts')
    if not isinstance(attempts, list):
        return {}
    return {str(index): reason for index, attempt in enumerate(attempts)
            if isinstance(attempt, dict) and (reason := _unfinished_attempt_reason(attempt, spec))}


class LabService:
    def __init__(self,worker_factory,agent,composition,is_busy,authorize,store=None,executor_factory=None,persist=lambda:None,policy=None,official_guard=lambda backend:None):
        self.model_catalog=None
        self.store=store or Store(); self.jobs=LabJobs(self.store); self.remote=RemoteTrainer()
        self.worker_factory=worker_factory; self.agent=agent; self.composition=composition
        self.is_busy=is_busy; self.authorize=authorize; self.executor_factory=executor_factory
        self.method_credentials=LabMethodKeys(self.store.root/'private-method-keys'); self._legacy_methods=None; self.policy=policy; self.official_guard=official_guard
        self.remote_jobs={}; self.lock=asyncio.Lock(); self.persist=persist
        self.harness_workflow = RobotWorkflow(self.store.root/'robot-harness', self.lock, authorize,
                                            lambda: self.jobs.active() or bool(self.jobs.pending),
                                            workbench_agent=agent, worker_factory=worker_factory, workbench_busy=is_busy)

    def resolve_model_config(self, config, *, active_only=True, require_credentials=True):
        if self.model_catalog is None:
            bindings = [config.catalog_ref, *(target.catalog_ref for target in config.router.targets)]
            if any(ref and ref.managed for ref in bindings):
                raise ValueError('模型 API 目录暂不可用。')
            return config
        return self.model_catalog.resolve_agent_config(config, active_only=active_only,
                                                      require_credentials=require_credentials)

    def preflight(self,method,robot):
        from .agent import AgentConfig, validate_agent_access
        from .policy import PolicyConfig
        from .decision import DecisionConfig
        method_id=method.get('method_id',method.get('id'))
        from .artifacts import verify_method
        if digest(verify_method(method_id))!=digest(method): raise ValueError('方法与冻结计划不一致，请重新创建计划。')
        from .lab_methods import agent_config
        recipe=method['recipe']
        if recipe['mode'] == 'subtask_router':
            from .subtask_routing import Versions, PROFILE
            route = recipe['subtask_route']
            if robot != PROFILE['robot'] or Versions(self.store.root).get(route['id']) != route:
                raise ValueError('子任务路由版本或机器人与冻结记录不一致。')
            if route['config']['subtask']['maxCost'] is not None and route.get('budgetMode')!='planning_estimate':
                raise ValueError('双 X5 的本地计算费用尚无可强制执行的金额上界，不能启动带硬性 USD 封顶的评测。')
            result = {}
            if route.get('recognizer') and not route['recognizer'].get('executor_id'):
                from .subtask_routing import recognizer_record
                model,secret=recognizer_record(self.subtask_model_connection,route['recognizer']['id'])
                frozen=route['recognizer']
                if frozen.get('provider_id'):
                    identity=('id','provider_id','model','provider','endpoint')
                    matches=all(model.get(field)==frozen.get(field) for field in identity)
                else:
                    matches={key:value for key,value in model.items() if key!='provider_id'}==frozen
                if not matches or not secret.get_secret_value():
                    raise ValueError('阶段识别模型的目录连接已改变或缺少凭据，请重新绑定。')
                result['@recognizer']=secret.get_secret_value()
            for key, binding in route['bindings'].items():
                candidate = verify_method(binding['method_id'])
                if digest(candidate) != binding['method_hash'] or candidate['recipe'] != binding['recipe']:
                    raise ValueError('子任务执行方案与冻结方法不一致。')
                result[key] = self.preflight(candidate, robot)
            recognizer=route.get('recognizer') or {}
            if recognizer.get('executor_id'):
                key=recognizer['executor_id'];binding=route['bindings'][key];agent=binding['recipe']['agent']
                if (recognizer['method_hash']!=binding['method_hash'] or recognizer['method_id']!=binding['method_id']
                        or (agent['provider'],agent['model'],agent['base_url'])!=
                        (recognizer['provider'],recognizer['model'],recognizer['endpoint'])):
                    raise ValueError('识别模型与冻结执行方案不一致。')
                secret=result[key].get('agent_api_key','')
                if not secret: raise ValueError('识别模型所绑定的 Agent 缺少方法凭据。')
                result['@recognizer']=secret
            return result
        credentials=deepcopy(self.method_credentials.get(method_id,{}))
        if recipe['mode'] in ('agent','hybrid'):
            try:
                frozen=agent_config(recipe['agent'],credentials)
                cfg=self.resolve_model_config(frozen)
                validate_hybrid_reviewer(cfg)
                validate_agent_access(cfg)
                if cfg is not frozen:
                    if cfg.catalog_ref and cfg.catalog_ref.managed and not cfg.router.enabled:
                        credentials['agent_api_key']=cfg.api_key.get_secret_value()
                    if cfg.router.enabled:
                        router_keys=credentials.setdefault('router_api_keys', {})
                        for target in cfg.router.targets:
                            if target.weight>0 and target.catalog_ref and target.catalog_ref.managed:
                                router_keys[target.id]=target.api_key.get_secret_value()
            except ValueError as exc:
                if 'key' in str(exc).lower() or '密钥' in str(exc):
                    label = recipe.get('name') or method_id
                    raise ValueError(f"测评方法「{label}」缺少可用凭据。请在计划详情的「测评方法密钥」中绑定后重试。{exc}") from None
                raise
        if recipe.get('policy'):
            config=PolicyConfig(**{**recipe['policy'],'api_key':SecretStr(credentials.get('policy_api_key',''))})
            if config.kind=='smolvla' and robot!='so101': raise ValueError('SmolVLA 当前要求 SO-101。')
            if config.kind=='lerobot' and robot not in ('arx_x5','so101'):
                raise ValueError('本地 LeRobot VLA 当前要求双 X5 或 SO-101。')
            if config.kind in ('vla','wam') and not config.endpoint: raise ValueError('请配置策略服务地址。')
        for i,value in enumerate(recipe.get('decisions') or ([recipe['decision']] if recipe.get('decision') else [])):
            DecisionConfig.model_validate(value).validate_credentials(credentials.get('decision_api_keys',{}).get(str(i),credentials.get('decision_api_key','')))
        return credentials

    def snapshot(self):
        data_jobs = getattr(self, 'training_data_jobs', None)
        remote_active = any(j.get('status') in ACTIVE for j in self.remote_jobs.values())
        active=self.jobs.active() or bool(self.jobs.pending) or self.harness_workflow.active or bool(data_jobs and data_jobs.active) or remote_active
        pending=[entry['job'] for entry in self.jobs.pending]
        return {'active':active,'remote_active':remote_active,'parallel_workbench':True,'error':self.jobs.cleanup_error,'job_id':self.jobs.current.get('id') if self.jobs.current else None,
                'status':self.jobs.current.get('status','idle') if self.jobs.current else 'idle',
                'queued':len(pending),'pending_jobs':[{'id':job['id'],'queue_position':job.get('queue_position'),
                                                        'kind':job.get('kind')} for job in pending]}

    def recover(self):
        try: self.jobs.recover()
        except (OSError,ValueError) as exc:
            self.jobs.cleanup_error='作业恢复写入失败：'+str(exc)
        for row in self.store.list('jobs'):
            if row.get('kind')=='vla_remote' and row.get('status') in ('interrupted','unconfirmed'):
                row.update(status='unconfirmed',error='后端重启；恢复同一远程服务凭据并查询，不自动重提。')
                self.remote_jobs[row['id']]=row; self.store.put('jobs',row,row['id'])
        self.harness_workflow.recover()

    def idle(self,*,allow_job_queue=False,workbench=True):
        if getattr(self, 'training_data_jobs', None) and self.training_data_jobs.active:
            raise ValueError('独立采集、冻结或本地训练作业尚未结束。')
        if self.harness_workflow.active:
            raise ValueError('Robot Harness 正在独立仿真，请在运行结束后开始新的评测。')
        self.jobs.can_submit() if allow_job_queue else self.jobs.idle()
        if any(j.get('status') in ACTIVE for j in self.remote_jobs.values()): raise ValueError('远程训练仍在运行或结果未确认。请先查询或取消。')
        if workbench and self.is_busy(): raise ValueError('工作台正在执行任务，请结束后再修改它的运行配置。')

    async def close(self):
        if getattr(self, 'training_data_jobs', None):
            await self.training_data_jobs.close()
        await self.harness_workflow.close()
        await self.jobs.close()
        # Remote tasks are not automatically cancelled/re-submitted on shutdown.

    def in_library(self, method):
        if method['recipe']['mode'] == 'robot_harness':
            return False
        if method['recipe'].get('controller',{}).get('workflow') == 'lab':
            return True
        if self._legacy_methods is None:
            self._legacy_methods = referenced_methods(self.store)
        return method['id'] in self._legacy_methods

    def evaluation_method(self, mid, *, plan_id=None):
        from .artifacts import get_method
        method = get_method(mid)
        if method['recipe']['mode'] == 'robot_harness':
            raise FileNotFoundError('请在智能体工作流中运行此 Harness。')
        if plan_id:
            plan=self.store.get('plans',plan_id)
            methods=plan.get('methods') or {(plan.get('spec') or {}).get('method_id'):plan.get('method')}
            frozen=methods.get(mid)
            if not frozen or digest(frozen)!=digest(method):
                raise ValueError('该方法与所选计划的已保存版本不一致。')
            return method
        if not self.in_library(method) or (self.store.root/'hidden-methods'/mid).exists():
            raise FileNotFoundError('测评方法不存在。')
        return method

    def router(self, mid):
        from .model_router import RouterConfig, public_router
        method = self.evaluation_method(mid)
        config = RouterConfig.model_validate((method['recipe'].get('agent') or {}).get('router') or {})
        if not config.enabled: raise ValueError('请选择启用了 Router 的测评方法。')
        value=public_router(config)
        return {'method_id':mid,'router':value,'hash':digest(value),'action_contracts':{t.id:digest(t.model_dump(exclude={'weight','api_key','note'})) for t in config.targets}}

    async def _plan_preflight(self, plan, *, resume_job=None):
        spec = plan.get('spec') or {}
        protocol = plan.get('suite') or spec.get('protocol') or 'platform-catalog'
        try:
            catalog = await asyncio.to_thread(evaluation_catalog, spec.get('backend'), protocol)
        except (ValueError, OSError):
            catalog = {}
        return await asyncio.to_thread(inspect_plan, self, plan, catalog, resume_job=resume_job)

    async def _launch_plan(self, plan, request, *, resume_job=None, display_name=None, retest=None):
        """Validate and launch one frozen plan; caller owns lab locks."""
        from .artifacts import verify_method
        from .lab_official import OfficialExecutor
        self.idle(allow_job_queue=True,workbench=False)
        report, credentials, resume_environment = await self._plan_preflight(plan, resume_job=resume_job)
        if not report['ready']:
            first = next(check for check in report['checks'] if check['status'] == 'blocked')
            raise HTTPException(409, {'message': first['message'], 'preflight': report})
        official=plan.get('suite')=='official-protocol'
        if official:
            factory=self.executor_factory or (lambda:OfficialExecutor(self.jobs.cancelled.is_set))
        elif plan.get('suite') == 'libero-agent':
            from .libero_agent_executor import LiberoAgentExecutor
            factory = self.executor_factory or (lambda: LiberoAgentExecutor(credentials, self.jobs.cancelled.is_set))
        else:
            factory=self.executor_factory or (
                lambda:NativeExecutor(self.worker_factory,credentials,self.jobs.cancelled.is_set))
        if retest is not None:
            plan_id=self.store.put('plans',{'created_at':now(),**plan})
            plan={**plan,'id':plan_id}
        from .repair import secret_values
        extra={'resume_job':resume_job,'resume_environment':resume_environment} if resume_job is not None else {}
        if display_name is not None: extra['display_name'] = display_name
        if retest is not None: extra['retest'] = retest
        return self.jobs.benchmark(plan,factory,verify_method,secret_values(credentials),**extra)

    async def _retest_plan(self, job, method_ids, task_keys, seeds, *, repeats=None, from_attempts=None):
        """Rebuild a frozen subset plan from an existing terminal evaluation job."""
        from .artifacts import verify_method
        method_ids=list(dict.fromkeys(method_ids))
        task_keys=sorted(set(task_keys))
        seeds=sorted(set(seeds))
        if not method_ids or not task_keys or not seeds:
            raise ValueError('原作业没有可重测的方法、任务或 seed。')
        methods=[]
        for mid in method_ids:
            method=verify_method(mid)
            frozen=(job.get('methods') or {}).get(mid)
            if frozen is None or digest(frozen)!=digest(method):
                raise ValueError('方法版本已变化；不能在旧结果上重测，请重新生成评测计划。')
            methods.append(method)
        base=deepcopy(job.get('spec') or {})
        if 'backend' not in base or 'robot' not in base:
            raise ValueError('原作业缺少后端或机器人配置，无法重测。')
        protocol=job.get('suite') or base.get('protocol') or 'platform-catalog'
        catalog = await asyncio.to_thread(evaluation_catalog, base['backend'], protocol)
        spec={field:base[field] for field in ('backend','robot','max_steps','max_sim_time_s',
                                               'max_wall_time_s','record_video','execution_order') if field in base}
        spec.update(method_id=method_ids[0],method_ids=method_ids,tasks=task_keys,
                    seeds=seeds,protocol=protocol)
        if repeats is not None:
            spec['repeats']=repeats
        else:
            spec['repeats']=base.get('repeats',1)
            spec['task_repeats']={k: count for k, count in (base.get('task_repeats') or {}).items() if k in task_keys}
        adapters=base.get('official_adapters') or {}
        if protocol=='official-protocol':
            spec['official_adapters']={mid:adapters[mid] for mid in method_ids if mid in adapters}
        plan=freeze_plan(spec,catalog,methods)
        origin_provenance = {
            attempt_identity(item, base.get('method_id')): deepcopy(item['training_provenance'])
            for item in ((job.get('frozen_plan') or {}).get('attempts') or [])
            if 'training_provenance' in item
        }
        if origin_provenance:
            for item in plan['attempts']:
                prov = origin_provenance.get(attempt_identity(item, base.get('method_id')))
                if prov is not None:
                    item['training_provenance'] = prov
        if from_attempts is not None:
            allowed={attempt_identity(item, base.get('method_id')) for item in from_attempts}
            plan['attempts']=[item for item in plan['attempts'] if attempt_identity(item) in allowed]
            if {attempt_identity(item) for item in plan['attempts']} != allowed:
                raise ValueError('原作业的任务、种子或重复序号与冻结配置不匹配，请新建测评计划。')
        return plan

    def save_method(self, body, source=None):
        from .artifacts import register_method
        recipe=lab_recipe(body,source)
        from .policy_artifact_registry import CONTROLLER_KEY, artifact_id, artifact_manifest, public_evidence, reference
        cfg=recipe.get('policy') or {}
        embedded=artifact_id(cfg.get('model'))
        bound=body.verified_policy_artifact_id
        if bound:
            if (not source or source['recipe']['mode']!='policy' or recipe['mode']!='policy'
                    or (source['recipe'].get('policy') or {}).get('kind')!='smolvla'
                    or recipe['policy']!=source['recipe']['policy'] or cfg.get('endpoint')
                    or body.training_job_id or body.training_policy_id):
                raise ValueError('请选择现有 SmolVLA 方法进行训练产物派生，原配置必须一致。')
        elif embedded:
            prior=(source or {}).get('recipe',{})
            if (prior.get('controller') or {}).get(CONTROLLER_KEY,{}).get('id') != embedded:
                raise ValueError('请选择已登记的训练产物编号进行派生。')
            if recipe['mode']!='policy' or cfg.get('kind')!='smolvla' or cfg.get('endpoint'):
                raise ValueError('训练产物只可用在本地 SmolVLA 策略。')
            bound=embedded
        if bound:
            _,manifest=artifact_manifest(bound,verify_files=True)
            recipe['policy']['model']=reference(bound)
            recipe['controller'][CONTROLLER_KEY]=public_evidence(manifest)
        if body.training_job_id:
            trained=self.store.get('jobs',body.training_job_id)
            if trained.get('kind')!='vla_remote' or trained.get('status')!='completed' or not trained.get('artifact_ref'):
                raise ValueError('训练产物尚未就绪。')
            recipe['controller'].update(training_job_id=body.training_job_id,training_association='user_declared_deployment_not_verified')
        if body.training_policy_id:
            self.store.get('policies',body.training_policy_id)
            recipe['controller']['training_policy_id']=body.training_policy_id
        prior=self.method_credentials.get(source['id'],{}) if source else {}
        creds=bound_keys(recipe,body.credentials,prior,source['recipe'] if source else None)
        if recipe.get('agent'):
            from .lab_methods import agent_config
            self.resolve_model_config(agent_config(recipe['agent'],creds), active_only=False, require_credentials=False)
        m=register_method(recipe, workflow='lab')
        existing=self.method_credentials.get(m['id'],{})
        for key,value in creds.items():
            if isinstance(value,dict):
                existing[key]={**existing.get(key,{}),**value}
            else: existing[key]=value
        existing=isolate_catalog_keys(recipe,existing)
        self.method_credentials[m['id']]=existing
        (self.store.root/'hidden-methods'/m['id']).unlink(missing_ok=True)
        return {**method_detail(m),'credential_flags':credential_flags(existing)}

    def mount(self):
        routes=APIRouter(prefix='/api/lab',route_class=LabRoute)
        from .lab_plan_management import mount_plan_management, with_edit_revisions
        mount_plan_management(routes, self)
        from .training_workspace import mount_training_workspace
        mount_training_workspace(routes, self)

        @routes.get('/runs/{run_id}/usage')
        def usage_for_run(run_id: str):
            from .run_usage import run_usage
            try:
                return run_usage(run_id)
            except (ValueError, FileNotFoundError) as exc:
                raise HTTPException(404, '找不到这条运行记录。') from exc

        @routes.get('/runs/{run_id}/interactions')
        def interactions(run_id: str, round_number: int | None = Query(None, alias='round', ge=1),
                         index: bool = False, view: Literal['round', 'trace', 'session'] = 'round'):
            from .interaction_inspection import inspect_interactions
            try:
                return inspect_interactions(run_id, round_number=round_number, include_index=index, view=view)
            except (ValueError, FileNotFoundError) as exc:
                raise HTTPException(404, '找不到这条运行记录。') from exc

        def error(exc):
            if isinstance(exc, ValidationError):
                # A validation exception's normal string includes the offending input.
                issues = exc.errors(include_input=False, include_context=False, include_url=False)
                message = '；'.join(issue['msg'].removeprefix('Value error, ') for issue in issues[:5])
                return HTTPException(400, message)
            return HTTPException(404 if isinstance(exc,FileNotFoundError) else 409 if '已有' in str(exc) else 400,str(exc))
        from .lab_methods import method_summary

        @routes.get('/pi-evidence')
        def pi_evidence(run_id: list[str] = Query(min_length=1, max_length=12)):
            from .pi_evidence import run_evidence
            values = {}
            for rid in dict.fromkeys(run_id):
                try:
                    values[rid] = run_evidence(rid)
                except (OSError, ValueError):
                    values[rid] = {'state': 'unavailable', 'acknowledged': None, 'calls': []}
            return {'runs': values}

        @routes.get('/methods')
        async def methods():
            from .artifacts import list_methods
            def load_methods():
                return [
                    method_summary(m) for m in list_methods(limit=None, include_lab=True)
                    if self.in_library(m) and not (self.store.root/'hidden-methods'/m['id']).exists()
                ]
            return {'features': EVALUATION_FEATURES, 'methods': await asyncio.to_thread(load_methods)}

        @routes.post('/methods')
        @routes.post('/methods/capture')
        async def create_method(body:LabMethodInput, request:Request):
            self.authorize(request)
            async with self.lock:
                try: return self.save_method(body)
                except (ValueError,FileNotFoundError) as exc: raise error(exc)

        @routes.get('/methods/{method_id}')
        async def method(method_id:str,plan_id:str|None=None):
            try:
                loaded = await asyncio.to_thread(self.evaluation_method, method_id, plan_id=plan_id)
                return {**method_detail(loaded),
                        'features':EVALUATION_FEATURES,
                        'credential_flags':credential_flags(self.method_credentials.get(method_id,{}))}
            except (ValueError,FileNotFoundError) as exc: raise error(exc)

        @routes.post('/methods/{method_id}/credentials')
        async def bind(method_id:str,body:Keys,request:Request,plan_id:str|None=None):
            self.authorize(request)
            async with self.lock:
                try:
                    recipe=self.evaluation_method(method_id,plan_id=plan_id)['recipe']
                    keys=bound_keys(recipe,body,self.method_credentials.get(method_id,{}))
                    self.method_credentials[method_id]=keys
                    return credential_flags(keys)
                except (ValueError,FileNotFoundError) as exc: raise error(exc)

        @routes.post('/methods/check/{kind}')
        async def check_method(kind:str,body:LabMethodInput,request:Request,plan_id:str|None=None):
            self.authorize(request)
            from .lab_methods import agent_config
            from .connection_probe import probe_agent_connection
            from .model_capabilities import discover_model_capabilities, discover_router_capabilities
            try:
                parent=body.recipe.get('parent_id')
                source=self.evaluation_method(parent,plan_id=plan_id) if parent else None
                recipe=lab_recipe(body,source)
                if not recipe.get('agent'):raise ValueError('请选择模型方法。')
                keys=bound_keys(recipe,body.credentials,self.method_credentials.get(parent,{}) if parent else {}, source['recipe'] if source else None)
                cfg=self.resolve_model_config(agent_config(recipe['agent'],keys))
                if kind=='connection':return await probe_agent_connection(cfg)
                if kind=='capabilities':
                    if cfg.router.enabled:
                        return await discover_router_capabilities(cfg)
                    return await discover_model_capabilities(cfg)
                raise ValueError('无效的模型检查类型。')
            except (ValueError,FileNotFoundError) as exc: raise error(exc)

        @routes.post('/methods/delete')
        async def delete_methods(body:DeleteMethods,request:Request):
            self.authorize(request)
            if len(set(body.method_ids))!=len(body.method_ids): raise HTTPException(400,'方法版本编号不能重复。')
            async with self.lock:
                try:
                    for method_id in body.method_ids: self.evaluation_method(method_id)
                    job=self.jobs.current or {}
                    active=bool(self.jobs.task and not self.jobs.task.done()) or job.get('status') in ACTIVE
                    used=set()
                    if active:
                        used.update(job.get('spec',{}).get('method_ids') or [])
                        used.update((job.get('methods') or {}).keys())
                        if job.get('spec',{}).get('method_id'): used.add(job['spec']['method_id'])
                        used.update(item.get('method_id') for item in job.get('attempts',[]) if item.get('method_id'))
                    for entry in self.jobs.pending:
                        queued=entry['job']
                        used.update((queued.get('methods') or {}).keys())
                        used.update((queued.get('spec') or {}).get('method_ids') or [])
                    blocked=sorted(set(body.method_ids)&used)
                    if blocked: raise ValueError('有测评正在使用所选方法，结束后可移除。')
                    for method_id in body.method_ids:
                        folder=self.store.root/'hidden-methods'
                        folder.mkdir(parents=True,exist_ok=True)
                        (folder/method_id).touch()
                        self.method_credentials.pop(method_id,None)
                    return {'deleted':body.method_ids,'credentials_removed':True}
                except (ValueError,FileNotFoundError,OSError) as exc: raise error(exc)
        @routes.post('/methods/{method_id}/derive')
        async def derive(method_id:str,body:LabMethodInput,request:Request,plan_id:str|None=None):
            self.authorize(request)
            async with self.lock:
                try: return self.save_method(body,self.evaluation_method(method_id,plan_id=plan_id))
                except (ValueError,FileNotFoundError) as exc: raise error(exc)
        @routes.get('/references')
        async def references():
            from pathlib import Path
            from .lab_reference_discovery import read_public_references
            return await asyncio.to_thread(read_public_references, Path(__file__).with_name('lab_references.json'))
        @routes.get('/schema')
        async def schema():
            return {'schema':Dataset.model_json_schema(), 'constraints':[
                '按 episode 分组留出，context 仅包含预先已知 backend/task_id/robot。',
                'reward 只能来自有效原生成功转移；tool 必须有实际执行与评价证据。',
                '外部 JSON 的来源为用户声明，平台不证明其真实性。',
                'Router 采用需要 /api/lab/router 返回的完整 action_contracts；不能给旧记录补造新契约。']}
        @routes.get('/official/protocol')
        async def official_protocol():
            from .lab_official import Adapter
            return {'schema':Adapter.model_json_schema(),'mapping':'official_adapters[method_id]',
                'robodojo':'XPolicyLab deploy.py / WebSocket; official 5.1; native episodes per task/seed',
                'omnigibson':'pinned BEHAVIOR runner / WebSocket; public_test indices 0–19 mapped to 301–320',
                'libero':'完整平台目录可用；官方 benchmark runner 尚未接入。',
                'libero_pro':'包含官方预制扰动资产；通过平台目录运行，独立于官方策略评测。',
                'identity':'声明为用户提供的端点-方法映射，不证明外部服务实现等于登记方法。'}
        @routes.get('/vla/protocol')
        async def remote_protocol():
            return {'protocol':'tieract-training-v2','legacy_protocol':'tieract-vla-training-v1','training_types':['vla','wam','llm','router'],'parameter_schema':'bounded scalar JSON schema; additional undeclared fields rejected','authentication':'Bearer; memory only',
                'capabilities':{'method':'GET','path':'/capabilities','response':{'protocol':'tieract-training-v2','training':True,'training_types':['vla','wam','llm','router'],'operations':['submit','query','cancel'],'parameter_schemas':{'llm':{'type':'object','properties':{'learning_rate':{'type':'number','minimum':0,'maximum':1}},'required':['learning_rate']}}}},
                'submit':{'method':'POST','path':'/jobs','body':['protocol','client_job_id','training_type','dataset_ref','base_model','epochs','seed','parameters','method_id','task_keys']},
                'query':{'method':'GET','path':'/jobs/{job_id}'},
                'reconcile':{'method':'GET','path':'/jobs/by-client/{client_job_id}'},
                'cancel':{'method':'POST','path':'/jobs/{job_id}/cancel'},
                'response':{'protocol':'tieract-training-v2','job_id':'server-generated-id','status':'queued','metrics':{}},
                'states':['queued','running','completed','failed','cancelled'],
                'boundary':'远程服务报告不等于平台已验证训练效果；禁止重定向与自动重复提交。'}
        @routes.get('/catalog')
        async def catalog(backend:str='mujoco',protocol:str='platform-catalog'):
            if protocol not in ('platform-catalog', 'official-protocol', 'libero-agent'):
                raise HTTPException(400, '未知评测协议。')
            try:
                result = await asyncio.to_thread(evaluation_catalog, backend, protocol)
                return {**result, 'features': EVALUATION_FEATURES}
            except ValueError as exc: raise error(exc)
        @routes.get('/records/{kind}')
        async def records(kind:str, view:Literal['full','summary']='full'):
            if kind not in ('datasets','policies','plans','jobs'): raise HTTPException(404)
            rows = await asyncio.to_thread(self.store.list, kind)
            if kind == 'jobs' and view == 'summary':
                return [job_record_summary(row) for row in rows]
            # Lists carry summaries; full bounded evidence is fetched explicitly.
            return [{k:v for k,v in row.items() if k not in ('data','policy','attempts','method')} for row in rows]
        @routes.get('/records/plans/{key}/preflight')
        async def plan_preflight(key:str,request:Request,response:Response):
            self.authorize(request)
            try:
                plan=await asyncio.to_thread(self.store.get,'plans',key)
                report, _, _=await self._plan_preflight(plan)
                response.headers['Cache-Control']='no-store'
                return report
            except (ValueError,FileNotFoundError) as exc: raise error(exc)

        @routes.get('/records/{kind}/{key}')
        async def record(kind:str,key:str,include_outcomes:bool=False,include_configuration_revision:bool=False):
            # Storage keeps the original payload; list and detail responses must
            # expose the same canonical record identity, including legacy plans.
            try:
                result = {**(await asyncio.to_thread(self.store.get, kind, key)), 'id': key}
                if kind == 'jobs':
                    result['features'] = EVALUATION_FEATURES
                    if include_outcomes:
                        result['attempt_outcomes'] = await asyncio.to_thread(job_attempt_outcomes, result)
                if kind == 'plans' and include_configuration_revision:
                    return with_edit_revisions(result, key)
                return result
            except (ValueError,FileNotFoundError) as exc: raise error(exc)
        @routes.post('/jobs/{key}/rename')
        async def rename_evaluation(key: str, body: RenameEvaluation, request: Request):
            self.authorize(request)
            async with self.lock:
                async with self.jobs._get_save_lock():
                    try:
                        stored = self.store.get('jobs', key)
                        if stored.get('kind') not in ('evaluation', 'benchmark'):
                            raise ValueError('这里只能为测评任务重命名。')
                        if stored.get('display_name') != body.expected_name:
                            raise HTTPException(409, '测评名称已被更新，请刷新后重试。')
                        labels = {'display_name': body.name, 'renamed_at': now()}
                        self.store.put('jobs', {**stored, **labels}, key)
                        # The scheduler saves the same job again on progress updates.
                        # Update its owned copy before returning the new name.
                        owned = [self.jobs.current, *(entry['job'] for entry in self.jobs.pending)]
                        for job in owned:
                            if job and job['id'] == key:
                                job.update(labels)
                        return {'id': key, **labels}
                    except (ValueError,FileNotFoundError) as exc:
                        raise error(exc)
        @routes.post('/jobs/delete')
        async def delete_jobs(body:DeleteJobs,request:Request):
            self.authorize(request)
            if len(set(body.job_ids))!=len(body.job_ids): raise HTTPException(400,'作业编号不能重复。')
            async with self.lock:
                try:
                    rows=[self.store.get('jobs',key) for key in body.job_ids]
                    active=[key for key,row in zip(body.job_ids,rows) if row.get('status') in ACTIVE]
                    if active: raise ValueError('运行中、停止中或结果未确认的作业不能删除：'+'、'.join(active))
                    if any(self.jobs.has_active_retest(key) for key in body.job_ids):
                        raise ValueError('原测评仍有运行或排队中的子任务重测，请在重测结束后删除。')
                    for key in body.job_ids:
                        self.store.delete('jobs',key); self.remote_jobs.pop(key,None)
                    return {'deleted':body.job_ids,'evidence_retained':True}
                except (ValueError,FileNotFoundError) as exc: raise error(exc)
        @routes.post('/datasets')
        async def dataset(body:Dataset,request:Request):
            self.authorize(request)
            from .artifacts import reject_secrets
            try:
                data=body.model_dump(); reject_secrets(data)
                key=self.store.put('datasets',{'created_at':now(),'data':data,'source':'user_import_unverified_provenance',
                    'data_hash':digest(data),'count':len(data['samples'])})
                return {'id':key,'count':len(data['samples']),'source':'user_import_unverified_provenance'}
            except ValueError as exc: raise error(exc)
        @routes.post('/datasets/from-runs')
        async def dataset_runs(body:RunImport,request:Request):
            self.authorize(request)
            from .training_data import export_transitions
            try:
                import json
                from .runlog import run_folder
                def metadata(run): return json.loads((run_folder(run)/'summary.json').read_text(encoding='utf-8'))
                data,rejected=await asyncio.to_thread(from_runs,body.run_ids,export_transitions,metadata)
                key=self.store.put('datasets',{'created_at':now(),'data':data,'source':'workspace_run_export',
                    'data_hash':digest(data),'count':len(data['samples']),'rejected':rejected})
                return {'id':key,'count':len(data['samples']),'rejected':rejected}
            except (ValueError,FileNotFoundError) as exc: raise error(exc)
        @routes.post('/train')
        async def training(body:TrainSpec,request:Request):
            self.authorize(request)
            async with self.lock:
                try: self.idle(workbench=False); return self.jobs.training(body.model_dump())
                except (ValueError,FileNotFoundError) as exc: raise error(exc)
        @routes.get('/router')
        async def router(method_id:str):
            try: return self.router(method_id)
            except (ValueError,FileNotFoundError) as exc: raise error(exc)
        @routes.post('/policies/{key}/predict')
        async def prediction(key:str,body:PredictRequest,request:Request):
            self.authorize(request)
            try: return predict(self.store.get('policies',key)['policy'],body.context.model_dump(),body.actions)
            except (ValueError,FileNotFoundError) as exc: raise error(exc)
        @routes.post('/policies/{key}/adopt')
        async def adopt(key:str,body:AdoptRequest,request:Request):
            self.authorize(request)
            async with self.lock:
                try:
                    policy=self.store.get('policies',key)['policy']
                    bound=self.router(body.method_id)
                    if policy['selection_kind']!='router_target': raise ValueError('请选择路由目标策略。')
                    if body.router_hash!=bound['hash'] or policy.get('action_contracts')!=bound['action_contracts']:
                        raise ValueError('路由目标或模型地址已变化，请重新检查。')
                    if set(body.actions)!=set(bound['action_contracts']): raise ValueError('策略候选与测评方法的目标不一致。')
                    chosen=predict(policy,body.context.model_dump(),body.actions)['action']
                    source=self.evaluation_method(body.method_id)
                    recipe=deepcopy(source['recipe'])
                    target_router = recipe['agent']['router']
                    for option in ('strategy', 'decision_target_id', 'decision_fallback'):
                        target_router.pop(option, None)
                    for target in target_router['targets']:target['weight']=float(target['id']==chosen)
                    saved=self.save_method(LabMethodInput(recipe=recipe,name=recipe['name'],training_policy_id=key,change_summary='采用训练所得的路由权重'),source)
                    return {'adopted':True,'selected':chosen,'method':saved,**self.router(saved['id'])}
                except (ValueError,FileNotFoundError) as exc: raise error(exc)
        @routes.post('/plans')
        async def plan(body:BenchSpec,request:Request,source_plan_id:str|None=None):
            self.authorize(request)
            from .artifacts import verify_method
            try:
                cat = await asyncio.to_thread(evaluation_catalog, body.backend, body.protocol)
                methods=[verify_method(mid) for mid in body.method_ids]
                frozen = plan_methods(self.store.get('plans', source_plan_id)) if source_plan_id else {}
                for method in methods:
                    mid = method['id']
                    if mid in frozen:
                        if digest(method) != digest(frozen[mid]):
                            raise ValueError('方法版本与原计划中的配置不一致。')
                    elif not self.in_library(method) or (self.store.root/'hidden-methods'/mid).exists():
                        raise ValueError('请选择本测评库中的方法。')
                value=freeze_plan(body.model_dump(),cat,methods)
                record={'created_at':now(),**value}
                key=self.store.put('plans',record)
                return with_edit_revisions({**record,'id':key}, key)
            except (ValueError,FileNotFoundError) as exc: raise error(exc)
        @routes.post('/evaluate')
        async def evaluate(body:PlanStart,request:Request):
            self.authorize(request)
            from .artifacts import verify_method
            async with self.lock:
                try:
                    return await self._launch_plan({**self.store.get('plans',body.plan_id),'id':body.plan_id},
                                                   request, display_name=body.name)
                except (ValueError,FileNotFoundError) as exc: raise error(exc)
        def retest_source(key):
            job = self.store.get('jobs', key)
            if job.get('kind') != 'evaluation':
                raise ValueError('只有任务评测作业支持重测。')
            if job.get('status') in ACTIVE:
                raise ValueError('当前作业尚未结束；请等待或停止后再重测。')
            if job.get('retest_origin_job_id'):
                raise ValueError('请从原测评记录发起新的子任务重测。')
            if job.get('id', key) != key:
                raise ValueError('原测评记录编号不一致。')
            return {**job, 'id': key}

        async def launch_retest(job, plan, request, *, repeat_into=None):
            from .lab_retest import retest_link
            return await self._launch_plan(plan, request, display_name=_retest_name(job),
                                           retest=retest_link(job, plan, repeat_into=repeat_into))

        @routes.post('/jobs/{key}/retest')
        async def retest(key: str, body: RetestTask, request: Request):
            self.authorize(request)
            async with self.lock:
                try:
                    job = retest_source(key)
                    attempts = job.get('attempts') or []
                    method_id = (job.get('spec') or {}).get('method_id')

                    def matches(item):
                        mid, task, seed, _ = attempt_identity(item, method_id)
                        return (item.get('supported', True) and mid == body.method_id
                                and task == body.task_key and (body.seed is None or seed == body.seed)
                                and type(seed) is int)

                    source_index = body.source_attempt_index
                    if source_index is not None:
                        if source_index >= len(attempts) or not matches(attempts[source_index]):
                            raise ValueError('所选方法、任务、种子或子任务索引已变化，请刷新后重试。')
                        selected = [attempts[source_index]]
                    else:
                        selected = [item for item in attempts if matches(item)]
                    if not selected:
                        raise ValueError('该作业中没有对应的方法、任务和种子组合可供重测。')
                    seeds = sorted({item['seed'] for item in selected})
                    if source_index is not None and body.repeats > 1:
                        plan = await self._retest_plan(job, [body.method_id], [body.task_key], seeds,
                                                       repeats=body.repeats)
                        return await launch_retest(job, plan, request, repeat_into=source_index)
                    if source_index is None and 'repeats' in body.model_fields_set:
                        per_seed = {seed: [] for seed in seeds}
                        for item in selected:
                            per_seed[item['seed']].append(item)
                        if any(len(items) < body.repeats for items in per_seed.values()):
                            raise ValueError('重测次数超过原测评的重复槽位，请选择具体子任务或新建测评计划。')
                        selected = [item for items in per_seed.values()
                                    for item in sorted(items, key=lambda row: row.get('repeat_index', 1))[:body.repeats]]
                    plan = await self._retest_plan(job, [body.method_id], [body.task_key], seeds,
                                                   from_attempts=selected)
                    return await launch_retest(job, plan, request)
                except (ValueError, FileNotFoundError, KeyError) as exc:
                    raise error(exc)

        async def launch_retest_subset(job, attempts, request):
            method_id = (job.get('spec') or {}).get('method_id')
            identities = [attempt_identity(item, method_id) for item in attempts]
            methods = list(dict.fromkeys(item[0] for item in identities if item[0]))
            tasks = [item[1] for item in identities if item[1]]
            seeds = [item[2] for item in identities if type(item[2]) is int]
            plan = await self._retest_plan(job, methods, tasks, seeds, from_attempts=attempts)
            return await launch_retest(job, plan, request)

        @routes.post('/jobs/{key}/retest-all')
        async def retest_all(key: str, request: Request):
            self.authorize(request)
            async with self.lock:
                try:
                    job = retest_source(key)
                    attempts = [item for item in (job.get('attempts') or []) if item.get('supported', True)]
                    if not attempts:
                        raise ValueError('原作业没有运行条件满足的任务。')
                    return await launch_retest_subset(job, attempts, request)
                except (ValueError, FileNotFoundError, KeyError) as exc:
                    raise error(exc)

        @routes.post('/jobs/{key}/retest-failed')
        async def retest_failed(key: str, request: Request):
            self.authorize(request)
            async with self.lock:
                try:
                    job = retest_source(key)
                    failed = [item for item in (job.get('attempts') or [])
                              if item.get('status') == 'failed' and item.get('supported', True)
                              and item.get('limit_reached') != 'max_wall_time'
                              and str(item.get('error') or '').strip() != '单任务墙钟预算已耗尽。']
                    if not failed:
                        raise ValueError('该作业没有报错的测评子任务。')
                    return await launch_retest_subset(job, failed, request)
                except (ValueError, FileNotFoundError, KeyError) as exc:
                    raise error(exc)
        @routes.post('/jobs/{key}/resume')
        async def resume(key:str,request:Request):
            self.authorize(request)
            from .lab_resume import load_resume_plan, prepare_resume
            async with self.lock:
                try:
                    job=self.store.get('jobs',key)
                    if job.get('id')!=key: raise ValueError('测评记录编号不一致。')
                    plan=load_resume_plan(self.store,job)
                    prepare_resume(job,plan)  # Validate before any credential/runtime work.
                    return await self._launch_plan(plan,request,resume_job=job)
                except (ValueError,FileNotFoundError,KeyError) as exc: raise error(exc)
        @routes.post('/jobs/{key}/stop')
        async def stop(key:str,request:Request):
            self.authorize(request)
            try: return await self.jobs.stop(key)
            except ValueError as exc: raise error(exc)
        @routes.get('/jobs/{key}/csv')
        async def csv_result(key:str):
            try: rows=(await asyncio.to_thread(self.store.get,'jobs',key)).get('attempts',[])
            except (ValueError,FileNotFoundError) as exc: raise error(exc)
            def build_csv():
                out=io.StringIO(); keys=['method_id','evaluation_valid','attempt_unit','scene_id','task_id','seed','repeat_index','repeat_count','status','success','score','elapsed_s','run_id','error','cost_amount_usd','cost_status','usage_json','native_evaluation_json','timing_json','official_results_json','previous_attempts_json']
                writer=csv.DictWriter(out,fieldnames=keys); writer.writeheader()
                for original in rows:
                    row={**attempt_contract(original),'previous_attempts_json':json.dumps(original.get('previous_attempts',[]),ensure_ascii=False),'cost_amount_usd':(original.get('cost') or {}).get('amount_usd'),
                         'cost_status':(original.get('cost') or {}).get('status','unknown'),
                         'usage_json':json.dumps(original.get('usage'),ensure_ascii=False),
                         'native_evaluation_json':json.dumps(original.get('evaluation'),ensure_ascii=False),'timing_json':json.dumps(original.get('timing'),ensure_ascii=False),'official_results_json':json.dumps(original.get('official_results'),ensure_ascii=False)}
                    # Spreadsheet formula injection protection, without changing JSON evidence.
                    writer.writerow({k:("'"+str(row.get(k)) if str(row.get(k,'')).startswith(('=','+','-','@')) else row.get(k)) for k in keys})
                return out.getvalue()
            return Response(await asyncio.to_thread(build_csv),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="evaluation.csv"'})
        @routes.post('/vla/config')
        async def remote_config(body:RemoteConfig,request:Request):
            self.authorize(request)
            async with self.lock:
                try:
                    self.jobs.idle()
                    active=[j for j in self.remote_jobs.values() if j.get('status') in ACTIVE]
                    if active and any(j['endpoint_hash']!=digest(body.endpoint) for j in active): raise ValueError('尚有远程作业，请恢复原服务后核对。')
                    return self.remote.configure(body)
                except ValueError as exc: raise error(exc)
        @routes.post('/vla/readiness')
        async def remote_ready(request:Request):
            self.authorize(request)
            try: return await self.remote.ready()
            except ValueError as exc: raise error(exc)
        @routes.post('/vla/jobs')
        async def remote_submit(body:RemoteSpec,request:Request):
            self.authorize(request)
            from .lab_remote import RemoteHTTPError
            async with self.lock:
                try:
                    self.idle(workbench=False)
                    if not self.remote.config: raise ValueError('请先配置服务。')
                    validated = await self.remote.validate(body)
                    if body.method_id:
                        from .artifacts import verify_method
                        await asyncio.to_thread(verify_method, body.method_id)
                    key='job-'+uuid4().hex
                    row={'id':key,'kind':'vla_remote','status':'submitting','spec':body.model_dump(),
                         'endpoint_hash':digest(self.remote.config.endpoint),'created_at':now()}
                    self.remote_jobs[key]=row
                    await asyncio.to_thread(self.store.put,'jobs',row,key)
                    try: row.update(await self.remote.submit(body.model_dump(),key,validated=validated))
                    except RemoteHTTPError as exc:
                        if exc.status_code in (400, 401, 403, 422):
                            row.update(status='failed',error=f'远程训练服务拒绝创建作业（HTTP {exc.status_code}）。')
                        else:
                            row.update(status='unconfirmed',error='提交结果未确认；请用 client_job_id 在训练服务核对，不自动重复。')
                        raise
                    except (ValueError,asyncio.CancelledError):
                        row.update(status='unconfirmed',error='提交结果未确认；请用 client_job_id 在训练服务核对，不自动重复。'); raise
                    finally: await asyncio.to_thread(self.store.put,'jobs',row,key)
                    return row
                except (ValueError,FileNotFoundError) as exc: raise error(exc)
        @routes.post('/vla/jobs/{key}/{action}')
        async def remote_action(key:str,action:str,request:Request):
            self.authorize(request)
            from .lab_remote import RemoteHTTPError
            if action not in ('query','cancel'): raise HTTPException(404)
            async with self.lock:
                try:
                    row=self.store.get('jobs',key)
                    if not row.get('remote_id'):
                        if action=='cancel':
                            if self.remote.config and row.get('endpoint_hash')==digest(self.remote.config.endpoint):
                                try:
                                    reconciled = await self.remote.reconcile(key)
                                except RemoteHTTPError as exc:
                                    if exc.status_code == 404:
                                        row.update(status='cancelled',error='远程训练服务未找到该 client_job_id（HTTP 404），已取消本地未确认记录。')
                                    else:
                                        row.update(status='cancelled',error=f'取消前查询远程服务失败（HTTP {exc.status_code}）；已在本地取消未确认记录，请在远程服务侧核对。')
                                except ValueError:
                                    row.update(status='cancelled',error='取消前未能联系远程训练服务；已在本地取消未确认记录，请在远程服务侧核对。')
                                else:
                                    row.update(reconciled)
                                    if row.get('remote_id') and row.get('status') in ACTIVE:
                                        row.update(await self.remote.cancel(row['remote_id']))
                            else:
                                row.update(status='cancelled',error='未连接原远程训练服务；已在本地取消未确认记录，请在远程服务侧核对。')
                        else:
                            if not self.remote.config or row.get('endpoint_hash')!=digest(self.remote.config.endpoint):
                                raise ValueError('请恢复原训练服务配置后再查询。')
                            try:
                                row.update(await self.remote.reconcile(key))
                            except RemoteHTTPError as exc:
                                if exc.status_code == 404:
                                    row.update(status='failed',error='远程训练服务确认该 client_job_id 未创建（HTTP 404）。')
                                else:
                                    raise
                    else:
                        if not self.remote.config or row.get('endpoint_hash')!=digest(self.remote.config.endpoint):
                            raise ValueError('请恢复原训练服务配置后再查询。')
                        row.update(await getattr(self.remote,action)(row['remote_id']))
                    self.remote_jobs[key]=row; self.store.put('jobs',row,key); return row
                except (ValueError,FileNotFoundError) as exc: raise error(exc)
        # Workbench reads use only workbench credentials. Lab checks above use the
        # method version and credentials owned by the selected evaluation plan.
        from .agent import AgentConfig, retain_agent_credentials
        api = APIRouter(route_class=LabRoute)
        @api.post('/api/agent/router-capabilities')
        async def workbench_router_capabilities(body:AgentConfig,request:Request):
            self.authorize(request)
            if not body.router.enabled:
                raise HTTPException(400,'请先启用 Router。')
            from .model_capabilities import discover_router_capabilities
            try:
                cfg = self.agent.runtime_model_config(retain_agent_credentials(body, self.agent.config))
                return await discover_router_capabilities(cfg)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
        api.include_router(routes)
        api.include_router(self.harness_workflow.mount())
        return api
