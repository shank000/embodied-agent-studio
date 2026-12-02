"""Parse the publishers' standard online text-generation tariffs, in USD per million tokens."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

import httpx


SOURCES = {'gemini':'https://aistudio.google.com/docs/pricing',
           'xai':'https://docs.x.ai/developers/pricing',
           'mistral':'https://docs.mistral.ai/inference/pricing'}
FETCH = {'gemini':SOURCES['gemini']+'?hl=en',
         'xai':SOURCES['xai']+'.md', 'mistral':SOURCES['mistral']+'.md'}
ENDPOINTS = {'generativelanguage.googleapis.com':('gemini','/v1beta/openai'),
             'api.x.ai':('xai','/v1'), 'us.api.x.ai':('xai','/v1'), 'api.mistral.ai':('mistral','/v1')}
INPUT, READ, OUTPUT = 'input_per_million','cached_input_per_million','output_per_million'
NUMBER = r'\d+(?:\.\d+)?'
MODEL = r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}'
MONTH_DATE = r'[A-Z][a-z]+ \d{1,2}, \d{4}'
MISTRAL_CACHE = 'https://docs.mistral.ai/inference/conversations/advanced/prompt-caching'


def direct_publisher(url):
    item = ENDPOINTS.get(url.hostname)
    if not item or url.query or url.fragment:
        return None
    name, base = item
    paths=(base,base+'/chat/completions',base+'/responses') if name=='xai' else (base,base+'/chat/completions')
    if url.path.rstrip('/') in paths:
        return name
    return None


def _group(model, low, high, cutoff):
    if not high:
        return {'model':model, **low}
    return {'model':model, 'publisher_tiers':[
        {'when':{'input':[None,cutoff]},'rates':low},
        {'when':{'input':[cutoff,None]},'rates':high}]}


def _xai(document):
    if 'All prices are in USD' not in document:
        return []
    text=document.partition('### Text API Pricing')[2].partition('\n### ')[0]
    if 'Input / 1M tokens | Cached input / 1M tokens | Output / 1M tokens' not in text:
        return []
    rows={}
    for line in text.splitlines():
        cols=[c.strip() for c in line.strip('|').split('|')]
        if len(cols)!=5:
            continue
        match=re.fullmatch(r'('+MODEL+r')(?: \((<|≥) (\d+)k prompt tokens\))?',cols[0])
        if not match or any(not re.fullmatch(r'\$'+NUMBER,c) for c in cols[2:]):
            continue
        name, op, bound=match.groups()
        rows.setdefault(name,{}).setdefault(op,[]).append(
            (int(bound)*1000 if bound else None,
             dict(zip((INPUT,READ,OUTPUT),(float(c[1:]) for c in cols[2:])))))
    models=[]
    for name, entries in rows.items():
        if any(len(v)!=1 for v in entries.values()):
            continue
        if set(entries)=={None}:
            models.append(_group(name,entries[None][0][1],None,None))
        elif set(entries)=={'<','≥'} and entries['<'][0][0]==entries['≥'][0][0]:
            models.append(_group(name,entries['<'][0][1],entries['≥'][0][1],entries['<'][0][0]))
    regional=document.partition('## US Regional Endpoint Pricing')[2].partition('\n## ')[0]
    ratio=re.search(r'token usage is billed at \*\*('+NUMBER+r')x\*\* the global token rates',regional)
    listed=re.search(r'\| Models \|[^|]+\| Currently (.+?) only \|',regional)
    if ratio and listed:
        eligible=set(re.findall('`('+MODEL+')`',listed[1]))
        for model in models:
            if model['model'] in eligible:model['us_token_multiplier']=float(ratio[1])
    return models


_MISTRAL_EXCLUDED_HEADINGS = (
    'audio', 'speech', 'transcription', 'ocr', 'embed', 'moderation',
    'fine-tuning', 'finetuning', 'batch', 'classifier', 'classifiers', 'vision-only',
)


def _mistral_price_token(text):
    cleaned = re.sub(r'\s+', ' ', text.replace(',', '').strip())
    match = re.fullmatch(r'\$\s*(' + NUMBER + r')(?:\s*/\s*1?M\s*tokens?)?', cleaned, re.I)
    return float(match[1]) if match else None


def _mistral_section_tables(document):
    """Yield (heading, table_lines) for markdown tables in normalized document."""
    text = document.replace('\r\n', '\n')
    heading = ''
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        if line.startswith('#'):
            heading = line.lstrip('#').strip()
            index += 1
            continue
        if '|' in line and index + 1 < len(lines) and re.match(r'^\s*\|?\s*:?-{3,}', lines[index + 1]):
            rows = []
            while index < len(lines) and '|' in lines[index] and lines[index].strip():
                rows.append([c.strip() for c in lines[index].strip().strip('|').split('|')])
                index += 1
            yield heading, rows
            continue
        index += 1


def _mistral_parse_table(rows, detail_pages, general_discount, omitted_is_miss):
    if len(rows) < 2:
        return []
    header = [re.sub(r'[^a-z0-9]+', ' ', c.lower()).strip() for c in rows[0]]
    api_col = next((i for i, h in enumerate(header) if h in ('api name', 'api id', 'api model', 'model id', 'api endpoint')), None)
    model_col = next((i for i, h in enumerate(header) if h == 'model'), None)
    if api_col is None:
        return []
    price_col = next((i for i, h in enumerate(header) if h in ('price', 'pricing')), None)
    input_col = next((i for i, h in enumerate(header) if h in ('input', 'input price', 'input tokens') or h.startswith('input ')), None)
    output_col = next((i for i, h in enumerate(header) if h in ('output', 'output price', 'output tokens') or h.startswith('output ')), None)
    cached_col = next((i for i, h in enumerate(header) if 'cached' in h and 'input' in h), None)
    if price_col is None and (input_col is None or output_col is None):
        return []
    parsed = []
    for cols in rows[1:]:
        if all(re.fullmatch(r'[:\s-]+', c) for c in cols if c):
            continue
        if api_col >= len(cols):
            continue
        raw_api = re.sub(r'`', '', cols[api_col]).strip()
        model = re.fullmatch('(' + MODEL + ')', raw_api)
        if not model:
            continue
        path_key = None
        if model_col is not None and model_col < len(cols):
            pm = re.search(r'\((?:https://docs\.mistral\.ai)?(/models/[a-z0-9-]+?)/?\)', cols[model_col])
            if pm:
                path_key = pm[1]
        rates = {}
        if price_col is not None:
            if price_col >= len(cols):
                continue
            for item in re.split(r'<br\s*/?>|;|,\s*(?=(?:Input|Cached input|Output)\b)', cols[price_col], flags=re.I):
                item = item.strip()
                if not item:
                    continue
                m = re.fullmatch(r'(Input|Cached input|Output)\s*:?\s*\$\s*(' + NUMBER + r')\s*/\s*1?M\s*Tokens?', item, re.I)
                if not m:
                    rates = {}
                    break
                key = {'input': INPUT, 'cached input': READ, 'output': OUTPUT}[m[1].lower()]
                if key in rates:
                    rates = {}
                    break
                rates[key] = float(m[2])
        else:
            if input_col >= len(cols) or output_col >= len(cols):
                continue
            inp = _mistral_price_token(cols[input_col])
            out = _mistral_price_token(cols[output_col])
            if inp is None or out is None:
                continue
            rates[INPUT] = inp
            rates[OUTPUT] = out
            if cached_col is not None and cached_col < len(cols):
                cached_val = _mistral_price_token(cols[cached_col])
                if cached_val is not None:
                    rates[READ] = cached_val
        if INPUT not in rates or OUTPUT not in rates:
            continue
        name = model[1]
        record = {'model': name, **rates, 'source_url': SOURCES['mistral']}
        if (READ not in rates and general_discount and
                name.startswith(('mistral-', 'ministral-', 'codestral-'))):
            record[READ] = float(Decimal(str(rates[INPUT])) / 10)
            record['cache_source_url'] = MISTRAL_CACHE
        if omitted_is_miss:
            record['omitted_cache_is_miss'] = True
        page = detail_pages.get(path_key, '') if path_key else ''
        ids = re.search(r'^- API names?: (.+)$', page, re.M)
        if ids:
            aliases = re.findall('`(' + MODEL + ')`', ids[1])
            if name in aliases:
                record['aliases'] = [a for a in aliases if a != name]
        parsed.append(record)
    return parsed


def _mistral(document, detail_pages, cache_doc):
    if '<html' in (cache_doc or '').lower():
        class Text(HTMLParser):
            def __init__(self):
                super().__init__();self.hidden=0;self.words=[]
            def handle_starttag(self,tag,attrs):
                if tag in ('script','style'):self.hidden+=1
            def handle_endtag(self,tag):
                if tag in ('script','style'):self.hidden=max(0,self.hidden-1)
            def handle_data(self,value):
                if not self.hidden:self.words.append(value)
        parser=Text();parser.feed(cache_doc)
        cache_doc=' '.join(' '.join(parser.words).split())
    # When a page omits its cached rate, the common rule only applies to
    # first-party models after the current caching page confirms the discount.
    general_discount=bool(re.search('cached (?:prompt )?tokens are billed at 10% of the standard input token price',
                                    cache_doc or '',re.I))
    omitted_is_miss=bool(re.search(r'cached_tokens.{0,40}\b0\b.{0,20}omitted',cache_doc or '',re.I|re.S))

    preferred_tables = []
    fallback_tables = []
    for heading, rows in _mistral_section_tables(document):
        h_low = heading.lower()
        if any(bad in h_low for bad in _MISTRAL_EXCLUDED_HEADINGS):
            continue
        if h_low in ('generalist models', 'code models'):
            preferred_tables.append(rows)
        else:
            fallback_tables.append(rows)

    def collect(table_list):
        by_model = {}
        conflicted = set()
        for rows in table_list:
            for record in _mistral_parse_table(rows, detail_pages, general_discount, omitted_is_miss):
                name = record['model']
                if name in conflicted:
                    continue
                if name in by_model:
                    prev = by_model[name]
                    rate_keys = (INPUT, OUTPUT, READ)
                    if any(prev.get(k) != record.get(k) for k in rate_keys):
                        conflicted.add(name)
                        by_model.pop(name, None)
                        continue
                    aliases = list(dict.fromkeys([*(prev.get('aliases') or ()), *(record.get('aliases') or ())]))
                    if aliases:
                        prev['aliases'] = aliases
                    continue
                by_model[name] = record
        return list(by_model.values())

    models = collect(preferred_tables)
    if not models:
        models = collect(fallback_tables)
    return models


def _as_date(value):
    return datetime.strptime(value,'%B %d, %Y').date()


def _google_rate(cell, today):
    """Resolve a single published rate or a disjoint prompt-length pair."""
    text=cell.replace('\\','').strip()
    lines=[l.strip() for l in text.splitlines() if l.strip() and
           'storage price' not in l.lower() and not l.strip().startswith('Implicit caching only')]
    amounts={}; end=None; starts=None
    for line in lines:
        m=re.fullmatch(r'\$('+NUMBER+r')(?:\s*\((text(?:\s*/\s*(?:image|video|audio))*|audio)\))?'
                       r'(?:, prompts\s*(<=|>)\s*(\d+)k(?: tokens)?)?'
                       r'(?:\s+(through|starting) ('+MONTH_DATE+r'))?\.?',line,re.I)
        if not m:
            return None
        value,modality,op,threshold,timing,day=m.groups()
        if timing:
            when=_as_date(day)
            if timing.lower()=='through':
                if today>when: continue
                end=min(end,when) if end else when
            else:
                if today<when: continue
                starts=max(starts,when) if starts else when
        key=('audio' if modality=='audio' else 'text',op,int(threshold)*1000+1 if threshold else None)
        if key in amounts:return None
        amounts[key]=float(value)
    return (amounts,starts,end) if amounts else None


def _gemini(document,today):
    models=[]
    for section in re.split(r'(?m)^## ',document)[1:]:
        header=section.splitlines()[0]
        model=re.search(r'id="('+MODEL+r')"',header)
        if not model:continue
        # Google uses shorter section anchors for some Preview releases.
        # The linked, code-formatted API name is the actual callable model.
        names=set(re.findall(r'\[`('+MODEL+r')`\]\(/docs/models/[a-z0-9.-]+\)',section.partition('{% hr /%}')[0][:1800]))
        if len(names)!=1:continue
        name=names.pop()
        if not name.startswith('gemini-') or any(k in name for k in
                ('image','embedding','tts','omni','transcribe','translate','audio','banana','decision','streaming','-live')):
            continue
        table=re.search(r'\{% tab title="Standard" %\}\s*\{% table %\}(.*?)\{% /table %\}',section,re.S)
        if not table or 'Paid Tier, per 1M tokens in USD' not in table[1]:continue
        rates={};starts=[];ends=[]; eligible_free=False
        for group in re.split(r'(?m)^\s*---\s*$',table[1]):
            cells=re.split(r'(?m)^\s*\* ',group)[1:]
            if len(cells)!=3:continue
            field=cells[0].strip().lower()
            key=INPUT if field=='input price' else OUTPUT if field.startswith('output price') else READ if field=='context caching price' else None
            if not key:continue
            item=_google_rate(cells[2],today)
            if item is None or key in rates:rates={};break
            rates[key]=item[0]
            if item[1]:starts.append(item[1])
            if item[2]:ends.append(item[2])
            if key==INPUT:eligible_free=cells[1].strip().lower()=='free of charge'
        if not {INPUT,READ,OUTPUT}.issubset(rates):continue
        # Every modality and context condition must match across rows.
        bounds={b for items in rates.values() for mod,op,b in items if b is not None}
        if len(bounds)>1:continue
        bound=next(iter(bounds),None)
        bands=[]
        for op in (('<=','>') if bound else (None,)):
            flat={}
            for key,items in rates.items():
                for modality in ('text','audio'):
                    target=(modality,op,bound) if (modality,op,bound) in items else (modality,None,None)
                    if target in items:
                        field=key if modality=='text' else ('audio_'+key)
                        flat[field]=items[target]
            if not {INPUT,READ,OUTPUT}.issubset(flat):break
            bands.append(flat)
        if len(bands)!=(2 if bound else 1):continue
        record=_group(name,bands[0],bands[1] if bound else None,bound)
        # A paid price is only a comparison when this endpoint can also serve
        # free-tier traffic and the request contains no account billing evidence.
        if eligible_free:record['paid_tier_reference']=True
        retirement=re.search(r'Effective\s+('+MONTH_DATE+r'),\s+all API\s+requests.*?automatically route',section,re.S)
        if retirement:ends.append(_as_date(retirement[1])-timedelta(days=1))
        if starts:record['valid_from']=max(starts).isoformat()
        if ends:
            valid_until=min(ends)
            if valid_until<today:continue
            record['valid_through']=valid_until.isoformat()
        record['source_url']=SOURCES['gemini']
        models.append(record)
    return models


def parse(provider, document, *, fetched_at=None, details=None, cache_doc=''):
    time=fetched_at or datetime.now(timezone.utc).isoformat()
    if provider=='gemini':rows=_gemini(document,date.fromisoformat(time[:10]))
    elif provider=='mistral':rows=_mistral(document,details or {},cache_doc)
    else:rows=_xai(document)
    if not rows or len({r['model'] for r in rows})!=len(rows):
        raise ValueError('官方目录缺少可唯一对应的标准在线 Token 单价')
    return {'provider':provider,'currency':'USD','region':'global','unit':'per_million_tokens',
            'service_tier':'standard','scope':'first_party_public_token_rates','source_url':SOURCES[provider],
            'fetched_at':time,'models':rows,'issues':[]}


_TRANSIENT_STATUSES = frozenset({429, 500, 502, 503, 504})
_GEMINI_CONNECT_TIMEOUT_S = 10.0
_GEMINI_READ_TIMEOUT_S = 30.0
_GEMINI_MAX_ATTEMPTS = 3
_RETRY_BACKOFF_S = 1.0


def fetch_document(url, *, connect_timeout=10.0, read_timeout=25.0, max_attempts=1, backoff_s=_RETRY_BACKOFF_S):
    # Explicit .md resources serve their Markdown with ordinary HTTP accept
    # negotiation; xAI returns a 404 when asked to negotiate it a second time.
    headers={'User-Agent':'TierAct-Pricing/1.0'}
    expected_host = urlsplit(url).hostname
    if expected_host == 'aistudio.google.com':
        headers['Accept']='text/markdown'
    timeout = httpx.Timeout(read_timeout, connect=connect_timeout, read=read_timeout, write=10.0, pool=10.0)
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        for attempt in range(max(1, max_attempts)):
            try:
                with client.stream('GET', url, headers=headers) as response:
                    if response.status_code in _TRANSIENT_STATUSES and attempt + 1 < max_attempts:
                        time.sleep(backoff_s * (2 ** attempt))
                        continue
                    response.raise_for_status()
                    if urlsplit(str(response.url)).hostname != expected_host:
                        raise ValueError('官方定价信息跳转到了其他域名')
                    chunks = bytearray()
                    for chunk in response.iter_bytes():
                        chunks.extend(chunk)
                        if len(chunks) > 2_000_000:
                            raise ValueError('官方目录超过读取上限')
                    return chunks.decode('utf8')
            except (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError):
                if attempt + 1 < max_attempts:
                    time.sleep(backoff_s * (2 ** attempt))
                    continue
                raise


def fetch(provider):
    if provider == 'gemini':
        document = fetch_document(
            FETCH[provider],
            connect_timeout=_GEMINI_CONNECT_TIMEOUT_S,
            read_timeout=_GEMINI_READ_TIMEOUT_S,
            max_attempts=_GEMINI_MAX_ATTEMPTS,
        )
        return parse(provider, document)
    document = fetch_document(FETCH[provider], connect_timeout=10.0, read_timeout=25.0, max_attempts=2)
    if provider != 'mistral':
        return parse(provider, document)
    # The pricing table provides canonical IDs. A model card's explicit API
    # names are the only accepted aliases (in particular, *-latest).
    from concurrent.futures import ThreadPoolExecutor
    paths = sorted(set(re.findall(r'\]\((?:https://docs\.mistral\.ai)?(/models/[a-z0-9-]+?)/?\)\s*\|', document)))[:40]
    def optional(url):
        try:
            return fetch_document(url, connect_timeout=8.0, read_timeout=12.0, max_attempts=1)
        except (OSError, ValueError, httpx.HTTPError):
            return ''
    with ThreadPoolExecutor(max_workers=4) as pool:
        pages = pool.map(optional, ['https://docs.mistral.ai' + p + '.md' for p in paths])
        details = dict(zip(paths, pages))
    return parse(provider, document, details=details, cache_doc=optional(MISTRAL_CACHE))


def bundled(provider):
    path=Path(__file__).with_name('pricing_global_snapshot.json')
    try:return json.loads(path.read_text(encoding='utf8')).get(provider)
    except (ValueError,OSError):return None


def regional_xai(row,host):
    if host!='us.api.x.ai':return row
    multiplier=row.get('us_token_multiplier')
    if not multiplier:return None
    def scaled(rates):
        return {k:float(Decimal(str(v))*Decimal(str(multiplier))) if k.endswith('_per_million') else v
                for k,v in rates.items()}
    result=scaled(row)
    if row.get('publisher_tiers'):
        result['publisher_tiers']=[{**tier,'rates':scaled(tier['rates'])} for tier in row['publisher_tiers']]
    return result


def xai_receipt(usage):
    # The first-party inference API defines 10^10 ticks per USD, including
    # server tools, discounts, and Prompt Cache. Protobuf int64 can be a string.
    ticks=usage.get('cost_in_usd_ticks')
    if isinstance(ticks,str) and re.fullmatch(r'\d{1,19}',ticks):ticks=int(ticks)
    if type(ticks) is not int or not 0 <= ticks <= 2**63-1:return None
    return float(Decimal(ticks)/Decimal(10_000_000_000))


def _count(usage,*keys):
    values=[usage[k] for k in keys if usage.get(k) is not None]
    if any(type(v) is not int or v<0 for v in values) or values and any(v!=values[0] for v in values):
        raise ValueError('上游 Token 计数无效或互相矛盾')
    return values[0] if values else None


def components(call,quote):
    usage=call.get('usage') or {}
    if not isinstance(usage,dict):raise ValueError('无效上游用量')
    detail=usage.get('prompt_tokens_details') or usage.get('input_tokens_details') or {}
    completion=usage.get('completion_tokens_details') or usage.get('output_tokens_details') or {}
    if not isinstance(detail,dict) or not isinstance(completion,dict):raise ValueError('无效用量明细')
    incoming=_count(usage,'prompt_tokens','input_tokens')
    outgoing=_count(usage,'completion_tokens','output_tokens')
    read=_count(detail,'cached_tokens','cached_text_tokens')
    top_read=_count(usage,'cached_prompt_text_tokens','cached_tokens','cached_input_tokens')
    if read is not None and top_read is not None and read!=top_read:raise ValueError('缓存计数不一致')
    if read is None:read=top_read
    raw=(call.get('protocol')!='responses' or call.get('upstream_protocol')!='chat_completions' or
         call.get('usage_source')=='upstream')
    if not raw and read==0:read=None
    if read is None and (incoming==0 or (quote.get('omitted_cache_is_miss') and raw)):read=0
    ordinary=incoming-read if None not in (incoming,read) else None
    if ordinary is not None and ordinary<0:raise ValueError('命中缓存数超出输入 Token 总数')
    provider=quote['provider']
    if provider=='xai':
        reasoning=_count(completion,'reasoning_tokens')
        total=_count(usage,'total_tokens')
        # Native Chat may report answer and reasoning separately, Responses
        # may report inclusive output. A reconciled total resolves the wire form.
        if None in (total,incoming,outgoing):outgoing=None
        elif total==incoming+outgoing:pass
        elif reasoning is not None and total==incoming+outgoing+reasoning:outgoing+=reasoning
        else:outgoing=None
    parts=[]
    if provider=='gemini' and 'audio_input_per_million' in quote and quote['audio_input_per_million']!=quote.get(INPUT):
        audio=_count(detail,'audio_tokens')
        if audio is None and call.get('text_image_only') is True:audio=0
        if audio is None or audio and read is None or audio and read:
            # The separate cached-audio fraction is unavailable. Do not
            # allocate mixed audio and cached text at either individual rate.
            ordinary=read=None
        elif audio and ordinary is not None:
            if audio>ordinary:raise ValueError('音频 Token 数超出实际输入')
            ordinary-=audio
            parts.append(('audio_input',audio,'audio_input_per_million'))
    if any(usage.get(k) for k in ('server_side_tool_usage','num_sources_used','server_tool_use','grounding_requests')):
        parts.append(('服务端工具附加费用',None,'unknown_tool_charge'))
    return [('input',ordinary,INPUT),('cached_input',read,READ),('output',outgoing,OUTPUT),*parts],incoming


def text_image_request(payload):
    """Return positive evidence only for known Chat Completions content schemas."""
    messages=payload.get('messages')
    if not isinstance(messages,list) or not messages:return None
    for message in messages:
        if not isinstance(message,dict) or message.get('audio'):return None
        content=message.get('content')
        if isinstance(content,str) or content is None:continue
        if not isinstance(content,list):return None
        if any(not isinstance(part,dict) or part.get('type') not in ('text','image_url') for part in content):
            return None
    return True
