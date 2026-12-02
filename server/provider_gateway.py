"""Loopback provider gateway for one autonomous uni-robot-agent or Qwen Code run.

Codex CLI and Claude Code perform the actual model requests for this harness.
The gateway either samples an enabled Router once per incoming provider request
or uses the one configured direct target. Pre-send connection retries reuse
that target. It forwards native Responses or Messages traffic, and converts a
standard Chat Completions target to the planner's Responses protocol. Routed
Qwen Code uses native Chat Completions on both hops.
"""
from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import hmac
import json
import math
import random
import re
import secrets
import ssl
import time
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
import uvicorn
from anyio import EndOfStream
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import SecretStr

from .costing import calculate_call_cost
from .model_router import DECISION_TIMEOUT_S, ProbabilityRouter, RouterTarget, configured_quote, request_features
from .pricing import estimate_quote, record_pending_price, start_service_price_discovery
from .pricing_global_publishers import text_image_request
from .provider_chat_codec import (
    chat_target_options,
    parse_response as parse_chat_response,
    chat_vendor,
    conversion_diagnostic,
    response_diagnostic,
    response_shape,
    decode_events as decode_chat_events,
    decode_parsed_response as decode_parsed_chat_response,
    decode_response as decode_chat_response,
    encode_request as encode_chat_request,
    native_search_tool,
    prepare_chat_images,
    response_failure as chat_response_failure,
)
from .telemetry import normalize_routing, usage_tokens, utc_now
from .uni_libero_profile import UNI_HARNESSES
from .provider_output import capture_output, documented_summary_fields
from .provider_qwen_chat import capture_qwen_chat, prepare_qwen_chat
from .provider_output_limit import (POLICY as OUTPUT_LIMIT_POLICY,
    MAX_RETRIES as MAX_OUTPUT_LIMIT_RETRIES, recovery_payload, failure_message as output_limit_message)

MAX_REQUEST_BYTES = 64 * 1024 * 1024
MAX_USAGE_EVENT_BYTES = 2 * 1024 * 1024
MAX_CONNECT_ATTEMPTS = 3
MAX_HTTP_RETRIES = 2
MAX_EMPTY_RETRIES = 1
MAX_ZERO_BYTE_RETRIES = 1
CONNECT_RETRY_BASE_S = 2.5
CONNECT_RETRY_FACTOR = 4.0
CONNECT_RETRY_MAX_S = 12.0
CONNECT_RETRY_JITTER = 0.2
STREAM_IDLE_TIMEOUT_S = 120.0
DEEPSEEK_FILE_LIFETIME_S = 86400
_DEEPSEEK_IMAGE_FORMATS = {
    'image/png': 'png', 'image/jpeg': 'jpg', 'image/gif': 'gif', 'image/webp': 'webp',
}
# Only positively traced connection establishment (or pre-origin proxy drops) can
# be retried. PoolTimeout has no acquisition trace in httpcore 1.0.9.
_PRE_SEND_RETRY_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.ProxyError, httpx.RemoteProtocolError)
_PROXY_TRANSIENT_STATUSES = frozenset((408, 429, 502, 503, 504))
_HTTP_TRANSIENT_STATUSES = frozenset((429, 500, 502, 503, 504, 529))
MAX_ERROR_BODY_BYTES = 1024 * 1024
MAX_CHAT_RESPONSE_BYTES = 16 * 1024 * 1024
CHAT_SSE_TRAILER_GRACE_S = 2.0
_SSE_DONE = re.compile(rb'(?:^|\r?\n)data:[ \t]*\[DONE\][ \t]*\r?\n\r?\n')
_SSE_FRAME_END = re.compile(rb'\r?\n\r?\n')
_CHAT_FINISH_REASONS = frozenset(('stop', 'tool_calls', 'function_call', 'length', 'content_filter'))
_DIAGNOSTIC_ERROR_CLASSES = frozenset((
    'ConnectError', 'ConnectTimeout', 'PoolTimeout', 'ProxyError',
    'RemoteProtocolError', 'LocalProtocolError', 'ReadError', 'ReadTimeout',
    'WriteError', 'WriteTimeout', 'ProtocolError', 'NetworkError',
    'TimeoutException', 'OSError', 'SSLError', 'SSLCertVerificationError', 'SSLEOFError',
    'TimeoutError', 'ConnectionError', 'ConnectionResetError', 'ConnectionAbortedError',
    'ConnectionRefusedError', 'BrokenPipeError', 'EndOfStream',
    'BrokenResourceError', 'ClosedResourceError', 'CancelledError',
    'KeyError', 'TypeError', 'UnicodeError', 'ValueError', 'ArithmeticError',
))


def _error_kind(error):
    name = type(error).__name__
    return name if name in _DIAGNOSTIC_ERROR_CLASSES else 'OtherError'


def _exception_chain(exc):
    chain, seen = [exc], {id(exc)}
    cause = exc.__cause__ or exc.__context__
    while cause is not None and id(cause) not in seen and len(chain) < 5:
        seen.add(id(cause))
        chain.append(cause)
        cause = cause.__cause__ or cause.__context__
    return chain


def _transport_diagnostics(exc, phase):
    """Never serialize exception messages, request objects or trace info."""
    return {'failure_phase': phase, 'exception_type': _error_kind(exc),
            'exception_cause_types': [_error_kind(error) for error in _exception_chain(exc)[1:]]}


def _tls_handshake_failure(exc):
    chain = _exception_chain(exc)
    if any(isinstance(error, ssl.SSLCertVerificationError) for error in chain):
        return 'certificate_verification'
    # AnyIO can wrap an EOF while SSLObject is waiting for more handshake
    # bytes. WANT_READ/WANT_WRITE in the chain is not a protocol rejection.
    ssl_errors = [error for error in chain if isinstance(error, ssl.SSLError)
                  and not isinstance(error, (ssl.SSLWantReadError, ssl.SSLWantWriteError))]
    if any(not isinstance(error, ssl.SSLEOFError)
           and getattr(error, 'reason', None) != 'UNEXPECTED_EOF_WHILE_READING' for error in ssl_errors):
        return 'tls_configuration_or_protocol'
    if ssl_errors or any(isinstance(error, EndOfStream) for error in chain):
        return 'peer_eof'
    if isinstance(exc, httpx.ConnectTimeout):
        return 'connect_timeout'
    if any(isinstance(error, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError))
           for error in chain):
        return 'connection_interrupted'
    return 'unclassified'


def _timeout_detail(exc, phase, budget, *, partial_response=False):
    if not isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return None
    # A request deadline while receiving a response is not a connect failure.
    if isinstance(exc, httpx.ConnectTimeout):
        code, message = 'connect_timeout', '连接模型服务超时，请检查网络与服务地址。'
    elif isinstance(exc, httpx.PoolTimeout):
        code, message = 'connection_pool_timeout', '等待模型连接超时，请稍后重试。'
    elif isinstance(exc, httpx.WriteTimeout):
        code, message = 'request_write_timeout', '向模型服务发送请求超时，未确认请求是否完整送达。'
    else:
        code = 'model_response_timeout'
        message = (f'单次模型请求超过 {budget:g} 秒，未收到完整响应。'
                   '这与整项测评的时间上限分别计算。')
        if partial_response:
            message = '已收到部分模型响应。' + message
    return {'type': 'model_request_timeout', 'code': code, 'phase': phase,
            'timeout_s': budget, 'message': message + ' 本次请求未自动重发，已有执行记录保留。'}


def _connect_retry_delay(attempt: int) -> float:
    base = min(CONNECT_RETRY_MAX_S, CONNECT_RETRY_BASE_S * (CONNECT_RETRY_FACTOR ** (attempt - 1)))
    if CONNECT_RETRY_JITTER > 0:
        base *= random.uniform(1.0 - CONNECT_RETRY_JITTER, 1.0 + CONNECT_RETRY_JITTER)
    return min(CONNECT_RETRY_MAX_S, max(0.0, base))


def _transient_rejection(status, body):
    """Only complete provider rejections; never retry partially generated output."""
    try:
        value = json.loads(body)
    except (ValueError, UnicodeError):
        if status in (502, 504):
            # Upstream gateway/proxy HTML or empty 502/504 pages contain no model output.
            lowered = body.lower() if isinstance(body, (bytes, bytearray)) else b''
            if not any(marker in lowered for marker in (b'"choices"', b'"output"', b'"content"', b'"usage"')):
                return 'provider_temporarily_unavailable'
        return None
    if not isinstance(value, dict) or not value.get('error'):
        return None
    if any(value.get(key) for key in ('choices', 'output', 'content', 'usage')):
        return None
    error = value['error']
    text = (json.dumps(error) if isinstance(error, dict) else str(error)).casefold()
    if any(word in text for word in ('insufficient_quota', 'billing_hard_limit', 'quota_exceeded')):
        return None
    if status in (429, 502, 503, 504, 529):
        return 'provider_temporarily_unavailable'
    if status == 500 and 'high demand' in text and 'temporary error' in text:
        return 'provider_high_demand'
    return None


