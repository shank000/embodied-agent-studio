"""Bounded recovery at inference boundaries; never replay physical commands."""
from __future__ import annotations

import asyncio
from copy import deepcopy
import json
from uuid import uuid4

from pydantic import ValidationError

from .telemetry import RECOVERY_CONTEXT

_SCHEMA_SELF_CORRECTION_PHASES = frozenset(('agent_inference', 'planning'))


def _schema_correction_feedback(exc, secrets=()):
    detail = str(exc) or type(exc).__name__
    for secret in secrets:
        if secret:
            detail = detail.replace(secret, '[已隐藏密钥]')
    return (
        f'Previous output failed JSON/schema validation ({type(exc).__name__}): {detail[:1200]}\n'
        'Correction: Return exactly one valid JSON object matching the required schema and field constraints.'
    )


async def invoke_with_recovery(owner, phase, operation, observation, config):
    coordinator = getattr(owner, 'recovery', None)
    if coordinator is None:
        try:
            return await operation('', config)
        except (ValidationError, json.JSONDecodeError) as exc:
            if phase not in _SCHEMA_SELF_CORRECTION_PHASES:
                raise
            log = getattr(owner, 'run_log', None) or getattr(owner, 'log', None)
            secrets = tuple(getattr(log, 'secrets', ())) if log is not None else ()
            feedback = _schema_correction_feedback(exc, secrets)
            if log is not None:
                log.write('schema_self_correction_retry', {
                    'round': owner.state.get('round', owner.state.get('step', 0)),
                    'phase': phase, 'error': feedback[:800],
                })
            return await operation(feedback, config)
    return await coordinator.call(owner, phase, operation, observation, config)


async def recover_execution(owner, error, observation, config):
    """Diagnose at a newly stopped observation; never resubmit the old command."""
    if getattr(owner, 'recovery', None) is None:
        # Without a diagnosis coordinator, an execution failure is still
        # recoverable feedback for the next model round. The old command was
        # not replayed; the controller has already observed the stopped state.
        return f'动作执行失败，未重放原命令：{error}', config
    first = True
    async def diagnose(feedback, effective_config):
        nonlocal first
        if first:
            first = False
            raise error
        return feedback, effective_config
    return await invoke_with_recovery(owner, 'execution', diagnose, observation, config)


def execution_recovered(owner, log):
    recovery = getattr(owner, 'recovery', None)
    pending = getattr(owner, '_pending_execution_recovery', None)
    if recovery and pending:
        recovery.view = {**pending, 'status':'recovered', 'can_resume':False,
                         'message':'重新观察和规划后的动作已执行完成，实验继续。'}
        owner.state['recovery'] = recovery.snapshot()
        log.write('recovery_complete', recovery.view)
        owner._pending_execution_recovery = None


