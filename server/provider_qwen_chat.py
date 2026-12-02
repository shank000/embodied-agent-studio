"""Adapt the routed Qwen CLI's native Chat Completions conversation."""

from .provider_chat_codec import chat_target_options, parse_response
from .provider_output import capture_output


# Never send an earlier model's private reasoning, signatures or session
# metadata to a newly sampled target. Keep tool IDs and camera image parts.
_REQUEST_FIELDS = frozenset({
    'tools', 'tool_choice', 'parallel_tool_calls', 'temperature', 'top_p', 'stop',
    'frequency_penalty', 'presence_penalty', 'response_format',
})
_MESSAGE_FIELDS = frozenset({'role', 'name', 'content', 'tool_call_id', 'refusal'})
_CONTENT_TYPES = frozenset({'text', 'image_url', 'refusal'})
_TOOL_CALL_FIELDS = frozenset({'id', 'type', 'function'})


def _clean_message(message):
    cleaned = {key: value for key, value in message.items() if key in _MESSAGE_FIELDS}
    content = cleaned.get('content')
    if isinstance(content, list):
        cleaned['content'] = [part for part in content
                              if isinstance(part, dict) and part.get('type') in _CONTENT_TYPES]
    if message.get('role') == 'assistant':
        if isinstance(message.get('tool_calls'), list):
            cleaned['tool_calls'] = [{key: item for key, item in call.items() if key in _TOOL_CALL_FIELDS}
                                     for call in message['tool_calls'] if isinstance(call, dict)]
        if isinstance(message.get('function_call'), dict):
            cleaned['function_call'] = message['function_call']
    return cleaned


def prepare_qwen_chat(payload, target):
    messages = payload.get('messages')
    if not isinstance(messages, list) or not messages or not all(isinstance(row, dict) for row in messages):
        raise ValueError('Chat Completions 需要非空的消息数组。')
    outgoing = {key: value for key, value in payload.items() if key in _REQUEST_FIELDS}
    outgoing['messages'] = [_clean_message(row) for row in messages]
    chat_target_options(outgoing, target)
    outgoing['stream'] = payload.get('stream') is True
    if outgoing['stream']:
        outgoing['stream_options'] = {'include_usage': True}
    return outgoing


def capture_qwen_chat(payload, content_type, *, stream, complete, secrets, **summary_fields):
    """Persist only public output from the gateway's own request evidence."""
    capture = capture_output(payload, content_type, stream=stream, complete=complete, secrets=secrets,
                             **summary_fields)
    if not complete:
        return capture, None
    try:
        parsed = parse_response(payload)
        reason = parsed['choices'][0].get('finish_reason')
    except (ValueError, TypeError, KeyError, UnicodeError):
        reason = None
    return capture, reason
