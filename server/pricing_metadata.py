"""Use explicit token tariffs published by the configured service's model endpoint.

This module never performs I/O. A workspace process calls observe() only after
a successful model-retrieve request and lookup() when preparing a price quote.
"""
from collections import OrderedDict
from collections.abc import Mapping
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import hmac
import json
import math
import re
import secrets
from threading import RLock
import time
from urllib.parse import quote, unquote, urlsplit, urlunsplit

TTL_SECONDS = 300
MAX_MODELS = 256
_secret = secrets.token_bytes(32)
_entries = OrderedDict()
_lock = RLock()
_model_id = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._:/-]{0,159}$")
_providers = {"openai", "compatible", "anthropic"}
_units = {"token": 1, "per_token": 1, "1_token": 1, "per_1_token": 1,
          "per_million": 1_000_000, "million_tokens": 1_000_000, "per_million_tokens": 1_000_000,
          "per_1m_tokens": 1_000_000, "1m_tokens": 1_000_000, "1m": 1_000_000,
          "per_1000000_tokens": 1_000_000, "1000000_tokens": 1_000_000,
          "per_1_million_tokens": 1_000_000, "1_million_tokens": 1_000_000}
_names = {
    "input": "input_per_million", "prompt": "input_per_million", "input_tokens": "input_per_million",
    "output": "output_per_million", "completion": "output_per_million", "output_tokens": "output_per_million",
    "cached_input": "cached_input_per_million", "cache_read": "cached_input_per_million",
    "input_cache_read": "cached_input_per_million", "cache_read_input": "cached_input_per_million",
}
# A separately priced operation cannot be counted from ordinary input/output
# counters, especially for a robotics request carrying images. An explicit zero
# is harmless; an unfamiliar field or nonzero separate price withholds the quote.
_separate = {"request", "per_request", "image", "image_input", "image_output", "audio", "audio_input",
             "audio_output", "video", "internal_reasoning", "web_search", "tool", "tools", "request_fee"}
_controls = {"currency", "unit", "pricing_unit", "service_tier", "modality", "no_cache_discount",
             "cache_discount", "cache_pricing", "text"}

def _get(settings, key, default=None):
    return settings.get(key, default) if isinstance(settings, Mapping) else getattr(settings, key, default)

def _valid_id(value):
    return isinstance(value, str) and _model_id.fullmatch(value) is not None and all(
        part not in ("", ".", "..") for part in value.split("/"))

def _url(value):
    if not isinstance(value, str) or len(value) > 2048 or any(ord(c) <= 32 or ord(c) == 127 for c in value):
        return None
    try:
        info = urlsplit(value)
        host, port = info.hostname, info.port
    except ValueError:
        return None
    if (not host or info.scheme not in ("http", "https") or info.username is not None or info.password is not None
            or info.query or info.fragment or "?" in value or "#" in value or "\\" in value
            or info.scheme == "http" and host not in ("127.0.0.1", "::1", "localhost")):
        return None
    if any(part in (".", "..") for part in unquote(info.path).split("/")) or "//" in info.path:
        return None
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and port != (443 if info.scheme == "https" else 80):
        netloc += f":{port}"
    return urlunsplit((info.scheme, netloc, info.path.rstrip("/"), "", ""))

def _credential(settings):
    key = _get(settings, "api_key", "")
    if hasattr(key, "get_secret_value"):
        key = key.get_secret_value()
    return "" if key is None else key

def _contains_credential(value, key):
    # Short strings can coincide with hostnames innocently; never admit a
    # path segment or model exactly equal to any credential.
    return bool(key) and (key in value.split("/") or (len(key) >= 8 and key in value))

def _identity(settings):
    provider = _get(settings, "provider") or _get(settings, "kind")
    model = _get(settings, "model")
    base = _url(_get(settings, "base_url") or _get(settings, "endpoint") or _get(settings, "url"))
    if not isinstance(provider, str) or provider not in _providers or not _valid_id(model) or not base:
        return None
    # Encoded path separators in a configured base have server-specific meaning;
    # the only encoded slash this module emits is inside the requested model ID.
    if re.search(r"%(?:2f|5c|25)", urlsplit(base).path, re.I):
        return None
    key = _credential(settings)
    if not isinstance(key, str) or _contains_credential(unquote(base), key) or _contains_credential(model, key):
        return None
    scope = hmac.new(_secret, json.dumps([provider, base, key], ensure_ascii=True).encode(), sha256).digest()
    api_base = base + "/v1" if provider == "anthropic" and not base.endswith("/v1") else base
    endpoint = api_base + "/models/" + quote(model, safe="")
    return scope, model, endpoint

def discovery_key(settings):
    """Opaque, process-local identity usable for coalescing on-demand GETs."""
    identity = _identity(settings)
    if identity is None:
        return None
    scope, model, _ = identity
    return hmac.new(_secret, scope + model.encode(), sha256).hexdigest()

def _decimal(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)) or len(str(value)) > 64:
        return None
    text = str(value).strip()
    if not re.fullmatch(r"(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d{1,3})?", text):
        return None
    try:
        result = Decimal(text)
    except InvalidOperation:
        return None
    return result if result.is_finite() and result >= 0 else None

def _normalized_unit(value):
    if not isinstance(value, str):
        return None, None
    text = re.sub(r"[\s/-]+", "_", value.lower().strip()).strip("_").replace(",", "")
    currency = None
    for code in ("usd", "cny"):
        if text.startswith(code + "_"):
            currency = code.upper()
            text = text[len(code)+1:]
            break
    return _units.get(text), currency

