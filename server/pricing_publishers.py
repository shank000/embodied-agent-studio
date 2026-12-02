"""Public, region-specific token price lists for Kimi, Zhipu, SiliconFlow and OpenRouter."""
import asyncio
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path
import re
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from . import pricing_global_publishers as global_prices


PUBLISHER_SOURCES = {
    **global_prices.SOURCES,
    'kimi': 'https://platform.kimi.com/docs/pricing/chat',
    'kimi-intl': 'https://platform.kimi.ai/docs/pricing/chat',
    'zhipu': 'https://docs.bigmodel.cn/cn/guide/start/pricing',
    'zhipu-intl': 'https://docs.z.ai/guides/overview/pricing',
    'siliconflow': 'https://www.siliconflow.cn/pricing',
    'openrouter': 'https://openrouter.ai/api/v1/models',
}
_ENDPOINTS = {
    'api.moonshot.cn': ('kimi', ('/v1', '/anthropic/v1')),
    'api.moonshot.ai': ('kimi-intl', ('/v1', '/anthropic/v1')),
    'open.bigmodel.cn': ('zhipu', ('/api/paas/v4',)),
    'api.z.ai': ('zhipu-intl', ('/api/paas/v4',)),
    'api.siliconflow.cn': ('siliconflow', ('/v1',)),
    'openrouter.ai': ('openrouter', ('/api/v1',)),
}
_REGIONS = {'kimi': 'china', 'kimi-intl': 'international', 'zhipu': 'china',
            'zhipu-intl': 'international', 'siliconflow': 'china', 'openrouter': 'global'}
INPUT = 'input_per_million'
OUTPUT = 'output_per_million'
READ = 'cached_input_per_million'
WRITE = 'cache_write_per_million'
SHORT = 'cache_write_5m_per_million'
LONG = 'cache_write_1h_per_million'


def publisher_for_endpoint(endpoint):
    try:
        url = urlsplit(endpoint or '')
        if url.scheme != 'https' or url.username or url.password or url.port not in (None, 443):
            return None
        if url.hostname in global_prices.ENDPOINTS:
            return global_prices.direct_publisher(url)
        publisher, bases = _ENDPOINTS.get(url.hostname, (None, ()))
        path = url.path.rstrip('/')
        if publisher and (not path or any(
            path == base + suffix for base in bases
            for suffix in ('', '/chat/completions', '/responses', '/messages')
        )):
            return publisher
    except (AttributeError, TypeError, ValueError):
        pass
    return None


def _price(value, factor=1):
    if value in ('免费', 'Free'):
        return 0.
    if isinstance(value, bool) or value is None:
        raise ValueError('单价缺失')
    try:
        number = Decimal(str(value)) * factor
        result = float(number)
    except (InvalidOperation, ValueError, OverflowError) as exc:
        raise ValueError('官方单价格式变化') from exc
    if not math.isfinite(result) or result < 0:
        raise ValueError('单价为负或不是有限数')
    return result


def _kimi(document, currency):
    # The provider's Markdown renderer emits empty tables. The actual public
    # HTML includes the labelled DocTable props. Read literals, never execute JS.
    names = {'模型': 'model', 'Model': 'model', '输入': INPUT, 'Input': INPUT,
             '输出': OUTPUT, 'Output': OUTPUT, '缓存命中': READ, 'Cached Input': READ,
             '缓存写入（5min）': SHORT, '5m writes': SHORT,
             '缓存写入（1h）': LONG, '1h writes': LONG}
    symbol = '¥' if currency == 'CNY' else '$'
    models = {}
    for match in re.finditer(r'columns:\[(.{1,4500}?)\],rows:\[\[(.*?)\]\]\}', document, re.S):
        columns = re.findall(r'(?:title:|children:)`([^`]{1,35})`', match[1])
        if any(label not in names for label in columns):
            continue
        keys = [names[label] for label in columns]
        if keys[:1] != ['model'] or {INPUT, OUTPUT, READ} - set(keys):
            continue
        for row in match[2].split('],['):
            ids = re.findall(r'`((?:kimi|moonshot)-[a-z0-9.-]+)`', row)
            prices = re.findall(r'`' + re.escape(symbol) + r'\s*([\d.]+)\s*/\s*MTok`', row)
            if len(ids) != 1 or len(prices) != len(keys) - 1:
                raise ValueError('Kimi 官方价格列、币种或计价单位变化')
            record = {'model': ids[0], **dict(zip(keys[1:], map(_price, prices)))}
            if ids[0] in models and models[ids[0]] != record:
                raise ValueError('Kimi 官方表格包含相互冲突的标准价格')
            models[ids[0]] = record
    return list(models.values())


