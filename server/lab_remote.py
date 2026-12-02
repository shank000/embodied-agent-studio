"""Explicit remote VLA training protocol; no shell, local GPU, or persisted token."""
import re
import math
from typing import Literal
from urllib.parse import urlsplit
import httpx
from pydantic import Field, SecretStr, field_validator, model_validator
from .lab_training import Strict
from .artifacts import reject_secrets


class RemoteHTTPError(ValueError):
    def __init__(self, message, status_code):
        super().__init__(message)
        self.status_code = status_code


class RemoteConfig(Strict):
    endpoint: str = Field(max_length=2000)
    api_key: SecretStr = Field(default=SecretStr(''), exclude=True)

    @field_validator('endpoint')
    @classmethod
    def url(cls,value):
        p=urlsplit(value)
        if p.scheme!='https' or not p.hostname or p.username or p.password or p.query or p.fragment:
            raise ValueError('训练服务须为无凭据、无查询参数的 HTTPS 地址。')
        return value.rstrip('/')


class RemoteSpec(Strict):
    training_type: Literal['vla','wam','llm','router'] = 'vla'
    parameters: dict = Field(default_factory=dict)
    method_id: str | None = Field(default=None, pattern=r'^method-[a-f0-9]{24}$')
    task_keys: list[str] = Field(default_factory=list, max_length=2000)
    dataset_ref: str = Field(min_length=1,max_length=500)
    base_model: str = Field(min_length=1,max_length=200)
    epochs: int = Field(default=1,ge=1,le=10000)
    seed: int = Field(default=42,ge=0,le=2**32-1)

    @model_validator(mode='after')
    def public_spec(self):
        if len(set(self.task_keys))!=len(self.task_keys) or any(not x or len(x)>300 for x in self.task_keys): raise ValueError('任务引用为空、重复或过长。')
        reject_secrets(self.model_dump()); return self


