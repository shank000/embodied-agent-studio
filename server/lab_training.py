"""Measured contextual selection estimates, not foundation-model fine tuning."""
from collections import Counter, defaultdict
import math
import random
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .lab_store import digest


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class Context(Strict):
    # A deliberately small pre-decision schema. No privileged state/outcome features.
    backend: str = Field(min_length=1, max_length=64)
    task_id: str = Field(min_length=1, max_length=160)
    robot: str = Field(min_length=1, max_length=64)


class Sample(Strict):
    episode_id: str = Field(min_length=1, max_length=160)
    decision_id: str = Field(min_length=1, max_length=160)
    context: Context
    action: str = Field(min_length=1, max_length=160)
    available_actions: list[str] = Field(min_length=1, max_length=64)
    propensity: float | None = Field(default=None, gt=0, le=1)
    reward: float
    reward_source: Literal['native-success-transition-v1']
    cost_usd: float | None = Field(default=None, ge=0)
    elapsed_s: float | None = Field(default=None, ge=0)
    status: Literal['complete', 'cancelled', 'error', 'interrupted']
    action_executed: bool
    evaluation_valid: bool
    evidence_ref: str = Field(min_length=1, max_length=300)

    @model_validator(mode='after')
    def consistent(self):
        if any(not a or len(a)>160 for a in self.available_actions): raise ValueError('动作编号长度无效。')
        if len(set(self.available_actions)) != len(self.available_actions) or self.action not in self.available_actions:
            raise ValueError('选择动作必须属于无重复的候选集合。')
        if self.reward not in (0, 1): raise ValueError('原生成功转移奖励只能是 0 或 1。')
        return self


class Dataset(Strict):
    schema_version: Literal['tieract-selector-data-v1'] = 'tieract-selector-data-v1'
    selection_kind: Literal['router_target', 'capability', 'tool']
    provenance: str = Field(min_length=1, max_length=1000)
    action_contracts: dict[str, str] = Field(default_factory=dict)
    samples: list[Sample] = Field(min_length=1, max_length=20000)

    @model_validator(mode='after')
    def unique(self):
        if any(len(k)>160 or len(v)!=64 or any(c not in '0123456789abcdef' for c in v) for k,v in self.action_contracts.items()):
            raise ValueError('动作契约必须是 SHA256。')
        ids=[(s.episode_id, s.decision_id) for s in self.samples]
        if len(set(ids)) != len(ids): raise ValueError('存在重复 episode/decision，不能重复计入训练。')
        # The same recorded decision cannot occur in multiple episode partitions.
        refs=[s.evidence_ref for s in self.samples]
        if len(set(refs)) != len(refs): raise ValueError('证据引用重复。')
        return self


class TrainSpec(Strict):
    selection_kind: Literal['router_target','capability','tool'] | None = None
    method_id: str | None = Field(default=None,pattern=r'^method-[a-f0-9]{24}$')
    task_keys: list[str] | None = Field(default=None,min_length=1,max_length=2000)
    dataset_id: str
    seed: int = Field(default=42, ge=0, le=2**32-1)
    holdout_fraction: float = Field(default=.25, gt=0, lt=1)
    reward_weight: float = Field(default=1, ge=0, le=1000)
    cost_weight: float = Field(default=0, ge=0, le=1000)
    time_weight: float = Field(default=0, ge=0, le=1000)


def context_key(context):
    return digest(context)


def predict(policy, context, actions):
    if not actions or len(actions) != len(set(actions)): raise ValueError('候选动作为空或重复。')
    unknown = set(actions)-set(policy['actions'])
    if unknown: raise ValueError('策略未覆盖候选动作：'+', '.join(sorted(unknown)))
    key = context_key(Context.model_validate(context).model_dump())
    estimates = policy['table'].get(key, {})
    scores = {a: estimates.get(a, policy['global'][a])['mean'] for a in actions}
    selected = max(sorted(actions), key=lambda a:scores[a])
    return {'action': selected, 'scores': scores, 'context_seen': key in policy['table'],
            'policy_version': policy['version'], 'selection_kind': policy['selection_kind']}


