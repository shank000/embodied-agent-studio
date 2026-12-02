"""Workspace-owned v2 routing versions. Only registered Lab methods supply live connections."""
from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
import tempfile
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .artifacts import canonical_json, reject_secrets
from .lab_store import digest

Ident = Annotated[str, Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$')]
MethodId = Annotated[str, Field(pattern=r'^method-[0-9a-f]{24}$')]
VersionId = Annotated[str, Field(pattern=r'^route-[0-9a-f]{64}$')]
Name = Annotated[str, Field(min_length=1, max_length=160)]
Text = Annotated[str, Field(max_length=2000)]
Count = Annotated[int, Field(ge=1, le=2147483647)]
Amount = Annotated[float, Field(ge=0)]
Score = Annotated[float, Field(ge=0, le=1)]
Extra = dict[str, Any]
PROFILE = {'backend': 'robodojo', 'robot': 'arx_x5', 'actionProfile': 'robodojo_x5_joint'}
PROFILE_NAME = 'RoboDojo · 双 ARX X5 · 14 维绝对关节'


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)


class Inference(Strict):
    temperature: Annotated[float, Field(ge=0, le=2)]
    maxTokens: Count
    timeoutMs: Count
    params: Extra


class Router(Inference):
    modelId: str
    prompt: Text


class Model(Inference):
    id: Ident
    name: Name
    enabled: bool
    role: Literal['router','worker','both']
    kind: Literal['LLM','VLM','VLA','Policy','Heuristic']
    provider: Name
    model: Annotated[str, Field(min_length=1,max_length=600)]
    endpoint: Text
    capabilities: list[Name] = Field(max_length=64)
    priority: int = Field(ge=0)
    estimatedLatencyMs: Amount
    estimatedCost: Amount


class Executor(Strict):
    id: Ident
    name: Name
    enabled: bool
    type: Literal['agent','vla','hybrid']
    agentModelId: str
    policyModelId: str
    backend: Text
    robot: Text
    actionProfile: Text
    timeoutMs: Count
    estimatedLatencyMs: int = Field(ge=0)
    estimatedCost: Amount
    params: Extra


class Stage(Strict):
    id: Ident
    name: Name
    enabled: bool
    match: Text
    primaryIds: list[Ident] = Field(max_length=32)
    fallbackIds: list[Ident] = Field(max_length=32)
    confidenceThreshold: Score
    params: Extra


class Settings(Strict):
    executors: list[Executor] = Field(max_length=32)
    stages: list[Stage] = Field(max_length=64)
    maxLatencyMs: Annotated[int, Field(ge=0)] | None
    maxCost: Amount | None


def unique(values, label):
    if len(set(values)) != len(values):
        raise ValueError(label + '重复。')


class Config(Strict):
    schemaVersion: Literal[2]
    name: Name
    router: Router
    models: list[Model] = Field(max_length=96)
    subtask: Settings
    params: Extra

    @model_validator(mode='after')
    def valid_graph(self):
        payload = self.model_dump()
        reject_secrets(payload)
        if len(canonical_json(payload).encode()) > 512_000:
            raise ValueError('路由配置超过 500 KB。')
        models = {m.id:m for m in self.models}
        executors = {e.id:e for e in self.subtask.executors}
        unique([m.id for m in self.models], '模型 ID')
        unique([e.id for e in self.subtask.executors], '执行方案 ID')
        unique([s.id for s in self.subtask.stages], '阶段 ID')
        for m in self.models:
            unique([c.strip().casefold() for c in m.capabilities], '模型能力')
            if m.endpoint:
                url=urlsplit(m.endpoint)
                if url.scheme not in ('http','https') or not url.hostname or url.username or url.password or url.query or url.fragment:
                    raise ValueError('模型服务地址应只包含服务来源和 API 路径。')
        if self.router.modelId:
            m = models.get(self.router.modelId)
            if not m or not m.enabled or m.role not in ('router','both') or m.kind not in ('LLM','VLM','Heuristic'):
                raise ValueError('阶段识别模型不存在、已停用或角色不匹配。')
        for e in executors.values():
            for key, needed, kinds in [(e.agentModelId,e.type != 'vla',('VLM','LLM','Heuristic')),
                                        (e.policyModelId,e.type != 'agent',('VLA','Policy'))]:
                if not needed:
                    if key: raise ValueError(e.name+' 绑定了多余的模型。')
                    continue
                if not key and not e.enabled: continue
                m = models.get(key)
                if not m or m.role not in ('worker','both') or m.kind not in kinds or (e.enabled and not m.enabled):
                    raise ValueError(e.name+' 的模型引用、角色或启用状态不匹配。')
        for s in self.subtask.stages:
            ids = s.primaryIds+s.fallbackIds
            unique(ids, s.name+' 的主选或回退执行器')
            if any(i not in executors for i in ids) or (s.enabled and not any(executors[i].enabled for i in ids)):
                raise ValueError(s.name+' 没有有效的执行路径。')
        return self


