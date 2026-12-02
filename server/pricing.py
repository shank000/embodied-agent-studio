"""Hourly public price discovery and immutable per-call price selection."""
import asyncio
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from .data_paths import data_path
import tempfile
from threading import RLock
import time
from urllib.parse import urlsplit

from .holiday_calendar import calendar_status as holiday_calendar_status
from .pricing_sources import (
    fetch_official_prices as fetch_core_prices, QWEN_BEIJING_FALLBACK, supplement_qwen4_plan_cache,
)
from .pricing_metadata import lookup as service_metadata_quote
from .pricing_discovery import service_discovery
from .pricing_global_publishers import regional_xai
from .pricing_publishers import PUBLISHER_SOURCES, bundled_publisher_prices, fetch_publisher_prices, publisher_for_endpoint

REFRESH_INTERVAL_S = 3600
DISPLAY_FX = {'cny_per_usd':6.6719,'date':'2026-11-13',
              'source_url':'https://api.frankfurter.dev/v2/providers/ecb/rate/usd/cny'}
CACHE_PATH = data_path('artifacts', 'pricing', 'catalog.json')
PROVIDERS = ('openai', 'deepseek', 'anthropic', 'qwen', *PUBLISHER_SOURCES)
SOURCE_URLS = {'openai': 'https://developers.openai.com/api/docs/pricing',
               'deepseek': 'https://api-docs.deepseek.com/quick_start/pricing/',
               'anthropic': 'https://platform.claude.com/docs/en/about-claude/pricing',
               'qwen': 'https://www.alibabacloud.com/help/en/model-studio/model-pricing', **PUBLISHER_SOURCES}


async def fetch_official_prices(provider):
    if provider in PUBLISHER_SOURCES:
        return await fetch_publisher_prices(provider)
    return await fetch_core_prices(provider)


def packaged_catalogs():
    catalogs = {}
    for name in ('pricing_core_snapshot.json','pricing_qwen_snapshot.json'):
        path = Path(__file__).with_name(name)
        if path.is_file():
            data = json.loads(path.read_text(encoding='utf-8'))
            sources = data.get('providers') or {data['provider']: data}
            catalogs.update({p: {**v, 'packaged': True} for p,v in sources.items() if p in PROVIDERS})
    for p in PUBLISHER_SOURCES:
        entry = bundled_publisher_prices(p)
        if entry and entry.get('models'):
            catalogs[p] = {**entry, 'packaged': True}
    return catalogs


def exact_price(entry, model):
    rows = entry.get('models', ())
    direct = [r for r in rows if r.get('model') == model]
    matches = direct or [r for r in rows if model and model in (r.get('aliases') or ())]
    return matches[0] if len(matches) == 1 else None


def supplement_verified_terms(current, packaged):
    """Keep independently verified model-card terms when the live price table agrees."""
    if current.get('provider') not in ('openai','anthropic','deepseek') or not packaged:
        return current
    rows=[]
    for item in current.get('models', ()):
        old=exact_price(packaged,item['model'])
        if not old:
            rows.append(item);continue
        published={k:v for k,v in item.items() if k.endswith('_per_million')}
        if not published or any(old.get(k)!=v for k,v in published.items()):
            rows.append(item);continue
        row=dict(item)
        today_iso = utc_now()[:10]
        for k in ('aliases','input_limit_basis','long_context_source_url','long_context_threshold'):
            if k in old:row.setdefault(k,old[k])
        if 'valid_through' in old and str(old['valid_through'])[:10] >= today_iso:
            row.setdefault('valid_through', old['valid_through'])
        if row.get('long_context_threshold') and old.get('long_context_rates')==row.get('long_context_rates'):
            row['unsupported']={k:v for k,v in (row.get('unsupported') or {}).items() if k!='long_context'}
        rows.append(row)
    return {**current,'models':rows}


def official_reference(catalogs, model):
    # A custom host may bill a different price. Match only a published,
    # unambiguous identity, and keep the estimate out of actual API spend.
    if not isinstance(model,str) or not model: return None
    matches = []
    for vendor in ('openai','anthropic','deepseek','kimi','kimi-intl','zhipu','zhipu-intl','qwen','xai','gemini','mistral'):
        row = exact_price(catalogs.get(vendor,{}),model)
        if row: matches.append((vendor,row))
    if len(matches)==1:
        vendor,row=matches[0]
        # A price with no specified region would silently pick the wrong tariff.
        return (vendor,row) if not row.get('regions') else None
    if not matches and '/' in model:
        row = exact_price(catalogs.get('openrouter',{}),model)
        if row: return 'openrouter',row
    return None


