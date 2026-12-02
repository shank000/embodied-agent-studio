"""One trace per actual provider invocation, including failed and cancelled calls."""
import asyncio
from contextvars import ContextVar
from datetime import datetime, timezone
from functools import wraps
import json
import math
import time
from urllib.parse import urlsplit
from uuid import uuid4

CURRENT_CALL = ContextVar('robot_inference_call', default=None)
RECOVERY_CONTEXT = ContextVar('robot_recovery_attempt', default=None)


def routing_request_context():
    """Correlation only; never send evaluation truth or credentials to a gateway."""
    record = CURRENT_CALL.get()
    if record is None: return {}
    return {'schema_version': 'robot-routing-trace-v1', 'trace_id': record.get('trace_id'),
            'decision_id': record.get('decision_id'), 'request_id': record['call_id'],
            'parent_call_id': record.get('parent_call_id')}


def normalize_routing(value):
    """Accept explicit gateway metadata, not confidence prose or arbitrary payloads."""
    value = value if isinstance(value, dict) else {}
    result = {'availability': 'returned' if value and value.get('availability') != 'unavailable' else 'unavailable'}
    for key in ('resolved_provider', 'resolved_model', 'router_policy_version', 'selected_capability',
                'reason_code', 'billing_source', 'usage_completeness'):
        item = value.get(key)
        result[key] = item[:500] if isinstance(item, str) and item.strip() else None
    probability = value.get('selection_probability')
    result['selection_probability'] = probability if (isinstance(probability, (int, float))
        and not isinstance(probability, bool) and math.isfinite(probability) and 0 <= probability <= 1) else None
    return result


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def usage_tokens(usage):
    usage = usage if isinstance(usage, dict) else {}
    def number(*names):
        for name in names:
            value = usage.get(name)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0: return value
        return None
    input_tokens = number('input_tokens', 'prompt_tokens')
    output_tokens = number('output_tokens', 'completion_tokens')
    reasoning_tokens = number('reasoning_tokens', 'reasoning_output_tokens')
    for name in ('output_tokens_details', 'completion_tokens_details'):
        if reasoning_tokens is None:
            details = usage.get(name)
            value = details.get('reasoning_tokens') if isinstance(details, dict) else None
            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0: reasoning_tokens = value
    total = number('total_tokens')
    if total is None and input_tokens is not None and output_tokens is not None: total = input_tokens + output_tokens
    return {'input_tokens': input_tokens, 'output_tokens': output_tokens,
            'reasoning_tokens': reasoning_tokens, 'total_tokens': total}


def reasoning_text(value):
    """Expose only summaries the provider or the trusted CLI marks as public."""
    from .provider_output import public_response_fields
    if not isinstance(value, dict):
        value = {}
    cli = value.get('public_reasoning_summary')
    if (isinstance(cli, dict) and cli.get('source') == 'codex_cli_public_summary'
            and isinstance(cli.get('text'), str) and cli['text'].strip()):
        return {'availability': 'returned', 'text': cli['text'][:128 * 1024], 'source': cli['source']}
    body = value.get('response') if isinstance(value.get('response'), dict) else value
    _, summary, _ = public_response_fields(body)
    # Older direct Responses captures stored typed summary parts separately.
    legacy = body.get('reasoning')
    if not summary and isinstance(legacy, list):
        items = [{'type': 'reasoning', 'summary': item['summary']} for item in legacy
                 if isinstance(item, dict) and isinstance(item.get('summary'), list)]
        _, summary, _ = public_response_fields({'output': items})
    return {'availability': 'returned' if summary else 'unavailable',
            'text': summary[:128 * 1024] if summary else None,
            'source': 'provider_public_summary' if summary else None}


def response_text(data):
    from .provider_output import public_response_fields
    if not isinstance(data, dict):
        return data if isinstance(data, str) else None
    for key in ('content', 'text', 'summary'):
        value = data.get(key)
        if isinstance(value, str) and value:
            return value
        if isinstance(value, list) and value and all(isinstance(item, str) for item in value):
            return '\n'.join(value)
    if isinstance(data.get('response'), dict):
        return response_text(data['response'])
    text, _, _ = public_response_fields(data)
    if text:
        return text
    choices = data.get('choices')
    if isinstance(choices, list):
        values = [choice['content'] for choice in choices if isinstance(choice, dict)
                  and isinstance(choice.get('content'), str) and choice['content']]
        if values:
            return '\n'.join(values)
    for key in ('output', 'actions', 'answers'):
        value = data.get(key)
        if value and (key != 'output' or isinstance(value, (str, dict))):
            return value if isinstance(value, str) else json.dumps(model_output_evidence(value), ensure_ascii=False)
    return None


