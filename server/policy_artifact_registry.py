"""Server-owned, content-addressed SmolVLA training artifacts."""

import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from .data_paths import data_path
from .lab_store import Store, digest

ARTIFACT_PATTERN=r'policy-artifact-[a-f0-9]{24}'
REFERENCE_PREFIX='verified-policy:'
HASH_PATTERN=r'[a-f0-9]{64}'
FILE_PATTERN=r'(?:model\.safetensors|config\.json|policy_(?:pre|post)processor(?:\.json|_step_[A-Za-z0-9_-]+\.safetensors))'
REQUIRED={'model.safetensors','config.json','policy_preprocessor.json','policy_postprocessor.json'}
CONTROLLER_KEY='verified_policy_artifact'


def file_digest(path):
    with path.open('rb') as data:
        return hashlib.file_digest(data,'sha256').hexdigest()


def token(value, pattern):
    return isinstance(value,str) and re.fullmatch(pattern,value) is not None


def reference(artifact_id):
    if not token(artifact_id,ARTIFACT_PATTERN):
        raise ValueError('训练产物编号无效。')
    return REFERENCE_PREFIX+artifact_id


def artifact_id(ref):
    if not isinstance(ref,str) or not ref.startswith(REFERENCE_PREFIX):
        return None
    key=ref[len(REFERENCE_PREFIX):]
    if not token(key,ARTIFACT_PATTERN):
        raise ValueError('训练产物引用格式无效。')
    return key


def public_evidence(manifest):
    return {key:manifest[key] for key in ('id','job_id','dataset_id','weights_sha256','receipt_sha256')}


def registry_root():
    path=data_path()/'verified_policy_artifacts'
    if path.is_symlink():
        raise ValueError('训练产物库路径已改变。')
    return path


def bounded_file(folder, filename):
    path=folder/filename
    if path.is_symlink() or not path.is_file() or path.resolve(strict=True).parent!=folder:
        raise ValueError('训练产物文件缺失或路径已改变。')
    return path


def bounded_folder(root,name):
    folder=root/name
    if folder.is_symlink() or not folder.is_dir() or folder.resolve(strict=True).parent!=root:
        raise ValueError('训练产物目录缺失或路径已改变。')
    return folder


def safe_hashes(hashes):
    if not isinstance(hashes,dict) or not REQUIRED.issubset(hashes) or len(hashes)>40:
        raise ValueError('训练产物缺少本地模型或处理器契约。')
    if any(not token(name,FILE_PATTERN) or not token(value,HASH_PATTERN) for name,value in hashes.items()):
        raise ValueError('训练产物文件清单无效。')
    return hashes


def verify_bundle(folder, manifest):
    hashes=safe_hashes(manifest['files'])
    if {item.name for item in folder.iterdir()}!={*hashes,'manifest.json','training-receipt.json'}:
        raise ValueError('训练产物文件清单已改变。')
    receipt=bounded_file(folder,'training-receipt.json')
    if file_digest(receipt)!=manifest['receipt_sha256']:
        raise ValueError('训练加载回执摘要不匹配。')
    for name,expected in hashes.items():
        if file_digest(bounded_file(folder,name))!=expected:
            raise ValueError('训练产物摘要不匹配。')
    return manifest


def artifact_manifest(key, *, verify_files=False):
    if not token(key,ARTIFACT_PATTERN):
        raise ValueError('训练产物编号无效。')
    folder=bounded_folder(registry_root(),key)
    path=bounded_file(folder,'manifest.json')
    if path.stat().st_size>64_000:
        raise ValueError('训练产物清单大小无效。')
    manifest=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(manifest,dict):
        raise ValueError('训练产物清单内容无效。')
    body={name:item for name,item in manifest.items() if name!='id'}
    if (manifest.get('id')!=key or 'policy-artifact-'+digest(body)[:24] !=key
            or body.get('schema')!='tieract-verified-policy-v1' or body.get('policy_type')!='smolvla'
            or body.get('robot')!='so101' or not token(body.get('weights_sha256'),HASH_PATTERN)
            or body.get('weights_sha256')!=body.get('files',{}).get('model.safetensors')
            or not token(body.get('receipt_sha256'),HASH_PATTERN)
            or not token(body.get('job_id'),r'job-[a-f0-9]{32}')
            or not token(body.get('dataset_id'),r'dataset-[a-f0-9]{24,32}')):
        raise ValueError('训练产物身份与冻结清单不匹配。')
    if verify_files:
        verify_bundle(folder,manifest)
    return folder,manifest


