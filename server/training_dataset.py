"""Reopen authoritative native evidence and freeze a SmolVLA development dataset."""

import collections
import hashlib
import json
import math
import os
import re
import tempfile
from pathlib import Path

from .training_capture import CONTROL_HZ, REQUIRED_CAMERAS, atomic_json
from .vla_models import model_root

BUILDER_VERSION = 'tieract-so101-lerobot-v1'
RUN_PATTERN = re.compile(r'\d{8}T\d{6}-[a-f0-9]{10}')
EXPECTED_EVENTS = ('observation','policy_action','execution','observation_after')
DEV_ROLES = {'development','validation'}


def smolvla_base_path() -> Path:
    return model_root() / 'lerobot' / 'smolvla_base'


SMOLVLA_BASE = smolvla_base_path()
ROWS_PER_FILE = 10_000


def sha(path):
    with path.open('rb') as blob:
        return hashlib.file_digest(blob, 'sha256').hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()).hexdigest()


def safe_path(root, relative):
    try:
        target = (root / relative).resolve(strict=True)
    except (TypeError, OSError):
        raise ValueError('采集资产缺失。') from None
    if not target.is_relative_to(root) or not target.is_file():
        raise ValueError('采集资产路径超出本回合。')
    return target


def jsonl(path):
    with path.open(encoding='utf-8') as reader:
        for index, line in enumerate(reader):
            if index >= ROWS_PER_FILE or len(line)>4_000_000:
                raise ValueError('采集证据超出单文件界限。')
            record = json.loads(line)
            if not isinstance(record,dict):
                raise ValueError('采集证据须为对象。')
            yield record


def check_frame(run, obs, asset, expected, names):
    if (obs.get('robot')!='so101' or asset.get('robot')!='so101'
            or obs.get('generation') != asset.get('generation')
            or obs.get('time') != asset.get('time')
            or obs.get('backend',{}).get('engine_id') != 'mujoco'):
        raise ValueError('原生观测与资产索引不匹配。')
    if len(obs['actuators']) != 6 or [item['name'] for item in obs['actuators']] != names:
        raise ValueError('观测执行器数量或顺序不匹配。')
    first, second = obs['cameras'], asset['cameras']
    if len(first) != len(REQUIRED_CAMERAS) or len(second) != len(REQUIRED_CAMERAS):
        raise ValueError('原生相机缺帧。')
    for (model, index), name in zip(zip(first,second),REQUIRED_CAMERAS):
        keys = ('name','image_ref','image_sha256','time','width','height')
        if (any(model[k] != index[k] for k in keys) or model['name']!=name
                or model['time']!=obs['time'] or (model['width'],model['height'])!=(640,426)
                or model['image_ref'] != expected+name+'.jpg'):
            raise ValueError('原生相机缺帧或时间/引用契约不一致。')
        if sha(safe_path(run, model['image_ref'])) != model['image_sha256']:
            raise ValueError('相机资产摘要校验失败。')


