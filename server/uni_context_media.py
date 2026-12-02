"""Pixel-aware accounting for the unchanged upstream context policy.

Only native image blocks are projected for estimation. Selection still uses
upstream's complete blocks / image window; selected wire bytes are restored.
The estimate is deliberately conservative, not a provider tokenizer or billing
counter. No image is resized and no user/assistant text is rewritten.
"""
import base64
from copy import deepcopy
import io
import json
import math
import warnings

from PIL import Image

IMAGE_TYPES = {'image', 'input_image', 'output_image'}
TEXT_TYPES = {'text', 'input_text'}
MAX_MEDIA_BYTES = 16 * 1024 * 1024


def _mcp_parts(text):
    """Recognize an entire legacy MCP envelope, never arbitrary text snippets."""
    if not isinstance(text, str) or not text.lstrip().startswith('{'):
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return None
    if (not isinstance(value, dict) or not set(value) <= {'content', 'isError', 'structuredContent', '_meta', 'resultType'}
            or not isinstance(value.get('content'), list)):
        return None
    parts = value['content']
    if not any(isinstance(p, dict) and p.get('type') == 'image' for p in parts):
        return None
    for p in parts:
        if not isinstance(p, dict):
            return None
        if p.get('type') == 'image':
            if (not isinstance(p.get('data'), str) or not isinstance(p.get('mimeType'), str)
                    or not p['mimeType'].startswith('image/')):
                return None
        elif p.get('type') != 'text' or not isinstance(p.get('text'), str):
            return None
    # Preserve additional evidence rather than silently dropping it.
    if value.get('structuredContent') or value.get('_meta') or value.get('isError'):
        return None
    return parts


def normalize_tool_images(body, protocol):
    """Unwrap SDK compatibility envelopes only within tool-result content."""
    result = deepcopy(body)
    normalized = 0

    def unwrap(content):
        nonlocal normalized
        parts = [{'type': 'text', 'text': content}] if isinstance(content, str) else content
        if not isinstance(parts, list):
            return content
        output, changed = [], False
        for part in parts:
            legacy = _mcp_parts(part.get('text')) if isinstance(part, dict) and part.get('type') in TEXT_TYPES else None
            if legacy is None:
                output.append(part)
                continue
            changed = True
            for child in legacy:
                if child['type'] == 'text':
                    output.append({'type': 'text' if protocol == 'messages' else 'input_text', 'text': child['text']})
                elif protocol == 'messages':
                    output.append({'type': 'image', 'source': {'type': 'base64', 'media_type': child['mimeType'], 'data': child['data']}})
                    normalized += 1
                else:
                    output.append({'type': 'input_image', 'image_url': f"data:{child['mimeType']};base64,{child['data']}"})
                    normalized += 1
        return output if changed else content

    if protocol == 'responses':
        for item in result.get('input', []) if isinstance(result.get('input'), list) else []:
            if isinstance(item, dict) and item.get('type') in ('function_call_output', 'custom_tool_call_output'):
                item['output'] = unwrap(item.get('output'))
    else:
        for message in result.get('messages', []):
            content = message.get('content') if isinstance(message, dict) else None
            for part in content if isinstance(content, list) else []:
                if isinstance(part, dict) and part.get('type') == 'tool_result':
                    part['content'] = unwrap(part.get('content'))
    return result, normalized


def normalize_mcp_result(result):
    """Repair a legacy envelope before CLI text truncation can destroy images."""
    if not isinstance(result, dict) or not isinstance(result.get('content'), list):
        return result
    output = []
    for part in result['content']:
        legacy = _mcp_parts(part.get('text')) if isinstance(part, dict) and part.get('type') == 'text' else None
        output.extend(legacy if legacy is not None else [part])
    return {**result, 'content': output}


def redact_mcp_media_text(text):
    """Telemetry must not duplicate camera bytes hidden inside legacy JSON."""
    parts = _mcp_parts(text)
    if parts is None:
        return text
    value = json.loads(text)
    value['content'] = [({'type': 'image', 'mimeType': p['mimeType'], 'media_omitted': True}
                         if p['type'] == 'image' else p) for p in parts]
    return json.dumps(value, ensure_ascii=False)


def _image_tokens(part):
    url = part.get('image_url')
    if isinstance(url, dict):
        url = url.get('url')
    source = part.get('source') or {}
    data = part.get('data') or (source.get('data') if isinstance(source, dict) else None)
    if isinstance(url, str) and url.startswith('data:image/') and ';base64,' in url:
        data = url.split(';base64,', 1)[1]
    if not isinstance(data, str):
        return 8192  # Remote image dimensions cannot be read without a request.
    if len(data) > MAX_MEDIA_BYTES * 4 // 3 + 4:
        return None  # Keep the original conservative byte estimate; fail closed.
    try:
        raw = base64.b64decode(data, validate=True)
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw)) as image:
                width, height = image.size
        # A 32-pixel grid with generous per-patch overhead; PNG compression
        # ratio must not change whether the same camera observation fits.
        return max(4096, math.ceil(width / 32) * math.ceil(height / 32) * 4 + 512)
    except (ValueError, OSError, Image.DecompressionBombWarning, Image.DecompressionBombError):
        return None


def image_budget_projection(body):
    originals = {}

    def project(value):
        if isinstance(value, list):
            return [project(v) for v in value]
        if not isinstance(value, dict):
            return value
        if value.get('type') in IMAGE_TYPES:
            tokens = _image_tokens(value)
            if tokens is not None:
                key = str(len(originals))
                originals[key] = value
                return {'type': value['type'], '_tieract_image_budget_id': key,
                        'image_budget': '.' * (tokens * 4)}
        return {k: project(v) for k, v in value.items()}

    projected = project(body)

    def restore(value):
        if isinstance(value, list):
            return [restore(v) for v in value]
        if not isinstance(value, dict):
            return value
        key = value.get('_tieract_image_budget_id')
        if isinstance(key, str) and key in originals and set(value) == {'type', '_tieract_image_budget_id', 'image_budget'}:
            return deepcopy(originals[key])
        return {k: restore(v) for k, v in value.items()}

    return projected, restore, len(originals)