def train(dataset, spec, cancelled=lambda:False):
    data = Dataset.model_validate(dataset); spec = TrainSpec.model_validate(spec)
    kept=[]; excluded=Counter()
    for row in data.samples:
        if cancelled(): raise InterruptedError('训练已停止。')
        if row.status != 'complete' or not row.action_executed or not row.evaluation_valid:
            excluded['invalid_or_unexecuted']+=1; continue
        if spec.cost_weight and row.cost_usd is None:
            excluded['unknown_cost']+=1; continue
        if spec.time_weight and row.elapsed_s is None:
            excluded['unknown_elapsed']+=1; continue
        kept.append(row)
    episodes=sorted({r.episode_id for r in kept})
    if len(episodes)<2: raise ValueError('有效数据至少需要两个独立 episode；未知费用加权样本已排除。')
    random.Random(spec.seed).shuffle(episodes)
    n=max(1,min(len(episodes)-1,math.ceil(len(episodes)*spec.holdout_fraction)))
    held=set(episodes[:n]); training=[r for r in kept if r.episode_id not in held]; testing=[r for r in kept if r.episode_id in held]
    actions=sorted({r.action for r in training})
    sums=defaultdict(list); global_values=defaultdict(list)
    def utility(r): return spec.reward_weight*r.reward-spec.cost_weight*(r.cost_usd or 0)-spec.time_weight*(r.elapsed_s or 0)
    for r in training:
        if cancelled(): raise InterruptedError('训练已停止。')
        sums[(context_key(r.context.model_dump()),r.action)].append(utility(r)); global_values[r.action].append(utility(r))
    def stats(v): return {'count':len(v),'mean':sum(v)/len(v)}
    table={}
    for (key,action),values in sums.items(): table.setdefault(key,{})[action]=stats(values)
    policy={'schema_version':'tieract-selector-policy-v1','algorithm':'tabular-contextual-mean-v1',
        'selection_kind':data.selection_kind,'action_contracts':data.action_contracts,'actions':actions,'table':table,'global':{k:stats(v) for k,v in global_values.items()},
        'data_hash':digest(data.model_dump()),'spec':spec.model_dump(),
        'split':{'train_episodes':sorted(set(episodes)-held),'holdout_episodes':sorted(held)},
        'limitations':['观测数据均值估计，不是模型权重微调。','未观察动作与新上下文的反事实结果未经原生验证。'],
        'excluded':dict(excluded),'train_count':len(training),'holdout_count':len(testing)}
    policy['version']=digest(policy)
    squared=[]; ips=[]; matches=0; unsupported=0; missing_propensity=0
    for r in testing:
        if not set(r.available_actions)<=set(actions): unsupported+=1; continue
        pred=predict(policy,r.context.model_dump(),r.available_actions)
        squared.append((pred['scores'][r.action]-utility(r))**2)
        same=pred['action']==r.action; matches+=int(same)
        if r.propensity is None: missing_propensity+=1
        else: ips.append((utility(r)/r.propensity) if same else 0)
    train_mse=sum((table[context_key(r.context.model_dump())][r.action]['mean']-utility(r))**2 for r in training)/len(training)
    policy['metrics']={'train_mse':train_mse,'holdout_mse':sum(squared)/len(squared) if squared else None,'supported_holdout':len(squared),
        'unsupported_holdout':unsupported,'matched_actions':matches,
        'ips_utility':sum(ips)/len(ips) if ips and not unsupported and not missing_propensity else None,
        'ips_reason': '需要全体留出样本的正选择概率与候选支持；估计不等于任务成功率。',
        'missing_propensity':missing_propensity,'train_distribution':dict(Counter(r.action for r in training)),
        'holdout_distribution':dict(Counter(r.action for r in testing))}
    return policy