class RecoveryCoordinator:
    def __init__(self, repair, *, secrets=lambda: ()):
        self.repair = repair
        self.secrets = secrets
        self.current = None
        self.view = None
        self._mutex = asyncio.Lock()
        repair.recovery_snapshot = self.snapshot

    def snapshot(self): return deepcopy(self.view)

    @staticmethod
    def _check(owner, observation, run_id):
        if asyncio.current_task().cancelling() or not getattr(owner,'_accepting',True):
            raise asyncio.CancelledError('实验已请求停止，迟到的恢复或模型输出不会执行。')
        with owner.worker.lock: state = owner.worker.snapshot.copy()
        if not owner.state.get('active') or owner.state.get('run_id') != run_id:
            raise asyncio.CancelledError('恢复所属实验已停止或被替换。')
        if not state.get('ready'):
            raise RuntimeError(state.get('error', '仿真服务未就绪，无法恢复当前轮次。'))
        if (state.get('generation') != observation.get('generation') or
                abs(state.get('time', -1)-observation.get('time', -2)) > 1e-7 or
                state.get('active_robot', 'arm1') != observation.get('active_robot', 'arm1')):
            raise RuntimeError('故障暂停期间场景或机械臂状态已改变，未执行旧观察的动作。')

    def resume(self, failure_id):
        current = self.current
        if not current or current['id'] != failure_id or not self.view.get('can_resume'):
            raise ValueError('该故障已结束或当前不能恢复，请刷新恢复状态。')
        self._check(current['owner'], current['observation'], current['run_id'])
        if self.repair.state.get('restart_required'):
            raise ValueError('源码修复尚未重启生效，不能用旧适配器假装恢复。')
        self.view.update(can_resume=False, message='已接受恢复请求，准备重试当前阶段。')
        current['resume'].set()
        return self.repair.snapshot()

    @staticmethod
    def _config_fingerprint(config):
        if config is None:
            return None
        secrets = []
        for name in ('api_key', 'harness_api_key'):
            secret = getattr(config, name, None)
            secrets.append(secret.get_secret_value() if secret is not None else '')
        router = getattr(config, 'router', None)
        if router is not None:
            for target in getattr(router, 'targets', ()):
                secret = getattr(target, 'api_key', None)
                secrets.append((target.id, secret.get_secret_value() if secret is not None else ''))
        for tool in getattr(config, 'autonomy_tools', ()):
            secret = getattr(tool, 'api_key', None)
            secrets.append((tool.name, secret.get_secret_value() if secret is not None else ''))
        return (config.model_dump(), tuple(secrets))

    @staticmethod
    def _settings(config, plan, target_id=None):
        changes = (plan.get('settings') or {})
        changes = {key:value for key,value in changes.items() if value is not None}
        if not changes: return config, {}
        if config is None: raise ValueError('该阶段不支持修改运行参数。')
        unknown = changes.keys()-type(config).model_fields.keys()
        if unknown: raise ValueError('当前策略不支持这些恢复参数：'+', '.join(sorted(unknown)))
        payload = config.model_dump()
        if getattr(config, 'router', None) and config.router.enabled:
            if target_id is None: raise ValueError('Router 参数修复需要明确失败请求的目标 ID。')
            target = next((t for t in payload['router']['targets'] if t['id'] == target_id), None)
            if target is None: raise ValueError('失败请求的 Router 目标已不存在，请重新配置。')
            target.update(changes)
        else:
            payload.update(changes)
        if 'api_key' in payload and getattr(config, 'catalog_ref', None) and config.catalog_ref.managed:
            payload['api_key'] = ''
        updated = type(config).model_validate(payload)
        if hasattr(config, 'router'):
            from pydantic import SecretStr
            from .agent import retain_agent_credentials, uses_managed_model
            if uses_managed_model(config) or any(uses_managed_model(t) for t in config.router.targets):
                previous_ref = config.model_copy(deep=True)
                if uses_managed_model(previous_ref):
                    previous_ref.api_key = SecretStr('')
                for t in previous_ref.router.targets:
                    if uses_managed_model(t):
                        t.api_key = SecretStr('')
            else:
                previous_ref = config
            updated = retain_agent_credentials(updated, previous_ref)
            if uses_managed_model(config) and uses_managed_model(updated):
                updated.api_key = config.api_key
            for target in updated.router.targets:
                old = next((t for t in config.router.targets if (t.id, t.provider, t.base_url) ==
                            (target.id, target.provider, target.base_url)), None)
                if old is not None and uses_managed_model(target) and uses_managed_model(old):
                    target.api_key = old.api_key
        validation_config = updated
        if getattr(updated, 'router', None) and updated.router.enabled:
            from .model_router import target_config
            validation_config = target_config(updated, next(t for t in updated.router.targets if t.id == target_id))
        if getattr(validation_config, 'reasoning_native', False) and getattr(validation_config, 'reasoning', None) is not None:
            from .model_capabilities import cached_model_capabilities
            capability = cached_model_capabilities(validation_config)
            if capability.get('levels') is not None and validation_config.reasoning not in capability['levels']:
                raise ValueError('恢复方案的推理等级不属于该模型的原生等级。')
        return updated, changes

    async def call(self, owner, phase, operation, observation, config):
        scope = {'locked':False}
        try:
            return await self._call(owner,phase,operation,observation,config,scope)
        except BaseException as exc:
            if self.current and self.current['task'] is asyncio.current_task():
                if isinstance(exc,asyncio.CancelledError):
                    self.view.update(status='stopped',can_resume=False,message='实验已停止，故障恢复已取消。')
                elif self.view['status'] != 'exhausted':
                    from .repair import redact
                    log=getattr(owner, 'run_log', None) or getattr(owner, 'log', None)
                    self.view.update(status='failed',can_resume=False,
                        message=redact(str(exc) or type(exc).__name__,(*self.secrets(), *getattr(log, 'secrets', ()))))
            raise
        finally:
            if self.current and self.current['task'] is asyncio.current_task(): self.current=None
            if scope['locked']: self._mutex.release()

    async def _call(self, owner, phase, operation, observation, config, scope):
        from .repair import RepairStart, redact
        log = getattr(owner, 'run_log', None) or getattr(owner, 'log', None)
        run_id = owner.state['run_id']
        if getattr(owner, '_recovery_config_run', None) != run_id:
            owner._recovery_config_run = run_id
            owner._recovery_configs = {}
        config = owner._recovery_configs.get(phase,config)
        feedback = ''
        attempt = 0
        schema_retried = False
        recovery_id = None
        previous_attempt_config = config.model_copy(deep=True) if config is not None else None
        while True:
            self._check(owner, observation, run_id)
            if config is not None and previous_attempt_config is not None:
                previous = previous_attempt_config.model_dump()
                current = config.model_dump()
                changed = [name for name in current if current[name] != previous.get(name)]
                if changed:
                    log.metadata['configuration_changed'] = True
                    log.write('configuration_change', {'round': owner.state.get('round', owner.state.get('step', 0)),
                        'phase': phase, 'reason': 'recovery_retry', 'attempt': attempt,
                        'changed_fields': changed,
                        'before': previous_attempt_config.model_dump(exclude={'api_key', 'harness_api_key'}),
                        'after': config.model_dump(exclude={'api_key', 'harness_api_key'})})
                    if phase == 'agent_inference' and log.metadata.get('kind') == 'agent':
                        owner.state.update({name: getattr(config, name) for name in ('provider', 'model', 'harness')
                                            if hasattr(config, name)})
                previous_attempt_config = config.model_copy(deep=True)
            token = RECOVERY_CONTEXT.set({'attempt':attempt, 'recovery_id':recovery_id})
            try:
                result = await operation(feedback, config)
                self._check(owner, observation, run_id)
                if recovery_id:
                    self.view.update(status='replanning' if phase == 'execution' else 'recovered', can_resume=False,
                        message='诊断完成，正在依据停止后的新观察重新规划；尚未确认动作恢复。' if phase == 'execution' else '当前阶段已恢复，实验继续执行。')
                    owner.state['recovery'] = self.snapshot()
                    if phase == 'execution': owner._pending_execution_recovery = self.snapshot()
                    log.write('recovery_replan' if phase == 'execution' else 'recovery_complete', self.view)
                return result
            except asyncio.CancelledError:
                if recovery_id and self.view:
                    self.view.update(status='stopped', can_resume=False, message='实验已停止，不再重试或执行迟到输出。')
                raise
            except Exception as exc:
                self._check(owner, observation, run_id)
                if not self.repair.config.auto_analyze:
                    if (not schema_retried and phase in _SCHEMA_SELF_CORRECTION_PHASES
                            and isinstance(exc, (ValidationError, json.JSONDecodeError))):
                        schema_retried = True
                        attempt += 1
                        feedback = _schema_correction_feedback(exc, (*self.secrets(), *getattr(log, 'secrets', ())))
                        log.write('schema_self_correction_retry', {
                            'round': owner.state.get('round', owner.state.get('step', 0)),
                            'phase': phase, 'attempt': attempt, 'error': feedback[:800],
                        })
                        continue
                    skipped = {'failure_id':uuid4().hex, 'owner':log.metadata.get('kind'),
                        'source_run_id':run_id, 'round':owner.state.get('round', owner.state.get('step', 0)),
                        'phase':phase, 'status':'skipped', 'reason':'auto_analyze_disabled',
                        'attempts_used':owner.state.get('recovery_attempts', 0),
                        'max_attempts':self.repair.config.max_recovery_attempts, 'can_resume':False,
                        'message':'未启动故障修复：自动分析已关闭。请在“模型故障修复 Agent → 配置、诊断与恢复”中开启自动分析并保存；仅勾选自动重试不会触发诊断。'}
                    owner.state['recovery'] = deepcopy(skipped)
                    if self.current is None: self.view = skipped
                    log.write('recovery_skipped', skipped)
                    raise
                if not scope['locked']:
                    await self._mutex.acquire()
                    scope['locked'] = True
                    self._check(owner, observation, run_id)
                used = owner.state.get('recovery_attempts', 0)
                budget = owner.state.setdefault('recovery_budget', self.repair.config.max_recovery_attempts)
                if used >= budget:
                    if self.view:
                        self.view.update(status='exhausted', can_resume=False, message='本次实验恢复预算已耗尽。')
                    log.write('recovery_exhausted', {'phase':phase,'attempts_used':used,'max_attempts':budget})
                    detail=redact(str(getattr(exc,'detail',exc)) or type(exc).__name__,(*self.secrets(),*log.secrets))
                    raise RuntimeError(f'本次实验恢复预算已耗尽（{used}/{budget}）；最后错误：{detail}') from exc
                if self.current is not None and self.current['owner'] is not owner:
                    raise RuntimeError('另一个修复任务仍占用恢复流程。') from exc
                await owner.worker.execute({'action':'pause','value':True})
                self._check(owner, observation, run_id)
                recovery_id = uuid4().hex
                used += 1
                owner.state['recovery_attempts'] = used
                secrets = (*self.secrets(), *log.secrets)
                message = redact(str(getattr(exc,'detail',exc)) or type(exc).__name__, secrets)[:6000]
                round_number = owner.state.get('round', owner.state.get('step', 0))
                self.view = {'failure_id':recovery_id, 'owner':log.metadata.get('kind'), 'source_run_id':run_id,
                    'round':round_number, 'phase':phase, 'status':'diagnosing', 'attempts_used':used,
                    'max_attempts':budget, 'can_resume':False, 'message':'当前轮次已暂停，正在诊断：'+message}
                self.current = {'id':recovery_id,'owner':owner,'task':asyncio.current_task(),
                                'observation':observation,'run_id':run_id,
                                'resume':asyncio.Event()}
                live_before = getattr(owner,'config',None)
                if live_before is None and hasattr(owner,'configs') and config is not None:
                    live_before = owner.configs.get(getattr(config,'kind',None))
                live_before = self._config_fingerprint(live_before)
                RECOVERY_CONTEXT.set({'attempt':attempt+1,'recovery_id':recovery_id,'recovery_stage':'diagnosis'})
                owner.state.update(status='repairing',message=self.view['message'],recovery=self.snapshot())
                log.metadata['recovery_assisted'] = True
                log.write('recoverable_error', {**self.view,'error':message,'attempt':attempt,
                    'observation_time':observation['time'],'action_submitted':phase == 'execution'})
                plan = None
                try:
                    try:
                        async with self.repair.lock:
                            await self.repair.start(RepairStart(source_run_id=run_id, description=
                                ('Physical execution failed. The old motion has been stopped; it may have partially executed. '
                                 'A fresh synchronized observation was captured after stopping. Retry means REPLAN from that new state, '
                                 'never replay the old command. Do not change execution budgets or claim recovery before a new action succeeds. '
                                 if phase == 'execution' else 'Live experiment paused before submitting an action. ')+
                                f'Failure phase: {phase}. '
                                f'Round: {round_number}. Authorized remaining recovery attempts: {budget-used+1}. '
                                'Return a structured recovery plan. This is a new inference, not a replay of a motion. '
                                'Original error: '+message),
                                secrets=secrets, parent_log=log)
                        try: await self.repair.task
                        except asyncio.CancelledError:
                            if asyncio.current_task().cancelling(): raise
                        proposal = self.repair.state.get('proposal') or {}
                        plan = proposal.get('recovery')
                        if proposal.get('edits'):
                            plan = None
                            notice = '已提出源码候选；请先停止实验，验证并应用修复、重启后端。当前适配器尚未更新，未自动重试。'
                        elif plan and plan.get('action') == 'retry':
                            config, changes = self._settings(config, plan,
                                target_id=(owner.state.get('router_choice') or {}).get('target_id'))
                            notice = '诊断已给出恢复方案：'+plan.get('instruction','')
                            if changes: notice += ' 本次参数修正：'+json.dumps(changes,ensure_ascii=False)
                            log.write('recovery_plan',{'failure_id':recovery_id,'instruction':plan.get('instruction'),
                                'settings_delta':changes,'effective_settings':config.model_dump(exclude={'api_key', 'harness_api_key'}) if config else None})
                        else:
                            notice = '诊断未给出可自动执行的恢复方案。请查看建议、修正配置后手动重试，或停止实验。'
                    except asyncio.CancelledError: raise
                    except Exception as repair_error:
                        plan = None
                        notice = '修复分析失败：'+redact(str(repair_error) or type(repair_error).__name__,secrets)
                        log.write('recovery_diagnosis_error',{'failure_id':recovery_id,'message':notice})
                    self._check(owner, observation, run_id)
                    if not plan or plan.get('action') != 'retry' or not self.repair.config.auto_recover:
                        has_edits = bool((self.repair.state.get('proposal') or {}).get('edits'))
                        self.view.update(status='waiting',can_resume=not has_edits,message=notice)
                        owner.state.update(status='repair_paused',message=notice,recovery=self.snapshot())
                        log.write('recovery_wait',self.view)
                        await self.current['resume'].wait()
                        # Explicit configuration changes made by the user while
                        # paused affect standalone controllers, not immutable recipes.
                        live = getattr(owner,'config',None)
                        if live is None and hasattr(owner,'configs') and config is not None:
                            live = owner.configs.get(getattr(config,'kind',None))
                        if live is not None and self._config_fingerprint(live) != live_before:
                            resolve_model_config = getattr(owner, 'runtime_model_config', None)
                            config = resolve_model_config(live) if resolve_model_config else live.model_copy(deep=True)
                            for name in ('api_key', 'harness_api_key'):
                                secret = getattr(config, name, None)
                                key = secret.get_secret_value() if secret is not None else ''
                                if key and key not in log.secrets: log.secrets.append(key)
                            router = getattr(config, 'router', None)
                            if router is not None:
                                for target in getattr(router, 'targets', ()):
                                    secret = getattr(target, 'api_key', None)
                                    key = secret.get_secret_value() if secret is not None else ''
                                    if key and key not in log.secrets: log.secrets.append(key)
                            for tool in getattr(config, 'autonomy_tools', ()):
                                secret = getattr(tool, 'api_key', None)
                                key = secret.get_secret_value() if secret is not None else ''
                                if key and key not in log.secrets: log.secrets.append(key)
                        log.write('recovery_manual_settings',config.model_dump(exclude={'api_key', 'harness_api_key'}) if config else {})
                    self._check(owner, observation, run_id)
                    if self.repair.state.get('restart_required'): raise RuntimeError('源码变更尚未重启生效，未重试旧适配器。')
                    feedback = (('Previous physical action failed and may have partially executed. It has been stopped. '
                        'Use the NEW observation to replan; never replay the previous motion blindly. Error: '
                        if phase == 'execution' else 'Previous attempt failed before action submission: ')+message+
                        '\nCorrection: '+((plan or {}).get('instruction') or 'Return a valid result matching the exact provided schema; do not repeat an invalid or empty output.'))
                    attempt += 1
                    owner._recovery_configs[phase] = config
                    self.view.update(status='retrying',can_resume=False,message='正在重试当前轮次的失败阶段，不重复提交旧动作。')
                    owner.state.update(status='retrying',message=self.view['message'],recovery=self.snapshot())
                    log.write('recovery_retry',{**self.view,'attempt':attempt})
                finally:
                    if asyncio.current_task().cancelling():
                        self.view.update(status='stopped',can_resume=False,message='实验已停止，故障恢复已取消。')
            finally: RECOVERY_CONTEXT.reset(token)
