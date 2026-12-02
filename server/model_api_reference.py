"""Identify a selected catalog revision in frozen methods and request evidence."""
from hashlib import sha256
import json

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class ModelCatalogRef(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    model_id: str = Field(pattern=r'^model-[0-9a-f]{24}$')
    revision: int = Field(ge=1, strict=True)
    provider_revision: int = Field(ge=1, strict=True)
    managed: bool = Field(default=False, strict=True, exclude_if=lambda value: not value)
    provider_id: str | None = Field(default=None, pattern=r'^provider-[0-9a-f]{24}$', exclude_if=lambda value: value is None)
    settings_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')


def settings_digest(settings):
    fields = ('provider', 'base_url', 'model', 'reasoning', 'deepseek_thinking', 'timeout_s', 'max_output_tokens')
    value = {key: settings.get(key) for key in fields}
    # Target adapters enable native reasoning when projecting a RouterTarget to AgentConfig.
    value['reasoning_native'] = settings.get('reasoning_native', True)
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def connection_digest(settings):
    endpoint = settings.get('base_url')
    identity = (
        settings.get('provider'),
        endpoint.rstrip('/') if isinstance(endpoint, str) else None,
        settings.get('model'),
    )
    return sha256(json.dumps(identity, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def managed_ref(value):
    return value if value is not None and value.managed else None


def verified_ref(settings):
    if not isinstance(settings, dict) or not settings.get('catalog_ref'):
        return None
    try:
        ref = ModelCatalogRef.model_validate(settings['catalog_ref'])
    except ValidationError:
        return None
    digest = connection_digest(settings) if ref.managed else settings_digest(settings)
    if ref.settings_sha256 == digest:
        return ref.model_dump(exclude={'settings_sha256', 'managed', 'provider_id'})
    return None
