"""Read-only model capability discovery, independent of inference requests.

Codex capabilities come only from its local official models_cache.json. API
capabilities come from explicit service metadata; exact OpenAI documentation
profiles are a labelled fallback, never an inference about arbitrary proxies.
"""
from copy import deepcopy
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import quote, urlsplit

from .workspace_network import workspace_proxy_enabled
from . import pricing_metadata
from .reasoning_catalog import describe_control, documented_capabilities, official_service
import httpx

DISCOVERY_TIMEOUT_S = 8.
CACHE_TTL_S = 300.
CACHE_MAX_ENTRIES = 256
_DISCOVERED = {}
_TOKEN = re.compile(r'^[A-Za-z0-9_.-]{1,64}$')
OPENAI_DOCS = 'https://developers.openai.com/api/docs/models/'
DEEPSEEK_DOCS = 'https://api-docs.deepseek.com/api/list-models/'
ANTHROPIC_DOCS = 'https://platform.claude.com/docs/en/api/models/retrieve'

# Each exact model page was fetched on 2026-10-22. These are API capabilities,
# deliberately separate from Codex's cache (which can additionally offer ultra).
# No prefix/family matching: a future model or a proxy with this name is unknown.
_OPENAI_PROFILES = {
    'gpt-6-astra': (['low', 'medium', 'high', 'xhigh', 'max'], None),
    'gpt-6.1-sol': (['low', 'medium', 'high', 'xhigh', 'max'], 'medium'),
    'gpt-6-sol': (['none', 'low', 'medium', 'high', 'xhigh', 'max'], 'medium'),
    'gpt-6-luna': (['none', 'low', 'medium', 'high', 'xhigh', 'max'], 'medium'),
    'gpt-5.6-sol': (['none', 'low', 'medium', 'high', 'xhigh', 'max'], 'medium'),
    'gpt-5.6-terra': (['none', 'low', 'medium', 'high', 'xhigh', 'max'], 'medium'),
    'gpt-5.6-luna': (['none', 'low', 'medium', 'high', 'xhigh', 'max'], 'medium'),
}


def _settings(config):
    def get(name, default=''):
        return config.get(name, default) if isinstance(config, dict) else getattr(config, name, default)
    provider = get('provider')
    default_url = 'https://api.anthropic.com' if provider == 'anthropic' else 'https://api.openai.com/v1'
    key = get('api_key')
    if hasattr(key, 'get_secret_value'): key = key.get_secret_value()
    return {'provider': provider, 'model': get('model'), 'base_url': get('base_url', default_url),
            'api_key': key if isinstance(key, str) else ''}


def _result(provider, model, *, source='unavailable', message='未获得明确的能力元数据；可保留服务默认值或手动填写推理强度。'):
    return {'provider': provider, 'model': model, 'levels': None, 'default_level': None,
            'source': source, 'verified': False, 'reasoning_supported': None,
            'thinking_modes': [], 'message': message, 'reasoning_control':'unspecified'}


def _levels(value):
    if not isinstance(value, list): return None
    values = [item.get('effort', item.get('value')) if isinstance(item, dict) else item for item in value]
    if any(not isinstance(item, str) or not _TOKEN.fullmatch(item) for item in values): return None
    return list(dict.fromkeys(values))


def _listed_model(entries,model):
    rows=[row for row in entries if isinstance(row,dict)]
    exact=next((r for r in rows if r.get('id',r.get('slug'))==model),None)
    if exact is not None: return exact
    aliases=[r for r in rows if isinstance(r.get('aliases'),list) and model in r['aliases']]
    return aliases[0] if len(aliases)==1 else {}