def _tariff_field(name):
    for suffix, unit in (("_per_million_tokens", 1_000_000), ("_per_million", 1_000_000),
                         ("_per_1m_tokens", 1_000_000), ("_per_token", 1)):
        if name.endswith(suffix):
            base = name[:-len(suffix)].removesuffix("_cost").removesuffix("_price")
            return _names.get(base), unit
    return _names.get(name.removesuffix("_cost").removesuffix("_price")), None

def _tariff(metadata):
    published = metadata.get("pricing")
    if not isinstance(published, Mapping) or len(published) > 50:
        return None
    fields = dict(published)
    if "text" in fields:
        text = fields.pop("text")
        if not isinstance(text, Mapping) or len(text) > 40:
            return None
        if any(key in fields and fields[key] != value for key, value in text.items()):
            return None
        fields.update(text)
    if fields.get("service_tier", "standard") not in ("default", "standard") or fields.get("modality", "text") != "text":
        return None
    units, currencies = set(), set()
    if "currency" in fields:
        currency = fields["currency"]
        if not isinstance(currency, str) or currency.strip().upper() not in ("USD", "CNY"):
            return None
        currencies.add(currency.strip().upper())
    for name in ("unit", "pricing_unit"):
        if name in fields:
            unit, currency = _normalized_unit(fields[name])
            if not unit:
                return None
            units.add(unit)
            if currency:
                currencies.add(currency)
    if len(currencies) != 1 or len(units) > 1:
        return None
    shared_unit = next(iter(units), None)
    rates = {}
    for name, raw in fields.items():
        if not isinstance(name, str):
            return None
        if name in _controls:
            continue
        if name in _separate:
            if _decimal(raw) != 0:
                return None
            continue
        field, unit = _tariff_field(name)
        price = _decimal(raw)
        if not field or price is None or not (unit or shared_unit) or (unit and shared_unit and unit != shared_unit):
            return None
        if (unit or shared_unit) == 1:
            sign, digits, exponent = price.as_tuple()
            price = Decimal((sign, digits, exponent + 6))
        normalized = float(price)
        if (not math.isfinite(normalized) or Decimal(str(normalized)) != price
                or field in rates and rates[field] != normalized):
            return None
        rates[field] = normalized
    if "input_per_million" not in rates or "output_per_million" not in rates:
        return None
    policies = set()
    for name in ("no_cache_discount", "cache_discount"):
        if name in fields:
            if not isinstance(fields[name], bool):
                return None
            policies.add(fields[name] if name == "no_cache_discount" else not fields[name])
    if "cache_pricing" in fields:
        if fields["cache_pricing"] not in ("same_as_input", "no_discount", "discounted"):
            return None
        policies.add(fields["cache_pricing"] != "discounted")
    if len(policies) > 1:
        return None
    known_policy = next(iter(policies), None)
    ordinary, cached = rates["input_per_million"], rates.get("cached_input_per_million")
    if known_policy is not None and cached is not None and known_policy != (ordinary == cached):
        return None
    if known_policy is True:
        rates["cached_input_per_million"] = ordinary
    return {**rates, "currency": currencies.pop(), "no_cache_discount": known_policy is True or cached == ordinary,
            "cache_discount_known": known_policy is not None or cached is not None}

def _prune(now):
    for key in [key for key, (observed, _, _) in _entries.items() if now-observed >= TTL_SECONDS]:
        _entries.pop(key, None)

def observe(settings, metadata, *, response_url):
    """Record an explicit price from the successful exact configured endpoint."""
    identity = _identity(settings)
    if identity is None:
        return None
    scope, requested, endpoint = identity
    if (not isinstance(metadata, Mapping) or str(response_url).endswith("/")
            or _url(str(response_url)) != endpoint):
        return None
    canonical = metadata.get("id")
    aliases = metadata.get("aliases", [])
    key_text = _credential(settings)
    valid = (_valid_id(canonical) and isinstance(aliases, list) and len(aliases) <= 64
             and all(_valid_id(alias) for alias in aliases)
             and not any(_contains_credential(name, key_text) for name in [canonical, *aliases])
             and not any(isinstance(metadata.get(name), list) for name in ("models", "data")))
    names = frozenset([canonical, *aliases]) if valid else frozenset()
    tariff = _tariff(metadata) if requested in names else None
    now = time.monotonic()
    with _lock:
        _prune(now)
        if tariff is None:
            # A newly successful, authoritative lookup may withdraw the tariff.
            for key in [k for k, (_, ids, _) in _entries.items() if k[0] == scope and requested in ids]:
                _entries.pop(key)
            return None
        # Store the allowlisted result only. Neither metadata, headers nor the
        # key used to authenticate the successful retrieval is retained.
        row = {**tariff, "provider": "service_metadata", "price_origin": "service_model_metadata",
               "source_protocol": "messages" if _get(settings, "provider", _get(settings, "kind")) == "anthropic" else "openai_compatible",
               "billing_kind": "api", "service_tier": "standard", "source_model": canonical, "source_url": endpoint,
               "status": "ready", "updated_at": datetime.now(timezone.utc).isoformat()}
        key = (scope, canonical)
        _entries[key] = (now, names, row)
        _entries.move_to_end(key)
        while len(_entries) > MAX_MODELS:
            _entries.popitem(last=False)
    return lookup(settings)

def lookup(settings, *, basis="recorded_snapshot"):
    """Get an unexpired, unambiguous service-published quote without I/O."""
    identity = _identity(settings)
    if identity is None:
        return None
    scope, requested, _ = identity
    with _lock:
        _prune(time.monotonic())
        matches = [row for (entry_scope, _), (_, names, row) in _entries.items()
                   if entry_scope == scope and requested in names]
        if len(matches) != 1:
            return None
        return {**deepcopy(matches[0]), "model":requested, "basis":basis}
