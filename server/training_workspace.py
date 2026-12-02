"""Workspace-owned simulation collection and training drafts.

Execution and immutable evaluation evidence remain in Lab and the run store.
"""
import asyncio
import re
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from .artifacts import reject_secrets
from .lab_evaluation import attempt_identity
from .lab_store import Store, now
from .training_plan_provenance import SCHEMA, PairedPlanInput, freeze_project_pair, source_record
from .runlog import safe_artifact_path


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120,
                                         pattern=r'^[^\x00-\x1f\x7f]+$')]
SettingText = Annotated[str, StringConstraints(max_length=2000)]
Setting = SettingText | bool | int | float | None
Settings = Annotated[dict[str, Setting], Field(max_length=32)]


class ProjectInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    name: Name
    description: str = Field(default='', max_length=2000)


class DraftFields(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    name: Name
    settings: Settings = Field(default_factory=dict)

    @field_validator('settings')
    @classmethod
    def safe_settings(cls, value):
        if any(not re.fullmatch(r'[a-z][a-z_0-9]{0,63}', key) for key in value):
            raise ValueError('草稿配置字段仅支持小写字母、数字和下划线。')
        reject_secrets(value)
        return value


class DraftInput(DraftFields):
    kind: Literal['collection', 'training']


class DraftUpdate(DraftFields):
    expected_revision: int = Field(ge=1, le=9007199254740991)


class SupplementalInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    report_id: str = Field(pattern=r'^job-[0-9a-f]{32}$')
    attempt_index: int = Field(ge=0, le=999999)
    name: Name | None = None


class TrainingStore(Store):
    """Reuse Lab's atomic JSON writes with distinct training-only record IDs."""

    _kinds = {'projects': 'project', 'drafts': 'draft', 'jobs': 'datajob'}

    def path(self, kind, key):
        prefix = self._kinds.get(kind)
        if prefix is None or not re.fullmatch(rf'{prefix}-[0-9a-f]{{32}}', key):
            raise FileNotFoundError('训练项目或草稿不存在。')
        path = self.root / kind / (key + '.json')
        if not path.resolve().is_relative_to(self.root.resolve()):
            raise FileNotFoundError('训练项目或草稿不存在。')
        return path

    def create_record(self, kind, data):
        key = self._kinds[kind] + '-' + uuid4().hex
        row = {**data, 'id': key}
        self.put(kind, row, key)
        return row


def mount_training_workspace(routes, lab):
    root = lab.store.root / 'training-workspace'
    projects = TrainingStore(root)
    prefix = '/training-workspace/projects'

    def read(store, kind, key):
        try:
            return store.get(kind, key)
        except FileNotFoundError:
            raise HTTPException(404, '训练项目或草稿不存在。') from None
        except ValueError:
            raise HTTPException(409, '训练项目或草稿记录无法读取。') from None

    def project_drafts(project_id):
        # Resolve beneath a validated project namespace. A draft ID is never
        # transferable to another project.
        project = read(projects, 'projects', project_id)
        drafts_path = (root / 'project-drafts' / project_id).resolve()
        if not drafts_path.is_relative_to(root.resolve()):
            raise HTTPException(404, '训练项目不存在。')
        return project, TrainingStore(drafts_path)

    def create_draft(drafts, project_id, *, kind, name, settings, source=None):
        timestamp = now()
        return drafts.create_record('drafts', {
            'project_id': project_id, 'kind': kind, 'name': name, 'settings': settings,
            'status': 'draft', 'revision': 1, 'created_at': timestamp, 'updated_at': timestamp,
            **({'source': source} if source is not None else {}),
        })

    def supplemental_source(project_id, report_id, attempt_index):
        try:
            report = lab.store.get('jobs', report_id)
        except FileNotFoundError:
            raise HTTPException(404, '评测报告不存在。') from None
        except ValueError:
            raise HTTPException(409, '评测报告无法读取。') from None

        attempts = report.get('attempts') or []
        frozen = report.get('frozen_plan') or {}
        frozen_attempts = frozen.get('attempts') or []
        if report.get('kind') != 'evaluation' or attempt_index >= len(attempts):
            raise HTTPException(404, '评测尝试不存在。')
        attempt = attempts[attempt_index]
        if attempt.get('success') is not False or attempt.get('evaluation_valid') is not True:
            raise HTTPException(409, '补采需要有明确原生评价的未通过尝试。')
        if attempt_index >= len(frozen_attempts):
            raise HTTPException(409, '该评测缺少可核对的冻结子任务来源。')
        frozen_attempt = frozen_attempts[attempt_index]
        default_method = (frozen.get('spec') or {}).get('method_id')
        identity = attempt_identity(attempt, default_method)
        if identity != attempt_identity(frozen_attempt, default_method) or any(part is None for part in identity):
            raise HTTPException(409, '实际尝试与冻结子任务的身份不一致。')
        provenance = frozen_attempt.get('training_provenance') or {}
        split_role = provenance.get('split_role')
        if (split_role != 'development' or provenance.get('allow_feedback') is not True
                or provenance.get('schema') != SCHEMA):
            raise HTTPException(409, '仅有确认来源的开发分区失败可生成补采草稿。')
        if provenance.get('project_id') != project_id:
            raise HTTPException(409, '该评测的冻结来源属于另一个训练项目。')
        try:
            current = source_record(lab.training_data_jobs, project_id, provenance['dataset_id'],
                                    provenance['dataset_manifest_sha256'], provenance['collection_id'],
                                    provenance['source_run_id'])
        except (HTTPException, OSError, ValueError, KeyError, TypeError):
            raise HTTPException(409, '开发分区来源已变更，不能生成补采草稿。') from None
        expected = {'schema': SCHEMA, 'source_run_id': current['source_run_id'],
                    'initial_group': current['initial_group'], 'state_id': current['state_id']}
        if current != provenance or attempt.get('training_initial_state') != expected:
            raise HTTPException(409, '该次评测没有在冻结开发初态执行的回执。')
        run_id = attempt.get('run_id')
        try:
            safe_artifact_path(run_id, 'summary.json')
        except (ValueError, FileNotFoundError):
            raise HTTPException(409, '该子任务缺少可读取的仿真运行记录。') from None
        method_id, task_key, seed, repeat_index = identity
        return {'report_id': report_id, 'plan_id': frozen.get('id'), 'attempt_index': attempt_index,
                'method_id': method_id, 'task_key': task_key, 'seed': seed, 'repeat_index': repeat_index,
                'run_id': run_id, 'split_role': split_role, 'failure_type': 'native_evaluation_failed',
                 'dataset_id': current['dataset_id'], 'dataset_manifest_sha256': current['dataset_manifest_sha256'],
                 'source_collection_id': current['collection_id'], 'source_run_id': current['source_run_id']}

    @routes.get(prefix)
    async def list_projects(request: Request):
        lab.authorize(request)
        return projects.list('projects')

    @routes.post(prefix, status_code=201)
    async def new_project(body: ProjectInput, request: Request):
        lab.authorize(request)
        async with lab.lock:
            return projects.create_record('projects', {**body.model_dump(), 'created_at': now()})

    @routes.get(prefix + '/{project_id}')
    async def get_project(project_id: str, request: Request):
        lab.authorize(request)
        project, drafts = project_drafts(project_id)
        return {**project, 'drafts': drafts.list('drafts')}

    @routes.post(prefix + '/{project_id}/drafts', status_code=201)
    async def new_draft(project_id: str, body: DraftInput, request: Request):
        lab.authorize(request)
        async with lab.lock:
            _, drafts = project_drafts(project_id)
            return create_draft(drafts, project_id, **body.model_dump())

    @routes.get(prefix + '/{project_id}/drafts/{draft_id}')
    async def get_draft(project_id: str, draft_id: str, request: Request):
        lab.authorize(request)
        _, drafts = project_drafts(project_id)
        return read(drafts, 'drafts', draft_id)

    @routes.patch(prefix + '/{project_id}/drafts/{draft_id}')
    async def edit_draft(project_id: str, draft_id: str, body: DraftUpdate, request: Request):
        lab.authorize(request)
        async with lab.lock:
            _, drafts = project_drafts(project_id)
            current = read(drafts, 'drafts', draft_id)
            if current.get('status') != 'draft' or current.get('revision') != body.expected_revision:
                raise HTTPException(409, '草稿已修改，请重新读取后再保存。')
            patch_data = body.model_dump(exclude={'expected_revision'}, exclude_unset=True)
            if 'settings' in patch_data and current.get('source') and isinstance(current.get('settings'), dict):
                merged_settings = dict(patch_data['settings'])
                for locked_key in ('backend', 'task_id', 'split'):
                    if locked_key in current['settings']:
                        merged_settings[locked_key] = current['settings'][locked_key]
                patch_data['settings'] = merged_settings
            value = {**current, **patch_data,
                     'revision': body.expected_revision + 1, 'updated_at': now()}
            drafts.put('drafts', value, draft_id)
            return value

    @routes.post(prefix + '/{project_id}/evaluation-plans', status_code=201)
    async def new_paired_plan(project_id: str, body: PairedPlanInput, request: Request):
        lab.authorize(request)
        async with lab.lock:
            project_drafts(project_id)
            try:
                return await asyncio.to_thread(freeze_project_pair, lab, project_id, body)
            except FileNotFoundError:
                raise HTTPException(404, '训练来源或测评方法不存在。') from None
            except ValueError as error:
                raise HTTPException(409, str(error)) from None

    @routes.get(prefix + '/{project_id}/supplemental-source')
    async def check_supplemental_source(project_id: str, request: Request,
                                        report_id: Annotated[str, Query(pattern=r'^job-[0-9a-f]{32}$')],
                                        attempt_index: Annotated[int, Query(ge=0, le=999999)]):
        lab.authorize(request)
        project_drafts(project_id)
        try:
            return {'eligible': True, 'source': await asyncio.to_thread(supplemental_source, project_id, report_id, attempt_index)}
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            return {'eligible': False, 'reason': exc.detail}

    @routes.post(prefix + '/{project_id}/supplemental-drafts', status_code=201)
    async def new_supplemental(project_id: str, body: SupplementalInput, request: Request):
        lab.authorize(request)
        async with lab.lock:
            _, drafts = project_drafts(project_id)
            source = await asyncio.to_thread(supplemental_source, project_id, body.report_id, body.attempt_index)
            return create_draft(drafts, project_id, kind='collection', name=body.name or '开发失败补采',
                                settings={'backend': 'mujoco', 'task_id': source['task_key'],
                                          'split': 'development', 'episode_count': 1}, source=source)

    from .training_data_jobs import mount_training_data_jobs
    lab.training_data_jobs = mount_training_data_jobs(routes, lab, project_drafts)
