"""Saved plan management. Already-started evaluations own their snapshots."""
import asyncio

from fastapi import HTTPException, Request
from pydantic import Field, ValidationError, field_validator

from .lab_evaluation import BenchSpec, EVALUATION_FEATURES, RepeatCount, RepeatOverrides, attempt_identity, evaluation_catalog, freeze_plan, plan_methods
from .lab_jobs import ACTIVE
from .lab_resume import RESUMABLE_ATTEMPTS, RESUMABLE_JOBS, historical_plan_variants
from .lab_store import digest, now
from .lab_training import Strict
from .training_plan_provenance import SCHEMA as TRAINING_PLAN_SCHEMA


class RenamePlan(Strict):
    name: str = Field(min_length=1, max_length=80)
    expected_name: str | None = Field(default=None, max_length=80)

    @field_validator('name')
    @classmethod
    def clean_name(cls, value):
        value = value.strip()
        if not value or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError('请输入 1–80 字的计划名称，不使用换行或控制字符。')
        return value


class DeletePlans(Strict):
    plan_ids: list[str] = Field(min_length=1, max_length=100)


class EditPlanConfiguration(Strict):
    expected_revision: str = Field(pattern=r'^[0-9a-f]{64}$')
    max_steps: int = Field(strict=True)
    max_sim_time_s: float = Field(strict=True, allow_inf_nan=False)
    max_wall_time_s: float = Field(strict=True, allow_inf_nan=False)
    record_video: bool = Field(strict=True)


class EditPlanTasks(Strict):
    expected_revision: str = Field(pattern=r'^[0-9a-f]{64}$')
    tasks: list[str] = Field(max_length=2000)
    repeats: RepeatCount | None = None
    task_repeats: RepeatOverrides | None = None


def has_frozen_training_source(attempts):
    return any(isinstance(item, dict) and isinstance(item.get('training_provenance'), dict)
               and item['training_provenance'].get('schema') == TRAINING_PLAN_SCHEMA for item in attempts)


def plan_configuration_revision(plan, key):
    spec = plan.get('spec')
    attempts = plan.get('attempts')
    if (not isinstance(spec, dict) or not isinstance(attempts, list) or not attempts
            or has_frozen_training_source(attempts)):
        return None
    # Official runners have their own fixed execution settings in each attempt.
    if plan.get('suite', 'platform-catalog') != 'platform-catalog' or spec.get('protocol', 'platform-catalog') != 'platform-catalog':
        return None
    return digest([key, spec, plan.get('configuration_updated_at')])


def plan_task_selection_revision(plan, key):
    spec = plan.get('spec')
    attempts = plan.get('attempts')
    if (not isinstance(spec, dict) or not isinstance(attempts, list) or not attempts
            or has_frozen_training_source(attempts)):
        return None
    if any(not isinstance(item, dict) or not isinstance(item.get('key'), str) for item in attempts):
        return None
    return digest([
        key, spec, plan.get('catalog_hash'), plan.get('configuration_updated_at'),
        plan.get('task_selection_updated_at'),
        [attempt_identity(item) for item in attempts],
    ])


