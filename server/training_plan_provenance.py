"""Freeze a paired SmolVLA evaluation from a verified project data split."""

from copy import deepcopy

from pydantic import BaseModel, ConfigDict, Field

from .artifacts import verify_method
from .lab_evaluation import evaluation_catalog, freeze_plan
from .lab_store import now
from .policy_artifact_registry import CONTROLLER_KEY, artifact_id, artifact_manifest, public_evidence
from .training_capture import ENVIRONMENT, TEACHER_TASK
from .training_dataset import collected_source, digest, inspect_run, smolvla_base_path


SCHEMA = 'tieract-training-plan-source-v1'
SOURCE_ROLES = {'train': 'development', 'validation': 'validation'}


def is_smolvla_base_model(model: str | None) -> bool:
    if not isinstance(model, str):
        return False
    return model.strip() in {
        'lerobot/smolvla_base',
        'smolvla-base',
        '/opt/tieract-models/lerobot/smolvla_base',
        str(smolvla_base_path()),
    }


class PairedPlanInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    dataset_id: str = Field(pattern=r'^dataset-[a-f0-9]{24}$')
    dataset_manifest_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    collection_id: str = Field(pattern=r'^collection-[a-f0-9]{32}$')
    source_run_id: str = Field(pattern=r'^\d{8}T\d{6}-[a-f0-9]{10}$')
    base_method_id: str = Field(pattern=r'^method-[a-f0-9]{24}$')
    candidate_method_id: str = Field(pattern=r'^method-[a-f0-9]{24}$')
    max_steps: int = Field(default=1, ge=1, le=100)
    max_sim_time_s: float = Field(default=1., ge=1, le=60)
    max_wall_time_s: int = Field(default=120, ge=15, le=600)
    record_video: bool = True


def source_record(jobs, project_id, dataset_id, manifest_sha256, collection_id, run_id):
    manifest = jobs.registered('dataset', dataset_id, project_id)
    sources = manifest.get('sources') or {}
    identity = digest({'tech': manifest.get('technical'), 'sources': sources, 'project_id': project_id})
    if (manifest.get('status') != 'loader_verified'
            or manifest.get('final_test') != 'not_in_training_dataset'
            or manifest.get('manifest_sha256') != manifest_sha256
            or set(sources) != set(SOURCE_ROLES)
            or dataset_id != 'dataset-' + identity[:24] or manifest.get('identity') != identity):
        raise ValueError('项目数据集清单已改变，或缺少开发与验证分区。')
    matches = [(SOURCE_ROLES[split], source) for split, rows in sources.items()
               for source in rows if source.get('run_id') == run_id]
    if len(matches) != 1:
        raise ValueError('指定回合不是该冻结数据集的唯一开发或验证来源。')
    role, source = matches[0]
    run = collected_source(jobs.root, project_id, collection_id, run_id)
    archived = inspect_run(run)
    exact = ('run_id', 'project_id', 'role', 'group', 'seed', 'state_id', 'draft_id',
             'draft_revision', 'source_provenance', 'native_success', 'summary_sha256', 'evidence_sha256')
    if any(archived.get(key) != source.get(key) or key not in source for key in exact):
        raise ValueError('源回合与冻结数据集的初态、摘要或分区不一致。')
    if (source['project_id'] != project_id or source['role'] not in ('development', 'validation')
            or (role == 'development' and source['role'] != 'development')
            or type(source['seed']) is not int or not 0 <= source['seed'] < 2**32):
        raise ValueError('该来源无法用于开发或验证评测。')
    return {'schema': SCHEMA, 'project_id': project_id, 'dataset_id': dataset_id,
            'dataset_manifest_sha256': manifest_sha256, 'collection_id': collection_id,
            'source_run_id': run_id, 'split_role': role, 'allow_feedback': role == 'development',
            'seed': source['seed'], 'state_id': source['state_id'], 'initial_group': source['group'],
            'source_summary_sha256': source['summary_sha256']}


