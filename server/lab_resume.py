"""Explicit, task-boundary resume of a frozen evaluation; no implicit replay."""
from copy import deepcopy
from .lab_store import digest, now

RESUMABLE_ATTEMPTS = frozenset({'not_run', 'cancelled', 'interrupted'})
RESUMABLE_JOBS = frozenset({'cancelled', 'interrupted', 'failed'})
FINISHED = frozenset({'completed', 'failed', 'timed_out', 'blocked'})


def validate_resume_environment(plan, catalog):
    """Permit recorded maintenance stamps, never changed versions/task contracts."""
    from .lab_evaluation import attempt_contract, attempt_identity, freeze_plan, runtime_identity, plan_methods
    before, after = plan['runtime_identity'], runtime_identity(catalog)
    changed = before != after
    if plan.get('suite') in ('official-protocol', 'libero-agent') and changed:
        raise ValueError('协议运行时已变化，不能混入原测评。请创建新的测评计划。')
    if {k:v for k,v in before.items() if k!='fingerprint'} != {k:v for k,v in after.items() if k!='fingerprint'}:
        raise ValueError('仿真运行时版本已变化，不能续入原测评。请创建新的测评计划。')
    fresh=freeze_plan(plan['spec'],catalog,list(plan_methods(plan).values()),plan.get('workbench_config_hash'))
    lookup={attempt_identity(item):item for item in fresh['attempts']}
    for old in plan['attempts']:
        current=lookup.get(attempt_identity(old))
        if current is None or digest(attempt_contract(current))!=digest(attempt_contract(old)):
            raise ValueError('原测评的任务条件已变化，不能安全续测。请创建新的测评计划。')
    return {'runtime_before':deepcopy(before),'runtime_after':deepcopy(after),
            'maintenance_changed':changed,'task_contract_verified':True}


def historical_plan_variants(record):
    """Return the saved-plan envelopes used by jobs that predate snapshots."""
    if 'attempts' not in record:
        return
    for drop_id, drop_created in ((False, False), (True, False), (False, True), (True, True)):
        candidate = dict(record)
        if drop_id:
            candidate.pop('id', None)
        if drop_created:
            candidate.pop('created_at', None)
        yield candidate


def load_resume_plan(store, job):
    """Find the exact plan, including the two historical record envelopes."""
    expected = job.get('plan_hash')
    if not expected:
        raise ValueError('原测评缺少冻结计划，无法安全续测。请使用全部任务重测。')
    snapshot = job.get('frozen_plan')
    if snapshot is not None:
        if digest(snapshot) != expected:
            raise ValueError('原测评的冻结计划校验失败，未启动续测。')
        return deepcopy(snapshot)
    for record in store.list('plans'):
        for candidate in historical_plan_variants(record):
            if digest(candidate) == expected:
                return deepcopy(candidate)
    raise ValueError('找不到原测评的完整冻结计划，无法安全续测。原结果已保留，可使用全部任务重测。')


def prepare_resume(job, plan):
    """Validate identities before changing anything; reset only unfinished slots."""
    from .lab_evaluation import attempt_contract, attempt_identity

    if job.get('kind') != 'evaluation':
        raise ValueError('只有任务测评支持断点续测。')
    if job.get('status') not in RESUMABLE_JOBS:
        raise ValueError('该测评已在运行或已经结束，不能重复续测。')
    if digest(plan) != job.get('plan_hash'):
        raise ValueError('续测计划与原测评不一致。')
    if digest(job.get('spec')) != digest(plan.get('spec')):
        raise ValueError('原测评参数与冻结计划不一致，未启动续测。')
    methods = plan.get('methods') or {plan['spec']['method_id']: plan['method']}
    if digest(job.get('methods')) != digest(methods):
        raise ValueError('原测评方法与冻结计划不一致，未启动续测。')
    attempts, frozen = job.get('attempts') or [], plan.get('attempts') or []
    if not attempts or len(attempts) != len(frozen):
        raise ValueError('原测评任务数量与冻结计划不一致。')
    seen, indices = set(), []
    for index, (item, original) in enumerate(zip(attempts, frozen)):
        identity = attempt_identity(item)
        expected = attempt_identity(original)
        if identity != expected or identity in seen:
            raise ValueError('原测评任务、方法、随机种子或重复序号不一致，未启动续测。')
        seen.add(identity)
        if item.get('status') not in RESUMABLE_ATTEMPTS | FINISHED:
            raise ValueError('子任务状态尚未确认，请刷新后再续测。')
        # All catalog/adapter fields remain frozen. Runtime result fields are separate.
        stored = attempt_contract(item)
        for key, value in attempt_contract(original).items():
            if key not in ('status', 'success', 'evaluation_valid', 'error') and stored.get(key) != value:
                raise ValueError('原测评任务条件已改变，未启动续测。')
        if item['status'] in RESUMABLE_ATTEMPTS:
            indices.append(index)
    if not indices:
        raise ValueError('该测评没有需要续测的子任务。')
    result = deepcopy(job)
    stamp = now()
    generation = int(result.get('resume_count', 0)) + 1
    for index in indices:
        old = result['attempts'][index]
        history = old.get('previous_attempts', [])
        if old['status'] != 'not_run' or old.get('run_id') or old.get('started_at'):
            archive = {key: value for key, value in old.items() if key != 'previous_attempts'}
            history = [*history, {**archive, 'archived_at': stamp}]
        fresh = deepcopy(frozen[index])
        if history:
            fresh['previous_attempts'] = history
        result['attempts'][index] = fresh
    result.setdefault('resume_history', []).append({
        'number': generation, 'requested_at': stamp, 'previous_status': job['status'],
        'previous_error': job.get('error'), 'previous_ended_at': job.get('ended_at'),
        'remaining': len(indices), 'preserved': len(attempts) - len(indices),
        'boundary': 'task_initial_state',
    })
    result.update(resume_count=generation, frozen_plan=deepcopy(plan), status='queued')
    for key in ('ended_at', 'error', 'queue_position'):
        result.pop(key, None)
    return result