def _safe_upstream_error(raw, status_code, secrets=()):
    """Extract bounded, redacted structured error info without echoing prompts or keys."""
    code = upstream_type = detail = None
    if raw:
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeError):
            value = None
        if isinstance(value, dict):
            error = value.get('error')
            container = error if isinstance(error, dict) else value
            raw_code = container.get('code')
            raw_type = container.get('type')
            if isinstance(raw_code, str) and re.fullmatch(r'[\w./:-]{1,80}', raw_code):
                code = raw_code
            if isinstance(raw_type, str) and re.fullmatch(r'[\w./:-]{1,80}', raw_type):
                upstream_type = raw_type
            raw_msg = container.get('message') if isinstance(error, dict) else (error if isinstance(error, str) else value.get('message'))
            if isinstance(raw_msg, str) and raw_msg.strip():
                cleaned = ' '.join(raw_msg.split())
                for secret in secrets:
                    if secret:
                        cleaned = cleaned.replace(secret, '[REDACTED]')
                cleaned = re.sub(r'(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+', 'Bearer [REDACTED]', cleaned)
                cleaned = re.sub(r'\bsk-[A-Za-z0-9_-]{12,}', '[REDACTED]', cleaned)
                detail = cleaned[:240]
    tags = [item for item in (upstream_type, code) if item]
    suffix = f'（{"/".join(tags)}）' if tags else ''
    message = f'上游 Chat Completions 返回 HTTP {status_code}{suffix}' + (f'：{detail}' if detail else '。')
    return {'code': code, 'upstream_type': upstream_type, 'message': message}


def _response_retry_delay(response, attempt):
    delay = min(4., .5 * 2 ** (attempt - 1))
    value = response.headers.get('retry-after')
    if value:
        try:
            seconds = float(value)
        except ValueError:
            try:
                date = parsedate_to_datetime(value)
                seconds = (date.replace(tzinfo=date.tzinfo or timezone.utc) - datetime.now(timezone.utc)).total_seconds()
            except (TypeError, ValueError, OverflowError):
                return delay
        if not math.isfinite(seconds):
            return math.inf  # An invalid infinite wait must not trigger immediate retries.
        delay = max(delay, seconds)
    return delay


async def _read_error_body(response):
    """Bound inspection memory; close every body even on disconnect/cancellation."""
    try:
        if response.is_stream_consumed:
            return response.content if len(response.content) <= MAX_ERROR_BODY_BYTES else None
        body = bytearray()
        async for chunk in response.aiter_raw():
            if len(body) + len(chunk) > MAX_ERROR_BODY_BYTES:
                return None
            body.extend(chunk)
        return bytes(body)
    finally:
        await response.aclose()


def _chat_frame_finish_reason(frame):
    decoded = decode_chat_events(frame)
    if decoded is None:
        return None
    events, _ = decoded
    for event in events:
        choices = event.get('choices')
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            reason = choices[0].get('finish_reason')
            if isinstance(reason, str) and reason in _CHAT_FINISH_REASONS:
                return reason
    return None


async def _read_chat_body(response, outcome, *, timeout_s=None, body=None):
    """Wait briefly for usage or [DONE] after a complete Chat SSE finish frame."""
    body = bytearray() if body is None else body
    content_type = response.headers.get('content-type', '').split(';', 1)[0].strip().lower()
    track_frames = response.is_success and content_type == 'text/event-stream'
    loop = asyncio.get_running_loop()
    read_timeout = asyncio.timeout(timeout_s)
    request_deadline = read_timeout.when()
    trailer_deadline = None
    frame_start = 0
    saw_sse_event = False
    try:
        async with read_timeout:
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > MAX_CHAT_RESPONSE_BYTES:
                    raise ValueError('模型响应超过允许大小。')
                previous_size = len(body)
                body.extend(chunk)
                outcome['response_bytes_received'] = len(body)
                if track_frames:
                    scan_start = max(frame_start, previous_size - 3)
                    for boundary in _SSE_FRAME_END.finditer(body, scan_start):
                        if not saw_sse_event and body.find(b'data:', frame_start, boundary.start()) >= 0:
                            frame = body[frame_start:boundary.start()]
                            if not re.fullmatch(rb'[\s\S]*data:[ \t]*\[DONE\][ \t]*', frame):
                                saw_sse_event = True
                        if trailer_deadline is None and body.find(b'"finish_reason"', frame_start, boundary.start()) >= 0:
                            reason = _chat_frame_finish_reason(bytes(body[frame_start:boundary.end()]))
                            if reason is not None:
                                outcome['stream_finish_reason'] = reason
                                trailer_deadline = loop.time() + CHAT_SSE_TRAILER_GRACE_S
                                if request_deadline is not None:
                                    trailer_deadline = min(trailer_deadline, request_deadline)
                        frame_start = boundary.end()
                    if trailer_deadline is not None:
                        # A trailing partial frame may still carry an error or
                        # tool fields. Only finalize on an event boundary.
                        deadline = trailer_deadline if frame_start == len(body) else request_deadline
                        if read_timeout.when() != deadline:
                            read_timeout.reschedule(deadline)
                if _SSE_DONE.search(body, max(0, previous_size - 64)):
                    if track_frames and saw_sse_event and frame_start == len(body):
                        outcome['stream_completion'] = 'sse_done'
                        return bytes(body)
                    decoded = decode_chat_events(bytes(body))
                    if decoded is not None and decoded[1]:
                        outcome['stream_completion'] = 'sse_done'
                        return bytes(body)
    except TimeoutError:
        if not read_timeout.expired() or trailer_deadline is None or frame_start != len(body):
            raise
        # Use the converter's normal EOF validation. No unframed data or
        # timeout before a declared finish may reach the planner.
        outcome['stream_completion'] = 'sse_finish_reason'
    return bytes(body)


class ChatImagePreparationError(RuntimeError):
    pass


class DeepSeekImageFiles:
    """Upload base64 images to DeepSeek Files and reuse them for this gateway session."""

    def __init__(self, client: httpx.AsyncClient):
        self.client = client
        self._cache: dict[tuple[str, str, str], dict] = {}
        self._owned: list[tuple[str, str, str]] = []
        self._lock = asyncio.Lock()
        self._closed = False

    @staticmethod
    def endpoint(base_url: str) -> str:
        base = base_url.rstrip('/')
        if base.endswith('/v1'):
            base = base[:-3]
        return base + '/files'

    async def prepare(self, body: dict, *, base_url: str, api_key: str) -> None:
        authorization = f'Bearer {api_key}'
        async with self._lock:
            if self._closed:
                raise ChatImagePreparationError('DeepSeek 图片会话已关闭。')
            for message in body.get('messages', []):
                content = message.get('content') if isinstance(message, dict) else None
                if not isinstance(content, list):
                    continue
                for index, part in enumerate(content):
                    if not isinstance(part, dict) or part.get('type') != 'image_url':
                        continue
                    image = part.get('image_url')
                    url = image.get('url') if isinstance(image, dict) else None
                    if not isinstance(url, str) or not url.startswith('data:'):
                        continue
                    if image.get('detail') == 'low':
                        continue
                    content[index] = {
                        'type': 'file',
                        'file_id': await self._file_id(url, base_url, authorization),
                    }

    async def _file_id(self, url: str, base_url: str, authorization: str) -> str:
        try:
            prefix, payload = url.split(',', 1)
        except ValueError:
            raise ChatImagePreparationError('DeepSeek 图片 data URL 格式无效。') from None
        media_type = prefix.removeprefix('data:').removesuffix(';base64')
        if not prefix.endswith(';base64') or media_type not in _DEEPSEEK_IMAGE_FORMATS:
            raise ChatImagePreparationError('DeepSeek Files 仅接受 base64 PNG、JPEG、GIF 或 WebP 图片。')
        try:
            data = base64.b64decode(payload, validate=True)
        except (ValueError, TypeError):
            raise ChatImagePreparationError('DeepSeek 图片 base64 数据无效。') from None
        if len(data) > 64 * 1024 * 1024:
            raise ChatImagePreparationError('DeepSeek 图片超过 64 MiB 上传上限。')
        digest = hashlib.sha256(data).hexdigest()
        cache_key = (base_url.rstrip('/'), hashlib.sha256(authorization.encode()).hexdigest(), digest)
        stored = self._cache.get(cache_key)
        if stored is not None and stored['expires_at'] > time.time() + 3600:
            return stored['file_id']

        endpoint = self.endpoint(base_url)
        try:
            response = await self.client.post(
                endpoint,
                headers={'Authorization': authorization},
                data={
                    'purpose': 'user_data',
                    'expires_after[anchor]': 'created_at',
                    'expires_after[seconds]': str(DEEPSEEK_FILE_LIFETIME_S),
                },
                files={'file': (digest + '.' + _DEEPSEEK_IMAGE_FORMATS[media_type], data, media_type)},
                timeout=120,
            )
        except httpx.HTTPError as exc:
            raise ChatImagePreparationError(f'DeepSeek 图片上传失败（{type(exc).__name__}）。') from exc
        if not response.is_success:
            raise ChatImagePreparationError(
                f'DeepSeek 图片上传失败（HTTP {response.status_code}）：{_provider_error(response)}')
        try:
            value = response.json()
            if not isinstance(value, dict):
                raise TypeError
            file_id = value['id']
        except (KeyError, TypeError, ValueError):
            raise ChatImagePreparationError('DeepSeek 图片上传响应缺少文件 ID。') from None
        if not isinstance(file_id, str) or not file_id:
            raise ChatImagePreparationError('DeepSeek 图片上传响应包含无效文件 ID。')
        expires_at = _numeric_expiry(value.get('expires_at'))
        stored = {'file_id': file_id, 'expires_at': expires_at}
        self._cache[cache_key] = stored
        self._owned.append((endpoint, authorization, file_id))
        return file_id

    async def close(self):
        async with self._lock:
            if self._closed:
                return
            self._closed = True
            owned, self._owned = self._owned, []
            self._cache.clear()

        async def delete(endpoint, authorization, file_id):
            try:
                response = await self.client.delete(
                    endpoint + '/' + file_id,
                    headers={'Authorization': authorization}, timeout=1)
                if response.status_code == 404:
                    return True
                value = response.json()
                return response.is_success and isinstance(value, dict) and value.get('deleted') is True
            except Exception:
                return False

        if owned:
            try:
                await asyncio.wait_for(asyncio.gather(*[
                    delete(*record) for record in owned
                ], return_exceptions=True), 3)
            except asyncio.TimeoutError:
                pass


