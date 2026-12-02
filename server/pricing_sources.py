"""Public official price sources, including a dated fallback for Beijing Qwen4-Max.

Rates are USD per million tokens. Ambiguous modifiers remain explicitly
unsupported; callers decide whether they can supply the missing conditions.
"""
import asyncio
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from html import unescape
from html.parser import HTMLParser
import math
import re

import httpx

SOURCES = {
    'openai': 'https://developers.openai.com/api/docs/pricing',
    'deepseek': 'https://api-docs.deepseek.com/quick_start/pricing/',
    'anthropic': 'https://platform.claude.com/docs/en/about-claude/pricing',
    'qwen': 'https://www.alibabacloud.com/help/en/model-studio/model-pricing',
}
FETCH_URLS = {**SOURCES, 'openai': SOURCES['openai'] + '.md', 'anthropic': SOURCES['anthropic'] + '.md'}
_OPENAI_WORKBENCH_MODELS = {'gpt-6-astra', 'gpt-6.1-sol', 'gpt-6-sol', 'gpt-6-luna',
                          'gpt-5.6-sol', 'gpt-5.6-terra', 'gpt-5.6-luna'}
_QWEN_REGIONS = {
    'china-beijing': 'china-beijing',
    'singapore': 'singapore',
    'germany-frankfurt': 'eu',
    'japan-tokyo': 'japan',
    'united-states-virginia': 'us',
    'china-hong-kong': 'hong-kong',
    'china-hongkong': 'hong-kong',
}

# A dated, exact-model fallback for the isolated deployment. Live official
# rates take priority. Other model IDs and deployment regions never inherit it.
QWEN_BEIJING_FALLBACK = {
    'model': 'qwen4-max', 'region': 'china-beijing', 'input_per_million': 1.413,
    'output_per_million': 4.24, 'cached_input_per_million': .071,
    'cache_write_5m_per_million': 1.767, 'cache_write_1h_per_million': 2.827,
    'long_context_threshold': 1_000_000, 'updated_at': '2026-11-19T00:00:00+00:00',
    'source_url': SOURCES['qwen'], 'status': 'stale', 'catalog_snapshot': 'verified_official_table',
}
QWEN_FLASH_DETAILS = 'https://www.alibabacloud.com/help/en/model-studio/qwen3-8-flash'
QWEN4_CACHE_DETAILS = 'https://platform.qianwenai.com/docs/developer-guides/run-and-scale/explicit-cache-qwen4'


def supplement_qwen4_plan_cache(quote):
    """Restore the dated USD cache-read rate omitted by the live pricing table."""
    terms = ('model', 'region', 'input_per_million', 'output_per_million', 'long_context_threshold')
    if (quote.get('provider') != 'qwen' or quote.get('currency') != 'USD'
            or quote.get('billing_kind') != 'reference' or quote.get('subscription_plan') is not True
            or quote.get('reference_kind') != 'public_model_reference'
            or quote.get('source_url') != SOURCES['qwen'] or quote.get('status') not in ('ready', 'stale')
            or quote.get('cached_input_per_million') is not None
            or quote.get('service_tier') not in (None, 'standard')
            or any(quote.get(key) for key in ('price_origin', 'input_token_tiers', 'peak', 'off_peak', 'unsupported'))
            or any(quote.get(key) != QWEN_BEIJING_FALLBACK[key] for key in terms)):
        return quote
    return {**quote, 'cached_input_per_million': QWEN_BEIJING_FALLBACK['cached_input_per_million'],
            'cache_read_rate_source_url': QWEN4_CACHE_DETAILS}


class PricingSourceError(ValueError):
    """The fetched official source cannot establish an unambiguous price."""


def _text(value):
    value = re.sub(r'<sup\b[^>]*>.*?</sup>', '', value, flags=re.I | re.S)
    value = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', value)
    return re.sub(r'\s+', ' ', unescape(re.sub(r'<[^>]*>', ' ', value)).replace('`', '')).strip()


def _money(value):
    text = _text(value)
    if re.search(r'-\s*\$|\$\s*-', text): raise PricingSourceError('美元金额不能为负数。')
    matches = re.findall(r'\$\s*((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.\d+)?)(?=\s|/|$)', text)
    if len(matches) != 1: raise PricingSourceError('价格单元格缺少唯一的明确美元金额。')
    try: amount = float(Decimal(matches[0].replace(',', '')))
    except (InvalidOperation, ValueError, OverflowError) as exc: raise PricingSourceError('美元金额不是有效数字。') from exc
    if not math.isfinite(amount) or amount < 0: raise PricingSourceError('美元金额必须是有限的非负数。')
    return amount