def _interval(text):
    text = text.replace('\\', '').strip().upper()
    num = r'(\d+(?:\.\d+)?K?)'
    match = re.fullmatch(r'\[\s*' + num + r'\s*,\s*(?:' + num + r'|\+?∞)\s*\)', text)
    if match:
        return [match[1], match[2]]
    match = re.fullmatch(r'≥\s*' + num, text)
    if match:
        return [match[1], None]
    raise ValueError('官方价格档位的边界无法识别')


def _cn_condition(text):
    items = text.replace('input-tokens-range:', '').strip().split('，')
    condition = {}
    for item in items:
        match = re.fullmatch(r'(输入|输出)(?:长度)?\s*(.*)', item.strip())
        if not match:
            raise ValueError('无法识别输入/输出价格条件')
        condition['input' if match[1] == '输入' else 'output'] = _interval(match[2])
    return condition


def _group_record(model, groups):
    if len(groups) == 1 and not groups[0]['when']:
        return {'model': model, **groups[0]['rates']}
    return {'model': model, 'publisher_tiers': groups}


def _zhipu(document, currency):
    chinese = currency == 'CNY'
    if not (('元/百万' in document) if chinese else
            ('Prices per 1M tokens' in document and 'USD' in document)):
        raise ValueError('智谱价格文档未声明预期币种与 Token 单位')
    groups = defaultdict(list)
    columns = {}
    for line in document.splitlines():
        line = line.strip().lstrip('>').strip()
        if not line.startswith('|'):
            columns = {}
            continue
        cells = [c.strip() for c in line.strip('|').split('|')]
        if cells[0] in ('模型名称', 'Model'):
            columns = {}
            for i, label in enumerate(cells):
                key = None
                if label == 'Input' or label.startswith('输入单价（元/百万 Tokens）'): key = INPUT
                elif label == 'Output' or label.startswith('输出单价（元/百万 Tokens）'): key = OUTPUT
                elif label == 'Cached Input' or label.startswith('缓存命中（元/百万 Tokens）'): key = READ
                elif label == '上下文': key = 'condition'
                elif label == 'Cached Input Storage' or label.startswith('缓存存储（元/百万 Tokens/小时）'): key = 'storage'
                if key: columns[key] = i
            continue
        if not re.fullmatch(r'GLM-[a-zA-Z0-9.-]+', cells[0], re.I) or {INPUT, OUTPUT} - columns.keys():
            continue
        if len(cells) <= max(columns.values()):
            raise ValueError('智谱官方 Token 价格表列数变化')
        rates, when = {}, {}
        for k in (INPUT, OUTPUT, READ):
            if k not in columns: continue
            cell = cells[columns[k]].replace('\\$', '$')
            if cell in ('不支持', '-', '—', '\\', '\\\\'):
                if k == READ:
                    rates['no_cache_discount'] = True
                continue
            if not chinese and cell != 'Free':
                if not cell.startswith('$'):
                    raise ValueError('智谱国际价格币种不明')
                cell = cell[1:].strip()
            rates[k] = _price(cell)
        if {INPUT, OUTPUT} - rates.keys(): continue
        if 'storage' in columns and cells[columns['storage']] not in (
            '限时免费', '免费', 'Limited-time Free', 'Free', '不支持', '-', '—', '\\', '\\\\'
        ):
            rates['storage_billed_separately'] = True
        if 'condition' in columns:
            tier = cells[columns['condition']]
            if '输入' in tier or '输出' in tier:
                when = _cn_condition(tier)
            elif not re.fullmatch(r'(?:\d+(?:\.\d+)?[KkMm]|—|-)', tier):
                raise ValueError('智谱官方 Token 表出现未知上下文条件')
        groups[cells[0].lower()].append({'when': when, 'rates': rates})
    return [_group_record(model, rows) for model, rows in groups.items()]