def from_runs(run_ids, exporter, metadata_reader=None):
    """Conservative credit: one successful route/call/action per transition only."""
    samples=[]; rejected=Counter(); kind=None; contracts=None; missing_contract=False
    for run_id in dict.fromkeys(run_ids):
        data=exporter(run_id)
        if metadata_reader:
            from .model_router import RouterTarget
            metadata=metadata_reader(run_id)
            targets=((metadata.get('settings') or {}).get('router') or {}).get('targets',[])
            required=set(RouterTarget.model_fields)-{'api_key','catalog_ref','note'}
            recorded={}
            for value in targets:
                if not required<=set(value): continue
                target=RouterTarget.model_validate({k:v for k,v in value.items() if k in RouterTarget.model_fields})
                recorded[target.id]=digest(target.model_dump(exclude={'weight','api_key','note'}))
            if not recorded or len(recorded)!=len(targets):
                rejected['missing_router_configuration']+=1; continue
            elif contracts is not None and contracts!=recorded:
                raise ValueError('实验中的 Router 模型/端点契约不同，请分开训练，不能仅凭相同目标 ID 合并。')
            else: contracts=recorded
        for row in data['transitions']:
            calls=[c for c in row.get('calls',[]) if c.get('request_kind')!='auxiliary_routing_decision']
            routes=row.get('routing_decisions',[])
            if row.get('reward_version')!='native-success-transition-v1':
                rejected['unknown_reward_contract']+=1; continue
            if not row.get('training_eligible') or len(row.get('action',[]))!=1 or len(calls)!=1:
                rejected['ambiguous_or_invalid_transition']+=1; continue
            executions=[event for event in row.get('events',[]) if event.get('event')=='execution']
            if len(executions)!=1 or any(e.get('event')=='execution_error' for e in row.get('events',[])):
                rejected['missing_or_ambiguous_execution']+=1; continue
            call=calls[0]
            if call.get('status') not in ('complete','completed','success'):
                rejected['call_not_completed']+=1; continue
            internal=call.get('probability_router')
            if internal:
                selected=internal.get('target_id'); available=list(internal.get('eligible_target_ids') or (internal.get('probabilities') or {}).keys())
                p=internal.get('probability'); selection_kind='router_target'
                if not selected or selected not in available:
                    rejected['missing_candidate_set']+=1; continue
            elif len(routes)==1:
                # External routers seldom record the complete candidate set. Do not invent it.
                rejected['missing_candidate_set']+=1; continue
            else:
                rejected['missing_routing_evidence']+=1; continue
            after=(row.get('privileged_evaluation') or {}).get('after') or {}
            if after.get('evaluation_valid') is not True:
                rejected['invalid_evaluator']+=1; continue
            before=row.get('observation') or {}
            backend=data.get('backend'); backend=backend.get('engine_id') if isinstance(backend,dict) else backend
            task_id=(before.get('task') or {}).get('id') if isinstance(before.get('task'),dict) else None
            task_id=task_id or before.get('task_id')
            prior=(row.get('privileged_evaluation') or {}).get('before') or {}
            # Task identity is configured before this decision. Never use outcome fields.
            if not task_id and prior.get('evaluation_valid') is True:
                task_id=(prior.get('evaluation') or {}).get('task_id')
            if not backend or not task_id or not isinstance(data.get('robot'),str):
                rejected['missing_predecision_context']+=1; continue
            cost=row.get('call_cost') or {}
            amount=cost.get('amount_usd') if cost.get('status') == 'complete' else None
            sample={'episode_id':run_id,'decision_id':str(row.get('decision_id') or row['round']),
                'context':{'backend':backend,'robot':data['robot'],'task_id':task_id},'action':selected,
                'available_actions':available,'propensity':p,'reward':row['reward'],'reward_source':'native-success-transition-v1',
                'cost_usd':amount,'elapsed_s':row.get('elapsed_s'),'status':'complete','action_executed':True,
                'evaluation_valid':True,'evidence_ref':f'{run_id}/round/{row["round"]}'}
            samples.append(Sample.model_validate(sample).model_dump()); kind=selection_kind
    if not samples: raise ValueError('没有满足单一选择/真实动作/有效评价的样本：'+str(dict(rejected)))
    return Dataset(selection_kind=kind,action_contracts=contracts if contracts is not None and not missing_contract else {},provenance='workspace training export; conservative single-call attribution',samples=samples).model_dump(),dict(rejected)
