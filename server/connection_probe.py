"""Non-mutating model and HTTP harness connection probes."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import ipaddress
import json
import re
import socket
import time
from types import SimpleNamespace
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict

from .model_router import target_config
from .provider_chat_codec import chat_target_options, chat_vendor, kimi_family
from .reasoning_catalog import official_service
from .workspace_network import workspace_proxy_enabled

PROBE_TIMEOUT_S = 30.
PROBE_OUTPUT_TOKENS = 384
PROBE_THINKING_OUTPUT_TOKENS = 2048
LOCAL_HOSTS = {'localhost', '127.0.0.1', '::1'}


def _check(kind, label, status, message, *, provider=None, model=None, base_url=None,
           http_status=None, elapsed_ms=None):
    return {'kind': kind, 'label': label, 'status': status, 'message': message,
            'provider': provider, 'model': model, 'base_url': base_url,
            'http_status': http_status, 'elapsed_ms': elapsed_ms,
            'inference_verified':kind=='model' and status=='ok'}


def _redact(value, secret):
    text = ' '.join(str(value or '').split())
    if secret:
        text = text.replace(secret, '[redacted]')
    return text[:400]


def _detail(response, secret):
    try:
        data = response.json()
    except ValueError:
        return _redact(response.text[:800], secret)
    if isinstance(data, dict):
        error = data.get('error')
        if isinstance(error, dict):
            return _redact(error.get('message') or error.get('detail') or error, secret)
        if error:
            return _redact(error, secret)
        for key in ('detail', 'message'):
            if data.get(key):
                return _redact(data[key], secret)
    return ''


def _http_check(response, secret, *, ok_message, warning_statuses=()):
    status = response.status_code
    detail = _detail(response, secret)
    suffix = f'：{detail}' if detail else ''
    if 200 <= status < 300:
        return 'ok', ok_message
    if status in warning_statuses:
        return 'warning', f'服务返回 HTTP {status}{suffix}'
    if status in (401, 403):
        return 'error', f'鉴权失败（HTTP {status}）{suffix}'
    if status == 404:
        return 'error', '接口或模型不存在（HTTP 404）' + suffix
    if status == 429:
        if any(word in detail.lower() for word in ('quota','balance','credit','余额','欠费','额度用尽')):
            return 'error', '服务报告可用额度不足，请检查余额或额度。'
        return 'warning', '服务已限流（HTTP 429），密钥可能有效，请稍后重试。' + suffix
    if 300 <= status < 400:
        return 'error', f'接口返回重定向（HTTP {status}）；请填写最终 API 地址。'
    return 'error', f'服务返回 HTTP {status}{suffix}'


def _endpoint(base, suffix):
    base = base.rstrip('/')
    return base if base.endswith(suffix) else base + suffix


def _inference_check(response, provider, key):
    status, message = _http_check(response, key, ok_message='模型已响应，地址与密钥验证通过。')
    if status != 'ok':
        return status, message
    # An HTTP success can be a login page, proxy notice or provider error.
    # A probe is successful only when the selected protocol actually responds.
    try:
        payload = response.json()
    except ValueError:
        return 'error', '服务未返回模型响应，请检查 API 地址与模型协议。'
    if not isinstance(payload, dict):
        return 'error', '模型响应格式不正确，请检查模型协议。'
    if payload.get('error') or payload.get('status') in ('failed', 'cancelled'):
        return 'error', '模型服务拒绝了验证请求。' + _detail(response, key)
    def text(value):
        return isinstance(value,str) and bool(value.strip())
    def blocks(value,kind):
        return isinstance(value,list) and any(isinstance(p,dict) and p.get('type')==kind and text(p.get('text')) for p in value)
    def function_call(value):
        if not isinstance(value,dict) or not text(value.get('name')): return False
        arguments=value.get('arguments',value.get('input'))
        if isinstance(arguments,str):
            try: arguments=json.loads(arguments)
            except ValueError: return False
        return isinstance(arguments,dict)
    valid=clipped=tool=recognized=False
    if provider == 'compatible':
        choices = payload.get('choices')
        for choice in choices if isinstance(choices,list) else ():
            if not isinstance(choice,dict) or not isinstance(choice.get('message'),dict): continue
            reply=choice['message']
            if reply.get('role') not in (None,'assistant'): continue
            recognized=True
            if choice.get('finish_reason') in ('length','content_filter'): clipped=True;continue
            valid|=text(reply.get('content')) or blocks(reply.get('content'),'text')
            tools=reply.get('tool_calls')
            tool|=isinstance(tools,list) and any(isinstance(t,dict) and function_call(t.get('function')) for t in tools)
    elif provider == 'openai':
        clipped=payload.get('status')=='incomplete'
        if payload.get('status')=='completed':
            recognized=isinstance(payload.get('output'),list)
            for item in payload.get('output') if isinstance(payload.get('output'),list) else ():
                if not isinstance(item,dict): continue
                valid|=item.get('type')=='message' and item.get('role','assistant')=='assistant' and blocks(item.get('content'),'output_text')
                tool|=item.get('type')=='function_call' and function_call(item)
    else:
        clipped=payload.get('stop_reason') in ('max_tokens','pause_turn')
        if payload.get('role','assistant')=='assistant':
            recognized=isinstance(payload.get('content'),list)
            valid=blocks(payload.get('content'),'text') and not clipped
            entries=payload.get('content')
            tool=isinstance(entries,list) and any(isinstance(p,dict) and p.get('type')=='tool_use' and function_call(p) for p in entries)
    if clipped and not valid: return 'warning','服务接受了推理请求，验证回答在结束前被截断；尚未确认完整回复。'
    if tool and not valid: return 'ok','模型已返回有效的工具调用。验证期间未执行工具。'
    if recognized and not valid: return 'warning','模型服务已响应，但未返回可验证的文本或完整工具调用。'
    return (status, message) if valid else ('error', '返回内容与所选模型协议不匹配，请核对服务地址。')


class _ProbeReply(BaseModel):
    model_config=ConfigDict(extra='forbid')
    reply: Literal['OK']

    @classmethod
    def action_schema(cls):
        return cls.model_json_schema()


async def _codex_check(config,label):
    from .agent import codex_action
    from .codex_auth import codex_login_status
    login=codex_login_status()
    if login.get('authenticated') is False:
        return _check('model',label,'error',login['message'],provider='codex',model=config.model)
    started=time.monotonic()
    probe=config.model_copy(update={'timeout_s':min(PROBE_TIMEOUT_S,config.timeout_s)})
    try:
        reply,_=await codex_action(probe,'Return {"reply":"OK"}.',[],response_type=_ProbeReply,
                                   system_prompt='Return a single JSON acknowledgement. No actions or tools.',
                                   schema_name='connection_probe')
        if reply.reply!='OK': raise ValueError('invalid acknowledgement')
        status,message='ok','当前工作区的 Codex 登录已用该模型返回验证回复。'
    except (TimeoutError,ValueError,RuntimeError,OSError) as exc:
        # CLI diagnostics can include private endpoints or credential text. Return a classified reason only.
        hint=str(exc).lower()
        if isinstance(exc,TimeoutError) or '超时' in hint or '秒，已终止' in hint: status,message='warning','Codex 验证已到时限，尚未获得完整回复。'
        elif any(w in hint for w in ('401','403','unauthoriz','forbidden','authentication','login','未登录')):
            status,message='error','当前 Codex 登录未获得该模型的推理权限。'
        elif any(w in hint for w in ('rate limit','quota','usage limit','429')):
            status,message='warning','Codex 报告达到调用限制，请检查订阅额度后重试。'
        elif any(w in hint for w in ('not found','not supported','does not exist','unsupported','不支持')):
            status,message='error','当前 Codex 登录或 CLI 不支持这项模型配置。'
        else: status,message='error','Codex 未返回有效的验证回复，请检查模型、推理强度与工作区登录状态。'
    return _check('model',label,status,message,provider='codex',model=config.model,
                  elapsed_ms=round((time.monotonic()-started)*1000,1))


def _anthropic_endpoint(base):
    base = base.rstrip('/')
    if base.endswith('/messages'):
        return base
    return base + ('/messages' if base.endswith('/v1') else '/v1/messages')


async def _public_target(parsed):
    host = parsed.hostname
    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    try:
        rows = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return False, '无法解析目标主机。'
    addresses = {row[4][0] for row in rows if row[4]}
    if not addresses:
        return False, '目标主机没有可用地址。'
    if any(not ipaddress.ip_address(address).is_global for address in addresses):
        return False, '本机或内网地址只能在实际工作区内验证。'
    return True, ''


async def _model_check(config, label, *, host_scope=False):
    provider = getattr(config, 'provider', None)
    model = str(getattr(config, 'model', '') or '').strip()
    base_url = str(getattr(config, 'base_url', '') or '').rstrip('/')
    if not model and provider!='custom':
        return _check('model', label, 'error', '未填写模型名称。', provider=provider)
    if provider == 'codex':
        if host_scope:
            return _check('model', label, 'warning', 'Codex 本机登录需在工作区内实际调用验证。',
                          provider=provider, model=model, base_url=None)
        return await _codex_check(config,label)
    if provider == 'custom':
        return _check('model', label, 'skipped', '模型由 HTTP Harness 管理；无需独立模型 API。',
                      provider=provider, model=model, base_url=None)
    try:
        parsed = urlsplit(base_url)
        _ = parsed.port
    except ValueError:
        parsed = None
    if (not parsed or parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.query or
            parsed.fragment or parsed.username or parsed.password or parsed.scheme=='http' and parsed.hostname not in LOCAL_HOSTS):
        return _check('model', label, 'error', '模型 API 地址无效。', provider=provider, model=model)
    if host_scope:
        allowed, reason = await _public_target(parsed)
        if not allowed:
            return _check('model', label, 'warning', reason, provider=provider, model=model, base_url=base_url)
    key = config.api_key.get_secret_value()
    if not key and config.harness=='http' and not config.forward_model_key:
        return _check('model', label, 'skipped', '由 HTTP Harness 管理模型凭据。可在实际任务中确认其模型调用。',
                      provider=provider, model=model, base_url=base_url)
    if not key:
        # Workbench and evaluation both call validate_agent_access, which requires this
        # credential even when the model server itself accepts an anonymous request.
        return _check('model', label, 'error', '平台运行此模型需要绑定模型 API Key，请绑定后再验证。',
                      provider=provider, model=model, base_url=base_url)
    headers = {'Content-Type': 'application/json'}
    if provider=='anthropic': headers['anthropic-version']='2023-06-01'
    if key:
        headers.update({'x-api-key': key, 'anthropic-version': '2023-06-01'} if provider == 'anthropic'
                       else {'Authorization': 'Bearer ' + key})
    effort = getattr(config, 'reasoning', None)
    reasoning_native = getattr(config, 'reasoning_native', True)
    configured_budget = getattr(config, 'max_output_tokens', PROBE_THINKING_OUTPUT_TOKENS) or PROBE_THINKING_OUTPUT_TOKENS
    thinking_budget = max(PROBE_OUTPUT_TOKENS, min(int(configured_budget), PROBE_THINKING_OUTPUT_TOKENS))
    if provider == 'anthropic':
        endpoint = _anthropic_endpoint(base_url)
        budget = thinking_budget if (effort and reasoning_native) else PROBE_OUTPUT_TOKENS
        body = {'model': model, 'max_tokens': budget,
                'messages': [{'role': 'user', 'content': 'Reply with OK.'}]}
        if effort and reasoning_native:
            body['output_config'] = {'effort': effort}
    elif provider == 'openai':
        endpoint = _endpoint(base_url, '/responses')
        budget = thinking_budget if (effort and reasoning_native and str(effort).strip().lower() != 'none') else PROBE_OUTPUT_TOKENS
        body = {'model': model, 'input': 'Reply with OK.', 'max_output_tokens': budget, 'store': False}
        if effort and reasoning_native:
            body['reasoning'] = {'effort': effort}
    elif provider == 'compatible':
        endpoint = _endpoint(base_url, '/chat/completions')
        service = official_service(provider, base_url)
        vendor = chat_vendor(config)
        deepseek_thinking = getattr(config, 'deepseek_thinking', 'enabled')
        probe_effort = effort if reasoning_native else None
        # Apply vendor-specific Chat extensions only on documented official endpoints
        # (private OpenAI-compatible aliases must not receive proprietary fields),
        # while still giving thinking-capable models enough output budget to reply OK.
        if service in ('qwen', 'kimi', 'deepseek'):
            if service == 'qwen' and (probe_effort is None or str(probe_effort).strip().lower() == 'none'):
                probe_effort = 'none'
                budget = PROBE_OUTPUT_TOKENS
            elif (service == 'kimi' and kimi_family(config) == 'k2'
                    and not model.lower().rsplit('/', 1)[-1].startswith('kimi-k2.7-code')
                    and (probe_effort is None or str(probe_effort).strip().lower() == 'none')):
                probe_effort = 'none'
                budget = PROBE_OUTPUT_TOKENS
            elif service == 'deepseek' and (deepseek_thinking == 'disabled'
                    or (probe_effort is not None and str(probe_effort).strip().lower() == 'none')):
                budget = PROBE_OUTPUT_TOKENS
            else:
                budget = thinking_budget
            probe_target = SimpleNamespace(
                model=model, base_url=base_url, reasoning=probe_effort,
                deepseek_thinking=deepseek_thinking, max_output_tokens=budget,
            )
            body = chat_target_options(
                {'messages': [{'role': 'user', 'content': 'Reply with OK.'}]},
                probe_target,
            )
        else:
            wants_thinking = (
                vendor in ('qwen', 'kimi', 'deepseek')
                or (probe_effort is not None and str(probe_effort).strip().lower() != 'none')
            )
            budget = thinking_budget if wants_thinking else PROBE_OUTPUT_TOKENS
            limit_field = 'max_completion_tokens' if service == 'openai' else 'max_tokens'
            body = {
                'model': model,
                'messages': [{'role': 'user', 'content': 'Reply with OK.'}],
                'stream': False,
                limit_field: budget,
            }
            if probe_effort is not None:
                body['reasoning_effort'] = probe_effort
    else:
        return _check('model', label, 'error', '未选择受支持的模型协议。', provider=provider, model=model, base_url=base_url)
    started = time.monotonic()
    timeout=min(PROBE_TIMEOUT_S, config.timeout_s)
    try:
        async with asyncio.timeout(timeout), httpx.AsyncClient(timeout=timeout, trust_env=workspace_proxy_enabled(),
                                     follow_redirects=False) as client:
            response = await client.post(endpoint, headers=headers, json=body)
        status, message = _inference_check(response, provider, key)
        if response.status_code == 403 and official_service(provider, base_url) == 'qwen':
            try:
                payload = response.json()
            except ValueError:
                payload = None
            error = payload.get('error', payload) if isinstance(payload, dict) else None
            if isinstance(error, dict) and error.get('code') == 'AccessDenied.Unpurchased':
                message = '百炼拒绝访问该模型（HTTP 403）。请检查该地域是否已开通模型服务，以及当前密钥是否有权使用该模型。'
        check=_check('model', label, status, message, provider=provider, model=model,
                     base_url=base_url, http_status=response.status_code,
                     elapsed_ms=round((time.monotonic() - started) * 1000, 1))
        if status=='ok':
            served=response.json().get('model')
            if isinstance(served,str) and re.fullmatch(r'[\w./:@+-]{1,160}',served) and not (key and key in served):
                check['resolved_model']=served
        return check
    except (TimeoutError,httpx.TimeoutException):
        return _check('model', label, 'warning', f'本次验证在 {timeout:g} 秒内未收到完整回复，可稍后重试。',
                      provider=provider, model=model, base_url=base_url,
                      elapsed_ms=round((time.monotonic() - started) * 1000, 1))
    except (httpx.RequestError, httpx.InvalidURL) as exc:
        message = f'连接失败（{type(exc).__name__}）；请检查网络和 API 地址。'
    return _check('model', label, 'error', message, provider=provider, model=model, base_url=base_url,
                  elapsed_ms=round((time.monotonic() - started) * 1000, 1))


async def _harness_check(config, *, host_scope=False):
    if config.harness != 'http':
        return None
    url = str(config.harness_url or '').strip()
    parsed = urlsplit(url)
    if host_scope and parsed.hostname not in LOCAL_HOSTS:
        allowed, reason = await _public_target(parsed)
        if not allowed:
            return _check('harness', 'HTTP Harness', 'warning', reason, base_url=url)
    if host_scope and parsed.hostname in LOCAL_HOSTS:
        return _check('harness', 'HTTP Harness', 'warning',
                      '本机 Harness 地址需在所属工作区内验证。', base_url=url)
    key = config.harness_api_key.get_secret_value()
    if parsed.hostname not in LOCAL_HOSTS and not key:
        return _check('harness', 'HTTP Harness', 'error',
                      '远程 HTTP Harness 未配置独立鉴权密钥；请重新输入后验证。', base_url=url)
    headers = {'X-TierAct-Connection-Test': '1'}
    if key:
        headers['Authorization'] = 'Bearer ' + key
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=PROBE_TIMEOUT_S, trust_env=workspace_proxy_enabled(),
                                     follow_redirects=False) as client:
            response = await client.request('OPTIONS', url, headers=headers)
            if response.status_code in (404, 405, 501):
                response = await client.get(url, headers=headers)
        status = response.status_code
        if status in (401, 403):
            result, message = 'error', f'Harness 拒绝鉴权（HTTP {status}）。'
        elif 500 <= status:
            result, message = 'error', f'Harness 服务异常（HTTP {status}）。'
        elif 300 <= status < 400:
            result, message = 'warning', f'Harness 返回重定向（HTTP {status}）；请填写最终地址。'
        elif status == 429:
            result, message = 'warning', 'Harness 已限流（HTTP 429）；请稍后重试。'
        else:
            result, message = 'warning', f'Harness 地址可达（HTTP {status}）；未提交动作，鉴权由实际任务验证。'
        return _check('harness', 'HTTP Harness', result, message, base_url=url,
                      http_status=status, elapsed_ms=round((time.monotonic() - started) * 1000, 1))
    except httpx.TimeoutException:
        message = f'Harness 连接超过 {PROBE_TIMEOUT_S:g} 秒。'
    except (httpx.RequestError, httpx.InvalidURL) as exc:
        message = f'Harness 连接失败（{type(exc).__name__}）。'
    return _check('harness', 'HTTP Harness', 'error', message, base_url=url,
                  elapsed_ms=round((time.monotonic() - started) * 1000, 1))


async def probe_agent_connection(config, *, host_scope=False):
    checks = []
    if config.router.enabled:
        targets = [target for target in config.router.targets if target.weight > 0]
        model_checks = await asyncio.gather(
            *(_model_check(target_config(config, target), target.id, host_scope=host_scope) for target in targets))
        checks.extend({**check,'target_id':target.id} for target,check in zip(targets,model_checks))
    else:
        checks.append(await _model_check(config, config.model or '当前模型', host_scope=host_scope))
    harness = await _harness_check(config, host_scope=host_scope)
    if harness is not None:
        checks.append(harness)
    errors = [check for check in checks if check['status'] == 'error']
    warnings = [check for check in checks if check['status'] == 'warning']
    active = [check for check in checks if check['status'] != 'skipped']
    ok = bool(active) and not errors and not warnings
    if not active:
        summary = '没有可验证的模型或 Harness 连接。'
    elif errors:
        summary = f'{len(errors)} 项验证失败' + (f'，{len(warnings)} 项需注意。' if warnings else '。')
    elif warnings:
        summary = f'{len(warnings)} 项尚未完成验证，请查看说明。'
    else:
        summary = '模型连接验证通过。'
    return {'ok': ok, 'summary': summary, 'checked_at': datetime.now(timezone.utc).isoformat(),
            'checks': checks}