def _qwen_region(host):
    if not host: return None
    host = host.lower()
    standard = {'dashscope.aliyuncs.com': 'china-beijing', 'dashscope-intl.aliyuncs.com': 'singapore',
                'dashscope-us.aliyuncs.com': 'us', 'cn-hongkong.dashscope.aliyuncs.com': 'hong-kong'}
    if host in standard:
        return standard[host]
    parts = host.split('.')
    if len(parts) != 5 or parts[2:] != ['maas','aliyuncs','com'] or not parts[0]:
        return None
    return {'cn-beijing':'china-beijing','ap-southeast-1':'singapore','ap-northeast-1':'japan',
            'eu-central-1':'eu','us-east-1':'us','cn-hongkong':'hong-kong'}.get(parts[1])


def utc_now():
    return datetime.now(timezone.utc).isoformat()


# Known subscription endpoints only identify the region of a comparable
# public API tariff. They do not establish Credits or subscription charges.
_QWEN_PLAN_REGIONS = {
    'token-plan.maas.qianwenaiapi.com': 'china-beijing',
    'token-plan.cn-beijing.maas.aliyuncs.com': 'china-beijing',
    'token-plan.ap-southeast-1.maas.aliyuncs.com': 'singapore',
}
_QWEN_API_PATHS = ('/compatible-mode/v1', '/api/v1', '/apps/anthropic', '/apps/anthropic/v1')


def configured_tariff(settings):
    price = settings.get('price')
    if not isinstance(price, dict):
        return None
    source = price.get('source')
    rates = {name: price.get(name) for name in ('input', 'output', 'cached_input')}
    if (not isinstance(source, str) or not source.strip() or len(source) > 500 or
            any(type(value) not in (int, float) or not 0 <= value < float('inf')
                for name, value in rates.items() if name != 'cached_input' or value is not None)):
        return None
    provider = settings.get('provider', settings.get('kind'))
    endpoint = settings.get('base_url') or settings.get('endpoint') or settings.get('url') or ''
    # Only the actual direct API origin can establish an upstream cash receipt.
    biller = None if settings.get('harness') == 'http' else publisher_for_endpoint(endpoint)
    try:
        url = urlsplit(endpoint)
        if url.query or url.fragment:
            biller = None
    except (TypeError, ValueError):
        biller = None
    harness = settings.get('harness')
    messages = harness == 'claude_code' or (provider == 'anthropic' and harness != 'http')
    quote = {'status':'ready', 'provider':provider, 'model':settings.get('model'), 'currency':'USD',
             'billing_kind':'reference' if provider=='codex' else 'api',
             'basis':'user_configured_snapshot', 'price_origin':'user_configured_tariff',
             'source_protocol':'messages' if messages else 'openai_compatible',
             'updated_at':utc_now(), 'source_url':None, 'configured_price_source':source,
             'message':'按用户配置的服务单价估算（USD / 百万 Token）。'}
    if biller in ('openrouter', 'xai'):
        quote['receipt_provider'] = biller
    for name, value in rates.items():
        if value is not None:
            quote[name+'_per_million'] = value
    if rates['cached_input'] is None:
        quote['cached_input_per_million'] = rates['input']
        quote['no_cache_discount'] = True
    return quote


