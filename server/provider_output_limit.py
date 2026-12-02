"""Recovery of a fully buffered Chat generation, never of a robot operation.

The caller must have parsed an explicit finish_reason=length. A broken stream
is not evidence of a finished generation. Native/provider-executed tools make
replay unsafe. Limits, prompts, target selection and context stay frozen.
"""

POLICY = 'buffered-chat-output-limit-v1'
MAX_RETRIES = 1


def recovery_payload(payload, target, *, native_search=False):
    if native_search or any(not isinstance(tool, dict) or tool.get('type') != 'function'
                            for tool in payload.get('tools', [])):
        return None
    retry = dict(payload)
    changes = {}
    name = str(target.model).lower().rsplit('/', 1)[-1]
    # Documented Qwen thinking_budget support. Do not guess support from a
    # proxy hostname or override an explicitly chosen reasoning level/budget.
    supported = name.startswith(('qwen3.8-', 'qwen3.7-', 'qwen3.6-', 'qwen3.5-', 'qwen3-vl-'))
    limit = payload.get('max_completion_tokens')
    if (supported and target.reasoning is None and payload.get('reasoning_effort') is None
            and payload.get('thinking_budget') is None and payload.get('enable_thinking') is not False
            and type(limit) is int and limit >= 512):
        # A default thinking budget can exceed the entire configured completion
        # limit. Reserve half for the answer/tool JSON on this one recovery.
        # Qwen 3.8 forbids combining reasoning_effort with thinking_budget.
        changes['thinking_budget'] = limit // 2
        retry.update(changes)
    return retry, {'policy': POLICY, 'max_retries': MAX_RETRIES,
                   'configured_max_output_tokens': target.max_output_tokens,
                   'effective_max_output_tokens': target.max_output_tokens,
                   'parameter_changes': changes, 'robot_actions_replayed': False}


def failure_message(*, retried=False, provider_tools=False, deadline=False):
    detail = ('一次恢复后仍未生成完整响应。' if retried else
              '本次请求的剩余时间不足，未自动重试。' if deadline else
              '请求包含模型服务内置工具，未自动重试。' if provider_tools else
              '尚未生成完整响应。')
    return ('模型输出达到本次请求上限，' + detail +
            '本次不完整响应未下发给机器人。请提高该方法的输出上限，或调整模型推理强度后重测。')