def _plain_money(value):
    text = _text(value)
    match = re.fullmatch(r'((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?)', text)
    if not match: raise PricingSourceError('价格单元格缺少唯一的明确金额。')
    try: amount = float(Decimal(match.group(1).replace(',', '')))
    except (InvalidOperation, ValueError, OverflowError) as exc: raise PricingSourceError('金额不是有效数字。') from exc
    if not math.isfinite(amount) or amount < 0: raise PricingSourceError('金额必须是有限的非负数。')
    return amount


class _HTMLTables(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables = []; self.stack = []; self.table = None; self.row = None; self.cell = None
        self.recent = ''; self.heading = ''; self.in_heading = False; self.skip_sup = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ('h1', 'h2', 'h3', 'h4'):
            self.in_heading = True; self.heading = ''
        if tag == 'sup': self.skip_sup += 1
        if tag == 'table' and self.table is None:
            context = ' '.join(f'{name}={value}' for _, values in self.stack for name, value in values.items())
            context += ' ' + ' '.join(f'{name}={value}' for name, value in attrs.items())
            self.table = {'rows': [], 'context': self.heading + ' ' + context, 'lead': self.recent[-3000:]}
        elif self.table is not None and tag == 'tr': self.row = []
        elif self.table is not None and tag in ('td', 'th'):
            self.cell = {'text': '', 'rowspan': attrs.get('rowspan', '1'), 'colspan': attrs.get('colspan', '1')}
        if tag == 'br' and self.cell is not None: self.cell['text'] += ' '
        if tag not in ('br', 'hr', 'img', 'input', 'meta', 'link', 'source', 'wbr'): self.stack.append((tag, attrs))

    def handle_endtag(self, tag):
        if tag == 'sup': self.skip_sup = max(0, self.skip_sup - 1)
        if tag in ('h1', 'h2', 'h3', 'h4'): self.in_heading = False
        if tag in ('td', 'th') and self.cell is not None and self.row is not None:
            self.row.append(self.cell); self.cell = None
        if tag == 'tr' and self.row is not None and self.table is not None:
            self.table['rows'].append(self.row); self.row = None
        if tag == 'table' and self.table is not None:
            self.table['rows'] = _expand(self.table['rows']); self.tables.append(self.table); self.table = None
        for index in range(len(self.stack)-1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]; break

    def handle_data(self, value):
        if self.skip_sup: return
        self.recent += value + ' '
        if self.in_heading: self.heading += value
        if self.cell is not None: self.cell['text'] += value


def _expand(rows):
    grid = {}; width = 0
    for row_index, row in enumerate(rows):
        column = 0
        for cell in row:
            while (row_index, column) in grid: column += 1
            try: rowspan, colspan = int(cell['rowspan']), int(cell['colspan'])
            except (TypeError, ValueError) as exc: raise PricingSourceError('官方价格表的跨行/跨列标记无效。') from exc
            if not 1 <= rowspan <= 64 or not 1 <= colspan <= 64: raise PricingSourceError('官方价格表跨度超出可识别范围。')
            for dr in range(rowspan):
                for dc in range(colspan): grid[row_index + dr, column + dc] = _text(cell['text'])
            column += colspan; width = max(width, column)
    return [[grid.get((index, column), '') for column in range(width)] for index in range(len(rows))]


def _tables(document):
    if '<table' in document.lower():
        parser = _HTMLTables(); parser.feed(document); return parser.tables
    tables = []; lines = document.splitlines(); headings = []; index = 0
    while index < len(lines):
        line = lines[index]
        if line.lstrip().startswith('#'):
            level = len(line) - len(line.lstrip('#'))
            headings = [(depth, title) for depth, title in headings if depth < level] + [(level, line.lstrip('#').strip())]
        if '|' in line and index + 1 < len(lines) and re.match(r'^\s*\|?\s*:?-{3,}', lines[index + 1]):
            start = index; rows = []
            while index < len(lines) and '|' in lines[index] and lines[index].strip():
                row = [_text(part) for part in lines[index].strip().strip('|').split('|')]
                if not all(re.fullmatch(r'[:\s-]*', cell) for cell in row): rows.append(row)
                index += 1
            tables.append({'rows': rows, 'context': ' / '.join(title for _, title in headings),
                           'lead': '\n'.join(lines[max(0, start-14):start])})
            continue
        index += 1
    return tables


_COLUMNS = {
    'input': 'input_per_million', 'inputtokens': 'input_per_million', 'baseinputtokens': 'input_per_million',
    'output': 'output_per_million', 'outputtokens': 'output_per_million',
    'cachedinput': 'cached_input_per_million', 'cachehitsandrefreshes': 'cached_input_per_million',
    '5mcachewrites': 'cache_write_5m_per_million', '5mwrites': 'cache_write_5m_per_million',
    '1hcachewrites': 'cache_write_1h_per_million', '1hwrites': 'cache_write_1h_per_million',
    '30mwrite': 'cache_write_30m_per_million', '30mwrites': 'cache_write_30m_per_million',
    '12hwrite': 'cache_write_12h_per_million', '12hwrites': 'cache_write_12h_per_million',
}


def _header(rows, prefix=''):
    for index, row in enumerate(rows[:4]):
        names = [re.sub(r'[^a-z0-9]', '', cell.lower()) for cell in row]
        if not any(name in ('model', 'name') for name in names): continue
        columns = {}
        for position, name in enumerate(names):
            if name.startswith(prefix) and name[len(prefix):] in _COLUMNS:
                columns.setdefault(_COLUMNS[name[len(prefix):]], position)
        if 'input_per_million' in columns and 'output_per_million' in columns:
            return index, columns, names.index('model') if 'model' in names else names.index('name')
    return None


def _rates(row, columns):
    result = {}
    for field, index in columns.items():
        if index >= len(row): raise PricingSourceError('价格表行缺少列，未沿用旧价格。')
        if row[index].strip() in ('-', '—', 'N/A', ''):
            if field in ('input_per_million', 'output_per_million'): raise PricingSourceError('模型输入/输出价格缺失。')
            continue
        result[field] = _money(row[index])
    return result


def parse_openai_prices(document):
    models = {}; issues = []; standard_selector_used = set()
    for table in _tables(document):
        short_header = _header(table['rows'], 'shortcontext')
        header = short_header or _header(table['rows'])
        if header is None: continue
        index, columns, model_column = header
        if any('modality' in cell.lower() or 'training' in cell.lower() for cell in table['rows'][index]): continue
        context, lead = table['context'].lower(), table['lead'].lower()
        explicit = re.findall(r'(?:data-(?:service-tier|tier|value)|value|id)\s*=\s*[\'\"]?(standard|default|flex|batch|fast|priority|ultrafast)\b', context)
        heading_tiers = re.findall(r'(?:^|/|\bpricing\s+)\s*(standard|flex|batch|fast|priority|ultrafast)(?:\s+pricing(?:\s+data)?)?\s*(?=/|$)', context)
        tiers = explicit or heading_tiers
        if tiers and tiers[-1] not in ('standard', 'default'): continue
        selector = re.search(r'\bstandard\s+(?:flex/batch|batch\s+flex|flex\s+batch)\s+fast(?:\s+ultrafast)?\b', lead)
        if not tiers:
            if selector and table['context'] not in standard_selector_used:
                standard_selector_used.add(table['context'])
            else:
                issues.append('未解析缺少明确 Standard 作用域的表格；未混用 Flex/Batch/Fast 费率。'); continue
        long_header = _header(table['rows'], 'longcontext') if short_header else None
        if short_header and long_header is None:
            raise PricingSourceError('OpenAI 上下文价格表缺少完整长档输入/输出列。')
        for row in table['rows'][index+1:]:
            if model_column >= len(row): continue
            match = re.fullmatch(r'(?:gpt-[a-z0-9_.-]+|o[0-9][a-z0-9_.-]*|chat-latest)', row[model_column])
            if not match: continue
            model = match.group()
            entry = {'model': model, **_rates(row, columns)}
            if long_header and any(position >= len(row) or row[position].strip() not in ('-', '—', 'N/A', '')
                                   for position in long_header[1].values()):
                entry['long_context_rates'] = _rates(row, long_header[1])
            if model in models and models[model] != entry: raise PricingSourceError(f'OpenAI Standard 表中 {model} 有冲突价格，无法确定上下文档位。')
            models[model] = entry
    if not models: raise PricingSourceError('未找到可明确识别的 OpenAI Standard 文本模型价格表。')
    for entry in models.values():
        entry['unsupported'] = {'long_context': '已读取短档与长档费率，但尚未从精确模型官方页面确认输入 Token 档位阈值。' if entry.get('long_context_rates') else
                               '该来源未给出可安全关联到此行的长上下文阈值与完整费率；长上下文请求不能直接套短档。'}
    return list(models.values()), issues


def _claude_id(label):
    match = re.match(r'^Claude\s+(Fable|Mythos|Opus|Sonnet|Haiku)\s+(\d+(?:\.\d+)*)\b', label, re.I)
    if not match: return None
    # Official model labels normalize to the corresponding documented API alias;
    # dated model revisions are not guessed or silently mapped to this alias.
    return 'claude-' + match[1].lower() + '-' + match[2].replace('.', '-')


def parse_anthropic_prices(document):
    models = {}; issues = []
    for table in _tables(document):
        if 'model pricing' not in table['context'].lower(): continue
        header = _header(table['rows'])
        if header is None: continue
        index, columns, model_column = header
        for row in table['rows'][index+1:]:
            if model_column >= len(row): continue
            label = row[model_column]; model = _claude_id(label)
            if not model: continue
            rates = _rates(row, columns)
            threshold = re.search(r'prompts\s+(up to|over)\s+([\d,]+)\s+tokens', label, re.I)
            if threshold:
                value = int(threshold[2].replace(',', ''))
                entry = models.setdefault(model, {'model': model})
                if entry.get('long_context_threshold', value) != value: raise PricingSourceError('Claude 上下文价格阈值不一致。')
                entry['long_context_threshold'] = value
                if threshold[1].lower() == 'over': entry['long_context_rates'] = rates
                else: entry.update(rates)
            elif model in models and any(models[model].get(key) != value for key, value in rates.items()):
                raise PricingSourceError(f'Claude 标准表中 {model} 有冲突价格。')
            else: models[model] = {'model': model, **rates}
            if 'retired' in label.lower(): models[model]['retired'] = True
    if not models: raise PricingSourceError('未找到 Claude Model pricing 标准费率表。')
    for entry in models.values():
        if 'input_per_million' not in entry or 'output_per_million' not in entry: raise PricingSourceError('Claude 模型缺少基础输入/输出档位。')
        if 'long_context_threshold' in entry and 'long_context_rates' not in entry:
            entry['unsupported'] = {'long_context': '价格表声明输入长度档位，但长档价格缺失。'}
    return list(models.values()), issues


def _deepseek_schedule(document):
    text = _text(document)
    match = re.search(r'Peak hours are\s+(.+?)\s+UTC[,.;]?\s*(.*?)(?:All other|\(3\)|For more|$)', text, re.I)
    if not match: return {'unsupported': {'calendar': '官方来源没有可明确解析的峰谷时段与时区规则。'}}
    pairs = re.findall(r'(\d{1,2}):(\d{2})\s*[-–]\s*(\d{1,2}):(\d{2})', match[1])
    windows = []
    for h1, m1, h2, m2 in pairs:
        start, end = int(h1)*60+int(m1), int(h2)*60+int(m2)
        if not 0 <= start < end <= 1440: return {'unsupported': {'calendar': '官方峰谷时间区间无效或跨日，未猜测边界。'}}
        windows.append([start, end])
    if not windows: return {'unsupported': {'calendar': '无法解析官方峰谷时间区间。'}}
    restriction = match[2].lower()
    result = {'peak_utc': windows}
    if 'monday through friday' in restriction:
        result['peak_weekdays_utc'] = [0, 1, 2, 3, 4]
    if 'excluding chinese public holidays' in restriction:
        result['holiday_region'] = 'CN'
        result['unsupported'] = {'calendar': '峰价仅适用于周一至五且排除中国公众假期；自动选择需权威假日日历，不能仅按每日 UTC 小时判断。'}
    elif restriction.strip(' .,;'):
        result['unsupported'] = {'calendar': '官方峰谷时段存在未识别的附加条件，未当作每日通用时间表。'}
    else:
        cursor = 0; off_peak = []
        for start, end in sorted(windows):
            if start > cursor: off_peak.append([cursor, start])
            cursor = max(cursor, end)
        if cursor < 1440: off_peak.append([cursor, 1440])
        result['off_peak_utc'] = off_peak
    return result


def parse_deepseek_prices(document):
    models = {}; issues = []; schedule = _deepseek_schedule(document)
    for table in _tables(document):
        rows = table['rows']
        if not rows: continue
        model_columns = {}
        for index, value in enumerate(rows[0]):
            match = re.fullmatch(r'deepseek-[a-z0-9_.-]+', value)
            if match: model_columns[index] = match.group()
        if not model_columns: continue
        for model in model_columns.values(): models[model] = {'model': model, 'peak': {}, 'off_peak': {}, **schedule}
        for row in rows[1:]:
            label = ' '.join(row[:min(model_columns)]).upper()
            if '1M' not in label or 'TOKENS' not in label: continue
            field = ('cached_input_per_million' if 'CACHE HIT' in label else 'input_per_million' if 'CACHE MISS' in label else 'output_per_million' if 'OUTPUT' in label else None)
            if field is None: continue
            tier = 'off_peak' if 'OFF-PEAK' in label else 'peak' if 'PEAK' in label else None
            if tier is None: raise PricingSourceError('DeepSeek 价格行未明确标记 PEAK/OFF-PEAK。')
            for column, model in model_columns.items():
                if column >= len(row): raise PricingSourceError('DeepSeek 价格行缺少模型列。')
                models[model][tier][field] = _money(row[column])
    if not models: raise PricingSourceError('未找到 DeepSeek 模型价格表。')
    text = _text(document)
    for model, entry in models.items():
        required = {'input_per_million', 'output_per_million', 'cached_input_per_million'}
        if any(set(entry[tier]) != required for tier in ('peak', 'off_peak')): raise PricingSourceError(f'DeepSeek {model} 的峰谷输入/缓存/输出价格不完整。')
        # Keep both tiers. The top-level fields are the explicitly labelled peak
        # rates, not an assertion that peak applies to any particular call.
        entry.update(entry['peak']); entry['default_rate_tier'] = 'peak_reference_only'
        if model == 'deepseek-flash':
            alias_sentence = re.search(r'The legacy names (.+?) are still accepted.*?billed at the Flash price', text, re.I)
            if alias_sentence:
                aliases = re.findall(r'\bdeepseek-[a-z0-9_.-]+\b', alias_sentence[1])
                if aliases: entry['aliases'] = list(dict.fromkeys(aliases))
    return list(models.values()), issues


def _qwen_input_band(cell):
    label = re.sub(r'\s+', '', cell.lower())
    if label in ('', 'notieredpricing', 'notierdistinction', 'noflat-tierdistinction'):
        return 0, None
    match = re.fullmatch(r'(\d+(?:\.\d+)?)([km]?)<tokens?(?:≤|<=)(\d+(?:\.\d+)?)([km]?)', label)
    if not match:
        return None
    multiplier = {'': 1, 'k': 1000, 'm': 1_000_000}
    lower = Decimal(match[1]) * multiplier[match[2]]
    upper = Decimal(match[3]) * multiplier[match[4]]
    if lower != lower.to_integral_value() or upper != upper.to_integral_value() or lower >= upper:
        return None
    return int(lower), int(upper)


def _qwen_catalog(tables):
    # Only USD per-million-token columns are eligible. Token ranges, deployment
    # regions, cache reads and writes must all come from their own table context.
    regional = {}
    cache = {}
    conflicted = set()
    for table in tables:
        rows = table['rows']
        region = next((name for marker, name in _QWEN_REGIONS.items()
                       if re.search(rf'(?:^|\s)id={re.escape(marker)}(?:-\d+)?(?:\s|$)', table['context'])), None)
        if region is None or len(rows) < 2:
            continue
        head = [str(cell).lower() for cell in rows[0]]
        if head == ['cache creation (5m)', 'cache creation (1h)', 'explicit/implicit cache hit']:
            match = re.search(r'\b([A-Za-z0-9][\w.-]*)\s*[—-]\s*cache unit prices?\s*\(per million tokens\)\s*$',
                              table.get('lead', ''), re.I)
            if match and len(rows) == 2:
                try:
                    rates = dict(zip(('cache_write_5m_per_million','cache_write_1h_per_million',
                                      'cached_input_per_million'), map(_money, rows[1]), strict=True))
                except (ValueError, PricingSourceError):
                    continue
                key = (match[1], region)
                if key in cache and cache[key] != rates:
                    conflicted.add(key)
                cache[key] = rates
            continue
        if head[0] != 'model id':
            continue
        inputs = [i for i, col in enumerate(head) if col.startswith('input unit price (per million tokens)')]
        outputs = [i for i, col in enumerate(head) if col.startswith('output unit price (per million tokens)')]
        if len(inputs) != 1 or not outputs:
            continue
        if len(outputs) > 1 and not (len(rows) >= 3 and
                all('thinking' in rows[1][i].lower() for i in outputs)):
            continue
        context_index = next((i for i, col in enumerate(head) if 'per request' in col and 'token' in col), None)
        cached_index = next((i for i, col in enumerate(head) if col.startswith('cache-hit input unit price (per million tokens)')), None)
        for row in rows[1:]:
            label = re.match(r'^([A-Za-z0-9][\w./-]*)(?:\s|$)', row[0])
            if not label or label[1].lower() in ('model','pattern'):
                continue
            key = (label[1], region)
            # Timed prices, provider discounts by time, or a modality-dependent
            # input/output column need more evidence than one token count.
            if re.search(r'off[- ]peak|peak.hours|busy.hours', row[0], re.I):
                conflicted.add(key)
                continue
            band = _qwen_input_band(row[context_index] if context_index is not None else '')
            if band is None:
                conflicted.add(key)
                continue
            try:
                relevant = [row[i] for i in [inputs[0], *outputs]]
                if cached_index is not None:
                    relevant.append(row[cached_index])
                if any(not re.fullmatch(r'\$\s*\d+(?:\.\d+)?', cell.strip()) for cell in relevant):
                    conflicted.add(key)
                    continue
                output_prices = {_money(row[i]) for i in outputs}
                # Multiple distinct output prices need provider mode evidence.
                # The ordinary input remains independently priceable.
                record = {'input_per_million': _money(row[inputs[0]]),
                          'output_per_million': next(iter(output_prices)) if len(output_prices)==1 else None}
                if cached_index is not None:
                    record['cached_input_per_million'] = _money(row[cached_index])
            except PricingSourceError:
                conflicted.add(key)
                continue
            bands = regional.setdefault(key, {})
            if band in bands and bands[band] != record:
                conflicted.add(key)
            bands[band] = record
    models = {}
    for (model, region), bands in regional.items():
        if (model, region) in conflicted:
            continue
        ordered = sorted(bands.items(), key=lambda item: (item[0][0], item[0][1] or float('inf')))
        if ordered[0][0][0] != 0 or any(previous[0][1] != current[0][0] for previous, current in zip(ordered, ordered[1:])):
            continue
        extras = cache.get((model, region), {})
        tiers = [{'min_exclusive': low, 'max_inclusive': high, **rates, **extras} for (low, high), rates in ordered]
        regional_rate = {**ordered[0][1], **extras}
        if len(tiers) > 1:
            regional_rate['input_token_tiers'] = tiers
        elif tiers[0]['max_inclusive'] is not None:
            regional_rate['long_context_threshold'] = tiers[0]['max_inclusive']
        models.setdefault(model, {'model': model, 'regions': {}})['regions'][region] = regional_rate
    return list(models.values())


def parse_qwen_prices(document):
    tables = _tables(document)
    catalog = _qwen_catalog(tables)
    if catalog:
        return catalog, []
    return _qwen_flash_detail(tables), []


def _qwen_flash_detail(tables):
    models = {}
    for table in tables:
        rows = table['rows']
        if not rows or len(rows[0]) < 3 or 'billing item' not in rows[0][0].lower():
            continue
        if 'price' not in ' '.join(rows[0][1:]).lower() or 'unit' not in rows[0][-1].lower():
            continue
        region = next((name for marker, name in _QWEN_REGIONS.items()
                       if re.search(rf'(?:^|\s)id={re.escape(marker)}(?:-\d+)?(?:\s|$)', table['context'])), None)
        if region is None:
            continue
        prices = {}
        for row in rows[1:]:
            if len(row) < 3 or '1m' not in row[2].lower():
                continue
            item = row[0].lower()
            field = ('input_per_million' if item == 'input' else
                     'output_per_million' if item == 'output' else
                     'cached_input_per_million' if 'implicit cache' in item else
                     'explicit_cache_write_per_million' if 'explicit cache creation' in item else
                     'explicit_cache_read_per_million' if 'explicit cache read' in item else None)
            if field is not None:
                prices[field] = _plain_money(row[1])
        if not {'input_per_million', 'output_per_million'} <= set(prices):
            raise PricingSourceError(f'Qwen {region} 缺少输入或输出价格。')
        entry = models.setdefault('qwen3.8-flash', {'model': 'qwen3.8-flash', 'regions': {}})
        entry['regions'][region] = prices
    if not models: raise PricingSourceError('未找到 Qwen3.8-Flash 的区域价格表。')
    for entry in models.values():
        default = entry['regions'].get('china-beijing') or next(iter(entry['regions'].values()))
        entry.update(default)
        entry['default_region'] = 'china-beijing' if 'china-beijing' in entry['regions'] else next(iter(entry['regions']))
    return list(models.values())


def parse_official_prices(provider, document):
    if provider not in SOURCES: raise PricingSourceError('仅支持 OpenAI、DeepSeek、Anthropic 和 Qwen 官方价格来源。')
    if not isinstance(document, str) or not document.strip(): raise PricingSourceError('官方价格文档为空。')
    parser = {'openai': parse_openai_prices, 'deepseek': parse_deepseek_prices,
              'anthropic': parse_anthropic_prices, 'qwen': parse_qwen_prices}[provider]
    models, issues = parser(document)
    return {'provider': provider, 'currency': 'USD', 'source_url': SOURCES[provider],
            'fetched_at': datetime.now(timezone.utc).isoformat(), 'models': models, 'issues': issues,
            'service_tier': 'standard', 'scope': 'first_party_public_token_rates'}


def parse_openai_long_context_policy(document):
    """Read the exact model page's explicit threshold and price multipliers."""
    text = _text(document)
    pattern = (r'Prompts with\s+(?:more than\s+|>\s*)([\d,.]+)\s*([KM]?)\s+input tokens '
               r'are priced at\s+([\d.]+)\s*[x×]\s+input(\s+and cache rates)?\s+and '
               r'([\d.]+)\s*[x×]\s+output\s+for the full request')
    policies = []
    for match in re.finditer(pattern, text, re.I):
        try:
            threshold = Decimal(match[1].replace(',', '')) * {'': 1, 'K': 1000, 'M': 1000000}[match[2].upper()]
            input_multiplier, output_multiplier = float(Decimal(match[3])), float(Decimal(match[5]))
        except (InvalidOperation, ValueError, KeyError) as exc: raise PricingSourceError('模型页的长上下文阈值或倍率无效。') from exc
        if threshold <= 0 or threshold != threshold.to_integral_value() or any(not math.isfinite(value) or value <= 0 for value in (input_multiplier, output_multiplier)):
            raise PricingSourceError('模型页的长上下文阈值或倍率无效。')
        policies.append({'threshold': int(threshold), 'input_multiplier': input_multiplier,
                         'output_multiplier': output_multiplier,
                         'cache_multiplier': input_multiplier if match[4] else None})
    if policies and any(policy != policies[0] for policy in policies): raise PricingSourceError('模型页包含互相冲突的长上下文定价规则。')
    return policies[0] if policies else None


async def _augment_openai(catalog, client):
    async def enrich(entry):
        source = 'https://developers.openai.com/api/docs/models/' + entry['model']
        reason = None
        try:
            response = await client.get(source + '.md', headers={'Accept': 'text/markdown'})
            response.raise_for_status()
            policy = parse_openai_long_context_policy(response.text)
            if policy is None: reason = '精确模型官方页面未声明可识别的长上下文倍率规则。'
        except httpx.HTTPStatusError as exc: reason = f'精确模型长上下文来源返回 HTTP {exc.response.status_code}。'
        except httpx.TimeoutException: reason = '精确模型长上下文来源请求超过 20 秒。'
        except httpx.RequestError as exc: reason = f'精确模型长上下文来源请求失败（{type(exc).__name__}）。'
        except PricingSourceError as exc: reason = str(exc)
        if reason:
            entry.setdefault('unsupported', {})['long_context'] = reason
            return
        entry['long_context_threshold'] = policy['threshold']
        entry['long_context_source_url'] = source
        # The current pricing table publishes both tiers directly. Use its
        # actual long-context rates; the exact model page supplies the threshold.
        explicit_rates = entry.get('long_context_rates')
        if explicit_rates is None:
            rates = {}
            for field, value in entry.items():
                if not field.endswith('_per_million'): continue
                multiplier = (policy['input_multiplier'] if field == 'input_per_million' else
                              policy['output_multiplier'] if field == 'output_per_million' else policy['cache_multiplier'])
                rates[field] = float(Decimal(str(value))*Decimal(str(multiplier))) if multiplier is not None else None
            entry['long_context_rates'] = rates
        else:
            # Missing long-tier cache/write prices are unknown, not the short
            # rate inherited when the cost calculator merges the two tiers.
            for field in entry:
                if field.endswith('_per_million'): explicit_rates.setdefault(field, None)
        entry.setdefault('unsupported', {}).pop('long_context', None)
        if explicit_rates is None and policy['cache_multiplier'] is None and any('cache' in field for field in entry['long_context_rates']):
            entry['unsupported']['long_context_cache'] = '模型页未明确长上下文缓存倍率；长档缓存价格保留未知，未套用短档价格。'
    await asyncio.gather(*(enrich(entry) for entry in catalog['models'] if entry['model'] in _OPENAI_WORKBENCH_MODELS))
    return catalog


_CORE_TIMEOUT = httpx.Timeout(20., connect=10., read=20., write=10., pool=10.)
_QWEN_TIMEOUT = httpx.Timeout(30., connect=10., read=30., write=10., pool=10.)
_QWEN_MAX_ATTEMPTS = 3
_QWEN_RETRY_BACKOFF_S = 1.0
_TRANSIENT_HTTP_STATUSES = frozenset({429, 500, 502, 503, 504})


async def _get_with_retry(client, url, *, headers, max_attempts=1, backoff_s=1.0):
    last_exc = None
    for attempt in range(max(1, max_attempts)):
        try:
            response = await client.get(url, headers=headers)
            if response.status_code in _TRANSIENT_HTTP_STATUSES and attempt + 1 < max_attempts:
                await asyncio.sleep(backoff_s * (2 ** attempt))
                continue
            response.raise_for_status()
            return response
        except (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError) as exc:
            last_exc = exc
            if attempt + 1 >= max_attempts:
                raise
            await asyncio.sleep(backoff_s * (2 ** attempt))
    if last_exc is not None:
        raise last_exc


async def fetch_official_prices(provider):
    """Public GETs only; OpenAI enriches at most seven exact model pages in parallel."""
    if provider not in FETCH_URLS: raise PricingSourceError('未知官方价格提供方。')
    timeout = _QWEN_TIMEOUT if provider == 'qwen' else _CORE_TIMEOUT
    max_attempts = _QWEN_MAX_ATTEMPTS if provider == 'qwen' else 1
    try:
        # Public documentation has no model credentials. Respect the machine's
        # normal HTTPS proxy/certificate configuration; TLS verification stays on.
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            response = await _get_with_retry(
                client,
                FETCH_URLS[provider],
                headers={'Accept': 'text/markdown' if FETCH_URLS[provider].endswith('.md') else 'text/html'},
                max_attempts=max_attempts,
                backoff_s=_QWEN_RETRY_BACKOFF_S,
            )
            if provider == 'qwen':
                models = _qwen_catalog(_tables(response.text))
                if not models:
                    raise PricingSourceError('百炼官方价目未返回可识别的区域 Token 价格表。')
                catalog = {'provider':'qwen','currency':'USD','source_url':SOURCES['qwen'],
                           'fetched_at':datetime.now(timezone.utc).isoformat(), 'models':models,'issues':[],
                           'service_tier':'standard','scope':'first_party_public_token_rates'}
                # The catalog omits Flash cache-hit rates. Merge its exact model
                # page only when both ordinary prices agree for the same region.
                flash = next((row for row in models if row['model']=='qwen3.8-flash'), None)
                if flash:
                    try:
                        extra = await _get_with_retry(
                            client, QWEN_FLASH_DETAILS, headers={'Accept':'text/html'},
                            max_attempts=2, backoff_s=_QWEN_RETRY_BACKOFF_S,
                        )
                        details = _qwen_flash_detail(_tables(extra.text))[0]
                        for region, rate in flash['regions'].items():
                            quoted = details['regions'].get(region) or {}
                            if (not rate.get('input_token_tiers') and
                                    all(rate.get(key) == quoted.get(key) for key in ('input_per_million','output_per_million'))):
                                for field, value in quoted.items():
                                    if 'cache' in field and field.endswith('_per_million'):
                                        rate.setdefault(field,value)
                                rate['cache_source_url']=QWEN_FLASH_DETAILS
                    except (httpx.HTTPError, PricingSourceError):
                        catalog['issues'].append('Qwen3.8-Flash 缓存补充单价暂不可用。')
            else:
                catalog = parse_official_prices(provider, response.text)
            if provider == 'openai': await _augment_openai(catalog, client)
    except httpx.HTTPStatusError as exc: raise PricingSourceError(f'{provider} 官方价格请求返回 HTTP {exc.response.status_code}。') from exc
    except httpx.TimeoutException as exc: raise PricingSourceError(f'{provider} 官方价格请求超过 {int(timeout.read or 20)} 秒。') from exc
    except httpx.RequestError as exc: raise PricingSourceError(f'{provider} 官方价格请求失败（{type(exc).__name__}）。') from exc
    return catalog
