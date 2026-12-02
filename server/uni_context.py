"""Uniform uni context boundary. Messages mapping is a platform protocol extension.

The selection algorithm is the pinned upstream SlidingWindowPolicy, not a
reimplementation. Native wire content (including signed thinking) is preserved.
Provider-owned continuation is rejected before dispatch, as upstream requires.
"""
from copy import deepcopy
from dataclasses import replace
import json
import re

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .provider_chat_codec import TOOL_FOLLOWUP_INSTRUCTIONS, tool_followup_metadata
from .uni_context_vendor.history import ContextRequest, estimate_tokens
from .uni_context_vendor.policies.sliding_window import ContextBudgetExceeded, SlidingWindowPolicy
from .uni_context_media import normalize_tool_images, image_budget_projection


class UniContextOptions(BaseModel):
    model_config = ConfigDict(extra='forbid')
    max_estimated_input_tokens: int = Field(default=131072, ge=1024, strict=True)
    target_estimated_input_tokens: int = Field(default=98304, ge=512, strict=True)
    reserve_output_tokens: int = Field(default=0, ge=0, strict=True)
    keep_recent_blocks: int = Field(default=4, ge=0, strict=True)
    keep_observation_blocks: int = Field(default=1, ge=0, strict=True)
    min_recent_tool_images: int = Field(default=3, ge=0, strict=True)
    image_eviction_batch_size: int = Field(default=20, ge=1, strict=True)

    @model_validator(mode='after')
    def valid_policy(self):
        SlidingWindowPolicy(**self.model_dump())
        return self


def _compaction(body, endpoint):
    if endpoint == 'responses/compact':
        return True
    if body.get('tools'):
        return False
    for item in reversed(body.get('input', []) if isinstance(body.get('input'), list) else []):
        if isinstance(item, dict) and item.get('type') == 'message' and item.get('role') == 'user':
            content = item.get('content', '')
            text = content if isinstance(content, str) else ''.join(
                p['text'] for p in content if isinstance(p, dict) and isinstance(p.get('text'), str)
            ) if isinstance(content, list) else ''
            return 'CONTEXT CHECKPOINT COMPACTION' in text
    return False


def _messages_projection(body):
    """Map native blocks to policy units; retain an out-of-band reverse map.

    Tool calls/results retain their real IDs. Thinking and assistant text stay
    adjacent to their tool batch. Non-tool user content remains a user message.
    No model-generated field is converted back from a different protocol.
    """
    projected = {k: deepcopy(v) for k, v in body.items() if k != 'messages'}
    items, origins = [], []
    for mi, message in enumerate(body.get('messages', [])):
        if not isinstance(message, dict) or message.get('role') not in ('user', 'assistant'):
            raise ValueError('Invalid Messages history')
        content = message.get('content')
        if not isinstance(content, (str, list)):
            raise ValueError('Invalid Messages content')
        parts = content if isinstance(content, list) else [{'type': 'text', 'text': content or ''}]
        for bi, part in enumerate(parts):
            if not isinstance(part, dict):
                raise ValueError('Invalid Messages content block')
            kind = part.get('type')
            if kind == 'tool_use':
                if not all(isinstance(part.get(k), str) and part[k] for k in ('id', 'name')):
                    raise ValueError('Invalid Messages tool call')
                item = {'type': 'function_call', 'call_id': part['id'], 'name': part['name'],
                        'arguments': json.dumps(part.get('input', {}), ensure_ascii=False)}
            elif kind == 'tool_result':
                if not isinstance(part.get('tool_use_id'), str) or not part['tool_use_id']:
                    raise ValueError('Invalid Messages tool result')
                item = {'type': 'function_call_output', 'call_id': part['tool_use_id'],
                        'output': deepcopy(part.get('content', '')), 'is_error': part.get('is_error', False)}
            else:
                item = {'type': 'message', 'role': message['role'], 'content': [deepcopy(part)]}
            items.append(item)
            origins.append((mi, bi, isinstance(content, list)))
    projected['input'] = items
    return projected, origins