class PriceCatalog:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else CACHE_PATH
        self._packaged = packaged_catalogs()
        self.providers = dict(self._packaged)
        self._state_lock = RLock()
        self._refresh_lock = asyncio.Lock()
        self._last_attempt = None
        self.refreshing = False
        self.running = False
        self._task = None
        self._miss_refresh = None
        self._last_miss = None
        self.cache_error = None
        try:
            cached = json.loads(self.path.read_text(encoding='utf-8'))
            if cached.get('schema_version') != 'official-prices-v1' or not isinstance(cached.get('providers'), dict):
                raise ValueError('价格缓存格式不正确。')
            for provider, value in cached['providers'].items():
                if provider in PROVIDERS and isinstance(value, dict) and isinstance(value.get('models'), list):
                    packaged = self.providers.get(provider,{})
                    if value['models'] and (not packaged or
                            (value.get('fetched_at') or '') >= (packaged.get('fetched_at') or '') and
                            not (provider=='qwen' and value.get('source_url','').endswith('/qwen3-8-flash'))):
                        self.providers[provider] = supplement_verified_terms(value,packaged)
        except FileNotFoundError: pass
        except (OSError, ValueError, TypeError) as exc: self.cache_error = f'价格缓存读取失败：{exc}'

    def status(self):
        with self._state_lock:
            rows = []
            for provider in PROVIDERS:
                item = self.providers.get(provider, {})
                state = 'unavailable'
                if item.get('models') and item.get('fetched_at'):
                    try: age = (datetime.now(timezone.utc) - datetime.fromisoformat(item['fetched_at'])).total_seconds()
                    except (TypeError, ValueError): age = float('inf')
                    state = 'stale' if age >= REFRESH_INTERVAL_S or item.get('error') or item.get('packaged') else 'ready'
                rows.append({'provider': provider, 'source_url': item.get('source_url', SOURCE_URLS[provider]),
                    'updated_at': item.get('fetched_at'), 'last_attempt_at': item.get('last_attempt_at'),
                    'status': state, 'error': item.get('error'), 'model_count': len(item.get('models', []))})
            return {'updated_at': max((row['updated_at'] for row in rows if row['updated_at']), default=None),
                    'refresh_interval_s': REFRESH_INTERVAL_S, 'refreshing': self.refreshing,
                    'providers': rows, 'cache_error': self.cache_error,
                    'holiday_calendar': holiday_calendar_status()}

    async def refresh(self, *, force=False):
        async with self._refresh_lock:
            if not force and self._last_attempt is not None and time.monotonic() - self._last_attempt < REFRESH_INTERVAL_S:
                return self.status()
            self._last_attempt = time.monotonic()
            self.refreshing = True
            attempt_at = utc_now()
            try:
                results = await asyncio.gather(*(fetch_official_prices(provider) for provider in PROVIDERS), return_exceptions=True)
                with self._state_lock:
                    for provider, result in zip(PROVIDERS, results):
                        if isinstance(result, Exception):
                            previous = self.providers.get(provider, {'models': [], 'source_url': SOURCE_URLS[provider]})
                            self.providers[provider] = {**previous, 'last_attempt_at': attempt_at,
                                                       'error': f'{type(result).__name__}: {str(result)[:1000]}'}
                        else:
                            current=supplement_verified_terms(result,self._packaged.get(provider))
                            self.providers[provider] = {**current, 'last_attempt_at': attempt_at, 'error': None}
                    try:
                        self.path.parent.mkdir(parents=True, exist_ok=True)
                        raw = json.dumps({'schema_version': 'official-prices-v1', 'providers': self.providers}, ensure_ascii=False, indent=2, allow_nan=False)
                        fd, pending_name = tempfile.mkstemp(dir=self.path.parent, prefix='.catalog-', suffix='.pending.json')
                        try:
                            with os.fdopen(fd, 'w', encoding='utf-8') as out:
                                out.write(raw)
                                out.flush()
                                os.fsync(out.fileno())
                            os.replace(pending_name, self.path)
                        finally:
                            if os.path.exists(pending_name):
                                os.unlink(pending_name)
                        self.cache_error = None
                    except (OSError, ValueError) as exc: self.cache_error = f'价格已读取，但本机缓存保存失败：{exc}'
            finally:
                self.refreshing = False
            return self.status()

    async def start(self):
        self.running = True
        async def loop():
            while self.running:
                await self.refresh()
                await asyncio.sleep(REFRESH_INTERVAL_S)
        self._task = asyncio.create_task(loop(), name='official-token-pricing')

    async def close(self):
        self.running = False
        if self._miss_refresh and not self._miss_refresh.done():
            self._miss_refresh.cancel()
            await asyncio.gather(self._miss_refresh, return_exceptions=True)
        if self._task is not None:
            self._task.cancel()
            try: await self._task
            except asyncio.CancelledError: pass
            self._task = None

    def refresh_missing(self):
        if not self.running or self.refreshing or self._miss_refresh and not self._miss_refresh.done(): return
        now = time.monotonic()
        if self._last_miss is not None and now-self._last_miss < 300: return
        try: loop=asyncio.get_running_loop()
        except RuntimeError: return
        self._last_miss=now
        self._miss_refresh=loop.create_task(self.refresh(force=True))

    def quote(self, settings, *, basis='recorded_snapshot'):
        configured = configured_tariff(settings)
        if configured is not None:
            return configured
        provider = settings.get('provider', settings.get('kind'))
        model = settings.get('model')
        if settings.get('harness') == 'http':
            return {'status': 'unavailable', 'provider': provider, 'model': model,
                    'harness': 'http', 'billing_kind': 'unpriced', 'currency': 'USD', 'basis': basis,
                    'message': '外部 HTTP harness 的用量可能包含多次模型或工具调用；缺少逐调用计费证据，不能直接按所选模型单价合算。'}
        endpoint = settings.get('base_url') or settings.get('endpoint') or settings.get('url') or ''
        try:
            url=urlsplit(endpoint);host=url.hostname
            public_endpoint=(url.scheme=='https' and url.port in (None,443) and not
                             (url.username or url.password or url.query or url.fragment))
        except (TypeError, ValueError):
            host=None;public_endpoint=False
        billing_kind = 'api'
        region = None
        reference=None
        qwen_plan = (provider in ('openai', 'compatible', 'anthropic', 'qwen', 'dashscope')
                     and public_endpoint and host in _QWEN_PLAN_REGIONS
                     and url.path.rstrip('/') in _QWEN_API_PATHS)
        official_publisher=publisher_for_endpoint(endpoint) if public_endpoint else None
        if provider == 'codex': vendor, billing_kind = 'openai', 'reference'
        elif provider in ('openai','compatible','anthropic') and official_publisher: vendor=official_publisher
        elif provider in ('openai', 'compatible') and public_endpoint and host == 'api.openai.com' and url.path.rstrip('/') in ('','/v1'): vendor = 'openai'
        elif provider in ('openai', 'compatible', 'anthropic') and public_endpoint and host == 'api.deepseek.com' and url.path.rstrip('/') in ('','/v1','/anthropic'): vendor = 'deepseek'
        elif provider in ('anthropic','compatible') and public_endpoint and host == 'api.anthropic.com' and url.path.rstrip('/') in ('','/v1'): vendor = 'anthropic'
        elif qwen_plan:
            vendor, billing_kind, region = 'qwen', 'reference', _QWEN_PLAN_REGIONS[host]
        elif provider in ('qwen', 'dashscope') or provider in ('openai', 'compatible', 'anthropic') and _qwen_region(host):
            vendor, region = 'qwen', _qwen_region(host)
        elif provider == 'smolvla':
            return {'status': 'ready', 'provider': 'local', 'model': model, 'billing_kind': 'local',
                    'currency': 'USD', 'basis': basis, 'updated_at': None, 'source_url': None}
        else:
            # Historical and aggregate readers lack the API account used by a
            # past request. Only an actual authenticated call may use this cache.
            service = service_metadata_quote(settings, basis=basis) if 'api_key' in settings else None
            if service:
                if service['currency'] == 'CNY':
                    service['display_fx'] = dict(DISPLAY_FX)
                return service
            with self._state_lock:
                reference=official_reference(self.providers,model) if provider in ('compatible','anthropic','openai') else None
            if not reference:
                return {'status':'unavailable','provider':provider,'model':model,'billing_kind':'unpriced',
                        'currency':'USD','basis':basis,'message':'当前服务地址与公开型号无法唯一对应到一份官方价目。'}
            vendor,billing_kind=reference[0],'reference'
        with self._state_lock:
            entry = self.providers.get(vendor, {})
            prices = exact_price(entry,model)
            status = next(row for row in self.status()['providers'] if row['provider'] == vendor)
            common = {'provider': vendor, 'model': model, 'billing_kind': billing_kind,
                      'currency': (prices or {}).get('currency') or entry.get('currency','USD'),
                      'basis': basis, 'source_url': (prices or {}).get('source_url') or entry.get('source_url', SOURCE_URLS[vendor]),
                      'updated_at': entry.get('fetched_at'), 'status': status['status']}
            if reference or qwen_plan: common['reference_kind']='public_model_reference'
            if qwen_plan:
                common['subscription_plan'] = True
                common['message']='Token Plan 的公开 API 等价参考金额，套餐 Credits 以供应商账单为准。'
            if entry.get('region'): common['region']=entry['region']
            if vendor=='xai' and host=='us.api.x.ai':
                common['region']='us'
                prices=regional_xai(prices,host) if prices else None
            if (prices or {}).get('paid_tier_reference'):
                common.update(billing_kind='reference',reference_kind='public_model_reference')
            if common['currency']=='CNY':
                # The native tariff is authoritative. Freeze the same display
                # conversion used by the platform so historical USD estimates reproduce.
                common['display_fx']=dict(DISPLAY_FX)
            valid_through=(prices or {}).get('valid_through') or (prices or {}).get('valid_until')
            snapshot_valid_through=(prices or {}).get('snapshot_valid_through')
            today_iso=utc_now()[:10]
            if valid_through and str(valid_through)[:10] < today_iso:
                self.refresh_missing()
                return {**common,'status':'unavailable','message':'已记录的官方价格已到期，正在查找新价目。'}
            if snapshot_valid_through and str(snapshot_valid_through)[:10] < today_iso:
                self.refresh_missing()
                common['status']='stale'
                common['snapshot_stale']=True
                stale_note=f'当前使用已过核验期的内置价格快照（核验截止 {str(snapshot_valid_through)[:10]}），正在后台尝试刷新官方价目；实际费用以账单为准。'
                common['message']=(common['message']+' '+stale_note) if common.get('message') else stale_note
            if vendor == 'qwen':
                common['region'] = region
                if not public_endpoint or url.path.rstrip('/') not in _QWEN_API_PATHS:
                    return {**common, 'status':'unavailable', 'region':None,
                            'message':'该端点未匹配百炼公开按量计费的 API 地址。'}
                if (region == 'china-beijing' and model == QWEN_BEIJING_FALLBACK['model'] and
                        not (prices or {}).get('regions', {}).get(region)):
                    return {**common, **QWEN_BEIJING_FALLBACK, 'refresh_error': entry.get('error')}
            if prices is None:
                self.refresh_missing()
                return {**common, 'status': 'unavailable', 'message': entry.get('error') or '官方报价尚未包含此精确模型 ID。'}
            if vendor == 'qwen':
                if not region:
                    return {**common, 'status': 'unavailable', 'message': '无法从 DashScope 端点确定计费区域。'}
                regional = (prices.get('regions') or {}).get(region)
                if not regional:
                    return {**common, 'status': 'unavailable', 'message': f'官方报价尚未包含 Qwen 区域 {region}。'}
                prices = {**prices, **regional, 'region': region}
            quote = {**deepcopy(prices), **common, 'catalog_model': prices.get('model'),
                     'refresh_error': entry.get('error')}
            return supplement_qwen4_plan_cache(quote) if qwen_plan else quote