class Submission(Strict):
    config: Config
    bindings: dict[Ident, MethodId] = Field(default_factory=dict, max_length=32)
    strategy: Literal['subtask','fixed','seeded_random'] = 'subtask'
    samplingSeed: int = Field(default=0, ge=0, le=2**32-1)
    actionsPerSegment: int = Field(default=1, ge=1, le=1000)
    decisionLimit: int | None = Field(default=None, ge=1, le=100000)
    budgetMode: Literal['verified_total','planning_estimate'] = 'verified_total'
    recognizerCatalogId: Ident | None = None
    recognizerExecutorId: Ident | None = None


def descriptors(method):
    r = method['recipe']
    agent, policy = r.get('agent') or {}, r.get('policy') or {}
    if r['mode'] not in ('agent','hybrid','policy'): return None
    actor = agent.get('autonomy_actor_enabled') is True
    mode = 'vla' if r['mode']=='policy' else 'hybrid' if (actor or policy or r['mode']=='hybrid') else 'agent'
    # A stage binding cannot silently substitute one member of a probability pool.
    am = {'model':agent.get('model',''), 'provider':agent.get('provider',''), 'endpoint':agent.get('base_url','')} if agent else None
    pm = {'model':policy['model'], 'provider':policy['kind'], 'endpoint':policy.get('endpoint','')} if policy else (
        {'model':agent.get('autonomy_actor_model') or 'robodojo-pi05-community','provider':'actor.v3','endpoint':agent.get('autonomy_actor_url','')} if actor else None)
    timeout=max(180,agent.get('timeout_s') or 0,policy.get('timeout_s') or 0)+60
    return {'id':method['id'], 'name':r['name'], 'type':mode, 'version':digest(method),
            'suggested_segment_ms':int(timeout*1000),
            'can_recognize':agent.get('provider')=='compatible' and bool(agent.get('model')) and not (agent.get('router') or {}).get('enabled'),
            'agent':am, 'policy':pm, 'harness':agent.get('harness'), 'profile':PROFILE}


def verify_profile(recipe):
    from .policy import validate_local_model
    policy = recipe.get('policy') or {}
    agent = recipe.get('agent') or {}
    if agent.get('harness') == 'uni_robot_agent_libero':
        raise ValueError('LIBERO Direct 不适配双 X5。')
    if policy:
        if policy.get('kind') != 'lerobot':
            raise ValueError('此策略尚无双 X5 14 维动作协议绑定。')
        from .vla_models import find_spec
        spec = find_spec(policy['model'])
        if not spec or spec.action_dim != 14 or spec.state_dim != 14 or spec.robot != 'arx_x5':
            raise ValueError('所选检查点没有双 X5 14 维动作契约。')
        validate_local_model('lerobot', policy['model'], 'arx_x5')
    if agent.get('autonomy_actor_enabled') and agent.get('autonomy_actor_binding','robodojo_x5_joint') != 'robodojo_x5_joint':
        raise ValueError('Hybrid Actor 动作绑定与双 X5 不一致。')


def recognizer_record(connection, model_id):
    model,provider,secret=connection(model_id)
    if provider['provider']!='compatible' or 'vision' not in model['capabilities']:
        raise ValueError('阶段识别需要目录中支持视觉的 Chat Completions 模型。')
    return {'id':model['id'],'revision':model['revision'],'provider_id':provider['id'],'provider_revision':provider['revision'],
            'model':model['model'],'provider':provider['provider'],'endpoint':provider['base_url']},secret


