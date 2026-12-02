"""Public method versions and endpoint-bound, memory-only Lab credentials."""
from copy import deepcopy
from typing import Any, Literal
from pydantic import Field, SecretStr
from .lab_training import Strict
from .lab_store import digest
from .uni_recipe import uni_recipe_profile


class CaptureSpec(Strict):
    name: str = Field(min_length=1, max_length=120)
    mode: Literal['agent', 'policy'] = 'agent'
    policy_kind: Literal['smolvla', 'lerobot', 'vla', 'wam'] = 'vla'
    config_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    training_job_id: str | None = Field(default=None, pattern=r'^job-[a-f0-9]{32}$')
    training_policy_id: str | None = Field(default=None, pattern=r'^policy-[a-f0-9]{32}$')


class DeriveSpec(Strict):
    name: str = Field(min_length=1, max_length=120)
    change_summary: str = Field(default='', max_length=2000)
    recipe: dict[str, Any] | None = None


def public_state(agent, policy=None):
    return {'agent':agent.config.model_dump(exclude={'api_key','harness_api_key'}),
            'policies':{k:v.model_dump(exclude={'api_key'}) for k,v in getattr(policy,'configs',{}).items()}}


def endpoint(config):
    return tuple(config.get(k) for k in ('provider','model','base_url'))


def rebind_credentials(inherited, source_recipe, target_recipe):
    """Keep inherited keys only when the derived recipe keeps their exact binding."""
    value = {k: deepcopy(v) for k, v in (inherited or {}).items() if k in ('agent_api_key', 'agent_harness_api_key', 'router_api_keys', 'tool_api_keys', 'policy_api_key', 'decision_api_key', 'decision_api_keys')}
    source = source_recipe.get('agent') or {}
    target = target_recipe.get('agent') or {}
    if not source or not target or endpoint(source) != endpoint(target):
        value.pop('agent_api_key', None)
    if not source or not target or any(source.get(k) != target.get(k)
                                     for k in ('harness', 'harness_url')):
        value.pop('agent_harness_api_key', None)
    for key, items, identity, fields in (
        ('router_api_keys', 'router', 'id', ('provider', 'model', 'base_url')),
        ('tool_api_keys', 'autonomy_tools', 'name', ('kind', 'model', 'endpoint')),
    ):
        before = (source.get('router') or {}).get('targets', []) if items == 'router' else source.get(items, [])
        after = (target.get('router') or {}).get('targets', []) if items == 'router' else target.get(items, [])
        originals = {item[identity]: item for item in before}
        allowed = {item[identity] for item in after
                   if item[identity] in originals and all(
                       item.get(field) == originals[item[identity]].get(field) for field in fields)}
        value[key] = {name: secret for name, secret in value.get(key, {}).items() if name in allowed}
    before, after = source_recipe.get('policy'), target_recipe.get('policy')
    if not before or not after or any(before.get(k) != after.get(k)
                                     for k in ('kind', 'model', 'endpoint')):
        value.pop('policy_api_key', None)
    before = source_recipe.get('decisions') or ([source_recipe['decision']] if source_recipe.get('decision') else [])
    after = target_recipe.get('decisions') or ([target_recipe['decision']] if target_recipe.get('decision') else [])
    if not before or before != after:
        value.pop('decision_api_key', None)
        value.pop('decision_api_keys', None)
    return value


def credentials_for(recipe, agent, policy=None, inherited=None, source_recipe=None):
    """Only match identical model/provider/URL; never inherit host CLI identity."""
    value=rebind_credentials(inherited, source_recipe, recipe) if isinstance(source_recipe, dict) else {}
    current=agent.config
    target=recipe.get('agent') or {}
    if target and endpoint(target)==endpoint(current.model_dump()):
        value.setdefault('agent_api_key',current.api_key.get_secret_value())
    if target and target.get('harness')==getattr(current,'harness',None) and target.get('harness_url')==getattr(current,'harness_url',None):
        value.setdefault('agent_harness_api_key',current.harness_api_key.get_secret_value())
    targets={t.id:t for t in current.router.targets}
    restored=value.setdefault('router_api_keys',{})
    for t in (target.get('router') or {}).get('targets',[]):
        live=targets.get(t['id'])
        if live is not None and endpoint(t)==endpoint(live.model_dump()):
            restored.setdefault(t['id'],live.api_key.get_secret_value())
    tools={t.name:t for t in current.autonomy_tools}
    restored_tools=value.setdefault('tool_api_keys',{})
    for t in target.get('autonomy_tools',[]):
        live=tools.get(t['name'])
        if live is not None and all(t.get(k)==getattr(live,k) for k in ('endpoint','model','kind')):
            restored_tools.setdefault(t['name'],live.api_key.get_secret_value())
    p=recipe.get('policy') or {}
    live=getattr(policy,'configs',{}).get(p.get('kind'))
    if live and all(p.get(k)==getattr(live,k) for k in ('kind','model','endpoint')):
        value.setdefault('policy_api_key',live.api_key.get_secret_value())
    return value


def agent_config(recipe, credentials):
    from .agent import AgentConfig
    raw=deepcopy(recipe)
    raw.update(api_key=SecretStr(credentials.get('agent_api_key','')),harness_api_key=SecretStr(credentials.get('agent_harness_api_key','')))
    for target in (raw.get('router') or {}).get('targets',[]):
        target['api_key']=SecretStr(credentials.get('router_api_keys',{}).get(target['id'],''))
    for tool in raw.get('autonomy_tools',[]):
        tool['api_key']=SecretStr(credentials.get('tool_api_keys',{}).get(tool['name'],''))
    return AgentConfig.model_validate(raw)


def method_summary(method):
    recipe=method['recipe']; agent=recipe.get('agent') or {}; policy=recipe.get('policy') or {}
    router=agent.get('router') or {}
    return {'id':method.get('method_id',method.get('id')), 'name':recipe['name'],'mode':recipe['mode'],
        'type':('Router' if router.get('enabled') else '自主 Agent' if agent.get('harness_mode')=='autonomous' else 'Agent') if recipe['mode']=='agent' else ('子任务路由' if recipe['mode']=='subtask_router' else {'vla':'VLA','wam':'WAM','smolvla':'SmolVLA','lerobot':'本地 LeRobot VLA'}.get(policy.get('kind'),'组合')),
        'harness':agent.get('harness'), 'model':agent.get('model') or policy.get('model'),
        'uni_recipe_profile':uni_recipe_profile(agent),
        'router':[{'id':t['id'],'model':t.get('model'),'weight':t.get('weight')} for t in router.get('targets',[])] if router.get('enabled') else [],
        'version':digest(method),'training_policy_id':recipe.get('controller',{}).get('training_policy_id'),'training_job_id':recipe.get('controller',{}).get('training_job_id'),
        'created_at':method.get('created_at'),'parent_id':recipe.get('parent_id'),'evolution_generation':recipe.get('evolution_generation',0),
        'change_summary':recipe.get('change_summary',''),'model_revision_status':method.get('model_revision_status','declared_unverified')}


def method_detail(method):
    """Return the public, immutable recipe without any runtime credentials."""
    return {**method_summary(method), 'recipe':deepcopy(method['recipe'])}
