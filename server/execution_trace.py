"""Measured spans for the experiment inspector, without inferring concurrency."""
from collections import defaultdict
from datetime import datetime, timezone


def timestamp(value):
    try: return datetime.fromisoformat(value).timestamp()
    except (ValueError, TypeError): return None


def tool_interactions(events, default_round=None):
    """Keep individual calls and pair only an identified or unambiguous receipt."""
    interactions = []
    pending = defaultdict(list)
    ordinal = defaultdict(int)
    for event in events:
        kind = event.get('event')
        data = event.get('data')
        if kind not in ('tool_call', 'tool_result', 'tool_error') or not isinstance(data, dict):
            continue
        number = data.get('round', default_round)
        if not isinstance(number, int) or isinstance(number, bool):
            number = default_round
        name = data.get('name')
        if not isinstance(name, str) or not name:
            name = '工具名称未保存'
        group = (number, name)
        call_id = data.get('tool_call_id') or data.get('tool_use_id') or data.get('call_id')
        if kind != 'tool_call':
            matches = [(group, item) for item in pending[group]]
            if call_id:
                matches = [(other, item) for other, items in pending.items() if other[0] == number
                           for item in items if item['call_id'] == call_id]
            if len(matches) == 1:
                match_group, item = matches[0]
                item['receipt'] = event
                pending[match_group].remove(item)
                if not pending[match_group]:
                    del pending[match_group]
                continue
        ordinal[number] += 1
        item = {'key': f'tool:{number}:{ordinal[number]}', 'round': number, 'name': name,
                'call_id': call_id, 'request': event if kind == 'tool_call' else None,
                'receipt': event if kind != 'tool_call' else None}
        interactions.append(item)
        if kind == 'tool_call':
            pending[group].append(item)
    return interactions


def execution_trace(events, calls, active=False):
    origin = next((timestamp(e.get('timestamp')) for e in events if e.get('event') == 'start'), None)
    if origin is None: return {'spans': [], 'duration_s': 0, 'measured': False}
    last = max((timestamp(e.get('timestamp')) or origin for e in events), default=origin)
    now = datetime.now(timezone.utc).timestamp() if active else last
    spans = []

    def add(identifier, lane, label, data, start, end=None, duration=None):
        start = timestamp(start)
        if start is None: return
        end = timestamp(end)
        status = data.get('status', 'complete' if end is not None else 'running' if active else 'interrupted')
        if end is None: end = now
        if isinstance(duration, (int, float)): end = start + max(0, duration)
        spans.append({'id': identifier, 'lane': lane, 'label': label, 'round': data.get('round'),
            'start_s': max(0, start-origin), 'end_s': max(0, end-origin),
            'duration_s': max(0, end-start), 'status': status,
            'call_id': data.get('call_id'), 'model': data.get('model'),
            'target_id': (data.get('probability_router') or {}).get('target_id'),
            'input_tokens': data.get('input_tokens'), 'output_tokens': data.get('output_tokens'),
            'error': data.get('error') or data.get('message'), 'cost': data.get('cost')})

    for call in calls:
        session = call.get('usage_scope') == 'harness_session'
        add(call['call_id'], 'session' if session else 'model',
            ('Harness 会话 · ' if session else '') + (call.get('model') or '模型请求'), call,
            call.get('started_at'), call.get('ended_at'), None if session else call.get('inference_s'))
    phases, executions, current_execution = {}, {}, {}
    for event in events:
        kind, data = event.get('event'), event.get('data') or {}
        if kind in ('phase_start', 'phase_end'): phases[data['span_id']] = data
        if kind in ('phase_start', 'phase_end') and data.get('phase') == 'execution':
            current_execution[data.get('round')] = data['span_id']
        if kind == 'execution':
            key = current_execution.get(data.get('round', data.get('step')))
            if key: executions[key] = data.get('result')
        if kind == 'round_end' and data.get('phase') == 'execution' and data.get('error'):
            # Older runs stored an escaping execution error only on round_end.
            # Attach it to that round's final execution span, never earlier attempts.
            key = current_execution.get(data.get('round'))
            if key in phases and not phases[key].get('error'):
                phases[key] = {**phases[key], 'error': data['error']}
    labels = {'observation': '采集同步观察', 'execution': '动作执行与核验', 'feedback': '执行后观察'}
    for key, data in phases.items():
        # Model lanes already contain measured requests; do not double-count a
        # whole inference/recovery phase as another model invocation.
        if data['phase'] in labels:
            if data['phase'] == 'execution':
                result = executions.get(key)
                if isinstance(result, str) and ('拒绝' in result or '失败' in result):
                    data = {**data, 'status': 'error', 'error': result}
                elif isinstance(result, dict) and result.get('status') in ('failed', 'error', 'blocked'):
                    data = {**data, 'status': 'error', 'error': result.get('message') or result['status']}
            add('phase:'+key, 'environment', data.get('label') or labels[data['phase']], data,
                data.get('started_at'), data.get('ended_at'), data.get('duration_s'))
    for tool in tool_interactions(events):
        request, receipt = tool['request'], tool['receipt']
        if request is None:
            continue
        data = {'round': tool['round']}
        if receipt:
            data['status'] = 'error' if receipt['event'] == 'tool_error' else 'complete'
            if data['status'] == 'error':
                data['error'] = receipt['data'].get('message')
        add(tool['key'], 'tool', tool['name'], data,
            request.get('timestamp'), receipt.get('timestamp') if receipt else None)
    spans.sort(key=lambda s: (s['start_s'], s['id']))
    return {'spans': spans, 'duration_s': max([max(0, now-origin), *(s['end_s'] for s in spans)]),
            'measured': bool(spans), 'phase_timing_available': bool(phases),
            'semantics': '真实墙钟时间轴；模型请求含服务排队与网络，不代表模型内部纯推理时间。历史未记录的工具阶段不补造。'}
