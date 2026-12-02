"""Reconcile a retest into the exact frozen slots of its originating job."""

from copy import deepcopy

from .lab_evaluation import aggregate, attempt_identity, task_aggregates
from .lab_store import now

_MERGEABLE = frozenset({'completed', 'failed', 'timed_out'})
_OUTCOME_FIELDS = frozenset({'status', 'success', 'evaluation_valid', 'error'})
_IDENTITY_FIELDS = frozenset({'method_id', 'key', 'seed', 'repeat_index', 'repeat_count'})


def _identities(job):
    method_id = (job.get('spec') or {}).get('method_id')
    return [attempt_identity(item, method_id) for item in job.get('attempts') or []]


def retest_link(origin, plan, *, repeat_into=None):
    """Bind each frozen retest attempt to its exact origin index."""
    source = _identities(origin)
    target = _identities(plan)
    frozen = origin.get('frozen_plan')
    if isinstance(frozen, dict) and _identities(frozen) != source:
        raise ValueError('原测评中的子任务与冻结计划不一致，无法合并。')
    if not target or len(set(source)) != len(source) or len(set(target)) != len(target):
        raise ValueError('原测评或重测的任务、方法、种子与重复序号不唯一，无法合并。')
    if repeat_into is not None:
        if not 0 <= repeat_into < len(source) or any(item[:3] != source[repeat_into][:3] for item in target):
            raise ValueError('重测的方法、任务或种子与原子任务不匹配。')
        indices = [repeat_into] * len(target)
    else:
        lookup = {item: index for index, item in enumerate(source)}
        if any(item not in lookup for item in target):
            raise ValueError('重测的任务、方法、种子或重复序号不属于原测评。')
        indices = [lookup[item] for item in target]
    return {
        'retest_origin_job_id': origin['id'],
        'retest_origin_plan_hash': origin.get('plan_hash'),
        'retest_source_attempt_indices': indices,
        'retest_source_repeat_index': source[repeat_into][3] if repeat_into is not None else None,
        'retest_merge_status': 'pending',
        'retest_merged_attempt_count': 0,
    }


def _validate_link(origin, child, active):
    if (origin.get('kind') != 'evaluation' or origin.get('status') in active
            or origin.get('plan_hash') != child.get('retest_origin_plan_hash')):
        raise ValueError('原测评状态或冻结计划已变化。')
    source, target = _identities(origin), _identities(child)
    frozen = child.get('frozen_plan') or {}
    original_frozen = origin.get('frozen_plan')
    if (len(set(source)) != len(source) or len(set(target)) != len(target)
            or isinstance(original_frozen, dict) and source != _identities(original_frozen)):
        raise ValueError('原测评中的子任务与冻结计划不一致。')
    if target != _identities(frozen):
        raise ValueError('重测结果与其冻结计划不匹配。')
    link = child.get('retest_source_attempt_indices')
    if not isinstance(link, list) or len(link) != len(target):
        raise ValueError('重测记录缺少有效的来源索引。')
    if any(type(index) is not int or not 0 <= index < len(source) for index in link):
        raise ValueError('原测评中的子任务索引不存在。')
    repeat_index = child.get('retest_source_repeat_index')
    if repeat_index is not None and (type(repeat_index) is not int or len(set(link)) != 1):
        raise ValueError('重复重测只能关联同一个原子任务。')
    if any(source[index] != (attempt if repeat_index is None else (*attempt[:3], repeat_index))
           for index, attempt in zip(link, target)):
        raise ValueError('原测评中的方法、任务、种子或重复序号已变化。')
    return link


def _replacement(original, result, frozen_source, frozen_retest):
    # Keep the origin slot's static protocol and catalog fields. Runtime
    # outcome fields come from the new evidence, even when an old field is absent.
    static_fields = (set(frozen_source or frozen_retest) | _IDENTITY_FIELDS) - _OUTCOME_FIELDS
    carried = {key: value for key, value in original.items() if key in static_fields}
    measured = {key: value for key, value in result.items()
                if (key in _OUTCOME_FIELDS or key not in frozen_retest)
                and key not in static_fields
                and key not in ('previous_attempts', 'retest_result')}
    return {**carried, **measured}


def _evidence_order(record):
    receipt = record.get('retest_result') or {}
    return receipt.get('ended_at', ''), receipt.get('job_id', ''), receipt.get('attempt_index', -1)


def _archive(result, stamp):
    return {'archived_at': stamp, **{key: value for key, value in result.items() if key != 'previous_attempts'}}


def reconcile_retest(store, child, active):
    """Save the origin once, before returning the child completion receipt.

    A retry after interruption observes the receipt already in the origin
    slot or its history and will not add a second copy or replace newer evidence.
    """
    source_id = child['retest_origin_job_id']
    finished = [index for index, item in enumerate(child.get('attempts') or [])
                if item.get('status') in _MERGEABLE]
    if not finished:
        return {'retest_merge_status': 'not_merged', 'retest_merged_attempt_count': 0}

    try:
        origin = store.get('jobs', source_id)
        if source_id == child.get('id') or (origin.get('id') or source_id) != source_id:
            raise ValueError('原测评记录编号不一致。')
        links = _validate_link(origin, child, active)
    except (FileNotFoundError, ValueError):
        return {'retest_merge_status': 'conflict', 'retest_merged_attempt_count': 0,
                'retest_merge_message': '原测评记录或冻结子任务已变化，重测结果仍可在当前记录查看。'}

    originals = origin['attempts']
    source_attempts = (origin.get('frozen_plan') or {}).get('attempts') or []
    retest_attempts = child['frozen_plan']['attempts']
    stamp = now()
    changed = False
    for index in finished:
        slot = links[index]
        original = originals[slot]
        history = list(original.get('previous_attempts') or [])
        receipt = {'job_id': child['id'], 'attempt_index': index, 'ended_at': child['ended_at']}
        prior = [original, *history]
        if any((item.get('retest_result') or {}).get('job_id') == child['id']
               and (item.get('retest_result') or {}).get('attempt_index') == index for item in prior):
            continue
        frozen_source = source_attempts[slot] if slot < len(source_attempts) else None
        result = _replacement(original, child['attempts'][index], frozen_source, retest_attempts[index])
        result['retest_result'] = receipt
        if _evidence_order(original) > _evidence_order(result):
            history.append(_archive(result, stamp))
            original['previous_attempts'] = history
        else:
            if original.get('status') != 'not_run' or original.get('run_id') or original.get('started_at'):
                history.append(_archive(original, stamp))
            if history:
                result['previous_attempts'] = history
            originals[slot] = result
        changed = True
    if changed:
        origin.update(updated_at=stamp, retest_merged_at=stamp,
                      aggregate=aggregate(originals), tasks=task_aggregates(originals))
        if origin.get('status') in ('cancelled', 'failed', 'interrupted', 'error') and originals and all(
                item.get('status') not in ('not_run', 'running', 'queued', 'cancelling', 'loading') for item in originals):
            origin['status'] = 'completed'
            origin['error'] = None
        store.put('jobs', origin, source_id)
    state = 'merged' if len(finished) == len(child['attempts']) else 'partial'
    return {'retest_merge_status': state, 'retest_merged_attempt_count': len(finished), 'retest_merged_at': stamp}
