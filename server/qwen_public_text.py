"""Project Qwen Code's archived public-text events onto request evidence."""
import re


SOURCE = 'qwen_code_public_output_event'
_REQUEST_PREFIX = 'qwen-code:'
_UUID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')
_COUNTERS = ('input_tokens', 'output_tokens', 'total_tokens')
_BOUNDARIES = frozenset({
    'start', 'finish', 'round_start', 'round_end', 'observation', 'observation_after',
    'tool_call', 'tool_result', 'tool_error', 'model_output', 'action',
    'error', 'execution_error', 'session_cancel_requested', 'harness_session_end',
})


def _completed_request(call):
    call_id = call.get('call_id')
    return (isinstance(call_id, str) and call_id.startswith(_REQUEST_PREFIX)
            and _UUID.fullmatch(call_id[len(_REQUEST_PREFIX):])
            and call.get('harness') == 'qwen_code' and call.get('usage_source') == 'qwen_cli_request'
            and call.get('usage_scope') == 'request' and call.get('status') == 'complete'
            and call.get('response_returned') is True)


def _matches_usage(record, evidence):
    usage, reported = record.get('usage'), evidence.get('usage')
    if not isinstance(usage, dict) or not isinstance(reported, dict):
        return False
    counters = tuple(reported.get(key) for key in _COUNTERS)
    return (all(type(value) is int and value >= 0 for value in counters)
            and counters[0]+counters[1] == counters[2] > 0
            and counters == tuple(usage.get(key) for key in _COUNTERS))


def _apply_public_text(call, item):
    if not call.get('public_text'):
        call.update(public_text=item['text'], public_text_source=SOURCE,
                    public_text_event_id=item['call_id'])


def restore_qwen_public_text(events, calls):
    """Enrich read-only call copies using the ordered CLI log, never timestamps.

    Qwen Code 0.24.0 emits separate assistant blocks. A public text block may
    precede the final usage block and have a different UUID. Require a unique
    adjacent candidate, and reset it at every intervening request/tool boundary.
    Text emitted after usage is accepted only with the exact same block UUID.
    """
    requests = {call['call_id']: call for call in calls if _completed_request(call)}
    if not requests:
        return

    round_number, pending, latest = None, [], None
    inferred, exact, repeated = {}, {}, set()
    for event in events:
        kind, data = event.get('event'), event.get('data')
        if not isinstance(data, dict):
            continue
        if kind in _BOUNDARIES:
            pending, latest = [], None
            continue
        if kind in ('inference_start', 'inference'):
            # Native Qwen request evidence is emitted immediately after
            # model_usage, before the final block's optional public text.
            if latest is None or data.get('call_id') != latest or data.get('round') != round_number:
                pending, latest = [], None
            continue
        if kind != 'harness_event':
            continue
        number = data.get('round')
        if type(number) is not int or number < 0 or number != round_number:
            round_number, pending, latest = number, [], None
        if type(number) is not int or number < 0:
            continue
        event_type = data.get('type')
        if event_type == 'text':
            raw_id, text = data.get('call_id'), data.get('text')
            if not isinstance(raw_id, str) or not _UUID.fullmatch(raw_id) or not isinstance(text, str) or not text.strip():
                pending, latest = [], None
                continue
            prefixed = _REQUEST_PREFIX + raw_id
            if prefixed == latest:
                # Distinct content sharing a final UUID is conflicting evidence.
                if prefixed not in exact:
                    exact[prefixed] = data
                elif exact[prefixed] is not None and exact[prefixed]['text'] != text:
                    exact[prefixed] = None
            else:
                latest = None
                if len(pending) < 2:
                    pending.append(data)
        elif event_type == 'model_usage':
            call_id = data.get('call_id')
            request = requests.get(call_id) if isinstance(call_id, str) else None
            if (request is None or request.get('round') != number or not _matches_usage(request, data)):
                pending, latest = [], None
                continue
            if call_id in inferred:
                repeated.add(call_id)
            item = pending[0] if len(pending) == 1 else None
            if item is not None:
                candidate_id = _REQUEST_PREFIX + item['call_id']
                # A final block ID already identifies its own request.
                if candidate_id in requests and candidate_id != call_id:
                    item = None
            inferred[call_id] = item
            pending, latest = [], call_id
        else:
            pending, latest = [], None

    for call_id, call in requests.items():
        if call_id not in repeated:
            item = exact.get(call_id, inferred.get(call_id))
            if item is not None:
                _apply_public_text(call, item)