def bind_version(submission, resolve, connection=None):
    config = submission.config
    if not any(s.enabled for s in config.subtask.stages): raise ValueError('至少启用一个阶段。')
    enabled = [e for e in config.subtask.executors if e.enabled]
    if set(submission.bindings) != {e.id for e in enabled}:
        raise ValueError('请为每个启用的执行方案选择一个注册方法。')
    models = {m.id:m for m in config.models}
    bindings = {}
    for e in enabled:
        m = resolve(submission.bindings[e.id])
        d = descriptors(m)
        if not d or d['type'] != e.type: raise ValueError(e.name+' 的执行类型与方法配方不一致。')
        if any(getattr(e,key) and getattr(e,key)!=value for key,value in PROFILE.items()):
            raise ValueError(e.name+' 的环境或动作声明与双 X5 不一致。')
        verify_profile(m['recipe'])
        for key, model_id in [('agent', e.agentModelId),('policy', e.policyModelId)]:
            if not model_id: continue
            model, actual = models[model_id], d[key]
            if not actual or model.model != actual['model'] or model.provider != actual['provider'] or (
                model.endpoint and model.endpoint.rstrip('/') != actual['endpoint'].rstrip('/')):
                raise ValueError(e.name+' 的模型、服务商或连接与登记版本不匹配。')
        bindings[e.id] = {'method_id':m['id'], 'method_hash':d['version'], 'recipe':m['recipe']}
    recognizer=None
    if config.router.modelId and models[config.router.modelId].kind != 'Heuristic':
        if bool(submission.recognizerCatalogId)==bool(submission.recognizerExecutorId):
            raise ValueError('请为阶段识别选择一个模型目录版本或已绑定的 Agent。')
        if submission.recognizerExecutorId:
            ref=bindings.get(submission.recognizerExecutorId)
            agent=(ref['recipe'].get('agent') or {}) if ref else {}
            if agent.get('provider')!='compatible' or (agent.get('router') or {}).get('enabled'):
                raise ValueError('借用执行方案识别阶段时，需要绑定有明确视觉模型的单模型 Agent。')
            recognizer={'executor_id':submission.recognizerExecutorId,'method_id':ref['method_id'],
                        'method_hash':ref['method_hash'],'model':agent['model'],'provider':agent['provider'],
                        'endpoint':agent['base_url']}
        else:
            if not connection: raise ValueError('工作区模型目录不可用。')
            recognizer,_=recognizer_record(connection,submission.recognizerCatalogId)
        selected=models[config.router.modelId]
        if ('vision' not in selected.capabilities or selected.model!=recognizer['model'] or selected.provider!=recognizer['provider'] or
                (selected.endpoint and selected.endpoint.rstrip('/')!=recognizer['endpoint'].rstrip('/'))):
            raise ValueError('识别模型与目录版本不一致。')
    elif submission.recognizerCatalogId or submission.recognizerExecutorId: raise ValueError('此规则策略未使用模型识别。')
    material = {'config':config.model_dump(), 'bindings':bindings, 'profile':PROFILE,
                'recognizer':recognizer,
                'strategy':submission.strategy,'samplingSeed':submission.samplingSeed,
                'actionsPerSegment':submission.actionsPerSegment}
    if submission.budgetMode!='verified_total':
        material['budgetMode']=submission.budgetMode
    if submission.decisionLimit is not None:
        material['decisionLimit']=submission.decisionLimit
    return {'id':'route-'+digest(material), **material}


