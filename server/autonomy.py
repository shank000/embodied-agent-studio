"""One native harness session, with robot tools and environment-owned outcomes."""
import asyncio
import math
import time
from functools import partial
from uuid import uuid4

from .autonomy_mcp import robot_endpoint
from .autonomy_tools import RobotToolSession
from .costing import calculate_call_cost
from .pricing import quote_for_call
from .task_verification import environment_stop
from .telemetry import effective_reasoning, normalize_routing, reasoning_text, usage_tokens, utc_now
from .uni_libero_profile import UNI_HARNESSES


PROMPT = '''You are the robot task harness inside EmbodiWorks. Complete the user's compound task through the robot MCP tools.
First observe; inspect all returned camera images, robot state, available actions and tool descriptions. Record a concise public plan with update_plan; revise it as feedback requires.
You may directly execute valid native actions, call perception/decision tools that are actually declared in this session, and call the configured VLA/WAM policy for a bounded action chunk. Choose tools based on the task; a policy service is not a guarantee of success.
Use only the tools declared in this session. Do not list MCP resources, inspect skill files, or look for shell, filesystem, network, app, plugin or additional MCP servers; those capabilities are unavailable.
Every action and model-tool request must use the latest observation_id. Re-observe after stale-observation errors. Tool errors are feedback: diagnose and change your plan instead of repeating identical failed actions indefinitely.
Use sequential robot tool calls. Do not use host shell, files, internet, subagents, personal plugins or interactive user questions. These are not robot capabilities.
Do not infer success from your own prose or another model. verify_task checks the trusted environment; if rejected, continue trying within the budgets. finish ends the session; rejected verification is recorded as unverified. A final text answer does not complete the physical task.
Only public camera/robot feedback is available. Do not request privileged object coordinates or modify the evaluator. The workbench controls physical execution and may stop on environment success/failure, tool interaction count, simulation/step budget or session wall-time limit.
User task:
'''


def public_event(value):
    """Retain readable CLI events without duplicating camera payloads or keys."""
    if isinstance(value, dict):
        if value.get('type') in ('image', 'input_image'):
            return {'type': 'image', 'recorded_in': 'observations/'}
        return {key: public_event(item) for key, item in value.items()
                if key not in ('image_base64', 'data_base64', 'encrypted_content', 'signature')}
    if isinstance(value, list): return [public_event(item) for item in value]
    if isinstance(value, str) and value.startswith('data:image/'): return '[image in observation archive]'
    return value


