"""Private, per-workspace model inventory and connection evidence.

A catalog change never mutates a running controller or an experiment recipe.
"""
from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
import tempfile
from pathlib import Path
from secrets import token_hex
from threading import RLock
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator, model_validator

from .agent import AgentConfig
from .model_api_reference import ModelCatalogRef, connection_digest, managed_ref
from .connection_probe import _public_target, probe_agent_connection
from .data_paths import data_path
from .model_capabilities import discover_model_capabilities


Protocol = Literal['compatible', 'openai', 'anthropic', 'codex']
Capability = Literal['text', 'vision', 'tools', 'reasoning']
Role = Literal['planner', 'actor', 'router', 'verifier']
DisplayName = Annotated[str, Field(min_length=1, max_length=120)]
Revision = Annotated[int, Field(ge=1, strict=True)]
Identifier = Annotated[str, Field(max_length=80, pattern=r'^[a-zA-Z0-9_.-]+$')]
UpstreamModel = Annotated[str, Field(min_length=1, max_length=120, pattern=r'^[\w./:-]+$')]
OutputBudget = Annotated[int, Field(ge=512, strict=True)]
RequestTimeout = Annotated[int, Field(ge=15, le=600, strict=True)]
Reasoning = Annotated[str, Field(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9_.-]+$')]
ApiKey = Annotated[SecretStr, Field(max_length=4096)]
_PROVIDER_CONNECTION_FIELDS = {'provider', 'base_url'}
_MODEL_METADATA_FIELDS = {'name', 'note'}
_ROLE_CAPABILITIES = {
    'planner': {'text', 'tools'}, 'actor': {'vision', 'tools'},
    'router': {'text'}, 'verifier': {'vision'},
}
_CAPABILITY_EVIDENCE = {
    'provider', 'model', 'resolved_model', 'source', 'source_url', 'verified',
    'reasoning_supported', 'reasoning_control', 'levels', 'default_level', 'thinking_modes',
    'message', 'metadata_status',
}
_CHECK_HISTORY_LIMIT = 300


class CatalogInput(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class ProviderFields(CatalogInput):
    type: Identifier = 'custom'
    name: DisplayName
    provider: Protocol
    region: str = Field(default='', max_length=80)
    base_url: str = Field(default='', max_length=1000)

    @field_validator('name', 'region', mode='before')
    @classmethod
    def strip_whitespace(cls, value):
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode='after')
    def normalize_connection(self):
        if self.provider == 'codex' and not self.base_url.strip():
            self.base_url = 'https://api.openai.com/v1'
        address = AgentConfig.valid_url(self.base_url.strip())
        try:
            _ = urlsplit(address).port
        except ValueError as exc:
            raise ValueError('服务地址端口无效。') from exc
        self.base_url = address
        return self


class ProviderCreate(ProviderFields):
    api_key: ApiKey | None = None


class ProviderPatch(CatalogInput):
    expected_revision: Revision
    type: Identifier | None = None
    name: DisplayName | None = None
    provider: Protocol | None = None
    region: Annotated[str, Field(max_length=80)] | None = None
    base_url: Annotated[str, Field(max_length=1000)] | None = None


class CredentialUpdate(CatalogInput):
    expected_revision: Revision
    api_key: ApiKey | None


class ModelFields(CatalogInput):
    name: DisplayName
    model: UpstreamModel
    provider_id: Identifier
    capabilities: list[Capability] = Field(default_factory=lambda: ['text', 'tools'], min_length=1, max_length=4)
    max_output_tokens: OutputBudget = 16384
    timeout_s: RequestTimeout = 120
    reasoning: Reasoning | None = None
    reasoning_native: bool = True
    deepseek_thinking: Literal['enabled', 'disabled'] = 'enabled'
    enabled: bool = True
    note: str = Field(default='', max_length=2000)

    @field_validator('name', 'model', 'note', mode='before')
    @classmethod
    def strip_whitespace(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator('capabilities')
    @classmethod
    def unique_capabilities(cls, value):
        return list(dict.fromkeys(value))


class ModelPatch(CatalogInput):
    expected_revision: Revision
    name: DisplayName | None = None
    model: UpstreamModel | None = None
    provider_id: Identifier | None = None
    capabilities: Annotated[list[Capability], Field(min_length=1, max_length=4)] | None = None
    max_output_tokens: OutputBudget | None = None
    timeout_s: RequestTimeout | None = None
    reasoning: Reasoning | None = None
    reasoning_native: bool | None = None
    deepseek_thinking: Literal['enabled', 'disabled'] | None = None
    enabled: bool | None = None
    note: Annotated[str, Field(max_length=2000)] | None = None


class PreferencesUpdate(CatalogInput):
    default_model_id: Identifier | None = None
    roles: dict[Role, Identifier | None] = Field(default_factory=dict)


def _empty_catalog():
    return {'schema_version': 1, 'providers': {}, 'models': {}, 'credentials': {},
            'default_model_id': None, 'roles': dict.fromkeys(_ROLE_CAPABILITIES), 'checks': []}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _secret(value):
    key = value.get_secret_value().strip() if value is not None else None
    if key == '':
        raise HTTPException(422, '请填写非空 API Key，清除凭据请使用独立操作。')
    if key and any(character.isspace() for character in key):
        raise HTTPException(422, 'API Key 不能包含空白字符。')
    return key


def _lookup(rows, identifier, label):
    row = rows.get(identifier)
    if row is None:
        raise HTTPException(404, f'{label}不存在。')
    return row


def _expected(row, revision):
    if row['revision'] != revision:
        raise HTTPException(409, '该配置已更新，请刷新后再保存。')


def _unique_name(rows, name, exclude=None):
    if any(identifier != exclude and row['name'].casefold() == name.casefold()
           for identifier, row in rows.items()):
        raise HTTPException(409, '该名称已存在，请使用不同的显示名称。')


def _clean_text(value, key, limit=500):
    if not isinstance(value, str):
        return None
    if key:
        value = value.replace(key, '[已隐藏密钥]')
    return value[:limit]


def _capability_dto(raw, key):
    result = {}
    for field in _CAPABILITY_EVIDENCE.intersection(raw):
        value = raw[field]
        if isinstance(value, str):
            result[field] = _clean_text(value, key)
        elif isinstance(value, list):
            result[field] = [_clean_text(item, key, limit=128) for item in value[:32] if isinstance(item, str)]
        elif isinstance(value, bool) or value is None:
            result[field] = value
    return result


class ModelCatalog:
    def __init__(self, path=None, *, persistent_credentials=None):
        self.path = Path(path) if path is not None else data_path('model-api', 'catalog.json')
        self.persistent_credentials = (os.environ.get('TIERACT_WORKSPACE') == '1'
                                       if persistent_credentials is None else persistent_credentials)
        self._volatile_credentials = {}
        self._lock = RLock()
        self._io_lock = asyncio.Lock()
        self._probe_slots = asyncio.Semaphore(3)
        self._latest_checks = {}
        self._latest_discovery = {}

    async def _run_io(self, fn, *args, **kwargs):
        async with self._io_lock:
            return await asyncio.to_thread(fn, *args, **kwargs)

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            data = _empty_catalog()
        except (OSError, ValueError) as error:
            raise HTTPException(503, '模型目录暂不可读取，原始文件已保留。') from error
        if (not isinstance(data, dict) or data.get('schema_version') != 1 or
                any(not isinstance(data.get(field), dict) for field in ('providers', 'models', 'credentials', 'roles'))
                or not isinstance(data.get('checks'), list)):
            raise HTTPException(503, '模型目录格式无效，原始文件已保留。')
        if not self.persistent_credentials:
            data['credentials'] = deepcopy(self._volatile_credentials)
        return data

    def _write(self, data):
        published = data if self.persistent_credentials else {**data, 'credentials': {}}
        temporary = None
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            descriptor, temporary = tempfile.mkstemp(prefix='.catalog-', dir=self.path.parent)
            with os.fdopen(descriptor, 'w', encoding='utf-8') as file:
                json.dump(published, file, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.path)
        except (OSError, ValueError) as error:
            raise HTTPException(503, '模型目录暂时无法保存，请稍后重试。') from error
        finally:
            if temporary is not None:
                Path(temporary).unlink(missing_ok=True)
        if not self.persistent_credentials:
            self._volatile_credentials = deepcopy(data['credentials'])

    @staticmethod
    def _credential(data, provider):
        item = data['credentials'].get(provider['id'])
        if (provider['provider'] != 'codex' and isinstance(item, dict) and
                all(item.get(field) == provider[field] for field in _PROVIDER_CONNECTION_FIELDS)):
            key = item.get('value')
            if isinstance(key, str):
                return key
        return ''

    @staticmethod
    def _provider_dto(data, row):
        return {**{field: row[field] for field in (*ProviderFields.model_fields, 'id', 'revision')},
                'has_api_key': bool(ModelCatalog._credential(data, row))}

    @staticmethod
    def _model_status(row):
        if not row['enabled']:
            return 'disabled'
        check = row.get('check')
        if check:
            if check['status'] == 'ok' and check['inference_verified']:
                return 'ready'
            if check['status'] == 'error':
                return 'error'
        return 'pending'

    @staticmethod
    def _model_dto(row, provider):
        identity = {'provider': provider['provider'], 'base_url': provider['base_url'], 'model': row['model']}
        reference = ModelCatalogRef(
            model_id=row['id'], revision=row['revision'], provider_id=provider['id'],
            provider_revision=provider['revision'], managed=True, settings_sha256=connection_digest(identity),
        )
        return {**{field: row[field] for field in (*ModelFields.model_fields, 'id', 'revision')},
                'status': ModelCatalog._model_status(row), 'check': row.get('check'),
                'capability_evidence': row.get('capability_evidence'),
                'connection_ref': reference.model_dump()}

    def resolve_agent_config(self, config, *, active_only=True, require_credentials=True):
        # Keep the entire routing pool on one atomic directory read.
        primary = managed_ref(config.catalog_ref) if not active_only or not config.router.enabled else None
        targets = [(slot, ref) for slot in config.router.targets
                   if (not active_only or (config.router.enabled and slot.weight > 0))
                   and (ref := managed_ref(slot.catalog_ref))]
        if not primary and not targets:
            return config
        if config.harness == 'http' and config.forward_model_key:
            raise ValueError('目录凭据不能转交给 HTTP Harness。')
        with self._lock:
            try:
                data = self._read()
            except HTTPException as exc:
                raise ValueError('模型 API 目录暂不可读取。') from exc
            snapshot = config.model_copy(deep=True)
            if primary:
                snapshot.api_key = self._managed_key(data, snapshot, primary, require_credentials)
            by_id = {slot.id: ref for slot,ref in targets}
            for slot in snapshot.router.targets:
                if slot.id in by_id:
                    slot.api_key = self._managed_key(data, slot, by_id[slot.id], require_credentials)
            return snapshot

    def _managed_key(self, data, settings, reference, require_credentials):
        model = data['models'].get(reference.model_id)
        if not model or (require_credentials and not model['enabled']):
            raise ValueError('模型 API 目录连接已停用或移除，请重新选择模型。')
        provider = data['providers'].get(model['provider_id'])
        if not provider or reference.provider_id != provider['id']:
            raise ValueError('模型 API 目录服务商已改变，请重新绑定。')
        identity = {'provider': provider['provider'], 'base_url': provider['base_url'], 'model': model['model']}
        configured = settings.model_dump(include={'provider', 'base_url', 'model'})
        digest = connection_digest(identity)
        if reference.settings_sha256 != digest or connection_digest(configured) != digest:
            raise ValueError('模型 API 目录连接身份与冻结配置不一致，请重新绑定。')
        key = self._credential(data, provider)
        if require_credentials and provider['provider'] != 'codex' and not key:
            raise ValueError('模型 API 目录缺少有效凭据，请在服务商配置中更新。')
        return SecretStr(key)

    def overview(self):
        with self._lock:
            data = self._read()
            return {'providers': [self._provider_dto(data, row) for row in data['providers'].values()],
                    'models': [self._model_dto(row, data['providers'][row['provider_id']]) for row in data['models'].values()],
                    'default_model_id': data['default_model_id'], 'roles': data['roles'],
                    'checks': list(reversed(data['checks']))}

    def model_connection(self, model_id, *, require_enabled=True):
        """Resolve an execution snapshot internally without exposing the key via HTTP."""
        with self._lock:
            data = self._read()
            model = _lookup(data['models'], model_id, '模型连接')
            if require_enabled and not model['enabled']:
                raise HTTPException(409, '该模型已停用，请先启用连接。')
            provider = _lookup(data['providers'], model['provider_id'], '服务商')
            return self._model_dto(model, provider), self._provider_dto(data, provider), SecretStr(self._credential(data, provider))

    def _store_credential(self, data, provider, key):
        if key and provider['provider'] == 'codex':
            raise HTTPException(422, 'Codex 使用工作区登录，请通过现有登录流程管理。')
        identifier = provider['id']
        if key is None:
            data['credentials'].pop(identifier, None)
        elif key:
            data['credentials'][identifier] = {
                'provider': provider['provider'], 'base_url': provider['base_url'], 'value': key,
            }

    @staticmethod
    def _invalidate_model(model):
        model['check'] = None
        model['capability_evidence'] = None
        model['connection_revision'] += 1

    def _invalidate_provider_dependents(self, data, provider_id):
        for model in data['models'].values():
            if model['provider_id'] == provider_id:
                self._invalidate_model(model)

    def create_provider(self, value):
        key = _secret(value.api_key)
        with self._lock:
            data = self._read()
            _unique_name(data['providers'], value.name)
            row = {**value.model_dump(exclude={'api_key'}), 'id': 'provider-' + token_hex(12),
                   'revision': 1, 'connection_revision': 1}
            data['providers'][row['id']] = row
            self._store_credential(data, row, key)
            self._write(data)
            return self._provider_dto(data, row)

    def update_provider(self, identifier, value):
        with self._lock:
            data = self._read()
            row = _lookup(data['providers'], identifier, '服务商')
            _expected(row, value.expected_revision)
            base = {field: row[field] for field in ProviderFields.model_fields}
            changes = value.model_dump(exclude={'expected_revision'}, exclude_unset=True)
            try:
                fields = ProviderFields.model_validate({**base, **changes}).model_dump()
            except ValidationError as error:
                raise HTTPException(422, '服务商配置无效，请检查名称、协议和地址。') from error
            if fields == base:
                return self._provider_dto(data, row)
            _unique_name(data['providers'], fields['name'], exclude=identifier)
            changed_connection = any(row[field] != fields[field] for field in _PROVIDER_CONNECTION_FIELDS)
            row.update(fields)
            row['revision'] += 1
            if changed_connection:
                row['connection_revision'] += 1
                data['credentials'].pop(identifier, None)
                self._invalidate_provider_dependents(data, identifier)
            self._write(data)
            return self._provider_dto(data, row)

    def set_credential(self, identifier, expected_revision, api_key, *, expected_connection=None):
        key = _secret(api_key)
        with self._lock:
            data = self._read()
            row = _lookup(data['providers'], identifier, '服务商')
            _expected(row, expected_revision)
            if expected_connection is not None and expected_connection != (row['provider'], row['base_url']):
                raise HTTPException(409, '凭据所属协议或地址和此服务商连接不一致。')
            if (key or '') == self._credential(data, row):
                return self._provider_dto(data, row)
            self._store_credential(data, row, key)
            row['revision'] += 1
            row['connection_revision'] += 1
            self._invalidate_provider_dependents(data, identifier)
            self._write(data)
            return self._provider_dto(data, row)

    def create_model(self, value):
        with self._lock:
            data = self._read()
            _lookup(data['providers'], value.provider_id, '服务商')
            _unique_name(data['models'], value.name)
            row = {**value.model_dump(), 'id': 'model-' + token_hex(12), 'revision': 1,
                   'connection_revision': 1, 'check': None, 'capability_evidence': None}
            data['models'][row['id']] = row
            self._write(data)
            return self._model_dto(row, data['providers'][row['provider_id']])

    def update_model(self, identifier, value):
        with self._lock:
            data = self._read()
            row = _lookup(data['models'], identifier, '模型连接')
            _expected(row, value.expected_revision)
            base = {field: row[field] for field in ModelFields.model_fields}
            changes = value.model_dump(exclude={'expected_revision'}, exclude_unset=True)
            try:
                fields = ModelFields.model_validate({**base, **changes}).model_dump()
            except ValidationError as error:
                raise HTTPException(422, '模型配置无效，请检查模型名称、能力和推理预算。') from error
            if fields == base:
                return self._model_dto(row, data['providers'][row['provider_id']])
            _lookup(data['providers'], fields['provider_id'], '服务商')
            _unique_name(data['models'], fields['name'], exclude=identifier)
            changed_connection = any(fields[field] != base[field] for field in fields.keys() - _MODEL_METADATA_FIELDS)
            row.update(fields)
            row['revision'] += 1
            if not row.get('enabled', True):
                if data.get('default_model_id') == identifier:
                    data['default_model_id'] = None
                for name, assigned in list((data.get('roles') or {}).items()):
                    if assigned == identifier:
                        data['roles'][name] = None
            if changed_connection:
                self._invalidate_model(row)
            self._write(data)
            return self._model_dto(row, data['providers'][row['provider_id']])

    def delete_model(self, identifier, revision):
        with self._lock:
            data = self._read()
            row = _lookup(data['models'], identifier, '模型连接')
            _expected(row, revision)
            del data['models'][identifier]
            self._latest_checks.pop(identifier, None)
            self._latest_discovery.pop(identifier, None)
            if data['default_model_id'] == identifier:
                data['default_model_id'] = None
            for name, value in data['roles'].items():
                if value == identifier:
                    data['roles'][name] = None
            self._write(data)
            return {'deleted': identifier}

    def update_preferences(self, value):
        with self._lock:
            data = self._read()
            requested = value.model_dump(exclude_unset=True)
            if 'default_model_id' in requested:
                identifier = requested['default_model_id']
                if identifier is not None and identifier != data['default_model_id']:
                    row = _lookup(data['models'], identifier, '模型连接')
                    if self._model_status(row) != 'ready':
                        raise HTTPException(409, '请先启用该模型并通过连接检查。')
                data['default_model_id'] = identifier
            for role, identifier in value.roles.items():
                if identifier is not None and identifier != data['roles'].get(role):
                    row = _lookup(data['models'], identifier, '模型连接')
                    if self._model_status(row) != 'ready':
                        raise HTTPException(409, '请先启用该模型并通过连接检查。')
                    if not _ROLE_CAPABILITIES[role].issubset(row['capabilities']):
                        raise HTTPException(422, '所选模型声明的能力不满足该角色。')
                data['roles'][role] = identifier
            self._write(data)
            return {'default_model_id': data['default_model_id'], 'roles': data['roles']}

    def export_config(self):
        with self._lock:
            data = self._read()
            return {'schema': 'tieract-model-api-v2',
                    'providers': [{field: row[field] for field in (*ProviderFields.model_fields, 'id')}
                                  for row in data['providers'].values()],
                    'models': [{field: row[field] for field in (*ModelFields.model_fields, 'id')}
                               for row in data['models'].values()],
                    'default_model_id': data['default_model_id'], 'roles': data['roles']}

    def _start_query(self, identifier, latest):
        with self._lock:
            data = self._read()
            model = _lookup(data['models'], identifier, '模型连接')
            if not model['enabled']:
                raise HTTPException(409, '该模型已停用，请先启用连接。')
            provider = _lookup(data['providers'], model['provider_id'], '服务商')
            token = token_hex(8)
            latest[identifier] = token
            key = self._credential(data, provider)
            config = AgentConfig(
                provider=provider['provider'], model=model['model'], base_url=provider['base_url'],
                api_key=SecretStr(key), reasoning=model['reasoning'], reasoning_native=model['reasoning_native'],
                deepseek_thinking=model['deepseek_thinking'], max_output_tokens=model['max_output_tokens'],
                timeout_s=model['timeout_s'],
            )
            return model, provider, config, key, token

    @staticmethod
    def _current_version(data, model, provider):
        current = data['models'].get(model['id'])
        connection = data['providers'].get(provider['id'])
        return bool(current and connection and current['enabled'] and
                    current['provider_id'] == provider['id'] and
                    current['connection_revision'] == model['connection_revision'] and
                    connection['connection_revision'] == provider['connection_revision'])

    def _verify_query_current(self, identifier, latest, token, model, provider, message):
        with self._lock:
            data = self._read()
            if latest.get(identifier) != token or not self._current_version(data, model, provider):
                raise HTTPException(409, message)

    def _record_check_event(self, identifier, token, model, provider, event):
        with self._lock:
            data = self._read()
            event['stale'] = (self._latest_checks.get(identifier) != token or
                              not self._current_version(data, model, provider))
            if not event['stale']:
                data['models'][identifier]['check'] = event
                self._latest_checks.pop(identifier, None)
            data['checks'] = (data['checks'] + [event])[-_CHECK_HISTORY_LIMIT:]
            self._write(data)
            return event

    def _record_capability_result(self, identifier, token, model, provider, result):
        with self._lock:
            data = self._read()
            if (self._latest_discovery.get(identifier) != token or
                    not self._current_version(data, model, provider)):
                raise HTTPException(409, '查询期间配置已变更，请重新查询。')
            self._latest_discovery.pop(identifier, None)
            data['models'][identifier]['capability_evidence'] = result
            self._write(data)
            return result

    async def check_connection(self, identifier, *, host_scope=False):
        model, provider, config, key, token = await self._run_io(self._start_query, identifier, self._latest_checks)
        async with self._probe_slots:
            await self._run_io(
                self._verify_query_current, identifier, self._latest_checks, token, model, provider,
                '等待检查期间配置已变更，请重新检查。',
            )
            raw = await probe_agent_connection(config, host_scope=host_scope)
        check = next((item for item in raw['checks'] if item.get('kind') == 'model'), {})
        status = check.get('status')
        event = {
            'id': 'check-' + token, 'source': 'connection_probe',
            'model_id': identifier, 'model_name': model['name'], 'model': model['model'],
            'model_revision': model['revision'], 'provider_id': provider['id'],
            'provider_name': provider['name'], 'provider_revision': provider['revision'],
            'status': status if status in ('ok', 'warning', 'error', 'skipped') else 'error',
            'checked_at': _clean_text(raw.get('checked_at'), key, limit=48) or _now(),
            'message': _clean_text(check.get('message') or raw.get('summary'), key) or '模型检查未返回结果。',
            'elapsed_ms': check.get('elapsed_ms'), 'http_status': check.get('http_status'),
            'inference_verified': check.get('inference_verified') is True,
        }
        return await self._run_io(self._record_check_event, identifier, token, model, provider, event)

    async def discover_capabilities(self, identifier, *, host_scope=False):
        model, provider, config, key, token = await self._run_io(self._start_query, identifier, self._latest_discovery)
        async with self._probe_slots:
            await self._run_io(
                self._verify_query_current, identifier, self._latest_discovery, token, model, provider,
                '等待查询期间配置已变更，请重新查询。',
            )
            if host_scope and config.provider != 'codex':
                allowed, reason = await _public_target(urlsplit(config.base_url))
                if not allowed:
                    raise HTTPException(422, reason)
            raw = await discover_model_capabilities(config)
        result = {**_capability_dto(raw, key), 'checked_at': _now()}
        return await self._run_io(self._record_capability_result, identifier, token, model, provider, result)


def mount_model_api(app, catalog, guard, *, host_scope=False):
    """Apply the same-origin control guard to the workspace catalog routes."""
    async def request_guard(request: Request):
        guard(request)

    router = APIRouter(prefix='/api/model-api', dependencies=[Depends(request_guard)])

    @router.get('/catalog')
    async def read_catalog():
        return await catalog._run_io(catalog.overview)

    @router.post('/providers', status_code=201)
    async def create_provider(body: ProviderCreate):
        return await catalog._run_io(catalog.create_provider, body)

    @router.patch('/providers/{identifier}')
    async def update_provider(identifier: Identifier, body: ProviderPatch):
        return await catalog._run_io(catalog.update_provider, identifier, body)

    @router.put('/providers/{identifier}/credential')
    async def set_credential(identifier: Identifier, body: CredentialUpdate):
        return await catalog._run_io(catalog.set_credential, identifier, body.expected_revision, body.api_key)

    @router.post('/models', status_code=201)
    async def create_model(body: ModelFields):
        return await catalog._run_io(catalog.create_model, body)

    @router.patch('/models/{identifier}')
    async def update_model(identifier: Identifier, body: ModelPatch):
        return await catalog._run_io(catalog.update_model, identifier, body)

    @router.delete('/models/{identifier}')
    async def delete_model(identifier: Identifier, expected_revision: Annotated[int, Query(ge=1)]):
        return await catalog._run_io(catalog.delete_model, identifier, expected_revision)

    @router.post('/models/{identifier}/checks')
    async def check_model(identifier: Identifier):
        return await catalog.check_connection(identifier, host_scope=host_scope)

    @router.post('/models/{identifier}/capabilities')
    async def discover_capabilities(identifier: Identifier):
        return await catalog.discover_capabilities(identifier, host_scope=host_scope)

    @router.put('/preferences')
    async def update_preferences(body: PreferencesUpdate):
        return await catalog._run_io(catalog.update_preferences, body)

    @router.get('/export')
    async def export_config():
        return await catalog._run_io(catalog.export_config)

    app.include_router(router)