def parse_model_capabilities(metadata, *, provider, model, source='service_metadata', source_url=None):
    """Normalize explicit Codex, DeepSeek, Claude or compatible metadata only.

    Lists select an exact model ID/slug. Single-model retrieve endpoints can
    resolve aliases, so the requested label remains unchanged in the result.
    """
    result = _result(provider, model, source=source)
    if not isinstance(metadata, dict): return result
    if isinstance(metadata.get('data'),dict): metadata=metadata['data']
    for key in ('data', 'models'):
        if isinstance(metadata.get(key), list):
            metadata = _listed_model(metadata[key],model)
            break
    model_id=metadata.get('id') or metadata.get('slug')
    if isinstance(model_id,str) and model_id!=model and re.fullmatch(r'[\w./:@+-]{1,256}',model_id):
        result['resolved_model']=model_id
    capabilities = metadata.get('capabilities') if isinstance(metadata.get('capabilities'), dict) else {}
    reasoning = metadata.get('reasoning', capabilities.get('reasoning'))
    reasoning = reasoning if isinstance(reasoning, dict) else {}
    effort = metadata.get('effort') if isinstance(metadata.get('effort'), dict) else capabilities.get('effort', reasoning.get('effort', {}))
    effort = effort if isinstance(effort, dict) else {}
    levels = None
    schema = metadata.get('reasoning_effort') or capabilities.get('reasoning_effort')
    schema = schema if isinstance(schema,dict) else {}
    for value in (metadata.get('supported_reasoning_levels'), metadata.get('supported_reasoning_efforts'),
                  metadata.get('supported_reasoning_effort'), metadata.get('reasoning_levels'), metadata.get('levels'),
                  capabilities.get('supported_reasoning_levels'),
                  effort.get('supported_levels'), reasoning.get('supported_levels'),schema.get('enum')):
        parsed = _levels(value)
        if parsed is not None: levels = parsed; break
    if levels is None and effort:
        flags = {key: value['supported'] for key, value in effort.items()
                 if isinstance(value, dict) and isinstance(value.get('supported'), bool) and _TOKEN.fullmatch(key)}
        if flags: levels = [key for key, supported in flags.items() if supported]
        elif effort.get('supported') is False: levels = []
    flag=metadata.get('supports_reasoning',metadata.get('reasoning_supported'))
    if levels is None and (flag is False or reasoning.get('supported') is False):
        levels = []
    thinking = capabilities.get('thinking', metadata.get('thinking'))
    thinking = thinking if isinstance(thinking, dict) else {}
    modes = _levels(metadata.get('thinking_modes'))
    if modes is None:
        types = thinking.get('types') if isinstance(thinking.get('types'), dict) else {}
        modes = [key for key, value in types.items() if isinstance(value, dict) and value.get('supported') is True and _TOKEN.fullmatch(key)]
    control = metadata.get('reasoning_control', capabilities.get('reasoning_control', reasoning.get('control')))
    if control in ('fixed', 'toggle'):
        levels = []
        if not modes:
            modes = ['enabled', 'disabled'] if control == 'toggle' else ['enabled']
    elif metadata.get('supports_reasoning_effort') is False or schema.get('supported') is False:
        levels = []
    supported = next((value for value in (flag, reasoning.get('supported'), thinking.get('supported')) if isinstance(value, bool)), None)
    if flag is False or reasoning.get('supported') is False or modes == ['disabled']:
        supported, levels, modes = False, [], []
    elif supported is None and modes:
        supported = True
    elif supported is None and isinstance(effort.get('supported'), bool):
        supported = effort['supported']
    if supported is None and levels is None:
        params=metadata.get('supported_parameters')
        if isinstance(params,list) and any(param in ('reasoning','reasoning_effort') for param in params):
            supported=True
    if supported is None and levels is not None: supported = any(level != 'none' for level in levels)
    if source == 'deepseek_models_api' and levels:
        modes = modes or ['enabled', 'disabled']
    default=metadata.get('default_reasoning_level',metadata.get('default_reasoning_effort',
        metadata.get('default_level', effort.get('default_level', reasoning.get('default_level',schema.get('default'))))))
    result.update(levels=levels, default_level=default if isinstance(default, str) and levels is not None and default in levels else None,
                  thinking_modes=modes, reasoning_supported=supported,
                  verified=levels is not None or supported is not None or bool(modes))
    result = describe_control(result)
    if result['verified']:
        result['message'] = '能力来自服务明确返回的模型元数据；未发送推理请求。'
        if result['reasoning_control'] == 'fixed':
            result['message'] += ' 当前端点使用固定的推理设置。'
        elif result['reasoning_control'] == 'toggle':
            result['message'] += ' 当前端点声明了思考开关。'
        elif result['reasoning_control'] == 'unspecified':
            result['message'] += ' 服务未声明具体强度列表，可保留默认值。'
    if source_url and source_url in (DEEPSEEK_DOCS, ANTHROPIC_DOCS): result['source_url'] = source_url
    return result