def _extract_json_array(text, key_name):
    decoder = json.JSONDecoder()
    # Prefer populated object lists (`[{"...`) over empty placeholder arrays (`[]`).
    for pattern in (rf'"{re.escape(key_name)}"\s*:\s*(?=\[\s*\{{)', rf'"{re.escape(key_name)}"\s*:\s*(?=\[)'):
        for match in re.finditer(pattern, text):
            try:
                value, _ = decoder.raw_decode(text[match.end():])
            except ValueError:
                continue
            if isinstance(value, list) and (value or pattern.endswith(r'(?=\[)')):
                return value
    return None


def _siliconflow_candidates(document):
    decoder = json.JSONDecoder()
    parts = []
    pos = 0
    marker = 'self.__next_f.push('
    while True:
        idx = document.find(marker, pos)
        if idx < 0:
            break
        start = idx + len(marker)
        while start < len(document) and document[start].isspace():
            start += 1
        try:
            payload, end = decoder.raw_decode(document, start)
        except ValueError:
            pos = start + 1
            continue
        pos = end
        if isinstance(payload, list) and len(payload) >= 2 and isinstance(payload[1], str):
            parts.append(payload[1])
    candidates = []
    if parts:
        flight = ''.join(parts)
        candidates.append(flight)
    next_data = re.search(r'<script[^>]*\bid=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', document, re.S | re.I)
    if next_data:
        candidates.append(next_data.group(1))
    candidates.append(document)
    # Some Next.js serializations double-escape embedded JSON payloads.
    if r'\"pricingApiItems\"' in document:
        candidates.append(document.replace(r'\"', '"').replace(r'\\', '\\'))
    return candidates


def _siliconflow(document):
    # Only the public billing SKU list has units, cache and conditional prices.
    # The model popularity cards contain a single display price and are unsuitable.
    chats = skus = None
    for candidate in _siliconflow_candidates(document):
        if chats is None:
            chats = _extract_json_array(candidate, 'chats')
        if skus is None:
            skus = _extract_json_array(candidate, 'pricingApiItems')
        if chats is not None and skus is not None:
            break
    if not skus or not chats:
        raise ValueError('硅基流动官网没有返回标准对话模型价格目录')
    active = {m['modelName'] for m in chats if isinstance(m, dict) and m.get('status') == 'normal'
              and m.get('subType') in ('chat', 'text', 'llm', None) and m.get('modelName')}
    grouped = defaultdict(lambda: defaultdict(dict))
    names = {'input-tokens': INPUT, 'output-tokens': OUTPUT, 'cached-input-tokens': READ,
             'input-image-tokens': 'image_input_per_million'}
    factors = {'k tokens': 1000, '1k tokens': 1000, 'm tokens': 1, '1m tokens': 1,
               'tokens': 1000000, '千tokens': 1000, '百万tokens': 1}
    for sku in skus:
        if not isinstance(sku, dict):
            continue
        component = names.get(sku.get('componentCode'))
        if sku.get('payloadBizText') != 'online' or not component: continue
        model, condition = sku.get('playgroundName'), sku.get('coordinateDesc')
        if model not in active: continue
        unit_raw = str(sku.get('unitZhCnName') or '').strip().lower()
        unit_norm = re.sub(r'\s+', ' ', unit_raw)
        factor = factors.get(unit_norm, factors.get(unit_norm.replace(' ', '')))
        if factor is None or not isinstance(condition, str):
            raise ValueError('硅基流动官网 Token 单位或价格条件变化')
        value = _price(sku.get('realTimePriceCnyUnit'), factor)
        row = grouped[model][condition]
        if component in row and row[component] != value:
            raise ValueError('硅基流动同一 SKU 条件出现冲突价格')
        row[component] = value
    models = []
    for model, conditional in grouped.items():
        groups = []
        if not all(INPUT in rates and OUTPUT in rates for rates in conditional.values()):
            continue  # e.g. embeddings only
        for label, rates in conditional.items():
            if READ not in rates: rates['no_cache_discount'] = True
            if not label:
                when = {}
            elif label.startswith('input-tokens-range:'):
                when = _cn_condition(label)
            elif label in ('费用发生时段: 2点～8点', '费用发生时段: 0点～2点/8点～24点'):
                # China billing timezone (UTC+8): 02:00–08:00 = 18:00–00:00 UTC.
                when = {'minutes_utc': [1080, 0] if label.endswith(': 2点～8点') else [0, 1080]}
            else:
                when = {'unresolved': label}
            groups.append({'when': when, 'rates': rates})
        models.append(_group_record(model, groups))
    return models


