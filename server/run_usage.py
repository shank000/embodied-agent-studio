"""Incremental read-only projection of a run's logged inference calls for the live usage chart."""
from functools import lru_cache
import json
import os
import re
from threading import Lock
from urllib.parse import urlsplit, urlunsplit

from .model_api_reference import verified_ref


_KIND = re.compile(rb'^\s*\{\s*(?:"timestamp"\s*:\s*"[^"]*"\s*,\s*)?"event"\s*:\s*"([a-zA-Z0-9_]+)"')
_KINDS = {'start', 'round_start', 'round_end', 'observation', 'inference', 'inference_start', 'inference_price', 'model_output', 'action'}
_CALL = ('call_id', 'parent_call_id', 'round', 'provider', 'model', 'harness', 'requested_model', 'status',
         'started_at', 'ended_at', 'response_at', 'usage_scope', 'usage_source', 'billing_scope', 'protocol',
         'upstream_protocol', 'service_tier', 'inference_geo', 'input_tokens', 'output_tokens', 'reasoning_tokens', 'total_tokens',
         'inference_s', 'cli_total_cost_usd', 'dsh_assistant_messages','text_image_only')
_PRICE = ('provider', 'model', 'region', 'status', 'basis', 'billing_kind', 'reference_kind', 'source_url',
          'updated_at', 'currency','price_origin','source_protocol','configured_price_source',
          'input_per_million', 'output_per_million', 'cached_input_per_million')
_COST = ('status', 'basis', 'evidence_type', 'excluded_from_total', 'has_reference', 'known_amount_available',
         'source_url', 'known_amount_usd', 'amount_usd', 'known_reference_amount_available',
         'known_reference_amount_usd', 'reference_amount_usd', 'amount_min_usd', 'amount_max_usd',
         'reference_amount_min_usd', 'reference_amount_max_usd', 'source_amount_cny', 'source_known_amount_cny',
         'source_reference_amount_cny', 'source_known_reference_amount_cny', 'source_amount_min_cny',
         'source_amount_max_cny', 'source_reference_amount_min_cny', 'source_reference_amount_max_cny')
_USAGE = ('input_tokens', 'prompt_tokens', 'output_tokens', 'completion_tokens', 'total_tokens',
          'reasoning_tokens', 'reasoning_output_tokens', 'cached_input_tokens', 'cached_tokens',
          'prompt_cache_hit_tokens', 'prompt_cache_miss_tokens', 'cache_read_input_tokens',
          'cache_creation_input_tokens', 'cache_write_input_tokens', 'cache_write_tokens', 'cost', 'is_byok',
          'service_tier', 'inference_geo','cost_in_usd_ticks','cached_prompt_text_tokens','num_sources_used','grounding_requests')
_DETAILS = ('cached_tokens', 'cache_write_tokens', 'cache_creation_input_tokens', 'reasoning_tokens',
            'image_tokens', 'audio_tokens', 'text_tokens')
_TTL = ('ephemeral_5m_input_tokens', 'ephemeral_1h_input_tokens', 'ephemeral_30m_input_tokens',
        'ephemeral_12h_input_tokens', 'ttl_5m_tokens', 'ttl_1h_tokens', 'ttl_30m_tokens', 'ttl_12h_tokens')


def _pick(mapping, fields):
    if not isinstance(mapping, dict): return {}
    return {key: mapping[key] for key in fields
            if key in mapping and isinstance(mapping[key], (str, int, float, bool, type(None)))}


def _usage(raw):
    if not isinstance(raw, dict): return None
    result = _pick(raw, _USAGE)
    for key in ('input_tokens_details', 'prompt_tokens_details', 'output_tokens_details', 'completion_tokens_details'):
        if not isinstance(raw.get(key), dict): continue
        detail = raw[key]
        result[key] = _pick(detail, _DETAILS)
        for ttl in ('cache_creation', 'cache_write_tokens_details'):
            if isinstance(detail.get(ttl), dict): result[key][ttl] = _pick(detail[ttl], _TTL)
    for key, names in (('cache_creation', _TTL), ('server_tool_use', ('web_search_requests',)),
                       ('cost_details', ('upstream_inference_cost', 'upstream_inference_prompt_cost',
                                         'upstream_inference_completions_cost'))):
        if isinstance(raw.get(key), dict): result[key] = _pick(raw[key], names)
    return result