def _restore_messages(body, origins, decision):
    selected = {}
    for item_id, effective in zip(decision.kept_item_ids, decision.request.items):
        mi, bi, is_list = origins[int(item_id.removeprefix('item_'))]
        original = body['messages'][mi]
        part = deepcopy(original['content'][bi] if is_list else {'type': 'text', 'text': original['content']})
        if part.get('type') == 'tool_result':
            output = deepcopy(effective['output'])
            if isinstance(output, list):
                for block in output:
                    if isinstance(block, dict) and block.get('type') == 'input_text':
                        block['type'] = 'text'
            elif isinstance(output, dict) and output.get('type') == 'input_text':
                output = [{'type': 'text', 'text': output['text']}]
            part['content'] = output
        selected.setdefault(mi, []).append(part)
    result = deepcopy(body)
    result['messages'] = []
    for mi, parts in selected.items():
        message = deepcopy(body['messages'][mi])
        message['content'] = parts if isinstance(message['content'], list) else parts[0]['text']
        result['messages'].append(message)
    return result


def _code_mode_followup_projection(body):
    """Convert only independently verified duplicate Code Mode completions."""
    items, queued, followups = [], [], []
    calls, pending = {}, set()
    for index, item in enumerate(body.get('input', [])):
        kind = item.get('type') if isinstance(item, dict) else None
        delayed = False
        if kind in ('function_call', 'custom_tool_call'):
            call_id = item.get('call_id')
            if not isinstance(call_id, str) or not call_id or call_id in calls:
                return None
            calls[call_id] = item
            pending.add(call_id)
        elif kind in ('function_call_output', 'custom_tool_call_output'):
            call_id = item.get('call_id')
            if not isinstance(call_id, str) or call_id not in calls:
                return None
            call = calls[call_id]
            if kind != call['type'] + '_output':
                return None
            if call_id in pending:
                pending.remove(call_id)
            else:
                identity = call.get('namespace'), call.get('name')
                output = item.get('output')
                if (kind != 'custom_tool_call_output' or call['type'] != 'custom_tool_call'
                        or identity not in (('functions', 'exec'), (None, 'functions__exec'))
                        or not isinstance(output, (str, list))):
                    return None
                content = [{'type': 'input_text', 'text':
                            tool_followup_metadata(call_id, 'functions__exec', index, pending)}]
                content += [{'type': 'input_text', 'text': output}] if isinstance(output, str) else output
                queued.append({'type': 'tieract_context_tool_followup', 'content': content})
                delayed = True
        if not delayed:
            items.append(item)
        if not pending and queued:
            followups.extend(range(len(items), len(items) + len(queued)))
            items.extend(queued)
            queued.clear()
    if pending or not followups:
        return None
    # Keep the newest observation even after its source call ages out. The
    # developer role is internal to selection and is never sent for this item.
    items[followups[-1]] = {**items[followups[-1]], 'type': 'message', 'role': 'developer'}
    instructions = {'type': 'message', 'role': 'developer', 'content': TOOL_FOLLOWUP_INSTRUCTIONS}
    return {**body, 'input': [instructions, *items]}, {index + 1 for index in followups}


def _select_code_mode_followups(policy, budget_body):
    # Apply the upstream image policy in arrival order before normalizing
    # old tool results into ordinary, untrusted Chat notifications.
    window = policy.select(ContextRequest(budget_body, preserve_history=True))
    adapted = _code_mode_followup_projection(window.request.body)
    if adapted is None:
        return None, 0
    projection, followups = adapted
    decision = policy.select(ContextRequest(projection))
    items = [
        {**item, 'type': 'message', 'role': 'user'} if int(item_id.removeprefix('item_')) in followups else item
        for item_id, item in zip(decision.kept_item_ids, decision.request.items)
    ]
    selected = decision.request.with_items(items)
    reason = 'image_window+' + decision.reason if window.truncated and decision.reason == 'token_budget' else decision.reason
    return replace(decision, request=selected, reason=reason,
                   truncated=window.truncated or decision.truncated,
                   estimated_tokens_before=window.estimated_tokens_before,
                   estimated_tokens_after=estimate_tokens(selected.body)), len(followups)


def _run_policy(policy, budget_body, *, preserve_history, protocol, allow_code_mode_followups):
    delayed_results = 0
    try:
        decision = policy.select(ContextRequest(budget_body, preserve_history=preserve_history))
    except ValueError as error:
        if (protocol != 'responses' or not allow_code_mode_followups
                or not str(error).startswith('tool output has no matching call:')):
            raise
        decision, delayed_results = _select_code_mode_followups(policy, budget_body)
        if decision is None:
            raise
    return decision, delayed_results