_OR_PRICES = {'prompt': INPUT, 'completion': OUTPUT, 'input_cache_read': READ, 'input_cache_write': WRITE,
              'input_cache_write_1h': LONG, 'internal_reasoning': 'reasoning_per_million'}
_OR_ADDONS = {'image', 'request', 'web_search', 'image_output', 'audio', 'input_audio_cache', 'audio_output'}
_DAY_NAMES = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')


def _hhmm(value):
    if isinstance(value, bool) or not isinstance(value, int): raise ValueError('UTC 时间无效')
    hour, minute = divmod(value, 100)
    if hour > 23 or minute > 59 or hour < 0: raise ValueError('UTC 时间无效')
    return hour*60 + minute


def _openrouter(document):
    result = []
    for model in json.loads(document)['data']:
        name, price = model.get('id'), model.get('pricing') or {}
        if not name or 'text' not in (model.get('architecture') or {}).get('output_modalities', []):
            continue
        if not {'prompt', 'completion'} <= price.keys() or any(str(price[k]) == '-1' for k in ('prompt', 'completion')):
            continue  # Auto routers: only the receipt can establish the chosen model's cost.
        def rates(p):
            mapped = {v: _price(p[k], 1000000) for k, v in _OR_PRICES.items() if p.get(k) is not None}
            mapped.update({k + '_price': _price(p[k]) for k in _OR_ADDONS if p.get(k) is not None})
            return mapped
        base = rates(price)
        if READ not in base and not any('input_cache_read' in t for t in price.get('overrides', [])):
            base['no_cache_discount'] = True
        tiers = []
        for override in price.get('overrides', []):
            when = {}
            unknown = set(override) - _OR_PRICES.keys() - _OR_ADDONS - {'min_prompt_tokens', 'utc_days', 'utc_start', 'utc_end'}
            if unknown: when['unresolved'] = ','.join(sorted(unknown))
            if 'min_prompt_tokens' in override:
                lower = override['min_prompt_tokens']
                if type(lower) is not int or lower < 0: raise ValueError('OpenRouter Token 档位无效')
                # OpenRouter explicitly specifies "strictly greater than".
                when['input'] = [lower + 1, None]
            if 'utc_start' in override or 'utc_end' in override:
                when['minutes_utc'] = [_hhmm(override['utc_start']), _hhmm(override['utc_end'])]
            if 'utc_days' in override:
                when['weekdays_utc'] = [_DAY_NAMES.index(d) for d in override['utc_days']]
            tiers.append({'when': when, 'rates': rates(override)})
        entry = {'model': name, **base}
        if tiers: entry['publisher_overrides'] = tiers
        result.append(entry)
    return result