def _endpoint(value):
    if not isinstance(value, str): return None
    try:
        u = urlsplit(value)
        if not u.scheme:
            return u.path if u.path.strip('/') in ('chat/completions', 'responses', 'messages') else None
        if u.scheme not in ('http', 'https') or not u.hostname or u.username or u.password: return None
        # The origin and API path identify the biller. A URL query can contain credentials.
        return urlunsplit((u.scheme, u.netloc, u.path, '', ''))
    except ValueError: return None


def _identity(raw):
    out = _pick(raw, ('provider', 'kind', 'model', 'harness', 'service_tier'))
    if isinstance(raw, dict):
        source = raw.get('base_url') or raw.get('endpoint') or raw.get('url')
        url = _endpoint(source)
        if url and source == url: out['base_url'] = url
    return out


def _frozen_identity(raw):
    identity = _identity(raw)
    ref = verified_ref(raw)
    if ref:
        identity['catalog_ref'] = ref
    if isinstance(raw, dict) and isinstance(raw.get('price'), dict):
        identity['price'] = raw['price']
    return identity


def _compact(data):
    row = _pick(data, _CALL)
    if data.get('usage') is not None: row['usage'] = _usage(data['usage'])
    models = data.get('model_usage_models')
    if models is None and isinstance(data.get('cli_model_usage'), dict):
        models = list(data['cli_model_usage'])
    if isinstance(models, list):
        row['model_usage_models'] = [name if isinstance(name, str) and len(name) <= 120 else None for name in models[:16]]
        if len(models) > 16:
            row['model_usage_models'].append(None)
    for key, fields in (('routing', ('resolved_model',)), ('probability_router', ('target_id',)),
                        ('prompt_cache_options', ('ttl',)), ('cost', _COST), ('pricing', _PRICE)):
        if isinstance(data.get(key), dict): row[key] = _pick(data[key], fields)
    for key in ('cost', 'pricing'):
        if row.get(key, {}).get('source_url'):
            row[key]['source_url'] = _endpoint(row[key]['source_url'])
    url = _endpoint(data.get('upstream_endpoint'))
    if url and '://' not in url: row['upstream_endpoint'] = url
    return row


def _cost_for(data, row, config, routes):
    from .costing import calculate_call_cost
    from .pricing import estimate_archived_call
    original = data['cost'] if isinstance(data.get('cost'), dict) else {}
    if (row.get('status') == 'running' or original.get('status') in ('complete', 'range', 'reference') or
            original.get('evidence_type') == 'provider_reported_charge' or original.get('excluded_from_total')):
        return
    saved = data['pricing'] if isinstance(data.get('pricing'), dict) else {}
    if saved.get('status') in ('ready', 'stale'):
        quote = saved
    else:
        target = (row.get('probability_router') or {}).get('target_id')
        source = (routes.get(target) or {}) if routes is not None else config
        quote = estimate_archived_call(row, source, _identity(data))
    cost = calculate_call_cost(row, quote)
    if not original or cost.get('status') not in ('unavailable', None):
        row['cost'] = _pick(cost, _COST)
        row['pricing'] = _pick(quote, _PRICE)


def _needs_reprice(row):
    if row.get('status') == 'running':
        return False
    cost = row.get('cost') if isinstance(row.get('cost'), dict) else {}
    return not (
        cost.get('status') in ('complete', 'range', 'reference') or
        cost.get('evidence_type') == 'provider_reported_charge' or
        cost.get('excluded_from_total')
    )