def refreeze_plan_tasks(plan, tasks, catalog, *, repeats=None, task_repeats=None):
    """Keep a sparse retest's original combinations for each retained task."""
    spec = plan['spec']
    saved_attempts = plan['attempts']
    saved_keys = {item['key'] for item in saved_attempts}
    selected = set(tasks)
    previous_order = dict.fromkeys([*(spec.get('tasks') or []), *(item['key'] for item in saved_attempts)])
    ordered = [key for key in previous_order if key in saved_keys and key in selected]
    ordered.extend(key for key in tasks if key not in saved_keys)
    original_default = spec.get('repeats', 1)
    original_overrides = spec.get('task_repeats') or {}
    if task_repeats is None:
        task_repeats = {key: count for key, count in original_overrides.items() if key in selected}
    updated = BenchSpec.model_validate({**spec, 'tasks': ordered, 'task_repeats': task_repeats,
                                       'repeats': original_default if repeats is None else repeats})
    methods = plan_methods(plan)
    ordered_methods = [methods.get(method_id) for method_id in updated.method_ids]
    if any(not isinstance(method, dict) or method.get('id') != method_id
           for method, method_id in zip(ordered_methods, updated.method_ids)):
        raise ValueError('原计划缺少可复用的方法版本，请重新生成评测计划。')
    fresh = freeze_plan(updated, catalog, ordered_methods, plan.get('workbench_config_hash'))
    kept = set()
    for item in saved_attempts:
        key = item['key']
        if key not in selected:
            continue
        identity = attempt_identity(item, updated.method_id)
        count = updated.task_repeats.get(key, updated.repeats)
        if count == original_overrides.get(key, original_default):
            kept.add(identity)
        else:
            kept.update((*identity[:3], index) for index in range(1, count + 1))
    fresh['attempts'] = [item for item in fresh['attempts'] if item['key'] not in saved_keys
                         or attempt_identity(item) in kept]
    retained = {attempt_identity(item) for item in fresh['attempts'] if item['key'] in saved_keys}
    if retained != kept:
        raise ValueError('原计划的执行组合已不匹配，请重新生成评测计划。')
    return fresh


def with_edit_revisions(plan, key):
    result = {**plan, 'id': key, 'features': EVALUATION_FEATURES}
    config_revision = plan_configuration_revision(plan, key)
    task_revision = plan_task_selection_revision(plan, key)
    if config_revision is not None:
        result['configuration_revision'] = config_revision
    if task_revision is not None:
        result['task_selection_revision'] = task_revision
    return result


def legacy_job_needs_plan(store, plan, key):
    previous_hashes = {digest(snapshot) for snapshot in historical_plan_variants({**plan, 'id': key})}
    return any(job.get('kind') == 'evaluation' and job.get('status') in RESUMABLE_JOBS
               and job.get('frozen_plan') is None and job.get('plan_hash') in previous_hashes
               and any(attempt.get('status') in RESUMABLE_ATTEMPTS for attempt in job.get('attempts') or [])
               for job in store.list('jobs'))