def codex_cache_path():
    """Only the non-secret model catalog is accessed; never read login files."""
    directory = Path(os.environ['CODEX_HOME']) if os.environ.get('CODEX_HOME') else Path.home() / '.codex'
    return directory / 'models_cache.json'


def _codex(settings):
    result = _result(settings['provider'], settings['model'], source='codex_models_cache')
    try: metadata = json.loads(codex_cache_path().read_text(encoding='utf-8'))
    except FileNotFoundError:
        result['message'] = '本机 Codex 模型缓存不存在；请在 Codex 中刷新模型目录后重试，或手动填写强度。'
        return result
    except (OSError, ValueError, UnicodeError):
        result['message'] = '本机 Codex 模型缓存无法读取或不是有效 JSON；请刷新模型目录后重试。'
        return result
    result = parse_model_capabilities(metadata, provider=settings['provider'], model=settings['model'], source='codex_models_cache')
    result['message'] = ('能力来自本机 Codex 官方模型缓存的精确 slug；未验证登录状态。' if result['verified'] else
                         '本机 Codex 模型缓存未声明此精确模型的推理强度；请刷新模型目录或手动填写。')
    return result


def _base_url(settings):
    value = settings['base_url']
    if not isinstance(value, str): raise ValueError('invalid endpoint')
    parsed = urlsplit(value)
    _ = parsed.port
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('invalid endpoint')
    if parsed.scheme == 'http' and parsed.hostname not in ('localhost', '127.0.0.1', '::1'):
        raise ValueError('remote endpoint requires HTTPS')
    return value.rstrip('/'), parsed.hostname


def _metadata_request(settings, base):
    key = settings['api_key']
    anthropic = settings['provider'] == 'anthropic'
    if anthropic and not base.endswith('/v1'):
        base += '/v1'
    headers = {}
    if key:
        headers = ({'x-api-key':key, 'anthropic-version':'2023-06-01'} if anthropic
                   else {'Authorization':'Bearer ' + key})
    listing = base + '/models'
    return listing, listing + '/' + quote(settings['model'], safe=''), headers


async def discover_endpoint_price(config):
    """Fetch only the selected service's exact model resource, within a small body budget."""
    import asyncio
    settings = _settings(config)
    if not pricing_metadata.discovery_key(settings):
        return None
    base, hostname = _base_url(settings)
    if not settings['api_key'] and hostname not in ('localhost', '127.0.0.1', '::1'):
        return None
    _, endpoint, headers = _metadata_request(settings, base)
    async with asyncio.timeout(DISCOVERY_TIMEOUT_S):
        async with httpx.AsyncClient(timeout=DISCOVERY_TIMEOUT_S, trust_env=workspace_proxy_enabled(), follow_redirects=False) as client:
            async with client.stream('GET', endpoint, headers=headers) as response:
                if not response.is_success:
                    return None
                body = bytearray()
                async for chunk in response.aiter_bytes(16384):
                    if len(body) + len(chunk) > 262144:
                        return None
                    body.extend(chunk)
                return pricing_metadata.observe(settings, json.loads(body), response_url=str(response.url))


def _profile(settings,resolved_model=None):
    profile=documented_capabilities(settings, resolved_model)
    if profile:
        return describe_control({**_result(settings['provider'],settings['model']),**profile,
            'message':'已根据该服务和模型的官方文档读取推理设置。'})
    exact=resolved_model or settings['model']
    if (official_service(settings['provider'],settings['base_url'])!='openai' or exact not in _OPENAI_PROFILES):
        return None
    levels, default = _OPENAI_PROFILES[exact]
    return describe_control({**_result(settings['provider'], settings['model']), 'levels': list(levels), 'default_level': default,
            'reasoning_supported': True, 'verified': True, 'source': 'official_docs_2026-10-22',
            'source_url': OPENAI_DOCS + exact,
            'message': '能力来自 2026-10-22 核对的精确模型官方 API 文档；不代表已验证账户访问权限。'})