class Versions:
    def __init__(self, root): self.root = Path(root)/'subtask-routing'

    def draft_scope(self):
        self.root.mkdir(parents=True,exist_ok=True)
        path=self.root/'browser-draft-scope'
        if not path.exists():
            with tempfile.NamedTemporaryFile(dir=self.root,delete=False) as f:
                pending=Path(f.name);f.write(secrets.token_hex(16).encode('ascii'));f.flush();os.fsync(f.fileno())
            try:
                try: os.link(pending,path)
                except FileExistsError: pass
            finally: pending.unlink(missing_ok=True)
        return path.read_text('ascii')

    def put(self, value):
        self.root.mkdir(parents=True, exist_ok=True)
        out = self.root/(value['id']+'.json')
        with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as f:
            pending = Path(f.name)
            try:
                f.write(canonical_json(value).encode()); f.flush(); os.fsync(f.fileno())
            except BaseException:
                pending.unlink(missing_ok=True); raise
        try:
            try: os.link(pending, out)
            except FileExistsError:
                if self.get(value['id']) != value: raise ValueError('已存版本校验失败。')
        finally: pending.unlink(missing_ok=True)
        return value

    def get(self, key):
        import re
        if not re.fullmatch(r'route-[0-9a-f]{64}',key): raise ValueError('无效的路由版本编号。')
        value = json.loads((self.root/(key+'.json')).read_text(encoding='utf8'))
        if value.get('id') != key or 'route-'+digest({k:v for k,v in value.items() if k!='id'})!=key:
            raise ValueError('已存版本内容校验失败。')
        return value


def mount_subtask_routing(app, lab, guard, models):
    from .artifacts import list_methods, register_method
    async def auth(request: Request): guard(request)
    api = APIRouter(prefix='/api/subtask-routing', dependencies=[Depends(auth)])
    catalog = Versions(lab.store.root)
    lab.subtask_model_connection=models.model_connection

    @api.get('/catalog')
    def listing():
        candidates = []
        for m in list_methods(limit=None, include_lab=True):
            if not lab.in_library(m) or (lab.store.root/'hidden-methods'/m['id']).exists(): continue
            d = descriptors(m)
            if d: candidates.append(d)
        versions = []
        for path in sorted(catalog.root.glob('route-*.json'),key=lambda p:p.stat().st_mtime,reverse=True):
            v = catalog.get(path.stem)
            versions.append({'id':v['id'],'name':v['config']['name'],'stages':len(v['config']['subtask']['stages'])})
        public=models.overview()
        providers={p['id']:p for p in public['providers']}
        recognizers=[]
        for m in public['models']:
            p=providers.get(m['provider_id'])
            if m['enabled'] and 'vision' in m['capabilities'] and p and p['provider']=='compatible':
                recognizers.append({'id':m['id'],'name':m['name'],'model':m['model'],'provider':p['provider'],'endpoint':p['base_url']})
        return {'profile':PROFILE,'profile_name':PROFILE_NAME,'candidates':candidates,'versions':versions,
                'recognizers':recognizers,'draft_scope':catalog.draft_scope()}

    def validate(body):
        try: return bind_version(body, lab.evaluation_method,models.model_connection)
        except (ValueError, FileNotFoundError) as e: raise HTTPException(422,str(e)) from None

    @api.post('/validate')
    def check(body: Submission):
        v=validate(body)
        return {'valid':True,'id':v['id'],'candidate_count':len(v['bindings'])}

    @api.post('/versions', status_code=201)
    def save(body: Submission):
        return catalog.put(validate(body))

    @api.get('/versions/{key}')
    def read(key: VersionId):
        try: return catalog.get(key)
        except FileNotFoundError: raise HTTPException(404,'路由版本不存在。') from None

    @api.post('/versions/{key}/register')
    def register(key: VersionId):
        v=read(key)
        for b in v['bindings'].values():
            try: current=lab.evaluation_method(b['method_id'])
            except FileNotFoundError: raise HTTPException(409,'绑定的候选方法已被删除或不可用，请重新绑定。') from None
            if digest(current) != b['method_hash']:
                raise HTTPException(409,'绑定的方法已改变。')
        m=register_method({'name':v['config']['name'], 'mode':'subtask_router',
                           'controller':{'workflow':'lab','initial_state_evidence':'robodojo-native-physics-v1'},
                           'subtask_route':v}, workflow='lab')
        (lab.store.root/'hidden-methods'/m['id']).unlink(missing_ok=True)
        from .lab_methods import method_summary
        return method_summary(m)
    app.include_router(api)
