"""Image-only context window for uni's existing provider gateway.

Mirrors the pinned official SlidingWindowPolicy v4 image retention rule:
keep at least the latest three tool images; evict older images in batches of
twenty. Never truncate text, user images, calls, results, or reasoning items.
This is stateless so retries and Router model switches select the same images.
"""
from copy import deepcopy


def select_visual_history(body, protocol, *, keep=3, batch=20):
    if keep < 1 or batch < 1:
        raise ValueError('Visual retention counts must be positive')
    if body.get('previous_response_id'):
        return body, {'policy': 'tool_images_v1', 'status': 'provider_owned_history', 'evicted_images': 0}
    if protocol not in ('responses', 'messages'):
        return body, {'policy': 'tool_images_v1', 'status': 'unsupported_protocol', 'evicted_images': 0}

    def outputs(value):
        if protocol == 'responses':
            for item in value.get('input', []) if isinstance(value.get('input'), list) else []:
                if isinstance(item, dict) and item.get('type') in ('function_call_output', 'custom_tool_call_output'):
                    if isinstance(item.get('output'), list): yield item['output']
        else:
            for message in value.get('messages', []) if isinstance(value.get('messages'), list) else []:
                if not isinstance(message, dict) or message.get('role') != 'user': continue
                content = message.get('content')
                for block in content if isinstance(content, list) else []:
                    if isinstance(block, dict) and block.get('type') == 'tool_result' and isinstance(block.get('content'), list):
                        yield block['content']

    def is_image(block):
        return isinstance(block, dict) and block.get('type') in ('input_image', 'output_image', 'image')

    count = sum(is_image(block) for content in outputs(body) for block in content)
    evict = max(0, count - keep) // batch * batch
    metadata = {'policy': 'tool_images_v1', 'status': 'applied', 'input_images': count,
                'evicted_images': evict, 'retained_images': count - evict}
    if not evict: return body, metadata
    result, remaining = deepcopy(body), evict
    for content in outputs(result):
        for index, block in enumerate(content):
            if remaining and is_image(block):
                content[index] = {'type': 'input_text' if protocol == 'responses' else 'text',
                    'text': '[Earlier tool image omitted from model context; original snapshot and text remain in the run record.]'}
                remaining -= 1
    return result, metadata