def _cache_key(settings):
    fingerprint = hashlib.sha256(settings['api_key'].encode()).hexdigest()
    return settings['provider'], settings['model'], settings['base_url'], fingerprint


def _prune_discovered(now):
    expired = [key for key, (stamp, _) in list(_DISCOVERED.items()) if now - stamp >= CACHE_TTL_S]
    for key in expired:
        _DISCOVERED.pop(key, None)
    overflow = len(_DISCOVERED) - CACHE_MAX_ENTRIES
    if overflow > 0:
        for key, _ in sorted(_DISCOVERED.items(), key=lambda item: item[1][0])[:overflow]:
            _DISCOVERED.pop(key, None)


def cached_model_capabilities(config):
    """Synchronous serialization guard: no HTTP, no inferred proxy capabilities."""
    settings = _settings(config)
    if settings['provider'] == 'codex': return _codex(settings)
    key = _cache_key(settings)
    stored = _DISCOVERED.get(key)
    if stored is not None:
        if time.monotonic() - stored[0] < CACHE_TTL_S:
            return deepcopy(stored[1])
        _DISCOVERED.pop(key, None)
    return _profile(settings) or _result(settings['provider'], settings['model'])


async def discover_model_capabilities(config):
    settings = _settings(config)
    if settings['provider'] == 'codex': return _codex(settings)
    provider, model, key = settings['provider'], settings['model'], settings['api_key']
    result = _result(provider, model)
    try: base, hostname = _base_url(settings)
    except ValueError:
        result['message'] = '元数据服务地址无效；请使用不含账号、参数或密钥的 HTTP(S) 地址，远程连接须使用 HTTPS。'
        return result
    if provider not in ('openai', 'compatible', 'anthropic'):
        result['message'] = '模型由 HTTP harness 管理，未定义独立模型元数据接口；可使用服务默认值或手动填写推理强度。'
        return result
    service=official_service(provider,base)
    if not key and hostname not in ('localhost', '127.0.0.1', '::1') and service!='openrouter':
        result = _profile(settings) or result
        result['message'] = '未提供 API Key，未查询远程元数据。' + result['message']
        result['metadata_status']='credentials_missing'
        return result
    deepseek = service=='deepseek' and provider in ('compatible', 'openai')
    source = 'deepseek_models_api' if deepseek else 'anthropic_models_api' if service=='anthropic' else 'service_metadata'
    docs = DEEPSEEK_DOCS if deepseek else ANTHROPIC_DOCS if service=='anthropic' else None
    listing, exact_endpoint, headers = _metadata_request(settings, base)
    endpoint = listing if deepseek else exact_endpoint
    openrouter = service=='openrouter' and re.fullmatch(r'[\w.-]+/[\w.:-]+', model)
    if openrouter: endpoint=listing+'/'+quote(model,safe='/')+'/endpoints'
    failure = None
    state='unavailable'
    try:
        async with asyncio.timeout(DISCOVERY_TIMEOUT_S*2), httpx.AsyncClient(timeout=DISCOVERY_TIMEOUT_S, trust_env=workspace_proxy_enabled(), follow_redirects=False) as client:
            response = await client.get(endpoint, headers=headers)
            # Compatible servers may expose only the standard list endpoint.
            if response.status_code in (404, 405) and not (deepseek or openrouter):
                endpoint = listing
                response = await client.get(endpoint, headers=headers)
            response.raise_for_status()
            try: metadata = response.json()
            except ValueError: failure = '模型元数据接口未返回有效 JSON。'
            else:
                if endpoint == exact_endpoint:
                    pricing_metadata.observe(settings, metadata, response_url=str(response.url))
                if openrouter and isinstance(metadata,dict):
                    entry = metadata.get('data')
                    if isinstance(entry,dict) and entry.get('id')==model:
                        endpoints=entry.get('endpoints')
                        if isinstance(endpoints,list) and any(
                            isinstance(r,dict) and isinstance(r.get('supported_parameters'),list)
                            and 'reasoning' in r['supported_parameters'] for r in endpoints
                        ):
                            metadata={**entry,'supports_reasoning':True}
                result = parse_model_capabilities(metadata, provider=provider, model=model, source=source, source_url=docs)
                state='read'
                if (isinstance(metadata,dict) and metadata.get('error')) or not isinstance(metadata,dict):
                    state='unavailable';failure='服务返回了错误或无效的模型元数据。'
                elif (endpoint==exact_endpoint and result['levels'] is None and result['reasoning_control']=='unspecified'
                      and not _profile(settings,result.get('resolved_model'))):
                    # Some self-hosted APIs return only an ID on retrieve but richer per-model capabilities on list.
                    try:
                        rows=await client.get(listing, headers=headers)
                        listed=rows.json() if rows.is_success else {}
                        if isinstance(listed,dict) and isinstance(listed.get('data',listed.get('models')),list):
                            alternative=parse_model_capabilities(listed,provider=provider,model=model,source=source,source_url=docs)
                            if alternative['levels'] is not None or not result['verified'] and alternative['verified']:
                                if result.get('resolved_model'): alternative.setdefault('resolved_model',result['resolved_model'])
                                result=alternative
                    except (ValueError,httpx.RequestError):
                        pass
                if openrouter and result['verified']: result['source_url']='https://openrouter.ai/docs/api/api-reference/endpoints/list-all-endpoints-for-a-model'
                if isinstance(metadata,dict) and isinstance(metadata.get('data',metadata.get('models')),list):
                    entries=metadata.get('data',metadata.get('models'))
                    if not _listed_model(entries,model):
                        state='not_found';failure='当前服务返回的模型目录未列出这个 ID。'
    except httpx.HTTPStatusError as exc:
        status=exc.response.status_code
        state='unauthorized' if status in (401,403) else 'not_found' if status==404 else 'unavailable'
        failure=f'模型元数据查询返回 HTTP {status}；请检查访问权限、模型 ID 和服务接口。'
    except (httpx.TimeoutException,TimeoutError): failure = f'模型元数据查询超过 {DISCOVERY_TIMEOUT_S:g} 秒；请检查网络后重试。'
    except (httpx.RequestError, httpx.InvalidURL) as exc: failure = f'模型元数据查询连接失败（{type(exc).__name__}）；请检查网络和服务地址。'
    if failure or result['levels'] is None and result['reasoning_control']=='unspecified':
        resolved=result.get('resolved_model')
        profile = _profile(settings,resolved)
        if profile is not None:
            result=profile
            if resolved: result['resolved_model']=resolved
            result['message'] = (failure or '模型接口没有返回推理强度字段。') + result['message']
        elif failure: result = _result(provider, model, source=source, message=failure + ' 可使用服务默认值或手动填写强度。')
    if key and any(key in str(value) for value in (result.get('levels'), result.get('default_level'), result.get('thinking_modes'),result.get('resolved_model'))):
        result = _result(provider, model, source=source, message='服务返回的能力字段包含凭据信息，已拒绝展示；请检查元数据接口。')
    result=describe_control({**result,'metadata_status':state})
    now = time.monotonic()
    _DISCOVERED[_cache_key(settings)] = (now, deepcopy(result))
    _prune_discovered(now)
    return result


async def discover_router_capabilities(config):
    from .model_router import target_config
    async def one(target):
        try:
            profile=await discover_model_capabilities(target_config(config,target))
        except (ValueError,ConnectionError,httpx.HTTPError):
            profile=_result(target.provider,target.model,message='这一路的元数据暂时无法读取。')
            profile['metadata_status']='unavailable'
        return {**profile,'target_id':target.id,'label':target.model}
    return {'models':await asyncio.gather(*(one(t) for t in config.router.targets if t.weight>0))}