class SessionTelemetry:
    def __init__(self, owner, config, log, pricing):
        self.owner, self.config, self.log, self.pricing = owner, config, log, pricing
        self.pending = {}
        self.completed = set()
        self.outputs = 0
        self.aggregate_id = 'harness:' + uuid4().hex
        self.aggregate_output = {}
        self.qwen = config.harness == 'qwen_code'
        self.routed_qwen = self.qwen and config.router.enabled
        self.qwen_usage = (dict.fromkeys(('input_tokens', 'output_tokens', 'total_tokens'), 0)
                           if self.qwen and not self.routed_qwen else None)
        self.qwen_requests = 0
        self.qwen_unmetered = 0
        self.qwen_incomplete = []
        self.qwen_request_anchors = {}
        self.qwen_closed = False
        # Gateways and per-request CLI output already account for individual
        # calls. An extra session total would double-count the same usage.
        self.session_aggregate = config.harness not in ('dsh', 'strands', 'qwen_code', *UNI_HARNESSES)
        if self.session_aggregate: self.start(self.aggregate_id, aggregate=True)

    def start(self, call_id, aggregate=False):
        if call_id in self.pending or call_id in self.completed: return
        number, started = self.qwen_request_anchors.pop(call_id, (self.log.current_round, utc_now()))
        record = {'call_id': call_id, 'phase': 'agent_inference', 'round': number,
            'trace_schema_version': 'robot-routing-trace-v1', 'trace_id': self.log.id,
            'decision_id': f'{self.log.id}:round:{number}', 'parent_call_id': None,
            'provider': self.config.provider, 'harness': self.config.harness, 'harness_mode': 'autonomous',
            'requested_model': self.config.model, 'model': self.config.model,
            'reasoning_effort': effective_reasoning(self.config.model_dump()),
            'routing': normalize_routing(None), 'billing_scope': 'self',
            'usage_scope': 'harness_session' if aggregate else 'request',
            'status': 'running', 'started_at': started, 'usage': None,
            'pricing': self.pricing, 'public_text': None, 'response_returned': False,
            'reasoning': {'availability': 'unavailable', 'text': None, 'source': None}}
        self.pending[call_id] = record
        # A CLI session includes tools and physics. Never time it as inference.
        self.log.begin_inference(record, None if aggregate or self.qwen_usage is not None else time.monotonic())

    def end(self, call_id, event, status='complete'):
        if call_id in self.completed: return
        aggregate = call_id == self.aggregate_id
        self.start(call_id, aggregate=aggregate)
        record = self.pending.pop(call_id)
        elapsed = event.get('cli_api_duration_s') if aggregate else event.get('inference_s')
        elapsed = elapsed if isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool) and math.isfinite(elapsed) and elapsed >= 0 else None
        if event.get('status') == 'error': status = 'error'
        if self.qwen_usage is None:
            reasoning = reasoning_text(event)
        else:
            # A Qwen adapter may use this normalized field after verifying an
            # explicit public-summary contract. No private reasoning fallback.
            summary = event.get('public_reasoning_summary')
            if (isinstance(summary, dict) and summary.get('source') == 'qwen_cli_public_summary'
                    and isinstance(summary.get('text'), str) and summary['text'].strip()):
                reasoning = {'availability': 'returned', 'text': summary['text'], 'source': summary['source']}
            else:
                reasoning = {'availability': 'unavailable', 'text': None, 'source': None}
        record.update(status=status, ended_at=utc_now(), inference_s=elapsed,
                      timing_basis='cli_reported_api_duration' if aggregate and elapsed is not None else
                                   'cli_model_step' if elapsed is not None else 'not_reported',
                      usage=event.get('usage'), public_text=event.get('content'),
                      response_returned=event.get('type') in ('model_output', 'model_usage'),
                      reasoning=reasoning,
                      error=event.get('error'))
        for key in ('model', 'cli_model_usage', 'cli_num_turns', 'cli_total_cost_usd'):
            if event.get(key) is not None: record[key] = event[key]
        if self.qwen_usage is not None and not aggregate:
            record.update(usage_source='qwen_cli_request', protocol='chat_completions',
                          upstream_protocol='chat_completions')
            if isinstance(event.get('public_tool_calls'), list):
                record['public_tool_calls'] = event['public_tool_calls']
        record.update(usage_tokens(record['usage']))
        if record['model'] != self.config.model:
            from .pricing import catalog
            record['pricing'] = catalog.quote({**self.config.model_dump(exclude={'price'}), 'model': record['model']})
        record['cost'] = calculate_call_cost(record, record['pricing'])
        if aggregate and self.qwen_usage is not None:
            record['cost']['call_count_incomplete'] = True
            if self.qwen_requests:
                # This aggregate is only a missing-coverage marker. It has
                # neither its own model request nor a second bill.
                record['cost'].update(total_calls=0, billable_calls=0, reference_calls=0,
                                      local_calls=0, has_reference=False, evidence_type='unknown',
                                      warnings=['Qwen Code 会话未返回可与逐请求核对的完整用量，已记录请求的估算金额保留。'])
        self.log.end_inference(record)
        self.completed.add(call_id)

    def event(self, event):
        # For uni the gateway has the real provider contract. The CLI can echo
        # converted planning metadata without distinguishing it from a summary.
        if self.config.harness in UNI_HARNESSES:
            if event.get('type') == 'reasoning':
                return
            event = {key: value for key, value in event.items() if key != 'public_reasoning_summary'}
        if event.get('type') in ('thinking', 'thinking_delta'):
            return
        if event.get('type') == 'model_output':
            event = {key: value for key, value in event.items()
                     if key not in ('reasoning', 'reasoning_content', 'returned_reasoning', 'thinking')}
        if self.qwen:
            if self.routed_qwen and event.get('type') in ('qwen_request_start', 'model_start', 'model_usage', 'model_output'):
                # The gateway logs the original request, chosen model, public
                # response and bill. Keep CLI public text/tools as separate events.
                return
            if event.get('type') in ('reasoning', 'thinking', 'thinking_delta'):
                return
            event = {key: value for key, value in event.items()
                     if key not in ('reasoning', 'reasoning_content', 'returned_reasoning', 'thinking')}
            summary = event.pop('public_reasoning_summary', None)
            if (isinstance(summary, dict) and summary.get('source') == 'qwen_cli_public_summary'
                    and isinstance(summary.get('text'), str) and summary['text'].strip()):
                event['public_reasoning_summary'] = {'text': summary['text'], 'source': summary['source']}
        event = self.log.clean(public_event(event))
        self.log.write('harness_event', {'round': self.log.current_round, **event})
        activity = self.owner.state.setdefault('harness_events', [])
        activity.append({'at': utc_now(), **event})
        del activity[:-50]
        kind = event.get('type')
        if kind == 'qwen_request_start' and self.qwen_usage is not None:
            self.qwen_request_anchors.setdefault(event['call_id'], (self.log.current_round, utc_now()))
        elif kind == 'model_start':
            self.start(event['call_id'])
            if self.owner.state.get('status') not in ('verified','unverified','failed','blocked','limit','error','stopped'):
                self.owner.state.update(status='thinking', message='Harness 正在结合工具反馈规划下一步。')
        elif kind == 'model_output':
            self.outputs += 1
            if self.qwen_usage is not None and event.get('usage_scope') == 'request':
                if event.get('status') == 'incomplete':
                    self.qwen_incomplete.append(event)
                else:
                    self._record_qwen_request(event)
            elif self.config.harness in ('dsh', 'strands'):
                self.end(event['call_id'], event)
            else:
                self.aggregate_output = event
        elif kind == 'model_usage' and self.qwen_usage is not None:
            self._record_qwen_request(event)
        elif kind == 'session_end' and self.session_aggregate:
            status = {'completed':'complete', 'stopped':'cancelled'}.get(event.get('status'), 'error')
            if status == 'complete' and self.aggregate_output.get('status') == 'incomplete': status = 'error'
            self.end(self.aggregate_id, {**self.aggregate_output,
                'error': str(event.get('reason') or 'CLI 会话未完整结束。') if status != 'complete' else None}, status)
        elif kind == 'session_end' and self.qwen_usage is not None:
            status = {'completed':'complete', 'stopped':'cancelled'}.get(event.get('status'), 'error')
            self._close_qwen_usage(status, event.get('reason'))

    def _record_qwen_request(self, event, status='complete'):
        call_id = event['call_id']
        if call_id in self.completed:
            return
        self.end(call_id, event, status)
        self.qwen_requests += 1
        usage = event.get('usage')
        if isinstance(usage, dict):
            for key in self.qwen_usage:
                self.qwen_usage[key] += usage[key]
        else:
            self.qwen_unmetered += 1

    def _close_qwen_usage(self, status, reason):
        if self.qwen_closed:
            return
        self.qwen_closed = True
        for request in self.qwen_incomplete:
            self._record_qwen_request({**request, 'error': reason or 'Qwen Code 请求未完整结束。'},
                                      'cancelled' if status == 'cancelled' else 'error')
        self.qwen_incomplete.clear()
        self.qwen_request_anchors.clear()
        output = self.aggregate_output
        if self.qwen_requests:
            total = output.get('usage')
            matches = status == 'complete' and not self.qwen_unmetered and isinstance(total, dict) and all(
                type(total.get(key)) is int and total[key] == value for key, value in self.qwen_usage.items())
            if matches:
                return
            output = {'cli_num_turns': output.get('cli_num_turns')}
        self.end(self.aggregate_id, {**output, 'error': reason}, status)

    def close(self, status, error=None):
        if self.qwen_usage is not None:
            self._close_qwen_usage(status, error)
        for call_id in list(self.pending):
            output = self.aggregate_output if call_id == self.aggregate_id else {}
            final_status = 'error' if status == 'complete' and output.get('status') == 'incomplete' else status
            self.end(call_id, {**output, 'error': error or ('会话停止前未返回完整用量。' if final_status != 'complete' else None)}, final_status)
        if self.session_aggregate and not self.outputs and not self.completed:
            self.end(self.aggregate_id, {'error': error or 'CLI 未返回请求级用量。'}, status)