def same_execution(recipe):
    matched = deepcopy(recipe)
    for key in ('name', 'change_summary', 'parent_id', 'evolution_generation'):
        matched.pop(key, None)
    matched['policy'].pop('model')
    matched['controller'].pop(CONTROLLER_KEY, None)
    return matched


def freeze_project_pair(lab, project_id, body):
    provenance = source_record(lab.training_data_jobs, project_id, body.dataset_id, body.dataset_manifest_sha256,
                               body.collection_id, body.source_run_id)
    if body.base_method_id == body.candidate_method_id:
        raise ValueError('基座与训练候选需为不同、已登记的方法版本。')
    methods = [verify_method(mid) for mid in (body.base_method_id, body.candidate_method_id)]
    for method in methods:
        if not lab.in_library(method) or (lab.store.root/'hidden-methods'/method['id']).exists():
            raise ValueError('请选择当前测评库中的方法。')
        recipe = method['recipe']
        cfg = recipe.get('policy') or {}
        if (recipe['mode'] != 'policy' or cfg.get('kind') != 'smolvla' or cfg.get('endpoint')
                or type(cfg.get('horizon')) is not int or type(cfg.get('max_chunks')) is not int
                or not 1 <= cfg['horizon'] <= 50 or not 1 <= cfg['max_chunks'] <= 600
                or min(cfg['max_chunks'], body.max_steps) < 1):
            raise ValueError('方法须为与控制步预算匹配的本地 SmolVLA 执行配置。')
    base, candidate = [method['recipe'] for method in methods]
    if (not is_smolvla_base_model(base['policy'].get('model'))
            or base['controller'].get(CONTROLLER_KEY) is not None
            or candidate.get('parent_id') != body.base_method_id
            or same_execution(base) != same_execution(candidate)):
        raise ValueError('基座与训练候选应属同一派生链，策略执行的其余配置须一致。')
    key = artifact_id(candidate['policy']['model'])
    if key is None:
        raise ValueError('候选方法没有已验证登记的训练产物。')
    _, artifact = artifact_manifest(key, verify_files=True)
    if (candidate['controller'].get(CONTROLLER_KEY) != public_evidence(artifact)
            or artifact.get('dataset_id') != body.dataset_id
            or artifact.get('dataset_manifest_sha256') != body.dataset_manifest_sha256):
        raise ValueError('候选模型的训练数据与该冻结计划来源不一致。')
    spec = {'backend': ENVIRONMENT, 'robot': 'so101', 'method_ids': [method['id'] for method in methods],
            'tasks': [TEACHER_TASK], 'seeds': [provenance['seed']],
            **body.model_dump(include={'max_steps','max_sim_time_s','max_wall_time_s','record_video'})}
    plan = freeze_plan(spec, evaluation_catalog(ENVIRONMENT, 'platform-catalog'), methods)
    for item in plan['attempts']:
        item['training_provenance'] = provenance.copy()
    record = {'created_at': now(), **plan}
    plan_id = lab.store.put('plans', record)
    return {**record, 'id': plan_id}


def match_initial(checkpoint, snapshot, item, spec):
    provenance = item.get('training_provenance') or {}
    if provenance.get('schema') != SCHEMA:
        raise ValueError('冻结计划没有可核对的训练初态来源。')
    identity = snapshot.get('backend') or {}
    backend = {key: identity.get(key) for key in ('engine_id', 'engine_version', 'control_frame')}
    group = digest({'initial': checkpoint.get('state'), 'backend': backend,
                    'robot': snapshot.get('model'), 'scene': snapshot.get('scene_id')})
    if (provenance.get('initial_group') != group or provenance.get('state_id') != checkpoint.get('state_id')
            or checkpoint.get('task_id') != item['task_id'] or provenance.get('seed') != checkpoint.get('seed')
            or spec['backend'] != ENVIRONMENT or spec['robot'] != 'so101'):
        raise ValueError('评测实际初态与冻结回合来源不一致，未启动策略。')
    return {'schema': SCHEMA, 'source_run_id': provenance['source_run_id'],
            'initial_group': group, 'state_id': checkpoint['state_id']}
