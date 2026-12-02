"""Project a provider response onto the fields safe for per-request inspection.

The gateway keeps this bounded projection separate from the bytes it sends to
the CLI. Authentication, encrypted reasoning and private thinking stay out of
the record.
"""

import json
import re
from urllib.parse import urlsplit

MAX_CAPTURE_BYTES = 2 * 1024 * 1024
MAX_TEXT = 128 * 1024
_PUBLIC_TEXT_TYPES = frozenset({'text', 'output_text', 'refusal'})
_SUMMARY_TYPES = frozenset({'summary_text'})
_CLAUDE_SUMMARIZED_MODELS = re.compile(r'^claude-(?:(?:opus|sonnet|haiku)-[45]|(?:fable|mythos)-5)(?:-|$)')


def documented_summary_fields(upstream_url, protocol, request):
    """Identify fields whose meaning depends on the actual provider request."""
    url = urlsplit(upstream_url)
    if url.scheme != 'https':
        return {}
    host = url.hostname or ''
    model = request.get('model')
    dashscope = (host in {'dashscope.aliyuncs.com', 'dashscope-intl.aliyuncs.com', 'dashscope-us.aliyuncs.com'}
                 or host.endswith('.maas.aliyuncs.com'))
    if (protocol == 'chat_completions' and dashscope and model == 'qwen4-max'
            and request.get('enable_thinking') is True and request.get('thinking_display') == 'summarized'):
        return {'chat_thinking_summary': True}
    if protocol != 'messages':
        return {}
    thinking = request.get('thinking')
    display = thinking.get('display') if isinstance(thinking, dict) else None
    if ((dashscope and model == 'qwen4-max' and display == 'summarized')
            or (host == 'api.anthropic.com' and isinstance(model, str)
                and _CLAUDE_SUMMARIZED_MODELS.match(model) and display in (None, 'summarized'))):
        return {'anthropic_thinking_summary': True}
    return {}


def _string(value):
    return value if isinstance(value, str) else ''


def _typed_parts(value, types):
    if not isinstance(value, list):
        return {}
    return {index: block for index, block in enumerate(value)
            if isinstance(block, dict) and block.get('type') in types
            and _string(block.get('refusal' if block['type'] == 'refusal' else 'text'))}


def _part_text(block):
    return _string(block.get('refusal' if block['type'] == 'refusal' else 'text'))


def _text(value):
    if isinstance(value, str):
        return value
    return '\n'.join(map(_part_text, _typed_parts(value, _PUBLIC_TEXT_TYPES).values()))


def public_response_fields(body, *, chat_thinking_summary=False, anthropic_thinking_summary=False,
                           responses_reasoning_summary=True):
    """Extract public text, verified summary, and model-requested tools."""
    text, reasoning, tools = [], [], []
    if not isinstance(body, dict):
        return '', '', []
    if isinstance(body.get('response'), dict):
        body = body['response']
    choices = body.get('choices') or []
    if choices and isinstance(choices[0], dict):
        message = choices[0].get('message') or {}
        text.append(_text(message.get('content')) or _text(message.get('refusal')))
        if chat_thinking_summary:
            reasoning.append(_string(message.get('reasoning_content')))
        calls = message.get('tool_calls') or []
        if not calls and isinstance(message.get('function_call'), dict):
            calls = [{'function': message['function_call']}]
        for call in calls:
            if not isinstance(call, dict):
                continue
            function = call.get('function')
            if isinstance(function, dict):
                tools.append({'id': call.get('id'), 'name': function.get('name'),
                              'arguments': function.get('arguments')})
    else:
        for item in body.get('output') or body.get('content') or []:
            if not isinstance(item, dict):
                continue
            kind = item.get('type')
            if kind == 'message' and item.get('role', 'assistant') == 'assistant':
                text.append(_text(item.get('content')))
            elif kind in _PUBLIC_TEXT_TYPES:
                text.append(_part_text(item))
            elif kind == 'reasoning' and responses_reasoning_summary:
                reasoning.extend(map(_part_text, _typed_parts(item.get('summary'), _SUMMARY_TYPES).values()))
            elif kind == 'thinking' and anthropic_thinking_summary:
                reasoning.append(_string(item.get('thinking')))
            elif kind in ('function_call', 'custom_tool_call', 'tool_use', 'web_search_call'):
                tools.append({'id': item.get('call_id') or item.get('id'),
                              'name': item.get('name') or ('web_search' if kind == 'web_search_call' else None),
                              'arguments': item.get('arguments', item.get('input', item.get('action')))})
    return '\n\n'.join(filter(None, text)), '\n\n'.join(filter(None, reasoning)), tools