def parse_publisher_prices(provider, document, *, fetched_at=None):
    if provider in global_prices.SOURCES:
        return global_prices.parse(provider,document,fetched_at=fetched_at)
    currency = 'CNY' if _REGIONS[provider] == 'china' else 'USD'
    if provider.startswith('kimi'): models = _kimi(document, currency)
    elif provider.startswith('zhipu'): models = _zhipu(document, currency)
    elif provider == 'siliconflow': models = _siliconflow(document)
    else: models = _openrouter(document)
    if not models: raise ValueError('官方页面没有可识别的对话模型 Token 单价')
    if len({r['model'] for r in models}) != len(models): raise ValueError('官方目录出现重复模型')
    return {'provider': provider, 'source_url': PUBLISHER_SOURCES[provider], 'currency': currency,
            'region': _REGIONS[provider], 'unit': 'per_million_tokens', 'service_tier': 'standard',
            'fetched_at': fetched_at or datetime.now(timezone.utc).isoformat(), 'models': models,
            'scope': 'first_party_public_token_rates', 'issues': []}


async def fetch_publisher_prices(provider):
    if provider in global_prices.SOURCES:
        return await asyncio.to_thread(global_prices.fetch, provider)
    import httpx
    url = PUBLISHER_SOURCES[provider]
    if provider.startswith('zhipu'): url += '.md'
    expected_host = urlsplit(url).hostname
    timeout = httpx.Timeout(25., connect=10., read=25., write=10., pool=10.)
    transient = {429, 500, 502, 503, 504}
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        for attempt in range(2):
            try:
                async with client.stream('GET', url, headers={'User-Agent': 'TierAct-Pricing/1.0'}) as response:
                    if response.status_code in transient and attempt == 0:
                        await asyncio.sleep(1.0)
                        continue
                    response.raise_for_status()
                    if urlsplit(str(response.url)).hostname != expected_host:
                        raise ValueError('官方定价页面重定向到了其他服务商')
                    chunks = bytearray()
                    async for chunk in response.aiter_bytes():
                        chunks.extend(chunk)
                        if len(chunks) > 8_000_000:
                            raise ValueError('官方定价文档超过大小上限')
                return parse_publisher_prices(provider, chunks.decode('utf-8'))
            except (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError):
                if attempt == 0:
                    await asyncio.sleep(1.0)
                    continue
                raise


def bundled_publisher_prices(provider):
    if provider in global_prices.SOURCES:
        return global_prices.bundled(provider)
    path = Path(__file__).with_name('pricing_publishers_snapshot.json')
    try:
        return json.loads(path.read_text(encoding='utf-8')).get(provider)
    except (OSError, ValueError):
        return None


def _condition_matches(condition, incoming, outgoing, minute, weekday, base):
    for key, count in (('input', incoming), ('output', outgoing)):
        if key not in condition: continue
        if count is None: return None
        bounds = [Decimal(str(bound)[:-1])*base if str(bound).endswith('K') else
                  Decimal(str(bound)) if bound is not None else None for bound in condition[key]]
        lo, hi = bounds
        if (lo is not None and count < lo) or (hi is not None and count >= hi): return False
    if 'minutes_utc' in condition:
        if minute is None: return None
        start, end = condition['minutes_utc']
        if not (start <= minute < end if start < end else (minute >= start or minute < end)): return False
    if 'weekdays_utc' in condition:
        if weekday is None: return None
        if weekday not in condition['weekdays_utc']: return False
    return None if 'unresolved' in condition else True