def inspect_run(run):
    """Reject invalid episodes wholly so missing intervals are never squeezed out."""
    run = Path(run).resolve(strict=True)
    if not RUN_PATTERN.fullmatch(run.name):
        raise ValueError('采集运行编号不合法。')
    summary_path = safe_path(run,'summary.json')
    summary=json.loads(summary_path.read_text())
    if (summary.get('kind')!='collection' or summary.get('run_id')!=run.name
            or summary.get('status')!='collected' or type(summary.get('native_success')) is not bool
            or summary.get('backend',{}).get('engine_id')!='mujoco'
            or summary.get('robot')!='so101' or summary.get('task_id')!='reach_up'):
        raise ValueError('采集回合没有有效的原生结束记录。')
    identity=summary['settings']
    if identity.get('sample_hz') != CONTROL_HZ or identity.get('teacher')!='scripted-so101-motion-smoke':
        raise ValueError('采集的教师或固定时钟不匹配。')
    role=identity.get('data_role')
    if role not in DEV_ROLES:
        raise ValueError('最终测试数据不可回流。')
    artifacts=summary['artifacts']
    initial=artifacts['checkpoints']['initial']
    initial_file=safe_path(run,initial['path'])
    if sha(initial_file)!=initial['sha256']:
        raise ValueError('初始检查点摘要校验失败。')
    checkpoint=json.loads(initial_file.read_text())
    if checkpoint['seed']!=summary['seed'] or checkpoint['task_id']!=summary['task_id'] or checkpoint.get('model')!='so101':
        raise ValueError('初态种子、任务或本体不匹配。')
    group=digest({"initial": checkpoint['state'], "backend": summary['backend'],
                  "robot": summary['robot'], "scene": summary['scene_id']})
    trajectory=list(jsonl(safe_path(run,artifacts['trajectory'])))
    if (len(trajectory)!=artifacts['trajectory_frames'] or not trajectory
            or [frame['index'] for frame in trajectory]!=list(range(len(trajectory)))
            or any(not (a['time']<b['time']) for a,b in zip(trajectory,trajectory[1:]))):
        raise ValueError('物理轨迹帧缺失或顺序异常。')
    trajectory_times={frame['time'] for frame in trajectory}
    manifest={}
    for record in jsonl(safe_path(run,artifacts['observation_manifest'])):
        key=(record.get('step'),record.get('phase'))
        if key in manifest:
            raise ValueError('存在重复观测。')
        manifest[key]=record
    events=list(jsonl(safe_path(run,'events.jsonl')))
    if sum(e.get('event')=='finish' for e in events)!=1 or events[-1].get('event')!='finish':
        raise ValueError('采集归档未完整结束。')
    grouped=collections.defaultdict(list)
    for event in events:
        if isinstance(event.get('data',{}).get('round'),int):
            grouped[event['data']['round']].append((event['event'], event['data']))
    if list(grouped)!=list(range(1, len(grouped)+1)) or len(manifest)!=2*len(grouped) or len(manifest)!=artifacts['observation_count']:
        raise ValueError('控制采样轮次或观测数量不连续。')
    if not grouped or len(grouped)!=summary['metrics'].get('transitions'):
        raise ValueError('可审核转移数量不匹配。')
    frames=[]
    for step, rows in grouped.items():
        if tuple(e for e,_ in rows)!=EXPECTED_EVENTS:
            raise ValueError('每轮须恰有一帧前观测、动作、执行回执和一帧后观测。')
        before, sent, receipt, after = (v for _,v in rows)
        before, after = before['observation'], after['observation']
        names = sent['output']['joint_names']
        if not isinstance(names,list) or len(names)!=6 or len(set(names))!=6:
            raise ValueError('动作关节契约无效。')
        applied=receipt['execution']
        if (receipt.get('physics_confirmed') is not True or applied['control_steps']!=25
                or not math.isclose(applied['time_delta_s'],1/CONTROL_HZ,abs_tol=1e-8)
                or not math.isclose(after['time']-before['time'],1/CONTROL_HZ,abs_tol=1e-8)
                or before['generation']!=after['generation']
                or after['time'] not in trajectory_times
                or (frames and frames[-1]['after']['time']!=before['time'])):
            raise ValueError('未收到已执行的固定控制回执。')
        targets=applied['applied_targets']
        if (targets!=sent['output']['actions'] or len(targets)!=1
                or len(targets[0])!=6 or targets[0]!=[a['target'] for a in after['actuators']]
                or not all(math.isfinite(value) for value in targets[0])):
            raise ValueError('已生效的执行器目标与下发或原生观测不一致。')
        check_frame(run,before,manifest[step,'before'],f'observations/{step:06d}/',names)
        check_frame(run,after,manifest[step,'after'],f'observations/{step:06d}-after/',names)
        frames.append({'before':before,'after':after,'receipt':applied,'round':step})
    return {'run_id':run.name,'run_dir':str(run),'role':role,'group':group,'task':summary['task'],
            'project_id':identity['project_id'], 'draft_id':identity['draft_id'], 'draft_revision':identity['draft_revision'],
            'source_provenance':identity.get('source_provenance'),
            'seed':summary['seed'],'state_id':checkpoint['state_id'],'frames':frames,
            'native_success':summary['native_success'],'summary_sha256':sha(summary_path),
            'evidence_sha256':{k:sha(safe_path(run,k)) for k in ('events.jsonl','observations/manifest.jsonl','trajectory.jsonl')}}


def check_partitions(train, validation, project_id):
    if not train or not validation:
        raise ValueError('冻结数据集至少需要独立的训练和验证回合。')
    seen, ids = set(), set()
    for split, rows in (('train',train),('validation',validation)):
        for row in rows:
            if (row['project_id']!=project_id or row['role'] not in DEV_ROLES
                    or (split=='train' and row['role']!='development')):
                raise ValueError('训练数据来源项目或分区不匹配，禁止最终测试回流。')
            if row['group'] in seen or row['run_id'] in ids:
                raise ValueError('训练与验证存在同一初态或重复回合。')
            seen.add(row['group'])
            ids.add(row['run_id'])