def _capture_events(payload):
    from .provider_chat_codec import decode_events
    decoded = decode_events(payload)
    if decoded is not None:
        return decoded[0]
    # A cancelled response may end in an incomplete SSE frame. Keep the
    # longest valid prefix so a malformed tail cannot erase earlier evidence.
    events = []
    for frame in re.split(rb'\r\n\r\n|\n\n|\r\r', payload):
        if not frame:
            continue
        decoded = decode_events(frame)
        if decoded is None:
            break
        events.extend(decoded[0])
        if decoded[1]:
            break
    return events


def _chat_stream_body(events, *, chat_thinking_summary):
    from .provider_chat_codec import _aggregate_chunks

    # Read public text independently. A malformed tool call or private field
    # must not erase public text already recorded for this request.
    content, refusal, summary, tool_frames = [], [], [], []
    for event in events:
        choices = event.get('choices') or []
        if not choices or not isinstance(choices[0], dict):
            continue
        choice = choices[0]
        snapshot = choice.get('message')
        delta = snapshot if isinstance(snapshot, dict) else choice.get('delta')
        if not isinstance(delta, dict):
            continue
        for parts, value in ((content, _text(delta.get('content'))), (refusal, _text(delta.get('refusal'))),
                             (summary, _string(delta.get('reasoning_content')) if chat_thinking_summary else '')):
            if not value:
                continue
            if isinstance(snapshot, dict):
                parts.clear()
            parts.append(value)
        tools = {key: delta[key] for key in ('tool_calls', 'function_call') if key in delta}
        if tools:
            tool_frames.append({'choices': [{'delta': tools}]})
    try:
        message = _aggregate_chunks(tool_frames)['choices'][0]['message']
    except (ValueError, TypeError, AttributeError, KeyError):
        message = {}
    message.update(content=''.join(content), refusal=''.join(refusal), reasoning_content=''.join(summary))
    return {'choices': [{'message': message}]}


_RESPONSE_TEXT_EVENTS = {
    'response.output_text.delta': ('content', 'output_text', 'content_index', 'delta'),
    'response.output_text.done': ('content', 'output_text', 'content_index', 'text'),
    'response.refusal.delta': ('content', 'refusal', 'content_index', 'delta'),
    'response.refusal.done': ('content', 'refusal', 'content_index', 'refusal'),
    'response.reasoning_summary_text.delta': ('summary', 'summary_text', 'summary_index', 'delta'),
    'response.reasoning_summary_text.done': ('summary', 'summary_text', 'summary_index', 'text'),
}


def _response_text_part(event, field):
    source, kind, key, value_key = field
    part_index = event.get(key, 0)
    text = _string(event.get(value_key))
    if type(part_index) is not int or part_index < 0 or not text:
        return None
    return source, part_index, kind, text