class UsageIndex:
    def __init__(self):
        self.lock = Lock()
        self.reset()

    def reset(self):
        self.offset = self.current = 0
        self.file_id = self.modified = None
        self.price_generation = None
        self.calls = {}
        self.finished = set()
        self.early_prices = {}
        self._reprice_sources = {}
        self.rounds = {}
        self.legacy = []
        self.legacy_actions = {}
        self.config = {}
        self.routes = None

    def consume(self, event, price_call):
        kind, data = event.get('event'), event.get('data')
        if not isinstance(data, dict): return
        if kind == 'start':
            recipe = data.get('recipe') or {}
            settings = recipe.get('agent') or recipe.get('policy') or data.get('settings') or {}
            self.config = {**_identity(data), **_frozen_identity(settings)}
            router = settings.get('router') or {}
            if router.get('enabled'):
                self.routes = {t['id']: _frozen_identity(t) for t in router.get('targets', ()) if isinstance(t, dict) and t.get('id')}
            return
        number = data.get('round', data.get('step', self.current))
        if kind in ('round_start', 'observation') and isinstance(number, int): self.current = number
        if kind in ('round_start', 'round_end', 'observation') and isinstance(number, int) and number > 0:
            row = self.rounds.setdefault(number, {'round': number})
            if kind == 'round_start': row.update(started_at=event.get('timestamp'), status='running')
            elif kind == 'round_end': row.update(ended_at=event.get('timestamp'), status=data.get('status'))
            return
        if kind == 'inference_price':
            cid = data.get('call_id')
            compact = _compact(data)
            price, cost = compact.get('pricing', {}), compact.get('cost', {})
            if (not isinstance(cid, str) or price.get('price_origin') != 'service_model_metadata' or
                    cost.get('evidence_type') != 'service_published_estimate'):
                return
            correction = {'pricing':price, 'cost':cost}
            if cid in self.finished:
                self.calls[cid].update(correction)
                if not _needs_reprice(self.calls[cid]):
                    self._reprice_sources.pop(cid, None)
            else:
                self.early_prices[cid] = correction
            return
        if kind in ('inference', 'inference_start'):
            cid = data.get('call_id')
            if not isinstance(cid, str) or not cid or (kind == 'inference_start' and cid in self.finished): return
            if kind == 'inference': self.finished.add(cid)
            row = {**self.calls.get(cid, {}), **_compact(data)}
            row.setdefault('round', number)
            target_id = (row.get('probability_router') or {}).get('target_id')
            source = self.config if self.routes is None and not target_id else (self.routes or {}).get(target_id, {})
            requested = row.get('requested_model') or row.get('model')
            row.pop('catalog_ref', None)
            if (source.get('catalog_ref') and source.get('model') == requested and
                    source.get('provider') == row.get('provider') and
                    row.get('billing_scope') != 'aggregate'):
                row['catalog_ref'] = dict(source['catalog_ref'])
            row['status'] = data.get('status') or ('running' if kind == 'inference_start' else 'complete')
            if kind == 'inference':
                row.setdefault('ended_at', row.get('response_at') or event.get('timestamp'))
                price_call(data, row, self.config, self.routes)
                if cid in self.early_prices:
                    row.update(self.early_prices.pop(cid))
                saved_pricing = data.get('pricing') if isinstance(data.get('pricing'), dict) else {}
                if _needs_reprice(row) and saved_pricing.get('status') not in ('ready', 'stale'):
                    reprice_src = _identity(data)
                    if isinstance(data.get('cost'), dict):
                        reprice_src['cost'] = _pick(data['cost'], _COST)
                    self._reprice_sources[cid] = reprice_src
                else:
                    self._reprice_sources.pop(cid, None)
            self.calls[cid] = row
            if self.legacy: self.legacy.clear()
            if self.legacy_actions: self.legacy_actions.clear()
        elif not self.calls and kind in ('model_output', 'action'):
            if kind == 'action':
                self.legacy_actions[number] = _usage(data.get('usage'))
                return
            raw = data.get('response') if isinstance(data.get('response'), dict) else data
            row = _compact({**_identity(self.config), **_pick(data, _CALL), 'usage':raw.get('usage')})
            row.update(round=number or len(self.legacy)+1, ended_at=event.get('timestamp'), status='returned')
            self.legacy.append((row, 'latency_s' in data))

    def reprice(self, generation, *, price_call):
        """Re-evaluate only previously unpriced calls when catalog prices update."""
        if generation == self.price_generation:
            return 0
        repriced = 0
        if self.price_generation is not None and self._reprice_sources:
            for cid in list(self._reprice_sources):
                row = self.calls.get(cid)
                if row is None:
                    self._reprice_sources.pop(cid, None)
                    continue
                price_call(self._reprice_sources[cid], row, self.config, self.routes)
                repriced += 1
                if not _needs_reprice(row):
                    self._reprice_sources.pop(cid, None)
        self.price_generation = generation
        return repriced

    def read(self, path, *, active, price_call):
        if not path.is_file(): return
        with path.open('rb') as stream:
            info = os.fstat(stream.fileno())
            fid = (info.st_dev, info.st_ino)
            if fid != self.file_id or info.st_size < self.offset or (
                info.st_size == self.offset and info.st_mtime_ns != self.modified
            ):
                self.reset()
            self.file_id, self.modified = fid, info.st_mtime_ns
            stream.seek(self.offset)
            while self.offset < info.st_size:
                line = stream.readline(info.st_size-self.offset)
                if not line or (active and not line.endswith(b'\n')): break
                self.offset += len(line)
                header = _KIND.match(line, 0, 260)
                if header:
                    kind = header[1].decode('ascii')
                    if kind not in _KINDS or (self.calls and kind in ('model_output','action')): continue
                try: event = json.loads(line)
                except (ValueError, UnicodeError): continue
                if isinstance(event, dict): self.consume(event, price_call)

    def snapshot(self, run_id, *, active, price_call):
        rounds = {n: {**v, 'calls':[]} for n,v in self.rounds.items()}
        prep, sessions = [], []
        calls = self.calls.values()
        if not self.calls and self.legacy:
            detailed = {r['round'] for r, yes in self.legacy if yes}
            calls = []
            for i,(original,yes) in enumerate(self.legacy):
                if not yes and original['round'] in detailed: continue
                r = {**original, 'call_id':f'legacy-{i+1}'}
                if not r.get('usage'): r['usage'] = self.legacy_actions.get(r['round'])
                price_call(r, r, self.config, self.routes)
                calls.append(r)
        for stored in calls:
            r = {**stored}
            if r.get('status')=='running' and not active: r['status']='interrupted'
            n = r.get('round')
            if r.get('usage_scope') == 'harness_session': sessions.append(r)
            elif type(n) is not int or n < 1: prep.append(r)
            else: rounds.setdefault(n, {'round': n,'calls':[]})['calls'].append(r)
        rows = sorted(rounds.values(), key=lambda r:r['round'], reverse=True)
        for row in rows:
            if row.get('status')=='running' and not active: row['status']='interrupted'
        return {'run_id':run_id,'active':active,'compact':True,'view':'usage','total':len(rows),'rounds':rows,
                'session_calls':sessions,'preparation_calls':prep}


@lru_cache(maxsize=64)
def _index(path):
    return UsageIndex()


def run_usage(run_id):
    from .runlog import LIVE_RUNS, run_folder
    from .pricing import catalog
    path = run_folder(run_id) / 'events.jsonl'
    # A newly published official tariff can resolve amounts for which the run had no usable quote.
    generation = tuple((p['provider'], p['updated_at']) for p in catalog.status()['providers'])
    index = _index(path)
    with index.lock:
        log = LIVE_RUNS.get(run_id)
        active = bool(log and not log._finished)
        index.read(path, active=active, price_call=_cost_for)
        index.reprice(generation, price_call=_cost_for)
        return index.snapshot(run_id, active=active, price_call=_cost_for)