def model_output_evidence(value):
    """Keep private thinking payloads out of archived model-output events."""
    if isinstance(value, list):
        return [model_output_evidence(item) for item in value
                if not (isinstance(item, dict) and item.get('type') in
                        ('thinking', 'redacted_thinking', 'reasoning_text'))]
    if not isinstance(value, dict):
        return value
    if value.get('type') in ('thinking', 'redacted_thinking', 'reasoning_text'):
        return {}
    if value.get('type') == 'reasoning':
        parts = value.get('summary')
        return {'type': 'reasoning', 'summary': [
            {'type': 'summary_text', 'text': part['text']} for part in parts
            if isinstance(part, dict) and part.get('type') == 'summary_text'
            and isinstance(part.get('text'), str)] if isinstance(parts, list) else []}
    public = {key: model_output_evidence(item) for key, item in value.items()
              if key not in ('reasoning', 'thinking', 'reasoning_content', 'returned_reasoning',
                             'encrypted_content', 'signature')}
    legacy = value.get('reasoning')
    if isinstance(legacy, list):
        explicit = [model_output_evidence({'type': 'reasoning', 'summary': item['summary']})
                    for item in legacy if isinstance(item, dict) and isinstance(item.get('summary'), list)]
        if explicit:
            public['reasoning'] = explicit
    return public


def note_response(data):
    record = CURRENT_CALL.get()
    if record is None or not isinstance(data, dict): return
    record['response_returned'] = True
    record['public_text'] = response_text(data)
    record['reasoning'] = reasoning_text(data)
    response = data.get('response') if isinstance(data.get('response'), dict) else data
    usage = data.get('usage') if data.get('usage') is not None else response.get('usage')
    if isinstance(usage, dict): record['usage'] = usage
    for field in ('cli_num_turns', 'cli_model_usage', 'cli_total_cost_usd', 'dsh_assistant_messages', 'model_usage_models'):
        if data.get(field) is not None: record[field] = data[field]
    if response.get('model'): record['model'] = response['model']
    metadata = response.get('metadata') if isinstance(response.get('metadata'), dict) else {}
    routing = data.get('routing', response.get('routing', metadata.get('routing')))
    if isinstance(routing, dict):
        record['routing'] = normalize_routing(routing)
        if record['routing']['resolved_model']: record['model'] = record['routing']['resolved_model']
    billing = data.get('billing', response.get('billing', metadata.get('billing')))
    if isinstance(billing, dict):
        scope = billing.get('scope')
        record['billing_scope'] = scope if scope in ('self', 'inclusive', 'included') else 'unknown'


def effective_reasoning(settings):
    provider = settings.get('provider')
    if settings.get('harness') in ('claude_code', 'dsh'):
        if (settings.get('harness') == 'dsh' and provider == 'compatible'
                and urlsplit(settings.get('base_url', '')).hostname == 'api.deepseek.com'
                and settings.get('deepseek_thinking') == 'disabled'): return 'off'
        return settings.get('reasoning') or 'provider_default'
    if provider == 'anthropic' and not settings.get('reasoning_native'): return 'not_requested'
    if provider == 'compatible':
        deepseek = urlsplit(settings.get('base_url', '')).hostname == 'api.deepseek.com'
        if not deepseek and not settings.get('reasoning_native'): return 'provider_default'
        if deepseek and settings.get('deepseek_thinking') == 'disabled': return 'off'
    return settings.get('reasoning') or 'provider_default'