def normalize(value, axis, gripper):
    lo,hi = axis['min'],axis['max']
    if axis['unit']!='rad' or not all(math.isfinite(x) for x in (value,lo,hi)) or hi<=lo:
        raise ValueError('归一化要求有有效的执行器弧度及区间。')
    unit = (value-lo)/(hi-lo)
    return 100*unit if gripper else 200*unit-100


def write_view(directory, split, rows, config):
    import numpy as np
    from PIL import Image
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    names=[axis['name'] for axis in rows[0]['frames'][0]['before']['actuators']]
    camera_keys=dict(zip(config.image_features,REQUIRED_CAMERAS,strict=True))
    features={key:{'dtype':'image','shape':(426,640,3),'names':['height','width','channels']} for key in camera_keys}
    features.update({key:{'dtype':'float32','shape':(6,),'names':names} for key in ('observation.state','action')})
    view=directory/split
    repo_id='tieract-local/so101-reach-'+split
    writer=LeRobotDataset.create(repo_id,fps=CONTROL_HZ,features=features,root=view,robot_type='so101',use_videos=False)
    try:
        for episode in rows:
            run=Path(episode['run_dir'])
            for record in episode['frames']:
                obs=record['before']
                axes=obs['actuators']
                if [a['name'] for a in axes]!=names:
                    raise ValueError('该版本的数据使用了不同的执行器顺序。')
                command=record['receipt']['applied_targets'][0]
                state=[normalize(a['position'],a,i==5) for i,a in enumerate(axes)]
                action=[normalize(command[i],a,i==5) for i,a in enumerate(axes)]
                if any(not -100.0001<=x<=100.0001 for x in action[:-1]) or not -0.0001<=action[-1]<=100.0001:
                    raise ValueError('已执行动作超出 SmolVLA 归一化范围。')
                by_name={cam['name']:cam for cam in obs['cameras']}
                data={'task':episode['task'],'observation.state':np.array(state,np.float32),'action':np.array(action,np.float32)}
                for key,name in camera_keys.items():
                    p=safe_path(run,by_name[name]['image_ref'])
                    if sha(p)!=by_name[name]['image_sha256']:
                        raise ValueError('采集相机文件在构建时变化。')
                    with Image.open(p) as image:
                        if image.format!='JPEG' or image.size!=(640,426):
                            raise ValueError('采集相机图像格式或尺寸不兼容。')
                        data[key]=np.asarray(image.convert('RGB'),dtype=np.uint8).copy()
                writer.add_frame(data)
            writer.save_episode()
    finally:
        writer.finalize()
    return view,repo_id


def read_batch(view, repo_id, config):
    import torch
    from lerobot.configs.default import DatasetConfig
    from lerobot.configs.train import TrainPipelineConfig
    from lerobot.datasets.factory import make_dataset

    cfg=TrainPipelineConfig(dataset=DatasetConfig(repo_id=repo_id,root=str(view)),policy=config,batch_size=2,num_workers=0)
    dataset=make_dataset(cfg)
    batch=next(iter(torch.utils.data.DataLoader(dataset,batch_size=2,num_workers=0,shuffle=False)))
    if (batch['action'].shape[-2:]!=(config.chunk_size,6) or batch['observation.state'].shape[-1]!=6
            or batch['action_is_pad'].shape!=batch['action'].shape[:-1]
            or not bool((~batch['action_is_pad']).any().item())
            or not all(bool(torch.isfinite(batch[k]).all().item()) for k in ('action','observation.state'))
            or any(batch[key].shape[-3:] != (3,426,640) for key in config.image_features)):
        raise ValueError('目标训练读取器的动作、观测或尾部 mask 契约不匹配。')
    return {'fps':dataset.fps,'frames':len(dataset),
            'tensor_shapes':{k:list(v.shape) for k,v in batch.items() if torch.is_tensor(v)},
            'padded_actions':batch['action_is_pad'].sum(dim=-1).tolist()}


def file_hashes(root):
    return {p.relative_to(root).as_posix():sha(p) for p in sorted(root.rglob('*')) if p.is_file() and p.name!='manifest.json'}