class RemoteTrainer:
    def __init__(self, transport=None): self.config=None; self.transport=transport; self.generation=0; self.capabilities=None
    def configure(self,config):
        self.config=RemoteConfig.model_validate(config); self.generation+=1; self.capabilities=None
        return {'endpoint':self.config.endpoint,'has_api_key':bool(self.config.api_key.get_secret_value())}

    async def request(self,method,path,body=None):
        if not self.config: raise ValueError('尚未配置远程 VLA 训练服务。')
        config=self.config.model_copy(deep=True)
        headers={'Accept':'application/json'}
        if config.api_key.get_secret_value(): headers['Authorization']='Bearer '+config.api_key.get_secret_value()
        # Honor the existing private-container egress proxy. Never follow a redirect with credentials.
        async with httpx.AsyncClient(timeout=30,follow_redirects=False,trust_env=True,transport=self.transport) as client:
            try: response=await client.request(method,config.endpoint+path,json=body,headers=headers)
            except httpx.HTTPError as exc: raise ValueError('远程训练连接失败（'+type(exc).__name__+'）；请求结果未确认，不自动重复提交。') from None
        if response.status_code not in (200,201,202):
            raise RemoteHTTPError(f'远程训练 HTTP {response.status_code}；未自动重复请求。', response.status_code)
        if len(response.content)>1024*1024: raise ValueError('远程训练响应过大。')
        data=response.json()
        if not isinstance(data,dict) or data.get('protocol') not in ('tieract-vla-training-v1','tieract-training-v2'): raise ValueError('远程训练协议不匹配。')
        # Do not return arbitrary remote bodies, URLs, logs, or credential echoes.
        secret=config.api_key.get_secret_value()
        if secret:
            def clean(value):
                if isinstance(value,str): return value.replace(secret,'[已隐藏密钥]')
                if isinstance(value,dict): return {k:clean(v) for k,v in value.items()}
                if isinstance(value,list): return [clean(v) for v in value]
                return value
            data=clean(data)
        return data

    async def ready(self):
        generation=self.generation
        data=await self.request('GET','/capabilities')
        if generation!=self.generation: raise ValueError('服务配置已变化，请重新检查能力。')
        if data.get('training') is not True or not all(x in data.get('operations',[]) for x in ('submit','query','cancel')):
            raise ValueError('服务未声明完整训练/查询/取消能力。')
        types=['vla'] if data['protocol']=='tieract-vla-training-v1' else data.get('training_types')
        if not isinstance(types,list) or not types or len(types)!=len(set(types)) or any(t not in ('vla','wam','llm','router') for t in types):
            raise ValueError('训练对象能力声明无效。')
        schemas=data.get('parameter_schemas',{}) if data['protocol']=='tieract-training-v2' else {}
        if not isinstance(schemas,dict) or any(k not in types for k in schemas): raise ValueError('训练参数 schema 无效。')
        for schema in schemas.values(): validate_schema(schema)
        self.capabilities={'ready':True,'protocol':data['protocol'],'operations':['submit','query','cancel'],
                           'training_types':types,'parameter_schemas':schemas}
        return self.capabilities

    async def validate(self,spec):
        spec=RemoteSpec.model_validate(spec)
        capabilities=await self.ready()
        if spec.training_type not in capabilities['training_types']: raise ValueError('服务未声明此训练对象的能力，未提交作业。')
        validate_parameters(spec.parameters,capabilities['parameter_schemas'].get(spec.training_type,{}))
        return spec,capabilities

    @staticmethod
    def status(data):
        remote_id=data.get('job_id')
        if not isinstance(remote_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',remote_id): raise ValueError('远程作业编号无效。')
        if data.get('status') not in ('queued','running','completed','failed','cancelled'): raise ValueError('远程作业状态无效。')
        metrics=data.get('metrics') or {}
        if not isinstance(metrics,dict) or any(k not in ('loss','validation_loss','steps') or (type(v) not in (int,float) or not math.isfinite(v)) for k,v in metrics.items()):
            raise ValueError('远程指标格式无效。')
        reject_secrets(metrics)
        error=data.get('error')
        if error is not None and (not isinstance(error,str) or len(error)>8000): raise ValueError('远程错误信息格式无效。')
        artifact=data.get('artifact_ref')
        if artifact is not None and (not isinstance(artifact,str) or len(artifact)>500): raise ValueError('训练产物引用无效。')
        reject_secrets({'artifact_ref':artifact})
        return {'artifact_ref':artifact,'remote_id':remote_id,'status':data['status'],'metrics':metrics,'error':error,'source':'remote_service_report'}

    async def submit(self,spec,client_id,*,validated=None):
        spec,capabilities = validated if validated is not None else await self.validate(spec)
        fields=spec.model_dump()
        if capabilities['protocol']=='tieract-vla-training-v1': fields={k:fields[k] for k in ('dataset_ref','base_model','epochs','seed')}
        return self.status(await self.request('POST','/jobs',{'protocol':capabilities['protocol'],'client_job_id':client_id,**fields}))
    async def reconcile(self,client_id):
        if not re.fullmatch(r'job-[0-9a-f]{32}',client_id): raise ValueError('客户作业编号无效。')
        return self.status(await self.request('GET','/jobs/by-client/'+client_id))

    async def query(self,remote_id):
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',remote_id): raise ValueError('远程编号无效。')
        result=self.status(await self.request('GET','/jobs/'+remote_id))
        if result['remote_id']!=remote_id: raise ValueError('远程作业编号不一致。')
        return result
    async def cancel(self,remote_id):
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',remote_id): raise ValueError('远程编号无效。')
        result=self.status(await self.request('POST','/jobs/'+remote_id+'/cancel',{}))
        if result['remote_id']!=remote_id: raise ValueError('远程取消返回不同作业编号。')
        return result


def validate_schema(schema):
    # Bounded scalar JSON-schema subset. No scripts, references, nested arbitrary objects or URLs.
    if not isinstance(schema,dict) or set(schema)-{'type','properties','required','additionalProperties'} or schema.get('type','object')!='object':
        raise ValueError('训练参数只支持有限的标量对象 schema。')
    props=schema.get('properties',{}); required=schema.get('required',[])
    if not isinstance(props,dict) or len(props)>32 or not isinstance(required,list) or any(k not in props for k in required): raise ValueError('训练参数 schema 越界。')
    for key,value in props.items():
        if not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_]{0,63}',key) or not isinstance(value,dict) or set(value)-{'type','enum','minimum','maximum','maxLength','description'}:
            raise ValueError('训练参数 schema 含不支持字段。')
        if value.get('type') not in ('string','integer','number','boolean'): raise ValueError('仅支持标量训练参数。')
        if 'description' in value and (not isinstance(value['description'],str) or len(value['description'])>1000): raise ValueError('参数说明过长或无效。')
        for bound in ('minimum','maximum'):
            if bound in value and (type(value[bound]) not in (int,float) or not math.isfinite(value[bound])): raise ValueError('参数数值边界无效。')
        if value.get('minimum',-float('inf'))>value.get('maximum',float('inf')): raise ValueError('参数上下界相反。')
        if 'maxLength' in value and (type(value['maxLength']) is not int or not 0<=value['maxLength']<=2000): raise ValueError('参数长度边界无效。')

        if 'enum' in value and (not isinstance(value['enum'],list) or not 1<=len(value['enum'])<=100): raise ValueError('枚举过长或无效。')
    if schema.get('additionalProperties',False) is not False: raise ValueError('不支持未声明参数。')
    for value in props.values():
        if 'enum' in value and any(type(v) not in (str,int,float,bool) or (type(v) is float and not math.isfinite(v)) or (isinstance(v,str) and len(v)>2000) for v in value['enum']): raise ValueError('参数枚举无效。')
    reject_secrets(schema)


def validate_parameters(parameters,schema):
    validate_schema(schema)
    props=schema.get('properties',{})
    if len(parameters)>32 or set(parameters)-set(props) or any(k not in parameters for k in schema.get('required',[])):
        raise ValueError('参数未被服务声明或缺少必填参数。')
    for key,value in parameters.items():
        rule=props[key]; kind=rule['type']
        allowed={'string':(str,), 'integer':(int,), 'number':(int,float), 'boolean':(bool,)}[kind]
        if type(value) not in allowed: raise ValueError('训练参数类型不匹配：'+key)
        if type(value) in (int,float) and (not math.isfinite(value) or value<rule.get('minimum',-float('inf')) or value>rule.get('maximum',float('inf'))):
            raise ValueError('训练参数超出范围：'+key)
        if isinstance(value,str) and len(value)>min(2000,rule.get('maxLength',2000)): raise ValueError('训练参数过长：'+key)
        if 'enum' in rule and value not in rule['enum']: raise ValueError('训练参数不属于允许选项：'+key)
    reject_secrets(parameters)