def track_inference(phase):
    def decorate(function):
        @wraps(function)
        async def traced(config, *args, **kwargs):
            from .runlog import CURRENT_LOG
            from .pricing import catalog, needs_service_quote, quote_for_call, record_pending_price
            from .costing import calculate_call_cost
            from .model_router import CURRENT_ROUTE
            log = CURRENT_LOG.get()
            if log is None: return await function(config, *args, **kwargs)
            settings = config.model_dump(exclude={'api_key', 'harness_api_key'}) if hasattr(config, 'model_dump') else {
                key: value for key, value in dict(config).items() if key not in ('api_key', 'harness_api_key')}
            route = CURRENT_ROUTE.get()
            key = config.get('api_key') if isinstance(config,dict) else getattr(config,'api_key',None)
            price_settings = {**settings, 'api_key':key}
            configured_price = route.get('quote') if route else None
            pricing = configured_price or await quote_for_call(price_settings)
            effort = effective_reasoning(settings)
            current_phase = 'repair_diagnosis' if kwargs.get('schema_name') == 'workbench_repair' else 'planning' if getattr(kwargs.get('response_type'), '__name__', '') == 'PlannerOutput' else phase
            if kwargs.get('schema_name') in ('harnesspai_edit', 'harnesspai_diagnosis', 'harnesspai_memory'):
                current_phase = kwargs['schema_name']
            parent = CURRENT_CALL.get()
            record = {'call_id': uuid4().hex, 'round': log.current_round, 'phase': current_phase,
                      'trace_schema_version': 'robot-routing-trace-v1', 'trace_id': log.id,
                      'decision_id': f'{log.id}:round:{log.current_round}',
                      'parent_call_id': parent['call_id'] if parent and parent.get('trace_id') == log.id else None,
                      'routing': normalize_routing(None), 'billing_scope': 'self',
                      'provider': settings.get('provider', settings.get('kind')), 'model': settings.get('model'),
                      'harness': settings.get('harness'), 'harness_url': settings.get('harness_url') or None,
                      'requested_model': settings.get('model'),
                      'reasoning_effort': effort, 'configured_reasoning': settings.get('reasoning'), 'started_at': utc_now(),
                      'status': 'running', 'public_text': None, 'response_returned': False, 'usage': None,
                      'pricing': pricing,
                      'reasoning': {'availability': 'unavailable', 'text': None, 'source': None}, 'error': None}
            if phase == 'routing_decision':
                record.update(request_kind='auxiliary_routing_decision', usage_scope='request')
            if RECOVERY_CONTEXT.get(): record.update(RECOVERY_CONTEXT.get())
            if route: record['probability_router'] = dict(route['choice'])
            started = time.monotonic()
            token = CURRENT_CALL.set(record)
            log.begin_inference(record, started)
            try:
                result = await function(config, *args, **kwargs)
                record['status'] = 'complete'
                return result
            except BaseException as exc:
                record['status'] = 'cancelled' if isinstance(exc, asyncio.CancelledError) else 'error'
                record['error'] = str(getattr(exc, 'detail', exc)) or type(exc).__name__
                if isinstance(getattr(exc, 'usage', None), dict): record['usage'] = exc.usage
                body = getattr(exc, 'body', None)
                if isinstance(body, dict) and not record['response_returned']: note_response(body)
                raise
            finally:
                record.update(inference_s=time.monotonic() - started, ended_at=utc_now())
                try:
                    record.update(usage_tokens(record['usage']))
                    if record.get('model') and (record['model'] != settings.get('model') or needs_service_quote(pricing)):
                        price_settings = {**price_settings, 'model':record['model']}
                        if record['model'] != settings.get('model'):
                            price_settings.pop('price', None)
                        pricing = catalog.quote(price_settings)
                        record['pricing'] = pricing
                    record['cost'] = calculate_call_cost(record, pricing)
                    log.end_inference(record)
                    record_pending_price(log, price_settings, record, pricing)
                finally: CURRENT_CALL.reset(token)
        return traced
    return decorate


async def enter_recorded_run(task, state):
    """Enter the run's logging/finally scope before acknowledging its start."""
    await asyncio.sleep(0)
    if task.done():
        try: task.result()
        except asyncio.CancelledError:
            state.update(active=False, status='stopped', message='实验启动已取消。')
            raise
        except Exception as exc:
            state.update(active=False, status='error', message=str(exc) or type(exc).__name__)
            raise


def controller_timing(state, log=None):
    if log is not None and state.get('run_id') == log.id:
        return {**state, **log.timing_snapshot()}
    return {**state, 'started_at': state.get('started_at'), 'elapsed_s': 0.,
            'timing': {'elapsed_wall_s': 0., 'inference_elapsed_s': 0., 'current_inference_s': 0., 'active_calls': 0}}


def batch_timing(state, log, children):
    result = controller_timing(state, log)
    # A reusable controller may still expose the previous trial during start().
    # Callers bind only a newly created task/run to its row; never infer ownership
    # merely from the presence of a running row or an active controller.
    bound = {row['run_id']: row for row in state.get('rows', []) if row.get('run_id')}
    pending = {child['run_id']: child for child in children if child.get('run_id') in bound}
    timing = result['timing']
    for run_id, row in bound.items():
        child_timing = pending.get(run_id, {}).get('timing', {})
        metrics = row.get('metrics') or {}
        inference_s = metrics.get('inference_s')
        inference_calls = metrics.get('inference_count')
        # Keep the finished child's clock during the short interval before its
        # parent copies the final metrics into the row.
        timing['inference_elapsed_s'] += inference_s if inference_s is not None else child_timing.get('inference_elapsed_s', 0.)
        timing['inference_calls'] = timing.get('inference_calls', 0) + (inference_calls
            if inference_calls is not None else child_timing.get('inference_calls', 0))
        timing['current_inference_s'] = max(timing['current_inference_s'], child_timing.get('current_inference_s', 0.))
        timing['active_calls'] += child_timing.get('active_calls', 0)
    return result