catalog = PriceCatalog()


async def quote_for_call(settings):
    # Price discovery never delays an observation/action loop. A request records
    # the currently available quote, including its unavailable/stale state.
    quote = catalog.quote(settings)
    start_service_price_discovery(settings, quote)
    return quote


def needs_service_quote(quote):
    return not quote.get('subscription_plan') and (
        quote.get('billing_kind') == 'unpriced' or quote.get('status') == 'unavailable' or
        quote.get('reference_kind') == 'public_model_reference'
    )


def start_service_price_discovery(settings, quote=None):
    if settings.get('harness') != 'http' and needs_service_quote(quote if quote is not None else catalog.quote(settings)):
        service_discovery.start(settings)


def record_pending_price(log, settings, call, initial):
    if (settings.get('harness') == 'http' or not needs_service_quote(initial) or
            not isinstance(call.get('usage'), dict) or not callable(getattr(log, 'write', None))):
        return
    # Keep only the counters and attribution fields required to price this call.
    # A later quote appends one correction without changing inference counts or timings.
    fields = ('call_id','trace_id','parent_call_id','decision_id','billing_scope','provider','model','usage',
              'harness','harness_mode','usage_scope','upstream_protocol','protocol','usage_source',
              'service_tier','inference_geo','status','started_at')
    billable = {field:call[field] for field in fields if field in call}
    def record(quote):
        from .costing import calculate_call_cost
        if quote.get('currency') == 'CNY':
            quote = {**quote, 'display_fx':dict(DISPLAY_FX)}
        cost = calculate_call_cost(billable, quote)
        if callable(getattr(log,'record_inference_price',None)):
            log.record_inference_price(billable['call_id'],quote,cost)
        else:
            log.write('inference_price', {'call_id':billable['call_id'], 'pricing':quote, 'cost':cost})
    service_discovery.start(settings)
    service_discovery.when_ready(settings, record)


def estimate_quote(settings):
    return catalog.quote(settings, basis='current_price_estimate')


def estimate_archived_call(call, frozen_settings, identity=None):
    """Find a current official quote or reconstruct an archived custom tariff."""
    identity = identity or {}
    model = call.get('model') or frozen_settings.get('model')
    requested = call.get('requested_model') or model
    frozen_model = frozen_settings.get('model')
    source = frozen_settings if not frozen_model or requested in (frozen_model, None) else {}
    settings = {**source, **identity, 'model':model}
    for name in ('provider', 'harness'):
        if call.get(name):
            settings[name] = call[name]
    # A frozen tariff must describe the provider route and model actually used.
    # Old records do not have to repeat immutable route fields on every call.
    route_fields = ('provider', 'base_url', 'endpoint', 'url')
    same_route = all(settings.get(key) == source.get(key) or not source.get(key) for key in route_fields)
    if not same_route or not model or model != source.get('model'):
        settings.pop('price', None)
    return estimate_quote(settings)
