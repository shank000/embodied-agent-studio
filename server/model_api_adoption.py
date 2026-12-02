"""Copy a directory selection into the platform's existing versioned consumers."""

from copy import deepcopy
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .agent import AgentConfig
from .lab_method_workflow import LabMethodInput
from .provider_gateway import validate_router_pool


class CredentialRevision(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: int = Field(ge=1, strict=True)


class Adoption(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)

    destination: Literal['workbench', 'router', 'method']
    weight: float | None = Field(default=None, gt=0, le=100000)
    method_id: str | None = Field(default=None, pattern=r'^method-[a-f0-9]{16,64}$')
    name: str | None = Field(default=None, min_length=1, max_length=120)

    @model_validator(mode='after')
    def required_selection(self):
        if (self.destination == 'router') != (self.weight is not None):
            raise ValueError('添加 Router 目标时请明确填写权重。')
        if (self.destination == 'method') != (self.method_id is not None):
            raise ValueError('采用到评测方法时请先选择一个来源版本。')
        if self.destination != 'method' and self.name is not None:
            raise ValueError('仅派生评测方法时可指定新名称。')
        return self


def _model_fields(model, provider):
    return {
        'model': model['model'], 'provider': provider['provider'], 'base_url': provider['base_url'],
        'reasoning': model.get('reasoning'), 'deepseek_thinking': model.get('deepseek_thinking', 'enabled'),
        'max_output_tokens': model['max_output_tokens'], 'timeout_s': model['timeout_s'],
    }


def _with_reference(fields, model, provider):
    return {**fields, 'catalog_ref': model['connection_ref']}


def _primary_fields(model, provider):
    # A configured price quote describes only the original model and provider.
    fields = {**_model_fields(model, provider), 'reasoning_native': model.get('reasoning_native', False), 'price': None}
    return _with_reference(fields, model, provider)


def _check_forwarding(settings):
    if settings.get('harness') == 'http' and settings.get('forward_model_key'):
        raise HTTPException(409, '此 HTTP Harness 已开启转交模型密钥，请先关闭转交，再采用目录连接。')


def _add_router_target(config, model, provider, weight):
    raw = config.model_dump()
    if not raw.get('harness'):
        raw['harness'] = 'workbench'
        raw['harness_mode'] = 'action'
    router = raw['router']
    target_id = model['id']
    if any(target['id'] == target_id for target in router['targets']):
        raise HTTPException(409, '该目录连接已在当前 Router 中，请到工作台调整目标配置。')
    router['targets'].append({
        **_with_reference(_model_fields(model, provider), model, provider), 'id': target_id, 'api_key': '', 'weight': weight,
    })
    # A disabled Router can be edited; still check the full enabled pool now.
    prospective = AgentConfig.model_validate({**raw, 'router': {**router, 'enabled': True}})
    validate_router_pool(prospective)
    return AgentConfig.model_validate(raw), target_id


def mount_model_api_adoption(app, catalog, guard, agent, lab, configure):
    lab.model_catalog = catalog

    async def _call_catalog(fn, *args, **kwargs):
        runner = getattr(catalog, '_run_io', None)
        return await runner(fn, *args, **kwargs) if runner is not None else fn(*args, **kwargs)

    @app.put('/api/model-api/providers/{provider_id}/credential/from-workbench')
    async def bind_workbench_key(provider_id: str, body: CredentialRevision, request: Request):
        guard(request)
        async with agent.lock:
            current = agent.config
            if current.api_key is None or not current.api_key.get_secret_value():
                raise HTTPException(409, '当前工作台连接尚未配置 API Key。')
            return await _call_catalog(
                catalog.set_credential, provider_id, body.expected_revision, current.api_key,
                expected_connection=(current.provider, current.base_url.rstrip('/')),
            )

    @app.post('/api/model-api/models/{model_id}/adopt')
    async def adopt(model_id: str, body: Adoption, request: Request):
        guard(request)
        try:
            if body.destination == 'method':
                async with lab.lock:
                    model, provider, secret = await _call_catalog(catalog.model_connection, model_id)
                    if provider['provider'] != 'codex' and not secret.get_secret_value():
                        raise HTTPException(409, '请先设置该服务商的模型密钥。')
                    source = lab.evaluation_method(body.method_id)
                    recipe = deepcopy(source['recipe'])
                    if recipe.get('mode') not in ('agent', 'hybrid') or not recipe.get('agent'):
                        raise HTTPException(409, '请选择使用模型的 Agent 或 Hybrid 方法。')
                    _check_forwarding(recipe['agent'])
                    had_router = bool((recipe['agent'].get('router') or {}).get('enabled'))
                    recipe['agent'].update(_primary_fields(model, provider))
                    if had_router and isinstance(recipe['agent'].get('router'), dict):
                        # Adopting a single primary model overrides any inherited Router pool.
                        recipe['agent']['router']['enabled'] = False
                    summary = '采用模型目录连接 ' + model['id'] + '，修订 ' + str(model['revision'])
                    if had_router:
                        summary += '（已关闭原 Router 路由以启用单模型）'
                    derived = lab.save_method(LabMethodInput(
                        recipe=recipe,
                        name=body.name or (recipe['name'][:69] + ' · ' + model['name'][:46]),
                        change_summary=summary,
                    ), source)
                    return {'destination': 'method', 'model_id': model['id'], 'method': derived,
                            'router_enabled': bool((recipe['agent'].get('router') or {}).get('enabled'))}
            async with agent.lock:
                model, provider, secret = await _call_catalog(catalog.model_connection, model_id)
                if provider['provider'] != 'codex' and not secret.get_secret_value():
                    raise HTTPException(409, '请先设置该服务商的模型密钥。')
                if body.destination == 'router':
                    config, target_id = _add_router_target(agent.config, model, provider, body.weight)
                else:
                    _check_forwarding(agent.config.model_dump())
                    config = AgentConfig.model_validate({**agent.config.model_dump(),
                        **_primary_fields(model, provider), 'api_key': ''})
                    target_id = None
                configured = configure(config)
                response = {'destination': body.destination, 'model_id': model['id'],
                            'target_id': target_id, 'router_enabled': config.router.enabled,
                            'agent_config': configured}
                if target_id:
                    target = next(row for row in config.router.targets if row.id == target_id)
                    response['target'] = {**target.model_dump(mode='json', exclude={'api_key'}),
                                          'has_api_key': bool(secret.get_secret_value())}
                return response
        except FileNotFoundError as exc:
            raise HTTPException(404, '该方法版本不可用。') from exc
        except ValidationError as exc:
            detail = [{key: error[key] for key in ('loc', 'msg', 'type')}
                      for error in exc.errors(include_input=False, include_context=False)]
            raise HTTPException(400, detail) from None
        except ValueError as exc:
            detail = str(exc).strip()
            raise HTTPException(400, detail[:400] if detail else '该模型连接与当前 Harness、Router 或实验方法不兼容。') from None