def _stream_body(payload, *, chat_thinking_summary, anthropic_thinking_summary):
    events = _capture_events(payload)
    if not events:
        return None
    if any(event.get('choices') for event in events):
        return _chat_stream_body(events, chat_thinking_summary=chat_thinking_summary)
    items, parts, terminal = {}, {}, {}
    for event in events:
        kind = event.get('type', '')
        response = event.get('response')
        if isinstance(response, dict) and isinstance(response.get('output'), list):
            if response['output'] or kind in ('response.completed', 'response.incomplete', 'response.failed'):
                terminal = response
        index = event.get('output_index', event.get('index', 0))
        if type(index) is not int or index < 0:
            continue
        if kind in ('response.output_item.added', 'response.output_item.done', 'content_block_start'):
            item = event.get('content_block' if kind == 'content_block_start' else 'item')
            if isinstance(item, dict):
                items[index] = dict(item)
        elif isinstance(kind, str) and kind in _RESPONSE_TEXT_EVENTS:
            part = _response_text_part(event, _RESPONSE_TEXT_EVENTS[kind])
            if part:
                field, part_index, part_type, text = part
                indexed = parts.setdefault(index, {}).setdefault(field, {})
                key = 'refusal' if part_type == 'refusal' else 'text'
                if kind.endswith('.delta') and indexed.get(part_index, {}).get('type') == part_type:
                    text = _string(indexed[part_index].get(key)) + text
                indexed[part_index] = {'type': part_type, key: text}
        elif kind == 'response.reasoning_summary_part.done':
            summary_index, summary = event.get('summary_index'), event.get('part')
            if (type(summary_index) is int and summary_index >= 0 and isinstance(summary, dict)
                    and summary.get('type') == 'summary_text' and _string(summary.get('text'))):
                parts.setdefault(index, {}).setdefault('summary', {})[summary_index] = summary
        elif kind == 'content_block_delta' and isinstance(event.get('delta'), dict):
            item = items.setdefault(index, {})
            delta = event['delta']
            if delta.get('type') == 'text_delta' and item.get('type', 'text') == 'text':
                item.update(type='text', text=_string(item.get('text')) + _string(delta.get('text')))
            elif (anthropic_thinking_summary and delta.get('type') == 'thinking_delta'
                    and item.get('type', 'thinking') == 'thinking'):
                item.update(type='thinking', thinking=_string(item.get('thinking')) + _string(delta.get('thinking')))
            elif delta.get('type') == 'input_json_delta':
                item['_input'] = item.get('_input', '') + _string(delta.get('partial_json'))
                item['input'] = item['_input']
        elif kind in ('response.function_call_arguments.delta', 'response.custom_tool_call_input.delta'):
            item = items.setdefault(index, {})
            field = 'arguments' if kind == 'response.function_call_arguments.delta' else 'input'
            item[field] = _string(item.get(field)) + _string(event.get('delta'))

    # Snapshots win for each populated field. Delta-only parts still survive
    # when a compatible server sends a completed item with missing fields.
    final_items = dict(enumerate(terminal.get('output', [])))
    output = []
    for index in sorted(items.keys() | final_items.keys() | parts.keys()):
        streamed = items.get(index, {})
        final = final_items.get(index)
        item = {**streamed, **(final if isinstance(final, dict) else {})}
        for field, indexed in parts.get(index, {}).items():
            item_type = 'message' if field == 'content' else 'reasoning'
            if item.get('type', item_type) != item_type:
                continue
            types = _PUBLIC_TEXT_TYPES if field == 'content' else _SUMMARY_TYPES
            combined = {**indexed, **_typed_parts(streamed.get(field), types), **_typed_parts(item.get(field), types)}
            item.update(type=item_type, **{field: [combined[key] for key in sorted(combined)]})
        output.append(item)
    return {**terminal, 'output': output}


def capture_output(payload, content_type='', *, stream=False, complete=True, secrets=(),
                   chat_thinking_summary=False, anthropic_thinking_summary=False, responses_reasoning_summary=True,
                   parsed_body=None):
    record = {'public_text': None, 'reasoning': {'availability':'unavailable','text':None,'source':None},
              'public_tool_calls': [], 'output_capture': {'version':1, 'status':'empty'}}
    if len(payload) > MAX_CAPTURE_BYTES:
        record['output_capture']['status'] = 'limit'
        return record
    if isinstance(parsed_body, dict):
        body = parsed_body
    else:
        try:
            body = json.loads(payload)
        except (ValueError, UnicodeError):
            try:
                body = _stream_body(payload, chat_thinking_summary=chat_thinking_summary,
                                    anthropic_thinking_summary=anthropic_thinking_summary) if (
                                        stream or 'text/event-stream' in content_type) else None
            except (TypeError, ValueError, AttributeError, KeyError):
                body = None
    if not isinstance(body, dict):
        record['output_capture']['status'] = 'unparsed' if payload else 'empty'
        return record
    # A fully received transport can still carry an incomplete generation.
    if body.get('status') == 'incomplete':
        details = body.get('incomplete_details')
        reason = details.get('reason') if isinstance(details, dict) else None
        if reason in ('max_output_tokens', 'content_filter'):
            record['incomplete_details'] = {'reason': reason}
            complete = False
    try:
        text, reasoning, tools = public_response_fields(
            body, chat_thinking_summary=chat_thinking_summary, anthropic_thinking_summary=anthropic_thinking_summary,
            responses_reasoning_summary=responses_reasoning_summary)
    except (TypeError, ValueError, AttributeError, KeyError):
        record['output_capture']['status'] = 'unparsed'
        return record
    truncated = len(text) > MAX_TEXT or len(reasoning) > MAX_TEXT or len(tools) > 64

    def clean(value):
        nonlocal truncated
        if value is None:
            return None
        if not isinstance(value, str):
            value = json.dumps(value, ensure_ascii=False)
        for secret in secrets:
            if secret:
                value = value.replace(secret, '[REDACTED]')
        truncated |= len(value) > MAX_TEXT
        return value[:MAX_TEXT]

    record['public_text'] = clean(text) or None
    if reasoning.strip():
        record['reasoning'] = {'availability':'returned', 'text':clean(reasoning), 'source':'provider_public_summary'}
    record['public_tool_calls'] = [{key:clean(tool.get(key)) for key in ('id','name','arguments')}
                                   for tool in tools[:64] if tool.get('name')]
    record['output_capture'].update(status='captured' if complete else 'partial', truncated=truncated)
    return record