def _provider_error(response: httpx.Response) -> str:
    try:
        value = response.json()
        error = value.get('error') if isinstance(value, dict) else None
        message = error.get('message') if isinstance(error, dict) else error
        if message:
            return str(message)[:300]
    except (TypeError, ValueError):
        pass
    return (response.text or '上游未返回错误说明')[:300]


def _numeric_expiry(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return time.time() + DEEPSEEK_FILE_LIFETIME_S


def with_loopback_no_proxy(environment):
    """Keep planner traffic to the private listener out of ambient proxies."""
    values = []
    for key in ('NO_PROXY', 'no_proxy'):
        values.extend(item.strip() for item in environment.get(key, '').split(',') if item.strip())
    for host in ('127.0.0.1', 'localhost', '::1'):
        if host not in values:
            values.append(host)
    result = dict(environment)
    result['NO_PROXY'] = ','.join(values)
    result['no_proxy'] = result['NO_PROXY']
    return result


def protocol_for(provider: str) -> str:
    return {
        'codex': 'responses',
        'openai': 'responses',
        'compatible': 'chat_completions',
        'anthropic': 'messages',
    }.get(provider, 'unsupported')


def validate_router_pool(config) -> str:
    """Validate the uni Router pool without consuming or requiring saved keys."""
    if config.harness == 'workbench' and config.harness_mode == 'action':
        return 'workbench-direct'
    if config.harness == 'qwen_code' and config.harness_mode == 'autonomous':
        from .qwen_code_harness import validate_qwen_router_targets
        validate_qwen_router_targets(config)
        return 'chat_completions'
    if config.harness != 'uni_robot_agent' or config.harness_mode != 'autonomous':
        raise ValueError('Router 目前支持工作台动作决策、uni-robot-agent 和 Qwen Code 自主模式。')
    active = [target for target in config.router.targets if target.weight > 0]
    if not active:
        raise ValueError('Router 至少需要一个正权重目标。')
    protocols = set()
    for target in active:
        protocol = protocol_for(target.provider)
        if protocol == 'unsupported':
            raise ValueError(f'Router 目标 {target.id} 仅支持 Responses、Chat Completions 或 Claude Messages 协议。')
        if not target.base_url:
            raise ValueError(f'Router 目标 {target.id} 缺少服务地址。')
        protocols.add(protocol)
    if protocols == {'messages'}:
        return 'messages'
    if 'messages' in protocols:
        raise ValueError('Claude Messages 目标不能与 Responses 或 Chat Completions 目标混用；请统一 Messages，或改用 GPT/Qwen/Kimi/DeepSeek 混合池。')
    # Codex CLI always speaks Responses.  Native Responses targets pass through;
    # standard Chat Completions targets are converted inside this loopback gateway.
    return 'responses'


def validate_provider_gateway(config) -> str:
    if config.router.enabled:
        return validate_router_pool(config)
    if config.harness not in UNI_HARNESSES or config.harness_mode != 'autonomous':
        raise ValueError('Provider Gateway 需要 uni-robot-agent 自主模式。')
    if config.provider not in ('codex', 'openai', 'compatible', 'anthropic'):
        raise ValueError('不支持此 uni 模型协议。')
    if not config.model or (config.provider != 'codex' and not config.base_url):
        raise ValueError('uni-robot-agent 直连需要模型名称与服务地址。')
    return 'messages' if config.provider == 'anthropic' else 'responses'


def direct_chat_target(config):
    """A fixed target for every direct provider; no Router sampling."""
    if config.router.enabled:
        raise ValueError('直连目标不能启用 Router。')
    if config.provider == 'codex':
        # Native CLI owns token refresh. It supplies per-request authentication;
        # neither auth.json nor a personal token is read by this gateway.
        return SimpleNamespace(provider='codex', model=config.model, base_url='',
            api_key=SecretStr(''), reasoning=config.reasoning, price=config.price,
            max_output_tokens=config.max_output_tokens, timeout_s=config.timeout_s)
    return RouterTarget(id='direct', weight=1, provider=config.provider,
        model=config.model, base_url=config.base_url, api_key=config.api_key,
        reasoning=config.reasoning, deepseek_thinking=config.deepseek_thinking,
        max_output_tokens=config.max_output_tokens, timeout_s=config.timeout_s, price=config.price)


def _canonical_endpoint(protocol: str, path: str) -> str:
    endpoint = path.strip('/')
    if endpoint.startswith('v1/'):
        endpoint = endpoint[3:]
    allowed = {
        'responses': {'responses', 'responses/compact'},
        'messages': {'messages', 'messages/count_tokens'},
        'chat_completions': {'chat/completions'},
    }
    if endpoint not in allowed.get(protocol, set()):
        raise ValueError('unsupported_endpoint')
    return endpoint


def _request_kind(protocol: str, endpoint: str) -> str:
    if protocol == 'messages' and endpoint == 'messages/count_tokens':
        return 'auxiliary_token_count'
    if protocol == 'responses' and endpoint == 'responses/compact':
        return 'auxiliary_context_compaction'
    return 'generation'


def _upstream_url(base_url: str, endpoint: str) -> str:
    base = base_url.rstrip('/')
    if base.endswith('/v1'):
        base = base[:-3]
    return f'{base}/v1/{endpoint}'


def _event_usage(payload: bytes, content_type: str, stream: bool):
    """Return only resolved model and token counters, never generated content."""
    if not payload or len(payload) > MAX_USAGE_EVENT_BYTES:
        return None, None

    def merge_usage(current, value):
        if not isinstance(value, dict):
            return current
        for key, item in value.items():
            if isinstance(item, dict) and isinstance(current.get(key), dict):
                current[key] = {**current[key], **item}
            elif item is not None:
                current[key] = item
        return current

    try:
        if stream or 'text/event-stream' in content_type:
            decoded = decode_chat_events(payload)
            if decoded is None:
                raise ValueError('not an event stream')
            model, usage = None, {}
            for value in decoded[0]:
                if not isinstance(value, dict):
                    continue
                response = value.get('response') if isinstance(value.get('response'), dict) else {}
                if not response and isinstance(value.get('message'), dict):
                    response = value['message']
                model = value.get('model') or response.get('model') or model
                merge_usage(usage, value.get('usage') or response.get('usage'))
            return model, usage or None
        value = json.loads(payload)
        if isinstance(value, dict):
            response = value.get('response') if isinstance(value.get('response'), dict) else value
            usage = response.get('usage') if isinstance(response.get('usage'), dict) else None
            return response.get('model'), usage
    except (ValueError, TypeError, UnicodeDecodeError):
        pass
    return None, None


class ProviderGateway:
    def __init__(self, config, log=None, router=None):
        self.config = config.model_copy(deep=True)
        self.protocol = validate_provider_gateway(self.config)
        if self.protocol == 'workbench-direct':
            raise ValueError('工作台动作决策不应启动 Provider Gateway。')
        self.routing_mode = 'router' if self.config.router.enabled else 'direct'
        self.router = (router or ProbabilityRouter(self.config.router)) if self.config.router.enabled else None
        self.direct_target = direct_chat_target(self.config) if self.routing_mode == 'direct' else None
        self.log = log
        self.token = secrets.token_urlsafe(32)
        self._server = None
        self._server_task = None
        self._client: httpx.AsyncClient | None = None
        self._deepseek_files: DeepSeekImageFiles | None = None
        self._port: int | None = None
        self._started = False
        self._closed = False
        self._active_handlers = set()
        self._active_outcomes = {}
        self._shutdown_reason = None
        self._close_task = None
        self._shutdown_pending = set()
        self._shutdown_events = []
        self._shutdown_log_failures = 0
        self._drain_timeout_s = 1.0
        self._close_timeout_s = 1.0
        self._prefix = f'/r/{self.protocol}'
        self._client_base_path = '/v1' if self.protocol in ('responses', 'chat_completions') else ''
        self._app = self._make_app()

    def _make_app(self):
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

        gateway = self
        class TrackRequests:
            def __init__(self, app): self.app = app
            async def __call__(self, scope, receive, send):
                if scope['type'] != 'http':
                    return await self.app(scope, receive, send)
                if gateway._closed:
                    return await JSONResponse({'error': {'type': 'gateway_closed'}}, status_code=503)(scope, receive, send)
                task = asyncio.current_task()
                gateway._active_handlers.add(task)
                try:
                    await self.app(scope, receive, send)
                finally:
                    gateway._active_handlers.discard(task)
        app.add_middleware(TrackRequests)

        async def authenticate(request: Request):
            peer = request.client.host if request.client else ''
            if peer not in ('127.0.0.1', '::1', 'localhost'):
                return JSONResponse({'error': {'type': 'forbidden', 'message': '仅允许本机模型客户端。'}}, status_code=403)
            api_key = (request.headers.get('x-api-key') or '').strip()
            authorization = (request.headers.get('authorization') or '').strip()
            supplied = ((request.headers.get('x-tieract-gateway') or '') if self.config.provider == 'codex' and self.routing_mode == 'direct' else
                        api_key or (authorization[7:].strip() if authorization.lower().startswith('bearer ') else ''))
            if not supplied or not hmac.compare_digest(supplied, self.token):
                return JSONResponse({'error': {'type': 'authentication_error', 'message': '本次模型会话令牌无效。'}}, status_code=401)
            return None

        async def forward(request: Request, protocol: str):
            if protocol != self.protocol:
                return JSONResponse({'error': {'type': 'protocol_mismatch', 'message': '本次会话未启用该模型协议。'}}, status_code=404)
            denied = await authenticate(request)
            if denied is not None:
                return denied
            try:
                endpoint = _canonical_endpoint(self.protocol, request.url.path[len(self._prefix):])
            except ValueError:
                return JSONResponse({'error': {'type': 'unsupported_endpoint', 'message': '此会话不开放该模型端点。'}}, status_code=404)
            if request.method != 'POST':
                return JSONResponse({'error': {'type': 'method_not_allowed', 'message': '模型端点只接受 POST。'}}, status_code=405)
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > MAX_REQUEST_BYTES:
                    return JSONResponse({'error': {'type': 'request_too_large', 'message': '模型请求超过本地代理上限。'}}, status_code=413)
            try:
                payload = json.loads(body or b'{}')
            except (ValueError, UnicodeDecodeError):
                return JSONResponse({'error': {'type': 'invalid_request', 'message': '模型请求不是有效 JSON。'}}, status_code=400)
            if not isinstance(payload, dict):
                return JSONResponse({'error': {'type': 'invalid_request', 'message': '模型请求须为 JSON 对象。'}}, status_code=400)

            request_kind = _request_kind(self.protocol, endpoint)
            if self.direct_target is not None:
                target, choice = self.direct_target, None
            else:
                features = request_features(payload) if self.config.router.strategy == 'decision_model' else {}
                target, choice = await self.router.select_for_request(self.config.router, features,
                    generation=request_kind == 'generation', log=self.log)
            target_protocol = protocol_for(target.provider)
            native_chat = self.protocol == 'chat_completions'
            visual_history = None
            if self.config.harness in UNI_HARNESSES:
                from .uni_context import select_context, context_error_detail
                try:
                    payload, visual_history = await asyncio.to_thread(select_context, payload, self.protocol,
                        options=self.config.uni_context, endpoint=endpoint,
                        allow_code_mode_followups=target_protocol in ('chat_completions', 'responses'))
                except ValueError as exc:
                    message, diagnostic = context_error_detail(exc, self.config.uni_context)
                    if self.log is not None:
                        self.log.write('context_rejected', {'protocol': self.protocol, **diagnostic})
                    return JSONResponse({'error': {'type': 'context_policy_error',
                        'message': message, 'reason': diagnostic['reason']}}, status_code=400)
            key = target.api_key.get_secret_value()
            client_stream = bool(payload.get('stream'))
            decode_state = None
            if target_protocol == 'chat_completions' and endpoint == 'responses/compact':
                return JSONResponse({'error': {'type': 'unsupported_endpoint',
                    'message': 'Chat Completions 目标不支持 Responses 上下文压缩端点；请在较小的任务上下文中重试。'}}, status_code=501)
            if request_kind == 'generation':
                if native_chat:
                    try:
                        payload = prepare_qwen_chat(payload, target)
                    except ValueError as exc:
                        return JSONResponse({'error': {'type': 'invalid_request',
                            'message': str(exc)}}, status_code=400)
                    try:
                        if chat_vendor(target) == 'qwen':
                            await asyncio.to_thread(prepare_chat_images, payload, target)
                        elif chat_vendor(target) == 'deepseek':
                            if self._deepseek_files is None:
                                self._deepseek_files = DeepSeekImageFiles(self._client)
                            await self._deepseek_files.prepare(
                                payload, base_url=target.base_url, api_key=key)
                    except Exception as exc:
                        return JSONResponse({'error': {'type': 'chat_image_preparation_error',
                            'message': f'模型图片准备失败：{str(exc)[:300]}'}}, status_code=502)
                elif target_protocol == 'chat_completions':
                    try:
                        payload, decode_state = encode_chat_request(
                            payload, native_search=native_search_tool(target))
                    except (TypeError, ValueError, KeyError) as exc:
                        diagnostic = conversion_diagnostic(exc)
                        if self.log is not None and hasattr(self.log, 'write'):
                            self.log.write('request_conversion_error', {
                                'round': getattr(self.log, 'current_round', 0) or 0,
                                'model': target.model, 'protocol': self.protocol,
                                'upstream_protocol': target_protocol, **diagnostic,
                                'sent_to_provider': False})
                        return JSONResponse({'error': {'type': 'request_conversion_error',
                            'code': diagnostic['code'],
                            'message': '无法整理本次模型请求：' + diagnostic['message']}}, status_code=400)
                    payload = chat_target_options(
                        payload, target,
                        native_search=bool(decode_state and decode_state.get('search_wire_name')))
                    if chat_vendor(target) == 'qwen':
                        payload['stream'] = True
                        payload['stream_options'] = {'include_usage': True}
                    else:
                        payload['stream'] = False
                    try:
                        if chat_vendor(target) == 'qwen':
                            await asyncio.to_thread(prepare_chat_images, payload, target)
                        elif chat_vendor(target) == 'deepseek':
                            if self._deepseek_files is None:
                                self._deepseek_files = DeepSeekImageFiles(self._client)
                            await self._deepseek_files.prepare(
                                payload, base_url=target.base_url, api_key=key)
                    except Exception as exc:
                        return JSONResponse({'error': {'type': 'chat_image_preparation_error',
                            'message': f'模型图片准备失败：{str(exc)[:300]}'}}, status_code=502)
                elif self.protocol == 'responses':
                    payload['model'] = target.model
                    if target.provider != 'codex':
                        payload['max_output_tokens'] = target.max_output_tokens
                    if target.reasoning is not None:
                        if not isinstance(payload.get('reasoning'), dict):
                            payload['reasoning'] = {}
                        payload['reasoning']['effort'] = target.reasoning
                    elif isinstance(payload.get('reasoning'), dict):
                        payload['reasoning'].pop('effort', None)
                else:
                    payload['model'] = target.model
                    payload['max_tokens'] = target.max_output_tokens
                    if target.reasoning is not None:
                        if not isinstance(payload.get('output_config'), dict):
                            payload['output_config'] = {}
                        payload['output_config']['effort'] = target.reasoning
                    elif isinstance(payload.get('output_config'), dict):
                        payload['output_config'].pop('effort', None)
            else:
                payload['model'] = target.model
            outbound_body = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            attempt_id = secrets.token_hex(16)
            started = time.monotonic()
            route = {**choice, 'sampling_unit': 'provider_request'} if choice is not None else None
            upstream_endpoint = 'chat/completions' if target_protocol == 'chat_completions' else endpoint
            upstream_url = _upstream_url(target.base_url, upstream_endpoint)
            if target.provider == 'codex':
                # Fixed official destinations only. Never forward login credentials
                # to a saved/custom model base URL or follow redirects.
                native_auth = request.headers.get('authorization', '')
                if not native_auth.lower().startswith('bearer ') or not native_auth[7:].strip():
                    return JSONResponse({'error': {'type': 'authentication_error', 'message': 'Codex 登录未提供有效凭据。'}}, status_code=401)
                key = native_auth[7:].strip()  # Redact echoed credentials from public output capture.
                upstream_url = ('https://chatgpt.com/backend-api/codex/' + upstream_endpoint
                    if request.headers.get('chatgpt-account-id') else 'https://api.openai.com/v1/' + upstream_endpoint)
            headers = {}
            blocked = {'host', 'authorization', 'x-api-key', 'api-key', 'content-length', 'accept-encoding',
                       'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization', 'te',
                       'trailer', 'transfer-encoding', 'upgrade', 'cookie', 'set-cookie', 'x-tieract-gateway'}
            if native_chat:
                # Do not forward the CLI token and proprietary session headers.
                headers['Accept'] = 'text/event-stream' if client_stream else 'application/json'
            else:
                for name, value in request.headers.items():
                    lower = name.lower()
                    if lower not in blocked and not lower.startswith('x-forwarded-'):
                        headers[name] = value
            if target_protocol == 'messages':
                headers['x-api-key'] = key
            else:
                headers['Authorization'] = native_auth if target.provider == 'codex' else 'Bearer ' + key
            headers['content-type'] = 'application/json'
            headers['accept-encoding'] = 'identity'
            headers['content-length'] = str(len(outbound_body))
            log_id = getattr(self.log, 'id', None)
            round_number = getattr(self.log, 'current_round', 0) or 0
            if self.log is not None and request_kind == 'generation' and configured_quote(target) is None:
                start_service_price_discovery({'provider':target.provider, 'model':target.model,
                                              'base_url':target.base_url, 'api_key':target.api_key})
            start = {'attempt_id': attempt_id, 'call_id': attempt_id, 'request_kind': request_kind,
                'phase': 'agent_inference', 'protocol': self.protocol, 'upstream_protocol': target_protocol,
                'method': 'POST', 'endpoint': endpoint, 'upstream_endpoint': upstream_endpoint,
                'harness': self.config.harness, 'harness_mode': self.config.harness_mode,
                'usage_scope': 'request', 'billing_scope': 'self', 'started_at': utc_now(),
                'round': round_number, 'trace_schema_version': 'robot-routing-trace-v1', 'trace_id': log_id,
                'decision_id': f'{log_id}:round:{round_number}' if log_id else None,
                'parent_call_id': None, 'dispatch_state': 'starting', 'routing': normalize_routing(None),
                'provider': target.provider, 'requested_model': target.model,
                'model': target.model, 'reasoning_effort': target.reasoning,
                'max_output_tokens': target.max_output_tokens,
                'output_limit_policy': OUTPUT_LIMIT_POLICY if target_protocol == 'chat_completions' and not native_chat else None}
            if (urlsplit(target.base_url).hostname=='generativelanguage.googleapis.com' and
                    text_image_request(payload)):
                start['text_image_only']=True
            if route is not None:
                start['probability_router'] = route
            if visual_history is not None:
                start['context_policy'] = visual_history
            if self.log is not None:
                self.log.begin_inference(start, started)
            outcome = {'attempt_id': attempt_id, 'status': 'error', 'http_status': None,
                'model': target.model, 'usage': None, 'upstream_request_id': None,
                'response_complete': False, 'delivery': 'unknown', 'error_type': None,
                'dispatch_state': 'dispatch_started'}
            self._active_outcomes[attempt_id] = outcome
            finished = False

            def finish():
                nonlocal finished
                if finished:
                    return
                finished = True
                self._active_outcomes.pop(attempt_id, None)
                if outcome.get('shutdown_cancel_requested') and outcome.get('status') in ('error', 'cancelled'):
                    outcome['raw_error_type'] = outcome.get('error_type')
                    outcome.update(status='cancelled', cancellation_reason=outcome['shutdown_cancel_reason'])
                outcome['provider_elapsed_s'] = max(0., time.monotonic() - started)
                self._finish_attempt(start, outcome, target, route)

            usage_buffer = bytearray()
            usage_parseable = True
            content_type = ''
            stream = bool(payload.get('stream'))
            connect_attempts = 0
            connection_failures = []
            transport_phase = 'before_response_headers'
            transmission_started = False
            pre_send_confirmed = False
            proxy_connect_status = None
            proxy_connect_sent = False
            origin_request_started = False
            buffered_error_body = None
            request_deadline = started + target.timeout_s
            first_attempt_id = attempt_id
            empty_outcome = dict(outcome)
            http_retries = 0
            output_retries = 0
            empty_retries = 0
            zero_byte_retries = 0

            def start_retry_attempt(**start_extra):
                nonlocal attempt_id, started, start, outcome, finished
                nonlocal connect_attempts, connection_failures
                connect_attempts = 0
                connection_failures = []
                attempt_id = secrets.token_hex(16)
                started = time.monotonic()
                start = {**start, 'attempt_id': attempt_id, 'call_id': attempt_id,
                    'started_at': utc_now(), 'parent_call_id': first_attempt_id,
                    'retry_index': http_retries + output_retries + empty_retries + zero_byte_retries,
                    **start_extra}
                outcome = {**empty_outcome, 'attempt_id': attempt_id}
                finished = False
                self._active_outcomes[attempt_id] = outcome
                if self.log is not None:
                    self.log.begin_inference(start, started)

            async def trace_transport(event, info):
                nonlocal transport_phase, transmission_started, pre_send_confirmed
                nonlocal proxy_connect_status, proxy_connect_sent, origin_request_started
                nonlocal tls_handshake_scope
                # Only fixed event names are used; info can contain credentials.
                operation = event.rsplit('.', 2)[-2] if '.' in event else ''
                phases = {'connect_tcp': 'connect', 'connect_unix_socket': 'connect',
                    'start_tls': 'tls', 'send_request_headers': 'request_headers',
                    'send_request_body': 'request_body',
                    'receive_response_headers': 'response_headers',
                    'receive_response_body': 'response_body'}
                # Require the recognized failure event, not an earlier start
                # that could be stale after a callback or transport change.
                if event.endswith(('.started', '.complete')):
                    pre_send_confirmed = False
                    tls_handshake_scope = None
                if event in ('connection.connect_tcp.failed', 'connection.connect_unix_socket.failed',
                        'connection.start_tls.failed'):
                    pre_send_confirmed = not transmission_started
                    if event == 'connection.start_tls.failed' and pre_send_confirmed:
                        tls_handshake_scope = 'connection'
                if event == 'proxy.start_tls.failed':
                    # HTTP CONNECT establishes a tunnel. The origin POST still
                    # cannot be sent while the tunnel's TLS handshake fails.
                    pre_send_confirmed = (proxy_connect_sent and not origin_request_started
                                          and proxy_connect_status is not None
                                          and 200 <= proxy_connect_status < 300)
                    if pre_send_confirmed:
                        tls_handshake_scope = 'origin_over_connect'
                if event == 'http11.receive_response_headers.failed' and proxy_connect_sent and not origin_request_started:
                    # Proxy dropped the CONNECT tunnel before any origin POST began.
                    pre_send_confirmed = True
                if operation in phases and event.endswith('.started'):
                    transport_phase = phases[operation]
                    if operation in ('send_request_headers', 'send_request_body'):
                        transmission_started = True
                        # Read the method only; never retain proxy URLs, headers
                        # or the trace request object, which may hold credentials.
                        method = getattr(info.get('request'), 'method', None) if isinstance(info, dict) else None
                        if method in (b'CONNECT', 'CONNECT'):
                            proxy_connect_sent = True
                        else:
                            origin_request_started = True
                if (event == 'http11.receive_response_headers.complete'
                        and proxy_connect_sent and not origin_request_started):
                    returned = info.get('return_value') if isinstance(info, dict) else None
                    if isinstance(returned, tuple) and len(returned) >= 2 and type(returned[1]) is int:
                        proxy_connect_status = returned[1]

            try:
                while True:
                    connect_attempts += 1
                    transport_phase = 'before_response_headers'
                    transmission_started = False
                    pre_send_confirmed = False
                    proxy_connect_status = None
                    proxy_connect_sent = False
                    origin_request_started = False
                    tls_handshake_scope = None
                    buffered_error_body = None
                    remaining = request_deadline - time.monotonic()
                    if remaining <= 0:
                        raise httpx.ConnectTimeout('Request budget exhausted before retry')
                    timeout_s = target.timeout_s if (connect_attempts == 1 and http_retries == 0 and output_retries == 0 and empty_retries == 0 and zero_byte_retries == 0) else remaining
                    timeout = httpx.Timeout(timeout_s, connect=min(10, timeout_s), read=min(timeout_s, STREAM_IDLE_TIMEOUT_S))
                    outcome.update(connection_attempts=connect_attempts,
                        dispatch_state='connecting' if connect_attempts == 1 else 'connect_retrying')
                    try:
                        upstream_request = self._client.build_request('POST', upstream_url,
                            params=[] if native_chat else list(request.query_params.multi_items()), headers=headers,
                            content=outbound_body, timeout=timeout,
                            extensions={'trace': trace_transport})
                        response = await asyncio.wait_for(
                            self._client.send(upstream_request, stream=True, follow_redirects=False), remaining)
                    except _PRE_SEND_RETRY_ERRORS as exc:
                        # A traced proxy CONNECT rejection or confirmed pre-send drop
                        # precedes the origin POST. Generic ProxyError, 407, and
                        # uncertain delivery remain non-retryable.
                        proxy_rejected = (isinstance(exc, (httpx.ProxyError, httpx.RemoteProtocolError))
                            and proxy_connect_sent and not origin_request_started
                            and (proxy_connect_status in _PROXY_TRANSIENT_STATUSES
                                 or (isinstance(exc, httpx.RemoteProtocolError) and proxy_connect_status is None)))
                        if not proxy_rejected and (origin_request_started or not pre_send_confirmed):
                            raise
                        if tls_handshake_scope is not None:
                            reason = _tls_handshake_failure(exc)
                            outcome.setdefault('tls_handshake_failures', []).append({
                                'scope': tls_handshake_scope, 'reason': reason,
                                'proxy_connect_status': proxy_connect_status,
                                'origin_request_started': origin_request_started,
                            })
                            if reason not in ('peer_eof', 'connect_timeout', 'connection_interrupted'):
                                raise
                        if proxy_rejected and proxy_connect_status is not None:
                            outcome.setdefault('proxy_connect_failures', []).append(proxy_connect_status)
                        connection_failures.append(_error_kind(exc))
                        outcome['connection_failures'] = list(connection_failures)
                        if self._closed or connect_attempts >= MAX_CONNECT_ATTEMPTS:
                            raise
                        delay = _connect_retry_delay(connect_attempts)
                        if delay >= request_deadline - time.monotonic():
                            raise
                        await asyncio.sleep(delay)
                        continue
                    if response.status_code in _HTTP_TRANSIENT_STATUSES:
                        transport_phase = 'response_body'
                        outcome.update(http_status=response.status_code, delivery='upstream_responded',
                            upstream_request_id=response.headers.get('request-id') or response.headers.get('x-request-id'))
                        buffered_error_body = await asyncio.wait_for(
                            _read_error_body(response), max(.001, request_deadline-time.monotonic()))
                        if buffered_error_body is None:
                            outcome.update(error_type='error_response_too_large')
                            finish()
                            return JSONResponse({'error': {'type': 'provider_gateway_error',
                                'message': '模型服务错误响应过大，请稍后重试。'}}, status_code=502)
                        reason = _transient_rejection(response.status_code, buffered_error_body)
                        delay = _response_retry_delay(response, http_retries+1)
                        if (not self._closed and reason and http_retries < MAX_HTTP_RETRIES
                                and delay < request_deadline-time.monotonic()):
                            # Each actual HTTP rejection gets its own truthful
                            # usage/cost record. Missing usage stays unknown.
                            _, usage = _event_usage(buffered_error_body, response.headers.get('content-type', ''), False)
                            outcome.update(status='error', response_complete=True, usage=usage,
                                error_type='upstream_http_' + str(response.status_code),
                                retry_reason=reason, retry_delay_s=delay)
                            finish()
                            await asyncio.sleep(delay)
                            http_retries += 1
                            start_retry_attempt()
                            continue
                    outcome.update(http_status=response.status_code,
                        upstream_request_id=response.headers.get('request-id') or response.headers.get('x-request-id'),
                        delivery='upstream_responded', dispatch_state='headers_received',
                        connection_attempts=connect_attempts)
                    content_type = response.headers.get('content-type', '')
                    pass_headers = {key: value for key, value in response.headers.items()
                        if key.lower() not in ('content-length', 'transfer-encoding', 'connection', 'keep-alive', 'set-cookie')}

                    if native_chat:
                        response_stream = content_type.split(';', 1)[0].strip().lower() == 'text/event-stream'
                        if not response.is_success or response_stream != client_stream:
                            # Inspect bounded evidence without relaying raw provider
                            # error bodies that could echo private context or keys.
                            transport_phase = 'response_body'
                            raw = buffered_error_body if buffered_error_body is not None else await asyncio.wait_for(
                                _read_error_body(response), max(.001, request_deadline - time.monotonic()))
                            resolved, usage = _event_usage(raw, content_type, response_stream)
                            if resolved:
                                outcome['model'] = resolved
                            if usage:
                                outcome.update(usage=usage, usage_source='upstream')
                            error_payload = {'type': 'chat_stream_mismatch',
                                             'message': '所选模型未按 Qwen Code 请求返回对应的流式或 JSON 响应。'}
                            if not response.is_success:
                                safe_err = _safe_upstream_error(raw, response.status_code, secrets=(key, self.token))
                                outcome.update(response_complete=raw is not None,
                                               error_type='upstream_http_' + str(response.status_code))
                                if safe_err['code']:
                                    outcome['upstream_error_code'] = safe_err['code']
                                if safe_err['upstream_type']:
                                    outcome['upstream_error_type'] = safe_err['upstream_type']
                                error_payload = {'type': outcome['error_type'], 'message': safe_err['message']}
                                if safe_err['code']:
                                    error_payload['code'] = safe_err['code']
                                if safe_err['upstream_type']:
                                    error_payload['upstream_type'] = safe_err['upstream_type']
                                status = response.status_code
                            else:
                                outcome.update(response_complete=raw is not None,
                                               error_type='chat_stream_mismatch')
                                status = 502
                            finish()
                            return JSONResponse({'error': error_payload},
                                status_code=status,
                                headers={'Retry-After': response.headers['retry-after']} if 'retry-after' in response.headers else None)
                        pass_headers.pop('content-encoding', None)
                        break

                    if target_protocol == 'chat_completions':
                        chat_buffer = bytearray()
                        summary_fields = documented_summary_fields(upstream_url, target_protocol, payload)

                        def capture_partial_chat():
                            if response.is_success and chat_buffer:
                                outcome.update(capture_output(chat_buffer, content_type, stream=stream,
                                    complete=False, secrets=(key, self.token), **summary_fields))

                        retry_zero_byte = False
                        try:
                            transport_phase = 'response_body'
                            upstream_body = buffered_error_body if buffered_error_body is not None else await _read_chat_body(
                                response, outcome, timeout_s=max(.001, request_deadline - time.monotonic()),
                                body=chat_buffer)
                        except asyncio.CancelledError:
                            capture_partial_chat()
                            outcome.update(status='cancelled', delivery='upstream_responded', error_type='client_disconnect')
                            finish()
                            raise
                        except BaseException as exc:
                            if (not self._closed
                                    and isinstance(exc, httpx.RemoteProtocolError)
                                    and not outcome.get('response_bytes_received')
                                    and zero_byte_retries < MAX_ZERO_BYTE_RETRIES
                                    and request_deadline - time.monotonic() > 1):
                                outcome.update(status='error', delivery='upstream_responded',
                                    error_type=_error_kind(exc), retry_reason='zero_byte_remote_protocol_error',
                                    **_transport_diagnostics(exc, 'response_body'))
                                finish()
                                retry_zero_byte = True
                            else:
                                capture_partial_chat()
                                timeout_detail = _timeout_detail(exc, 'response_body', target.timeout_s,
                                    partial_response=bool(outcome.get('response_bytes_received')))
                                outcome.update(status='error', delivery='upstream_responded', error_type=_error_kind(exc),
                                    **_transport_diagnostics(exc, 'response_body'))
                                if timeout_detail:
                                    outcome.update(error_type=timeout_detail['code'], request_timeout_s=target.timeout_s)
                                finish()
                                if timeout_detail:
                                    return JSONResponse({'error': timeout_detail}, status_code=504)
                                return JSONResponse({'error': {'type': 'provider_gateway_error',
                                    'message': f'读取 Chat Completions 上游响应失败（{_error_kind(exc)}）；未自动重试。'}}, status_code=502)
                        finally:
                            await response.aclose()
                        if retry_zero_byte:
                            delay = min(1.0, max(0.0, _connect_retry_delay(1)))
                            if delay < request_deadline - time.monotonic():
                                await asyncio.sleep(delay)
                            if self._closed or await request.is_disconnected():
                                raise asyncio.CancelledError('zero_byte_recovery_cancelled')
                            zero_byte_retries += 1
                            start_retry_attempt(retry_reason='zero_byte_remote_protocol_error')
                            continue

                        if not response.is_success:
                            resolved_model, usage = _event_usage(upstream_body, content_type, False)
                            if resolved_model:
                                outcome['model'] = resolved_model
                            if usage:
                                outcome['usage'] = usage
                                outcome['usage_source'] = 'upstream'
                            failure = chat_response_failure(upstream_body)
                            outcome.update(status='error', response_complete=True,
                                error_type='upstream_http_' + str(response.status_code))
                            finish()
                            detail = failure or {'code': 'provider_response_failed',
                                'message': f'上游 Chat Completions 返回 HTTP {response.status_code}。'}
                            return JSONResponse({'error': {'type': detail['code'], 'message': detail['message']}},
                                status_code=response.status_code,
                                headers={'Retry-After': response.headers['retry-after']} if 'retry-after' in response.headers else None)
                        try:
                            # Parse buffered JSON/SSE once off the event loop and reuse
                            # parsed_chat for usage, capture, shape and Responses encoding.
                            parsed_chat = await asyncio.to_thread(parse_chat_response, upstream_body)
                            resolved_model = parsed_chat.get('model')
                            usage = parsed_chat.get('usage') if isinstance(parsed_chat.get('usage'), dict) else None
                            if resolved_model:
                                outcome['model'] = resolved_model
                            if usage:
                                outcome['usage'] = usage
                                outcome['usage_source'] = 'upstream'
                            provider_capture = await asyncio.to_thread(
                                capture_output, upstream_body, content_type, stream=stream,
                                secrets=(key, self.token), parsed_body=parsed_chat, **summary_fields)
                            outcome.update(provider_capture)
                            shape = response_shape(parsed_chat)
                            outcome['response_shape'] = shape
                            finish_reason = parsed_chat['choices'][0].get('finish_reason')
                            # A finished choice without a transport terminator
                            # can be validated, but cannot authorize a new POST.
                            may_replay = outcome.get('stream_completion') != 'sse_finish_reason'
                            if finish_reason == 'length':
                                # No output has been sent to the CLI: even partial
                                # tool arguments remain quarantined in this buffer.
                                if outcome['output_capture']['status'] == 'captured':
                                    outcome['output_capture']['status'] = 'partial'
                                outcome.update(status='error', response_complete=False, transport_complete=True,
                                    error_type='output_limit_exceeded',
                                    incomplete_details={'reason': 'max_output_tokens'},
                                    output_limit_retries=output_retries)
                                recovery = recovery_payload(payload, target,
                                    native_search=bool(decode_state and decode_state.get('search_wire_name')))
                                remaining = request_deadline - time.monotonic()
                                can_retry = (may_replay and output_retries < MAX_OUTPUT_LIMIT_RETRIES
                                    and recovery is not None and remaining > 1)
                                if can_retry:
                                    next_payload, recovery_record = recovery
                                    outcome.update(retry_reason='max_output_tokens',
                                        output_limit_recovery=recovery_record)
                                    finish()
                                    # Cooperate with stop/disconnect before another
                                    # inference; never restart the CLI or the episode.
                                    await asyncio.sleep(0)
                                    if self._closed or await request.is_disconnected():
                                        raise asyncio.CancelledError('output_limit_recovery_cancelled')
                                    output_retries += 1
                                    payload = next_payload
                                    outbound_body = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()
                                    headers['content-length'] = str(len(outbound_body))
                                    start_retry_attempt(retry_reason='max_output_tokens',
                                        output_limit_recovery=recovery_record)
                                    outcome['output_limit_retries'] = output_retries
                                    continue
                                finish()
                                return JSONResponse({'error': {'type': 'output_limit_exceeded',
                                    'code': 'max_output_tokens',
                                    'message': output_limit_message(retried=bool(output_retries),
                                        provider_tools=recovery is None, deadline=remaining <= 1)}}, status_code=400)
                            client_body = await asyncio.to_thread(
                                decode_parsed_chat_response, parsed_chat, decode_state or {})
                            # The planner's Chat bridge uses synthetic reasoning
                            # items to preserve its conversation. Only the actual
                            # upstream response can establish a public summary.
                            captured = await asyncio.to_thread(
                                capture_output, client_body,
                                'text/event-stream' if client_stream else 'application/json',
                                stream=client_stream, secrets=(key, self.token), responses_reasoning_summary=False)
                            captured['reasoning'] = provider_capture['reasoning']
                            if captured.get('output_capture', {}).get('status') == 'limit':
                                # Do not misclassify a >2 MiB payload as empty merely
                                # because telemetry text capture stopped at MAX_CAPTURE_BYTES.
                                has_output = bool(
                                    shape['content_chars']
                                    or shape['tool_calls_count']
                                    or shape['legacy_function_call']
                                )
                            else:
                                has_output = bool((captured.get('public_text') or '').strip()
                                                  or captured.get('public_tool_calls'))
                            outcome['response_shape'] = {**shape, 'converted_has_output': has_output}
                            if (not has_output and finish_reason != 'content_filter'
                                    and self.config.harness in UNI_HARNESSES):
                                # A complete reasoning-only/empty reply cannot advance
                                # robot control. Nothing has been delivered or executed.
                                # Retain its real usage and try the SAME request once.
                                outcome.update(captured)
                                outcome.update(status='error', response_complete=True,
                                    error_type='empty_model_response', empty_response_retries=empty_retries)
                                upstream_empty = (not shape['content_chars'] and not shape['refusal_present']
                                    and not shape['tool_calls_count'] and not shape['legacy_function_call'])
                                native_search = bool(decode_state and decode_state.get('search_wire_name'))
                                can_retry = (may_replay and upstream_empty and not native_search
                                    and empty_retries < MAX_EMPTY_RETRIES
                                    and request_deadline - time.monotonic() > 1)
                                if can_retry:
                                    outcome['retry_reason'] = 'empty_model_response'
                                    finish()
                                    await asyncio.sleep(0)
                                    if self._closed or await request.is_disconnected():
                                        raise asyncio.CancelledError('empty_response_recovery_cancelled')
                                    empty_retries += 1
                                    start_retry_attempt(retry_reason='empty_model_response')
                                    outcome['empty_response_retries'] = empty_retries
                                    continue
                                finish()
                                return JSONResponse({'error': {'type': 'empty_model_response',
                                    'message': '模型未返回公开输出或工具调用，无法继续控制；已保留本次响应诊断及已执行动作。'}},
                                    status_code=400)
                        except (KeyError, TypeError, UnicodeError, ValueError) as exc:
                            if not outcome.get('usage'):
                                resolved_model, usage = await asyncio.to_thread(
                                    _event_usage, upstream_body, content_type, False)
                                if resolved_model:
                                    outcome['model'] = resolved_model
                                if usage:
                                    outcome['usage'] = usage
                                    outcome['usage_source'] = 'upstream'
                            if 'output_capture' not in outcome:
                                outcome.update(await asyncio.to_thread(
                                    capture_output, upstream_body, content_type, stream=stream,
                                    secrets=(key, self.token), **summary_fields))
                            diagnostic = await asyncio.to_thread(response_diagnostic, exc, upstream_body)
                            outcome.update(status='error', response_complete=True,
                                error_type='upstream_response_error' if diagnostic['code'] == 'upstream_response_error' else 'chat_response_conversion_error',
                                response_diagnostic=diagnostic)
                            finish()
                            return JSONResponse({'error': {'type': 'response_conversion_error',
                                'code': diagnostic['code'], 'message': diagnostic['message']}},
                                status_code=502)
                        # Billing evidence comes from the original provider response.
                        # The CLI envelope can insert zero counters or discard cache
                        # TTL/price metadata. Missing upstream evidence stays missing.
                        outcome.update(captured)
                        if finish_reason == 'content_filter':
                            outcome.update(status='error', response_complete=False, transport_complete=True,
                                error_type='content_filter', incomplete_details={'reason': 'content_filter'})
                        else:
                            outcome.update(status='complete', response_complete=True)
                        finish()
                        return Response(content=client_body, status_code=response.status_code,
                            media_type='text/event-stream' if client_stream else 'application/json')
                    break

                async def relay():
                    nonlocal usage_parseable
                    native_done = False
                    tail = b''
                    try:
                        async def chunks():
                            if buffered_error_body is not None:
                                yield buffered_error_body
                            elif native_chat:
                                upstream = response.aiter_bytes()
                                while True:
                                    async with asyncio.timeout(max(0., request_deadline - time.monotonic())):
                                        chunk = await anext(upstream, None)
                                    if chunk is None:
                                        return
                                    yield chunk
                            else:
                                upstream = response.aiter_raw()
                                while True:
                                    async with asyncio.timeout(max(0., request_deadline - time.monotonic())):
                                        chunk = await anext(upstream, None)
                                    if chunk is None:
                                        return
                                    yield chunk
                        async for chunk in chunks():
                            if native_chat:
                                received_bytes = outcome.get('response_bytes_received', 0) + len(chunk)
                                outcome['response_bytes_received'] = received_bytes
                                if received_bytes > MAX_CHAT_RESPONSE_BYTES:
                                    raise ValueError('Chat Completions 响应超过允许大小。')
                            if usage_parseable and len(usage_buffer) + len(chunk) <= MAX_USAGE_EVENT_BYTES:
                                usage_buffer.extend(chunk)
                            else:
                                usage_parseable = False
                                if native_chat and stream:
                                    # Keep a bounded tail for the usage frame even
                                    # when earlier public output exceeds its limit.
                                    if len(chunk) >= MAX_USAGE_EVENT_BYTES:
                                        usage_buffer[:] = chunk[-MAX_USAGE_EVENT_BYTES:]
                                    else:
                                        drop = len(usage_buffer) + len(chunk) - MAX_USAGE_EVENT_BYTES
                                        if drop > 0:
                                            del usage_buffer[:drop]
                                        usage_buffer.extend(chunk)
                                else:
                                    usage_buffer.clear()
                            if native_chat and stream:
                                received = tail + chunk
                                native_done = bool(_SSE_DONE.search(received))
                                tail = received[-64:]
                            yield chunk
                            if native_done:
                                outcome['stream_completion'] = 'sse_done'
                                break
                        outcome['response_complete'] = True
                        outcome['status'] = 'complete' if response.is_success else 'error'
                        if not response.is_success:
                            outcome['error_type'] = 'upstream_http_' + str(response.status_code)
                    except asyncio.CancelledError:
                        if native_done:
                            outcome.update(status='complete', response_complete=True, stream_completion='sse_done')
                        else:
                            outcome.update(status='cancelled', delivery='upstream_responded', error_type='client_disconnect')
                        raise
                    except BaseException as exc:
                        outcome.update(status='error', delivery='upstream_responded', error_type=_error_kind(exc),
                            **_transport_diagnostics(exc, 'response_body'))
                        timeout_detail = _timeout_detail(exc, 'response_body', target.timeout_s,
                                                         partial_response=bool(usage_buffer))
                        if timeout_detail:
                            outcome.update(error_type=timeout_detail['code'], request_timeout_s=target.timeout_s)
                        raise
                    finally:
                        if usage_parseable:
                            raw_usage_bytes = bytes(usage_buffer)
                            offload = len(raw_usage_bytes) > 65536
                            if offload:
                                resolved_model, usage = await asyncio.to_thread(_event_usage, raw_usage_bytes, content_type, stream)
                            else:
                                resolved_model, usage = _event_usage(raw_usage_bytes, content_type, stream)
                            if resolved_model:
                                outcome['model'] = resolved_model
                            if usage:
                                outcome['usage'] = usage
                                outcome['usage_source'] = 'upstream'
                            summary_fields = documented_summary_fields(upstream_url, target_protocol, payload)
                            if native_chat:
                                if offload:
                                    captured, reason = await asyncio.to_thread(
                                        capture_qwen_chat, raw_usage_bytes, content_type, stream=stream,
                                        complete=outcome['response_complete'], secrets=(key, self.token), **summary_fields)
                                else:
                                    captured, reason = capture_qwen_chat(raw_usage_bytes, content_type, stream=stream,
                                        complete=outcome['response_complete'], secrets=(key, self.token), **summary_fields)
                                outcome.update(captured)
                                if outcome.get('status') == 'complete':
                                    if reason == 'length':
                                        outcome['incomplete_details'] = {'reason': 'max_output_tokens'}
                                    elif reason == 'content_filter':
                                        outcome['incomplete_details'] = {'reason': 'content_filter'}
                                    elif reason not in _CHAT_FINISH_REASONS:
                                        outcome.update(status='error', response_complete=False,
                                                       error_type='incomplete_chat_response')
                            else:
                                if offload:
                                    captured_out = await asyncio.to_thread(
                                        capture_output, raw_usage_bytes, content_type,
                                        stream=stream, complete=outcome.get('response_complete', False),
                                        secrets=(key, self.token), **summary_fields)
                                else:
                                    captured_out = capture_output(raw_usage_bytes, content_type,
                                        stream=stream, complete=outcome.get('response_complete', False),
                                        secrets=(key, self.token), **summary_fields)
                                outcome.update(captured_out)
                            incomplete = outcome.get('incomplete_details')
                            if incomplete and outcome.get('status') == 'complete':
                                outcome.update(status='error', response_complete=False, transport_complete=True,
                                    error_type='output_limit_exceeded' if incomplete['reason'] == 'max_output_tokens'
                                               else 'content_filter')
                        else:
                            outcome['output_capture'] = {'version': 1, 'status': 'limit'}
                            if native_chat and stream:
                                boundary = _SSE_FRAME_END.search(usage_buffer)
                                if boundary:
                                    resolved, usage = _event_usage(bytes(usage_buffer[boundary.end():]),
                                                                   content_type, True)
                                    if resolved:
                                        outcome['model'] = resolved
                                    if usage:
                                        outcome.update(usage=usage, usage_source='upstream')
                        finish()
                        await response.aclose()

                return StreamingResponse(relay(), status_code=response.status_code,
                    headers=pass_headers, media_type=None)
            except asyncio.CancelledError:
                outcome.update(status='cancelled', error_type='cancelled_before_headers', delivery='unknown',
                    connection_attempts=connect_attempts)
                finish()
                raise
            except BaseException as exc:
                timeout_detail = _timeout_detail(exc, transport_phase, target.timeout_s)
                outcome.update(status='error', error_type=_error_kind(exc), delivery=outcome.get('delivery', 'unknown'),
                    **_transport_diagnostics(exc, transport_phase),
                    connection_attempts=connect_attempts,
                    dispatch_state='connection_failed' if isinstance(exc, _PRE_SEND_RETRY_ERRORS) and pre_send_confirmed and not origin_request_started else 'failed')
                if timeout_detail:
                    outcome.update(error_type=timeout_detail['code'], request_timeout_s=target.timeout_s)
                finish()
                if timeout_detail:
                    return JSONResponse({'error': timeout_detail}, status_code=504)
                recovery = (f'已进行 {connect_attempts} 次连接尝试；请求是否送达上游无法确认。'
                            if connect_attempts > 1 else '未自动重试。')
                return JSONResponse({'error': {'type': 'provider_gateway_error',
                    'message': f'上游请求失败（{_error_kind(exc)}）；{recovery}',
                    'attempts': connect_attempts}}, status_code=502)

        @app.post('/r/{protocol}/{path:path}')
        async def proxy(protocol: str, path: str, request: Request):
            return await forward(request, protocol)

        return app

    def _finish_attempt(self, start, outcome, target, route):
        if self.log is None:
            return
        model = outcome.get('model') or target.model
        settings = {'provider': target.provider, 'model': model, 'base_url': target.base_url,
                    'api_key':target.api_key}
        quote = configured_quote(target) if model == target.model else None
        if quote is None:
            quote = estimate_quote(settings)
            if model != target.model and quote.get('status') == 'unavailable':
                requested = estimate_quote({**settings, 'model':target.model})
                if (requested.get('status') in ('ready','stale') and
                        (model == requested.get('catalog_model') or model in (requested.get('aliases') or []))):
                    quote = requested
        call = {'call_id': start['attempt_id'], 'trace_id': start.get('trace_id'),
                'provider': target.provider, 'model': model,
                'usage': outcome.get('usage'), 'inference_s': outcome.get('provider_elapsed_s'),
                'protocol':start.get('protocol'), 'upstream_protocol':start.get('upstream_protocol'),
                'usage_source':outcome.get('usage_source'),
                'text_image_only':start.get('text_image_only'),
                'status': outcome.get('status'), 'started_at': start['started_at']}
        token_usage = usage_tokens(call['usage'])
        call.update(token_usage)
        try:
            cost = calculate_call_cost(call, quote)
        except (TypeError, ValueError, ArithmeticError) as exc:
            cost = {'status': 'unavailable', 'currency': 'USD', 'amount_usd': None,
                    'known_amount_usd': 0., 'total_calls': 1, 'missing_calls': 1,
                    'billable_calls': 1, 'warnings': [f'上游用量字段无法按当前计价合同计算：{type(exc).__name__}']}
        record = {**start, **outcome, **token_usage, 'ended_at': utc_now(),
                  # Legacy UI name: elapsed request wall time, not model compute.
                  'inference_s': outcome.get('provider_elapsed_s'),
                  'timing_basis': 'provider_request_wall_time',
                  'pricing': quote, 'usage_tokens': token_usage, 'cost': cost,
                  'response_returned': outcome.get('status') == 'complete' and outcome.get('response_complete') is True,
                  'error': outcome.get('error_type')}
        if route is not None:
            record['probability_router'] = route
        self.log.end_inference(record)
        if start.get('request_kind','generation') == 'generation':
            record_pending_price(self.log, settings, record, quote)

    async def start(self):
        if self._closed:
            raise RuntimeError('Provider Gateway 已关闭。')
        if self._started:
            return self
        self._client = httpx.AsyncClient(follow_redirects=False, trust_env=True)
        config = uvicorn.Config(self._app, host='127.0.0.1', port=0, log_config=None,
            access_log=False, lifespan='off', log_level='critical', server_header=False, date_header=False)
        self._server = uvicorn.Server(config)
        self._server_task = asyncio.create_task(self._server.serve(), name='uni-provider-gateway')
        deadline = asyncio.get_running_loop().time() + 5
        while not self._server.started:
            if self._server_task.done():
                await self._server_task
                raise RuntimeError('Provider Gateway 无法启动 loopback listener。')
            if asyncio.get_running_loop().time() >= deadline:
                await self.close()
                raise TimeoutError('Provider Gateway loopback listener 启动超时。')
            await asyncio.sleep(.01)
        sockets = [sock for server in (self._server.servers or []) for sock in server.sockets or []]
        if not sockets:
            await self.close()
            raise RuntimeError('Provider Gateway 未创建监听 socket。')
        self._port = sockets[0].getsockname()[1]
        self._started = True
        return self

    def client_config(self, config):
        if not self._started:
            raise RuntimeError('Provider Gateway 尚未启动。')
        result = config.model_copy(deep=True)
        result.router.enabled = False
        result.provider = ('codex' if config.provider == 'codex' and self.routing_mode == 'direct'
                           else {'responses': 'openai', 'messages': 'anthropic',
                                 'chat_completions': 'compatible'}[self.protocol])
        if self.protocol == 'chat_completions':
            result.router.targets = []
            result.reasoning = None
        result.api_key = SecretStr(self.token)
        result.base_url = f'http://127.0.0.1:{self._port}{self._prefix}{self._client_base_path}'
        # The CLI waits for the gateway's buffered conversion. A smaller parent
        # timeout used to abort a valid slow Router target before its own limit.
        # Only this loopback transport gets a delivery margin; provider budgets
        # and frozen method configuration are never expanded here.
        targets = [t for t in config.router.targets if t.weight > 0] if self.routing_mode == 'router' else [self.direct_target]
        result.timeout_s = max([config.timeout_s, *(t.timeout_s for t in targets)])
        decision_margin = DECISION_TIMEOUT_S if config.router.enabled and config.router.strategy == 'decision_model' else 0
        object.__setattr__(result, '_gateway_response_wait_s', result.timeout_s + 10 + decision_margin)
        return result

    def _shutdown_event(self, phase):
        event = {'phase': phase, 'reason': self._shutdown_reason,
            'at': utc_now(), 'monotonic_s': time.monotonic(),
            'active_requests': len(self._active_handlers),
            'pending_cleanup_tasks': len(self._shutdown_pending)}
        # Fixed fields only; retain bounded diagnostics even after the run log closes.
        self._shutdown_events.append(event)
        del self._shutdown_events[:-32]
        if self.log is not None and hasattr(self.log, 'write'):
            try:
                self.log.write('gateway_shutdown', dict(event))
            except Exception:
                # Telemetry must not interrupt teardown or a late task callback.
                # Never retain/log exception text: it can contain private paths/data.
                self._shutdown_log_failures += 1

    def _retain_shutdown_task(self, task):
        self._shutdown_pending.add(task)
        def completed(done):
            self._shutdown_pending.discard(done)
            if not done.cancelled(): done.exception()
            self._shutdown_event('pending_task_exited')
        task.add_done_callback(completed)

    async def _bounded_cleanup(self, awaitable, phase):
        task = asyncio.create_task(awaitable)
        done, pending = await asyncio.wait({task}, timeout=self._close_timeout_s)
        if pending:
            task.cancel(self._shutdown_reason)
            self._retain_shutdown_task(task)
            self._shutdown_event(phase + '_timeout')
        else:
            results = await asyncio.gather(task, return_exceptions=True)
            if isinstance(results[0], BaseException): self._shutdown_event(phase + '_error')

    async def close(self, reason='gateway_close'):
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close(reason))
        await asyncio.shield(self._close_task)

    async def _close(self, reason):
        if self._closed: return
        self._closed = True
        self._shutdown_reason = reason if reason in ('episode_limit', 'user_cancel', 'task_cancelled', 'gateway_close') else 'task_cancelled'
        self._shutdown_event('begin')
        handlers = {task for task in self._active_handlers if task is not asyncio.current_task() and not task.done()}
        for outcome in self._active_outcomes.values():
            outcome.update(shutdown_cancel_requested=True, shutdown_cancel_reason=self._shutdown_reason,
                           shutdown_cancel_at=utc_now())
        for task in handlers: task.cancel(self._shutdown_reason)
        self._shutdown_event('handlers_cancel_requested')
        pending = set()
        if handlers:
            _, pending = await asyncio.wait(handlers, timeout=self._drain_timeout_s)
        if pending: self._shutdown_event('drain_timeout')
        else: self._shutdown_event('handlers_drained')
        # Force transport shutdown on timeout; never wait indefinitely for cancellation.
        if self._deepseek_files is not None:
            await self._bounded_cleanup(self._deepseek_files.close(), 'files_close')
        self._shutdown_event('client_close_begin')
        if self._client is not None:
            await self._bounded_cleanup(self._client.aclose(), 'client_close')
        if pending:
            for task in pending: task.cancel(self._shutdown_reason)
            _, remaining = await asyncio.wait(pending, timeout=self._drain_timeout_s)
            for task in remaining: self._retain_shutdown_task(task)
            self._shutdown_event('handlers_remaining' if remaining else 'handlers_drained_after_force')
        if self._server is not None: self._server.should_exit = True
        if self._server_task is not None:
            _, remaining = await asyncio.wait({self._server_task}, timeout=self._close_timeout_s)
            if remaining:
                self._server_task.cancel(self._shutdown_reason)
                _, remaining = await asyncio.wait(remaining, timeout=self._close_timeout_s)
                if remaining:
                    self._retain_shutdown_task(self._server_task)
                    self._shutdown_event('server_remaining')
        self.token = ''
        self._shutdown_event('complete')

    async def __aenter__(self):
        return await self.start()

    async def __aexit__(self, exc_type, exc, tb):
        reason = 'gateway_close'
        if isinstance(exc, asyncio.CancelledError):
            reason = str(exc.args[0]) if exc.args else 'task_cancelled'
        await self.close(reason)