def select_context(body, protocol, *, options=None, endpoint='responses', allow_code_mode_followups=False):
    if body.get('previous_response_id') or body.get('conversation'):
        raise ValueError('上下文需要完整历史；不接受 previous_response_id 隐式续接，请重新启动会话。')
    if protocol not in ('responses', 'messages'):
        raise ValueError('Unsupported uni context protocol')
    history = body.get('input' if protocol == 'responses' else 'messages', [])
    if not isinstance(history, list) and not (protocol == 'responses' and isinstance(history, str)):
        raise ValueError('Invalid context history type')
    body, normalized_images = normalize_tool_images(body, protocol)
    options = options or UniContextOptions()
    policy = SlidingWindowPolicy(**options.model_dump())
    projection, origins = _messages_projection(body) if protocol == 'messages' else (deepcopy(body), None)
    # Responses' short user-message syntax is valid. Make its type explicit so
    # upstream can protect user messages when it builds complete blocks.
    if protocol == 'responses' and isinstance(projection.get('input'), str):
        projection['input'] = [{'type': 'message', 'role': 'user', 'content': projection['input']}]
    for item in projection.get('input', []):
        if isinstance(item, dict) and 'role' in item and 'type' not in item:
            item['type'] = 'message'
    budget_body, restore, image_count = image_budget_projection(projection)
    preserve_history = _compaction(projection, endpoint)
    emergency_eviction = None
    try:
        decision, delayed_results = _run_policy(
            policy, budget_body, preserve_history=preserve_history,
            protocol=protocol, allow_code_mode_followups=allow_code_mode_followups,
        )
    except ContextBudgetExceeded as budget_error:
        if options.image_eviction_batch_size <= 1:
            raise
        # Emergency sub-batch eviction: evict older non-recent tool images down to
        # min_recent_tool_images instead of crashing when a large batch_size leaves
        # many un-evicted tool images inside protected turns.
        fallback_policy = SlidingWindowPolicy(**{**options.model_dump(), 'image_eviction_batch_size': 1})
        decision, delayed_results = _run_policy(
            fallback_policy, budget_body, preserve_history=preserve_history,
            protocol=protocol, allow_code_mode_followups=allow_code_mode_followups,
        )
        emergency_eviction = {
            'triggered': True,
            'original_batch_size': options.image_eviction_batch_size,
            'fallback_batch_size': 1,
            'min_recent_tool_images': options.min_recent_tool_images,
            'original_error': str(budget_error),
        }
    decision = replace(decision, request=replace(decision.request, body=restore(decision.request.body)))
    effective = _restore_messages(body, origins, decision) if origins is not None else decision.request.body
    metadata = {**decision.to_dict(), 'native_protocol': protocol,
                'implementation': 'upstream-d5e8085',
                'protocol_adapter': 'messages_projection_v1' if protocol == 'messages' else 'native_responses',
                'history_ownership': 'explicit_client_history'}
    metadata.update(image_accounting='pixel_estimate_v1', estimated_image_count=image_count,
                    normalized_tool_images=normalized_images)
    if emergency_eviction is not None:
        metadata['emergency_image_eviction'] = emergency_eviction
        metadata['reason'] = f'{metadata["reason"]}+emergency_image_eviction'
    if delayed_results:
        metadata['validated_delayed_tool_results'] = delayed_results
    return effective, metadata


def context_error_detail(error, options):
    """Useful bounded diagnostics without copying IDs or request text to logs."""
    from .uni_context_vendor.policies.sliding_window import ContextBudgetExceeded
    message = str(error)
    detail = {'sent_to_provider': False, 'reason': 'invalid_history'}
    if isinstance(error, ContextBudgetExceeded):
        detail['reason'] = 'protected_context_exceeds_budget'
        numbers = re.fullmatch(r'pinned context exceeds target_estimated_input_tokens: estimated=(\d+), target=(\d+)', message)
        if numbers:
            detail.update(estimated_protected_tokens=int(numbers[1]), target_tokens=int(numbers[2]))
        text = '当前必须保留的任务内容超过上下文预算；请减少单次工具返回的文字，或提高该方法的上下文目标上限。'
    elif 'previous_response_id' in message:
        detail['reason'] = 'provider_owned_history'
        text = '模型连接未提供完整历史，请重新启动会话；本次请求未发送。'
    elif message.startswith('tool output has no matching call:'):
        detail['reason'] = 'unpaired_tool_result'
        text = '工具调用与返回记录未完整配对；本次请求未发送，已完成的执行记录保留。'
    else:
        text = '模型上下文记录格式不完整；本次请求未发送，已完成的执行记录保留。'
    return text, detail