def select_publisher_rates(quote, call):
    tiers = quote.get('publisher_tiers') or quote.get('publisher_overrides')
    if not tiers or quote.get('provider') not in PUBLISHER_SOURCES:
        return quote
    usage = call.get('usage') or {}
    incoming = _count(usage, 'prompt_tokens', 'input_tokens')
    outgoing = _count(usage, 'completion_tokens', 'output_tokens')
    minute = weekday = None
    try:
        instant = datetime.fromisoformat(call['started_at'].replace('Z', '+00:00'))
        if instant.tzinfo is not None:
            instant = instant.astimezone(timezone.utc)
            minute, weekday = 60*instant.hour+instant.minute, instant.weekday()
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    def unavailable():
        return {**quote, 'status': 'unavailable', 'message': '此调用的用量或时间无法唯一匹配官方价格档位。'}
    resolved = []
    # Several providers publish literal "32K" etc., without saying whether K
    # means 1,000 or 1,024 for thresholds. Away from a boundary both agree.
    for base in (1000, 1024):
        matches = []
        for tier in tiers:
            answer = _condition_matches(tier['when'], incoming, outgoing, minute, weekday, base)
            if answer is None: return unavailable()
            if answer: matches.append(tier)
        if quote.get('publisher_overrides'):
            # Official precedence is source order, with later entries winning per key.
            merged = {}
            for match in matches: merged.update(match['rates'])
            resolved.append(merged)
        else:
            if not matches or any(t['rates'] != matches[0]['rates'] for t in matches[1:]):
                return unavailable()
            resolved.append(matches[0]['rates'])
    if resolved[0] != resolved[1]: return unavailable()
    return {**quote, **resolved[0]}


def _count(mapping, *keys):
    values = [mapping[k] for k in keys if mapping.get(k) is not None]
    if not values: return None
    value = values[0]
    if any(type(v) is not int or v < 0 or v != value for v in values):
        raise ValueError('服务商返回的 Token 数量无效或不一致')
    return value


def _detail_count(detail, usage, detail_keys, usage_keys=()):
    a, b = _count(detail, *detail_keys), _count(usage, *usage_keys)
    if a is not None and b is not None and a != b: raise ValueError('缓存用量明细不一致')
    return a if a is not None else b