def mount_plan_management(routes, service):
    @routes.patch('/records/plans/{key}/configuration')
    async def edit_configuration(key: str, body: EditPlanConfiguration, request: Request):
        service.authorize(request)
        async with service.lock:
            try:
                row = service.store.get('plans', key)
                revision = plan_configuration_revision(row, key)
                if revision is None:
                    raise HTTPException(409, '这份计划不支持编辑运行配置。')
                if revision != body.expected_revision:
                    raise HTTPException(409, '计划配置已被更新，请刷新后重试。')
                changes = body.model_dump(exclude={'expected_revision'})
                spec = row['spec']
                updated = BenchSpec.model_validate({**spec, **changes})
                fields = updated.model_dump(include=set(changes))
                if any(spec.get(name) != value for name, value in fields.items()):
                    if await asyncio.to_thread(legacy_job_needs_plan, service.store, row, key):
                        raise HTTPException(409, '旧测评续测仍依赖这份配置，请新建计划后调整参数。')
                    row.update(spec={**spec, **fields}, configuration_updated_at=now())
                    service.store.put('plans', row, key)
                return with_edit_revisions(row, key)
            except FileNotFoundError:
                raise HTTPException(404, '这份计划已不存在，请刷新列表。') from None
            except ValidationError:
                raise HTTPException(400, '请检查控制上限（至少 1 次）和仿真、墙钟时间（1–7200 秒）。') from None
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None

    @routes.patch('/records/plans/{key}/tasks')
    async def edit_tasks(key: str, body: EditPlanTasks, request: Request):
        service.authorize(request)
        async with service.lock:
            try:
                row = service.store.get('plans', key)
                revision = plan_task_selection_revision(row, key)
                if revision is None:
                    raise HTTPException(409, '这份计划没有可编辑的任务清单。')
                if revision != body.expected_revision:
                    raise HTTPException(409, '计划任务或配置已被更新，请刷新后重试。')
                selected = set(body.tasks)
                if not selected or len(selected) != len(body.tasks):
                    raise HTTPException(400, '请至少选择一项任务，且任务不能重复。')
                old_spec = row['spec']
                repeats_unchanged = body.repeats is None or body.repeats == old_spec.get('repeats', 1)
                overrides_unchanged = body.task_repeats is None or body.task_repeats == (old_spec.get('task_repeats') or {})
                if selected == {item['key'] for item in row['attempts']} and repeats_unchanged and overrides_unchanged:
                    return with_edit_revisions(row, key)
                if await asyncio.to_thread(legacy_job_needs_plan, service.store, row, key):
                    raise HTTPException(409, '旧测评续测仍依赖这份任务清单，请新建计划后调整任务。')
                spec = BenchSpec.model_validate(row['spec'])
                catalog = await asyncio.to_thread(evaluation_catalog, spec.backend, spec.protocol)
                frozen = await asyncio.to_thread(refreeze_plan_tasks, row, body.tasks, catalog,
                                                 repeats=body.repeats, task_repeats=body.task_repeats)
                updated = {**row, **frozen, 'task_selection_updated_at': now()}
                service.store.put('plans', updated, key)
                return with_edit_revisions(updated, key)
            except FileNotFoundError:
                raise HTTPException(404, '这份计划或关联资源已不存在，请刷新后重试。') from None
            except ValidationError:
                raise HTTPException(400, '原计划的任务或测评配置无效，请检查后重新生成。') from None
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None

    @routes.post('/plans/{key}/rename')
    async def rename(key: str, body: RenamePlan, request: Request):
        service.authorize(request)
        async with service.lock:
            try:
                row = service.store.get('plans', key)
                if row.get('display_name') != body.expected_name:
                    raise HTTPException(409, '计划名称已被更新，请刷新后重试。')
                # Only display metadata changes. Methods, spec, attempts and all
                # integrity hashes remain byte-for-byte JSON-equivalent.
                row.update(display_name=body.name, renamed_at=now())
                service.store.put('plans', row, key)
                return {'id': key, 'display_name': row['display_name'], 'renamed_at': row['renamed_at']}
            except FileNotFoundError:
                raise HTTPException(404, '这份计划已不存在，请刷新列表。') from None
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None

    @routes.post('/plans/delete')
    async def delete(body: DeletePlans, request: Request):
        service.authorize(request)
        if len(set(body.plan_ids)) != len(body.plan_ids):
            raise HTTPException(400, '所选计划不能重复。')
        async with service.lock:
            # Validate ALL identifiers before touching the filesystem.
            try:
                for key in body.plan_ids: service.store.path('plans', key)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None
            current = service.jobs.current or {}
            active = bool(service.jobs.task and not service.jobs.task.done()) or current.get('status') in ACTIVE
            jobs = ([current] if active else []) + [entry['job'] for entry in getattr(service.jobs, 'pending', [])]
            used = {job.get('plan_id') or (job.get('frozen_plan') or {}).get('id') for job in jobs}
            deleted, blocked = [], []
            for key in body.plan_ids:
                if key in used:
                    blocked.append({'id': key, 'message': '当前测评正在使用此计划，结束后可删除。'})
                    continue
                try:
                    service.store.delete('plans', key)
                    deleted.append(key)
                except FileNotFoundError:
                    # A repeated request after a lost response is safe.
                    deleted.append(key)
                except OSError:
                    blocked.append({'id': key, 'message': '这份计划暂时无法删除，请稍后重试。'})
            return {'deleted': deleted, 'blocked': blocked, 'evaluation_records_retained': True}
