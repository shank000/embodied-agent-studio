"""Independent method configuration for training and evaluation."""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import Field, SecretStr
from .lab_training import Strict
from .artifacts import METHOD_ID, MethodRecipe
from .lab_methods import rebind_credentials


class LabRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        if not self.path.startswith('/api/lab/methods'):
            return handler

        async def validate_method_request(request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                # FastAPI normally returns the submitted value for each invalid field.
                errors = [{k: error[k] for k in ('loc','type','msg')} for error in exc.errors()]
                raise HTTPException(422, errors) from None
        return validate_method_request


class Keys(Strict):
    agent_api_key: SecretStr | None = None
    agent_harness_api_key: SecretStr | None = None
    policy_api_key: SecretStr | None = None
    decision_api_key: SecretStr | None = None
    router_api_keys: dict[str, SecretStr] = Field(default_factory=dict)
    tool_api_keys: dict[str, SecretStr] = Field(default_factory=dict)
    decision_api_keys: dict[str, SecretStr] = Field(default_factory=dict)


class LabMethodInput(Strict):
    recipe: dict
    credentials: Keys = Field(default_factory=Keys)
    name: str = Field(default='', max_length=120)
    change_summary: str = Field(default='', max_length=2000)
    training_job_id: str | None = Field(default=None, pattern=r'^job-[a-f0-9]{32}$')
    training_policy_id: str | None = Field(default=None, pattern=r'^policy-[a-f0-9]{32}$')
    verified_policy_artifact_id: str | None = Field(default=None, pattern=r'^policy-artifact-[a-f0-9]{24}$')


class LabMethodKeys(dict):
    """Use the workspace's private volume, never the workbench key store."""
    def __init__(self, directory):
        super().__init__()
        self.directory = Path(directory) if os.environ.get('TIERACT_WORKSPACE') == '1' else None

    def path(self, mid):
        if not isinstance(mid, str) or not METHOD_ID.fullmatch(mid):
            raise ValueError('无效的方法版本。')
        return self.directory/(mid+'.json')

    def get(self, mid, default=None):
        if self.directory:
            p = self.path(mid)
            if p.exists():
                return json.loads(p.read_text(encoding='utf-8'))
        return super().get(mid, default)

    def __setitem__(self, mid, value):
        if self.directory:
            p = self.path(mid)
            p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, name = tempfile.mkstemp(dir=p.parent)
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as f:
                    json.dump(value, f)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(name, p)
            finally:
                Path(name).unlink(missing_ok=True)
        else:
            super().__setitem__(mid, deepcopy(value))

    def pop(self, mid, default=None):
        if self.directory:
            self.path(mid).unlink(missing_ok=True)
        return super().pop(mid, default)


def validate_hybrid_reviewer(config):
    if not (config.autonomy_actor_enabled and config.autonomy_actor_review):
        return
    from .provider_gateway import validate_provider_gateway
    # The worker's ChunkReviewer receives the same session gateway as the
    # planner. Today it requires the Responses endpoint and API credentials.
    if (not config.router.enabled and config.provider == 'codex'
            or validate_provider_gateway(config) != 'responses'):
        raise ValueError('π0.5 动作复核需要支持 Responses 或 Chat Completions 的测评模型。请更换模型服务，或在「执行前复核」中关闭此项。')


def lab_recipe(body, source=None):
    from .policy import PolicyConfig
    recipe = deepcopy(body.recipe)
    recipe['name'] = body.name.strip() or recipe.get('name','')
    controller = recipe.setdefault('controller', {})
    if not isinstance(controller, dict):
        raise ValueError('方法控制配置格式无效。')
    controller['workflow'] = 'lab'
    from .policy_artifact_registry import CONTROLLER_KEY
    if CONTROLLER_KEY in controller:
        previous = (source or {}).get('recipe',{}).get('controller',{}).get(CONTROLLER_KEY)
        if controller[CONTROLLER_KEY] != previous:
            raise ValueError('训练产物证据由已登记回执提供，不能直接提交。')
        controller.pop(CONTROLLER_KEY)
    if source:
        recipe.update(parent_id=source['id'], evolution_generation=source['recipe'].get('evolution_generation',0)+1,
                      change_summary=body.change_summary)
    else:
        recipe.update(parent_id=None,evolution_generation=0)
    recipe = MethodRecipe.model_validate(recipe).model_dump(mode='json')
    if recipe['mode'] in ('agent','hybrid'):
        raw=recipe['agent']
        if not raw.get('provider') or not str(raw.get('model') or '').strip():
            raise ValueError('请选择模型服务并填写模型名称。')
        # Validate public structure before injecting secrets according to its identities.
        from .agent import AgentConfig
        settings=AgentConfig.model_validate(raw)
        validate_hybrid_reviewer(settings)
        recipe['agent']=settings.model_dump(mode='json',exclude={'api_key','harness_api_key'})
    if recipe.get('policy') is not None:
        recipe['policy']=PolicyConfig.model_validate(recipe['policy']).model_dump(mode='json',exclude={'api_key'})
    return recipe


def catalog_managed_slot(slot):
    return isinstance(slot.get('catalog_ref'), dict) and slot['catalog_ref'].get('managed') is True


def isolate_catalog_keys(recipe, values):
    agent = recipe.get('agent') or {}
    if catalog_managed_slot(agent):
        values.pop('agent_api_key', None)
    router_keys = values.get('router_api_keys') or {}
    for target in (agent.get('router') or {}).get('targets', []):
        if catalog_managed_slot(target):
            router_keys.pop(target['id'], None)
    return values


def bound_keys(target, supplied, inherited=None, source=None):
    values=rebind_credentials(inherited or {},source or target,target)
    agent = target.get('agent') or {}
    decisions = target.get('decisions') or ([target['decision']] if target.get('decision') else [])
    bindings = {
        'router_api_keys': {item['id'] for item in (agent.get('router') or {}).get('targets', [])},
        'tool_api_keys': {item['name'] for item in agent.get('autonomy_tools', [])},
        'decision_api_keys': {str(i) for i in range(len(decisions))},
    }
    supplied_keys = supplied.agent_api_key
    managed_targets = {item['id'] for item in (agent.get('router') or {}).get('targets', [])
                       if catalog_managed_slot(item)}
    if (catalog_managed_slot(agent) and supplied_keys and supplied_keys.get_secret_value()) or any(
            identity in managed_targets and secret.get_secret_value() for identity, secret in supplied.router_api_keys.items()):
        raise ValueError('目录模型的 API Key 请在模型 API 服务商中配置。')
    for key in Keys.model_fields:
        value=getattr(supplied,key)
        if isinstance(value,dict):
            if set(value) - bindings[key]:
                raise ValueError('密钥对应的服务不在此方法中，请核对模型或工具。')
            dest=values.setdefault(key,{})
            for item,secret in value.items():
                raw=secret.get_secret_value()
                if raw:
                    dest[item]=raw
        elif value is not None and value.get_secret_value():
            values[key]=value.get_secret_value()
    return isolate_catalog_keys(target, rebind_credentials(values,target,target))


def credential_flags(values):
    return {key:{name:bool(v) for name,v in val.items()} if isinstance(val,dict) else bool(val)
            for key,val in values.items()}


def referenced_methods(store):
    """Identify pre-split versions already frozen into the lab; keep manifests immutable."""
    ids = set()
    for folder in ('plans', 'jobs'):
        for path in (store.root / folder).glob('*.json'):
            try:
                row = store.get(folder,path.stem)
            except (OSError, ValueError):
                continue
            methods = row.get('methods')
            if isinstance(methods, dict):
                ids.update(methods)
            spec = row.get('spec') or {}
            ids.update(spec.get('method_ids') or [])
            if spec.get('method_id'):
                ids.add(spec['method_id'])
            ids.update(a['method_id'] for a in row.get('attempts',[]) if a.get('method_id'))
    return ids