def register_completed_job(job_id):
    """Internal trainer handoff. The stored job and candidate folder are worker-owned."""
    if not token(job_id,r'job-[a-f0-9]{32}'):
        raise ValueError('训练作业编号无效。')
    job=Store().get('jobs',job_id)
    if (job.get('id')!=job_id or job.get('kind')!='local_policy_training' or job.get('status')!='completed'
            or job.get('contract')!='tieract-smolvla-worker-v1'
            or not token(job.get('dataset_id'),r'dataset-[a-f0-9]{24,32}')
            or not token(job.get('dataset_manifest_sha256'),HASH_PATTERN)
            or not token(job.get('receipt_sha256'),HASH_PATTERN)
            or type(job.get('checkpoint_step')) is not int or job['checkpoint_step']<1):
        raise ValueError('本地训练作业没有可登记的完整回执。')
    worker_root=bounded_folder(data_path(),'policy_training_jobs')
    run=bounded_folder(worker_root,job_id)
    source=bounded_folder(run,f"checkpoint-{job['checkpoint_step']}")
    receipt_file=bounded_file(source,'receipt.json')
    if file_digest(receipt_file)!=job['receipt_sha256']:
        raise ValueError('训练作业归档与实际回执摘要不匹配。')
    receipt=json.loads(receipt_file.read_text(encoding='utf-8'))
    if (receipt.get('dataset_id')!=job['dataset_id']
            or receipt.get('dataset_manifest_sha256')!=job['dataset_manifest_sha256']
            or receipt.get('step')!=job['checkpoint_step']
            or receipt.get('fixed_output_reload_max_abs')!=0.0
            or receipt.get('fixed_output_shape')!=[1,50,6]
            or receipt.get('before_weights')==receipt.get('after_weights')
            or not receipt.get('before_weights') or not receipt.get('after_weights')):
        raise ValueError('训练回执缺少参数更新、固定输入或重新加载证据。')
    hashes=safe_hashes({name:value for name,value in receipt.get('files_sha256',{}).items() if token(name,FILE_PATTERN)})
    config=json.loads(bounded_file(source,'config.json').read_text())
    state=config.get('input_features',{}).get('observation.state',{}).get('shape')
    action=config.get('output_features',{}).get('action',{}).get('shape')
    if config.get('type')!='smolvla' or state!=[6] or action!=[6]:
        raise ValueError('已登记产物目前只支持 SO-101 的 SmolVLA 策略。')
    payload={'schema':'tieract-verified-policy-v1','job_id':job_id,'dataset_id':job['dataset_id'],
             'dataset_manifest_sha256':job['dataset_manifest_sha256'],'receipt_sha256':job['receipt_sha256'],
             'policy_type':'smolvla','robot':'so101','weights_sha256':hashes['model.safetensors'],'files':hashes}
    key='policy-artifact-'+digest(payload)[:24]
    manifest={**payload,'id':key}
    root=registry_root()
    root.mkdir(mode=0o700,exist_ok=True)
    if (root/key).exists():
        return artifact_manifest(key,verify_files=True)[1]
    with tempfile.TemporaryDirectory(dir=root,prefix='.artifact-') as work:
        draft=Path(work)/'verified'
        draft.mkdir(mode=0o700)
        for name in hashes:
            shutil.copyfile(bounded_file(source,name),draft/name)
        shutil.copyfile(receipt_file,draft/'training-receipt.json')
        (draft/'manifest.json').write_text(json.dumps(manifest,sort_keys=True,ensure_ascii=False),encoding='utf-8')
        verify_bundle(draft,manifest)
        for record in draft.iterdir():
            with record.open('rb') as f:
                os.fsync(f.fileno())
            record.chmod(0o400)
        try:
            os.rename(draft,root/key)
        except OSError:
            if not (root/key).is_dir():
                raise
            return artifact_manifest(key,verify_files=True)[1]
        fd=os.open(root,os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    return manifest


def check_receipt(model,result):
    key=artifact_id(model)
    if key is None:
        return
    _,manifest=artifact_manifest(key)
    if (result.get('artifact_evidence')!=public_evidence(manifest)
            or result.get('model')!=model
            or (result.get('status') is not None and result['status']!='ready')):
        raise ValueError('策略服务实际加载的训练产物与冻结方法不匹配。')