def publisher_components(call, quote):
    """Actual billed units for one publisher, including mutually exclusive cache classes."""
    usage = call.get('usage') or {}
    incoming = _count(usage, 'prompt_tokens', 'input_tokens')
    outgoing = _count(usage, 'completion_tokens', 'output_tokens')
    detail = usage.get('prompt_tokens_details') or usage.get('input_tokens_details') or {}
    completion = usage.get('completion_tokens_details') or usage.get('output_tokens_details') or {}
    read = _detail_count(detail, usage, ('cached_tokens',), ('cached_input_tokens', 'cached_tokens', 'cache_read_input_tokens', 'prompt_cache_hit_tokens'))
    miss = _count(usage, 'prompt_cache_miss_tokens')
    written = _detail_count(detail, usage, ('cache_write_tokens',), ('cache_creation_input_tokens',))
    provider = quote['provider']
    kimi_writes = provider.startswith('kimi') and SHORT in quote
    or_writes = provider == 'openrouter' and WRITE in quote
    if not kimi_writes and not or_writes and written is None: written = 0
    if written is None and incoming == 0: written = 0
    if read is None and (incoming == 0 or quote.get('no_cache_discount') or
                         (READ in quote and quote[READ] == quote.get(INPUT))):
        read = 0
    if read is None and miss is not None and incoming is not None:
        read = incoming-miss
    if incoming is None and read is not None and miss is not None: incoming = read+miss
    if read is not None and miss is not None and incoming is not None and read+miss != incoming:
        raise ValueError('服务商缓存命中、未命中与输入总数不一致')
    separate = provider.startswith('kimi') and (
        'cache_creation_input_tokens' in usage or 'cache_read_input_tokens' in usage
    ) and 'prompt_tokens' not in usage and not detail
    if separate:
        ordinary = incoming
        incoming = ordinary+read+written if None not in (ordinary, read, written) else None
    else:
        ordinary = incoming-read-written if None not in (incoming, read, written) else None
    parts = []
    # Kimi Messages reports TTL-specific write counts; Chat/Responses uses the
    # single TTL in prompt_cache_options (official default 5m) for the request.
    if kimi_writes or or_writes or written:
        creation = usage.get('cache_creation') or {}
        short = _count(creation, 'ephemeral_5m_input_tokens')
        long = _count(creation, 'ephemeral_1h_input_tokens')
        if short is not None or long is not None:
            if written is not None:
                if short is None: short = written-long
                if long is None: long = written-short
                if short+long != written or min(short, long) < 0:
                    raise ValueError('缓存写入明细与总数不一致')
            parts.extend([('cache_write_5m', short, SHORT if kimi_writes else WRITE),
                          ('cache_write_1h', long, LONG)])
        else:
            options = call.get('prompt_cache_options') or quote.get('prompt_cache_options') or {}
            ttl = options.get('ttl', quote.get('cache_write_ttl'))
            if kimi_writes:
                key = {None: SHORT, '5m': SHORT, '1h': LONG}.get(ttl, 'unpublished_write')
            elif or_writes:
                key = LONG if ttl == '1h' else WRITE if LONG not in quote or ttl == '5m' or written == 0 else 'unpublished_write'
            else: key = 'unpublished_write'
            parts.append(('cache_write', written, key))
    input_details = [('audio_tokens', 'audio_input_per_million'), ('image_tokens', 'image_input_per_million')]
    output_details = [('audio_tokens', 'audio_output_per_million'), ('reasoning_tokens', 'reasoning_per_million')]
    for name, key in input_details:
        count = _count(detail, name)
        if key in quote and count and quote[key] != quote.get(INPUT):
            # Modality token counters may overlap with cached input. Without
            # their intersection a split between regular/cached rates is unsafe.
            if read != 0: ordinary = None
            elif ordinary is not None: ordinary -= count
            parts.append(('modal_' + name, count if read == 0 else None, key))
    for name, key in output_details:
        count = _count(completion, name)
        if key in quote and quote[key] != quote.get(OUTPUT):
            if count is None: outgoing = None
            elif outgoing is not None: outgoing -= count
            parts.append(('modal_' + name, count, key))
    if (ordinary is not None and ordinary < 0) or (read is not None and read < 0) or (outgoing is not None and outgoing < 0):
        raise ValueError('缓存或模态用量超过相应 Token 总数')
    if quote.get('request_price') or quote.get('storage_billed_separately'):
        parts.append(('附加费用', None, 'unpublished_additional_fee'))
    searches = _count(usage.get('server_tool_use') or {}, 'web_search_requests')
    if searches and quote.get('web_search_price'):
        parts.append(('联网搜索', None, 'unpublished_additional_fee'))
    # The OpenRouter catalog documents image as a per-image charge, *not*
    # per image token. Optional media operations cannot be reconstructed from
    # prompt tokens. Preserve the known subtotal until a provider receipt exists.
    for price_key, usage_key in (('image_price', 'image_tokens'), ('audio_price', 'audio_tokens'),
                                 ('input_audio_cache_price', 'audio_tokens')):
        if quote.get(price_key) and _count(detail, usage_key) != 0:
            parts.append((usage_key + '_费用', None, 'unpublished_additional_fee'))
    if quote.get('image_output_price') or quote.get('audio_output_price'):
        if _count(completion, 'image_tokens') != 0 and quote.get('image_output_price') or (
            _count(completion, 'audio_tokens') != 0 and quote.get('audio_output_price')
        ):
            parts.append(('输出媒体费用', None, 'unpublished_additional_fee'))
    read_key = INPUT if quote.get('no_cache_discount') and READ not in quote else READ
    return [('input', ordinary, INPUT), ('cached_input', read, read_key), ('output', outgoing, OUTPUT)] + parts, incoming