async def run_autonomous(owner, config, log, initial_state, policy_config=None, *, router=None):
    # The official harness exposes the environment's native ending, never the
    # evaluator's successful verdict as a reason to stop a still-running task.
    if config.harness in UNI_HARNESSES:
        owner.state['evaluator_stop'] = False
    # CLI startup and its first planning request are inference, not simulation.
    await owner.worker.execute({'action': 'pause', 'value': True})
    with owner.worker.lock: current = owner.worker.snapshot.copy()
    terminal = environment_stop(current, evaluator_stop=owner.state.get('evaluator_stop', True))
    if terminal:
        owner.state.update(terminal)
        return
    session = RobotToolSession(owner, config, log, initial_state, policy_config)
    routed_qwen = config.harness == 'qwen_code' and config.router.enabled
    pricing = None if routed_qwen else await quote_for_call(config.model_dump(exclude={'api_key', 'harness_api_key'}))
    trace = SessionTelemetry(owner, config, log, pricing)
    owner.state.update(status='thinking', message='正在启动自主 Harness 与机器人工具会话。', harness_events=[])
    started = time.monotonic()
    status, error = 'complete', None
    cancellation_reason = 'task_cancelled'
    tasks = []
    try:
        if config.harness == 'kimi_code':
            from .kimi_code_harness import KIMI_ROBOT_TOOLS
            endpoint = robot_endpoint(session, tool_names=KIMI_ROBOT_TOOLS)
        elif config.harness == 'qwen_code':
            from .qwen_code_harness import QWEN_ROBOT_TOOLS
            endpoint = robot_endpoint(session, tool_names=QWEN_ROBOT_TOOLS)
        else:
            endpoint = robot_endpoint(session)
        async with endpoint as (url, token):
            log.secrets.append(token)
            if config.harness == 'dsh':
                from .autonomy_dsh import run_dsh_session as adapter
            elif config.harness == 'kimi_code':
                from .kimi_code_harness import run_kimi_session as adapter
            elif routed_qwen:
                from .qwen_code_harness import run_routed_qwen_session
                adapter = partial(run_routed_qwen_session, log=log, router=router)
            elif config.harness == 'qwen_code':
                from .qwen_code_harness import run_qwen_session as adapter
            elif config.harness in (*UNI_HARNESSES, 'strands'):
                from .autonomy_native import run_native_session
                adapter = partial(run_native_session, router=router) if router is not None else run_native_session
            else:
                from .autonomy_cli import run_claude_session, run_codex_session
                adapter = run_codex_session if config.harness == 'codex_cli' else run_claude_session
            prompt = PROMPT + owner.state['task'] + '\nBudgets: ' + str({
                'session_wall_s': config.autonomy_timeout_s, 'tool_interactions': config.max_rounds,
                'simulation_s': owner.state.get('max_sim_time_s'),
                'environment_steps': owner.state.get('max_environment_steps')})
            if config.harness in ('kimi_code', 'qwen_code'):
                prompt += '\nAvailable tools are observe, execute_action, update_plan, verify_task, and finish.'
            task = asyncio.create_task(adapter(config, prompt, url, token, trace.event))
            ending = asyncio.create_task(session.finished.wait())

            def environment_error(current):
                if not current.get('ready') or current.get('generation') != initial_state.get('generation'):
                    return current.get('error') or '仿真已断开或场景已改变，自主会话停止。'
                return None

            async def watch_environment():
                while True:
                    with owner.worker.lock: current = owner.worker.snapshot.copy()
                    if failure := environment_error(current):
                        return failure
                    await asyncio.sleep(.2)
            monitoring = asyncio.create_task(watch_environment())
            tasks = [task, ending, monitoring]
            done, _ = await asyncio.wait(tasks, timeout=config.autonomy_timeout_s, return_when=asyncio.FIRST_COMPLETED)
            if not done:
                owner.state.update(status='limit', message=f'已达到自主会话墙钟时限 {config.autonomy_timeout_s} 秒。')
                status = 'cancelled'
                log.write('session_cancel_requested', {'reason': 'episode_limit'})
            elif ending in done:
                # Tool code has already archived the terminal round and the true outcome.
                status = 'cancelled' if not task.done() else 'complete'
            elif monitoring in done:
                error = monitoring.result()
                status = 'error'
                owner.state.update(status=status, message=error)
            else:
                result = await task
                owner.state['harness_result'] = log.clean(public_event(result))
                with owner.worker.lock: current = owner.worker.snapshot.copy()
                # The planner can return before the next watchdog poll.
                if failure := environment_error(current):
                    status, error = 'error', failure
                    owner.state.update(status=status, message=error)
                else:
                    terminal = environment_stop(current, evaluator_stop=owner.state.get('evaluator_stop', True))
                    if terminal: owner.state.update(terminal)
                    else: owner.state.update(status='unverified', message='Harness 会话已结束，但环境未确认任务完成；请查看工具反馈与计划。')
            # Revoke tools before killing a CLI: queued or late model output cannot act.
            await session.close()
            for pending in tasks:
                if not pending.done(): pending.cancel('episode_limit' if not done else 'task_cancelled')
            await asyncio.gather(*tasks, return_exceptions=True)
    except BaseException as exc:
        if isinstance(exc, asyncio.CancelledError):
            cancellation_reason = (exc.args[0] if exc.args and exc.args[0] in
                                   ('user_cancel', 'episode_limit') else 'task_cancelled')
            log.write('session_cancel_requested', {'reason': cancellation_reason})
        status = 'cancelled' if isinstance(exc, asyncio.CancelledError) else 'error'
        error = str(getattr(exc, 'detail', exc)) or type(exc).__name__
        raise
    finally:
        try:
            await session.close()
        except Exception as exc:
            log.write('cleanup_error', {'phase': 'autonomous_tools', 'message': str(exc)})
        finally:
            for task in tasks:
                if not task.done(): task.cancel(cancellation_reason)
            if tasks: await asyncio.gather(*tasks, return_exceptions=True)
            trace.close(status, error)
            per_request = config.harness in ('dsh', 'strands', *UNI_HARNESSES)
            timing = {'harness_session_s': time.monotonic()-started, 'tool_wall_s': session.tool_time_s,
                      'usage_note': ('模型网关按实际路由目标记录每次请求的用量、费用和耗时。' if routed_qwen else
                                     'Qwen Code 返回的逐请求用量已记录，未返回逐请求耗时。' if config.harness == 'qwen_code' else
                                     '按原生模型事件记录逐请求用量与耗时；工具交互另行计时。' if per_request else
                                     'CLI 汇总用量不拆分到工具轮次；未返回的请求级耗时与用量保留未知。')}
            owner.state['harness_timing'] = timing
            log.write('harness_session_end', {'round': log.current_round, 'status': owner.state['status'], **timing})