def validate_published(root, identity):
    manifest=json.loads(safe_path(root,'manifest.json').read_text())
    if manifest.get('identity')!=identity or manifest.get('files_sha256')!=file_hashes(root):
        raise ValueError('同一冻结标识下的资产摘要发生变化。')


def sync_published_tree(root):
    directories=[root]
    for path in root.rglob('*'):
        if path.is_dir():
            directories.append(path)
        elif path.is_file():
            with path.open('rb') as f:
                os.fsync(f.fileno())
    for directory in reversed(directories):
        fd=os.open(directory,os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def freeze(root, project_id, training_runs, validation_runs):
    """Write to a sibling staging directory and publish only after the loader succeeds."""
    import importlib.metadata
    from lerobot.policies.smolvla.configuration_smolvla import SmolVLAConfig

    root=Path(root).resolve(strict=True)
    train=[inspect_run(p) for p in training_runs]
    validation=[inspect_run(p) for p in validation_runs]
    check_partitions(train,validation,project_id)
    smolvla_base=smolvla_base_path()
    config=SmolVLAConfig.from_pretrained(smolvla_base)
    config.device='cpu'
    config.push_to_hub=False
    source_fields=('run_id','role','group','project_id','draft_id','draft_revision','source_provenance',
                   'seed','state_id','native_success','summary_sha256','evidence_sha256')
    sources={split:[{key:row[key] for key in source_fields} for row in rows]
             for split,rows in (('train',train),('validation',validation))}
    technical={
        'builder':BUILDER_VERSION,'base_model':'lerobot/smolvla_base',
        'purpose':'development-loader-smoke','teacher_quality':'task_success_not_verified',
        'base_config_sha256':sha(smolvla_base/'config.json'),
        'lerobot':importlib.metadata.version('lerobot'),'fps':CONTROL_HZ,
        'normalized_control':'SO-101 absolute arm [-100,100], gripper [0,100]',
        'camera_mapping':dict(zip(config.image_features,REQUIRED_CAMERAS,strict=True)),
    }
    identity=digest({'tech':technical,'sources':sources,'project_id':project_id})
    dst=root/('dataset-'+identity[:24])
    if dst.is_dir():
        validate_published(dst,identity)
        return dst
    with tempfile.TemporaryDirectory(prefix='.build-',dir=root) as staging:
        output=Path(staging)/'dataset'
        output.mkdir(mode=0o700)
        view,repo_id=write_view(output,'train',train,config)
        receipt=read_batch(view,repo_id,config)
        write_view(output,'validation',validation,config)
        manifest={
            'id':dst.name,'identity':identity,'project_id':project_id,'status':'loader_verified',
            'technical':technical,'sources':sources,
            'training_statistics':'train/meta/stats.json','final_test':'not_in_training_dataset',
            'loader_receipt':receipt,'files_sha256':file_hashes(output),
        }
        atomic_json(output/'manifest.json',manifest)
        sync_published_tree(output)
        try:
            os.rename(output,dst)
        except OSError:
            if not dst.is_dir():
                raise
            validate_published(dst,identity)
        fd=os.open(root,os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    return dst


def collected_source(root, project_id, collection_id, run_id):
    """Resolve source IDs against the requested project's completed collection."""
    root=Path(root).resolve(strict=True)
    if (not isinstance(collection_id,str) or not re.fullmatch(r'collection-[a-f0-9]{32}',collection_id)
            or not isinstance(run_id,str) or not RUN_PATTERN.fullmatch(run_id)):
        raise ValueError('采集批次或运行编号不合法。')
    collection=(root/collection_id).resolve(strict=True)
    if collection.parent!=root or collection.name!=collection_id:
        raise ValueError('采集批次不在本工作区。')
    report=json.loads(safe_path(collection,'collection.json').read_text())
    if (report.get('id')!=collection_id or report.get('project_id')!=project_id
            or report.get('status')!='completed'
            or not any(episode['run_id']==run_id for episode in report['episodes'])):
        raise ValueError('采集运行不属于本项目中的完整批次。')
    run=(collection/'runs'/run_id).resolve(strict=True)
    if run.parent!=collection/'runs' or run.name!=run_id:
        raise ValueError('采集运行不在已登记批次中。')
    return run


def freeze_registered(root, project_id, train_ids, validation_ids):
    """Accept (collection_id, run_id) references, never a caller's filesystem paths."""
    train=[collected_source(root,project_id,*source) for source in train_ids]
    val=[collected_source(root,project_id,*source) for source in validation_ids]
    return freeze(root,project_id,train,val)
