"""Bounded local SmolVLA training using a frozen Lab data-job input."""

import hashlib
import json

from .data_paths import data_path
from .lab_store import now
from .policy_artifact_registry import public_evidence, register_completed_job, token
from .training_dataset import sha


KIND = 'smolvla_train'
CONTRACT = 'tieract-smolvla-worker-v1'
TIMEOUT_SECONDS = 420
DATASET_PATTERN = r'dataset-[0-9a-f]{24}'
HASH_PATTERN = r'[0-9a-f]{64}'


def training_job_id(datajob_id):
    if not token(datajob_id, r'datajob-[0-9a-f]{32}'):
        raise ValueError('训练作业编号无效。')
    return 'job-' + datajob_id.removeprefix('datajob-')


def frozen_dataset(root, fields):
    dataset_id = fields['dataset_id']
    if not token(dataset_id, DATASET_PATTERN) or not token(fields['dataset_manifest_sha256'], HASH_PATTERN):
        raise ValueError('训练数据集身份无效。')
    source = root / dataset_id
    manifest = source / 'manifest.json'
    if source.is_symlink() or not source.is_dir() or manifest.is_symlink() or not manifest.is_file():
        raise ValueError('冻结数据集目录或清单不可读取。')
    payload = manifest.read_bytes()
    if hashlib.sha256(payload).hexdigest() != fields['dataset_manifest_sha256']:
        raise ValueError('冻结数据集清单已变化。')
    value = json.loads(payload)
    if (not isinstance(value, dict) or value.get('id') != dataset_id
            or value.get('project_id') != fields['project_id']
            or value.get('status') != 'loader_verified'
            or value.get('final_test') != 'not_in_training_dataset'):
        raise ValueError('训练需要当前项目内已实际读取、独立保留最终测试的数据集。')
    return source


def checkpoint_output(workspace_root, datajob_id):
    folder = workspace_root / 'policy_training_jobs'
    if folder.is_symlink():
        raise ValueError('本地训练产物目录状态无效。')
    folder.mkdir(mode=0o700, exist_ok=True)
    child = folder / training_job_id(datajob_id)
    if child.is_symlink():
        raise ValueError('本地训练作业输出目录状态无效。')
    return child


def fit_once(root, workspace_root, datajob_id, fields):
    from .training_smolvla import fit

    source = frozen_dataset(root, fields)
    output = checkpoint_output(workspace_root, datajob_id)
    checkpoint = fit(source, output, fields['seed'])
    if checkpoint != output / 'checkpoint-1':
        raise ValueError('训练器产物路径与已批准契约不一致。')
    return {'checkpoint_step':1, 'receipt_sha256':sha(checkpoint / 'receipt.json')}


def verified_result(store, root, row, result):
    """Promote only after the caller journals a successful supervised exit."""
    if row['status'] != 'verifying' or row['worker_evidence'] != result:
        raise ValueError('隔离训练没有已确认的进程退出回执。')
    fields = row['input']
    frozen_dataset(root, fields)
    key = training_job_id(row['id'])
    if result.get('checkpoint_step') != 1 or not token(result.get('receipt_sha256'), HASH_PATTERN):
        raise ValueError('隔离训练没有可复核的 checkpoint。')
    checkpoint = checkpoint_output(data_path(), row['id']) / 'checkpoint-1'
    receipt = checkpoint / 'receipt.json'
    if checkpoint.is_symlink() or receipt.is_symlink() or not receipt.is_file() or sha(receipt) != result['receipt_sha256']:
        raise ValueError('隔离训练作业回执缺失或摘要不匹配。')
    evidence = json.loads(receipt.read_text(encoding='utf-8'))
    if (not isinstance(evidence,dict) or evidence.get('contract') != CONTRACT
            or evidence.get('seed') != fields['seed']
            or evidence.get('fixed_input_split') != 'validation'
            or evidence.get('fixed_input_rgb') != 'float32_0_to_1'
            or not token(evidence.get('fixed_input_sha256'), HASH_PATTERN)
            or not token(evidence.get('fixed_output_sha256'), HASH_PATTERN)
            or evidence.get('resume_second_step_matches_continuous') is not True):
        raise ValueError('训练回执未确认独立验证输入与优化器恢复。')
    verification = {key:evidence[key] for key in ('loss','before_weights','after_weights','fixed_input_split',
        'fixed_input_sha256','fixed_output_sha256','fixed_output_shape','fixed_output_reload_max_abs',
        'fixed_output_baseline_max_abs','resume_second_step_matches_continuous')}
    value = {
        'id':key, 'name':row['name'], 'kind':'local_policy_training',
        'contract':CONTRACT, 'status':'completed', 'dataset_id':fields['dataset_id'],
        'dataset_manifest_sha256':fields['dataset_manifest_sha256'], 'project_id':row['project_id'],
        'draft_id':row['draft_id'], 'draft_revision':row['draft_revision'], 'source_data_job_id':row['id'],
        'checkpoint_step':result['checkpoint_step'], 'receipt_sha256':result['receipt_sha256'],
        'created_at':row['created_at'], 'updated_at':now(),
    }
    store.put('jobs',value,key)
    try:
        artifact = public_evidence(register_completed_job(key))
    except (OSError, ValueError, KeyError, TypeError):
        store.put('jobs',{**value,'status':'failed','error':'训练产物复核未通过。'},key)
        raise
    store.put('jobs',{**value,'policy_artifact_id':artifact['id']},key)
    return {'training_job_id':key, 'policy_artifact_id':artifact['id'], 'artifact_evidence':artifact,
            'receipt_sha256':result['receipt_sha256'], 'checkpoint_step':result['checkpoint_step'],
            'verification':verification}
