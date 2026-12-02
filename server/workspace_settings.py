"""Persist only an isolated workspace's own settings across idle suspension.

The existing maintainer backend keeps its in-memory credential behavior.
"""
import json
import os
from pathlib import Path
from pydantic import BaseModel, SecretStr
from .data_paths import data_path


def private_value(value):
    if isinstance(value,SecretStr): return value.get_secret_value()
    if isinstance(value,BaseModel):
        return {name:private_value(getattr(value,name)) for name in type(value).model_fields}
    if isinstance(value,dict): return {key:private_value(item) for key,item in value.items()}
    if isinstance(value,(tuple,list)): return [private_value(item) for item in value]
    return value


def save(agent,policy,repair,composition):
    if os.environ.get('TIERACT_WORKSPACE')!='1': return
    path=data_path('settings.json'); path.parent.mkdir(parents=True,exist_ok=True)
    content={'agent':private_value(agent.config),'policy':private_value(policy.configs),
             'repair':private_value(repair.config),'method_credentials':private_value(composition.runtime_credentials)}
    temporary=path.with_suffix('.pending')
    fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'w',encoding='utf-8') as file:
        json.dump(content,file,ensure_ascii=False); file.flush(); os.fsync(file.fileno())
    os.replace(temporary,path)


def restore(agent,policy,repair,composition):
    if os.environ.get('TIERACT_WORKSPACE')!='1': return
    path=data_path('settings.json')
    if not path.exists(): return
    from .agent import AgentConfig
    from .policy import PolicyConfig
    from .repair import RepairConfig
    try:
        data=json.loads(path.read_text(encoding='utf-8'))
        agent.configure(AgentConfig.model_validate(data['agent']))
        for value in data['policy'].values(): policy.configure(PolicyConfig.model_validate(value))
        repair.configure(RepairConfig.model_validate(data['repair']))
        composition.runtime_credentials=data.get('method_credentials',{})
    except (ValueError,KeyError,TypeError):
        raise RuntimeError('工作区配置文件无法恢复；原文件已保留，请联系维护人员。') from None
