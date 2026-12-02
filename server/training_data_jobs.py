"""Simulation data operations scoped to saved Lab workspace drafts."""
import asyncio
from contextlib import suppress
import json
import os
from pathlib import Path
import re
import sys
import stat
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .lab_store import digest, now
from .resource_admission import guarded_command, ResourceAdmissionError
from .training_capture import ENVIRONMENT, REQUIRED_CAMERAS, TEACHER_TASK, CollectionRequest
from .training_dataset import SMOLVLA_BASE, smolvla_base_path, collected_source, inspect_run, jsonl, safe_path, sha
from .training_policy_jobs import KIND as SMOLVLA, TIMEOUT_SECONDS, frozen_dataset, verified_result


PREFIX = '/training-workspace'
PROJECT = PREFIX + '/projects/{project_id}'
OPEN = {'queued', 'waiting_resource', 'running', 'cancelling'}
TERMINAL = {'completed', 'failed', 'interrupted', 'cancelled', 'timed_out', 'cleanup_pending'}
COLLECTION = r'collection-[a-f0-9]{32}'
DATASET = r'dataset-[a-f0-9]{24}'
Seed = Annotated[int, Field(ge=0, lt=2**32)]


class Operation(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    expected_revision: int = Field(ge=1, le=2**53-1)


class CaptureInput(Operation):
    seeds: list[Seed] = Field(min_length=1, max_length=4)
    split: Literal['development', 'validation']
    steps_per_episode: int = Field(default=4, ge=1, le=100)

    @field_validator('seeds')
    @classmethod
    def distinct_seeds(cls, values):
        if len(set(values)) != len(values):
            raise ValueError('初态种子不能重复。')
        return values


class SourceRef(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    collection_id: str = Field(pattern='^'+COLLECTION+'$')
    run_id: str = Field(pattern=r'^\d{8}T\d{6}-[a-f0-9]{10}$')


class FreezeInput(Operation):
    train_sources: list[SourceRef] = Field(min_length=1, max_length=16)
    validation_sources: list[SourceRef] = Field(min_length=1, max_length=16)


class SmolVLAInput(Operation):
    dataset_manifest_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')


def read_object(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise HTTPException(404, '指定记录不存在。') from None
    except (OSError, ValueError, ResourceAdmissionError):
        raise HTTPException(409, '指定记录不可读。') from None
    if not isinstance(value, dict):
        raise HTTPException(409, '指定记录不可读。')
    return value


class TrainingDataJobs:
    def __init__(self, lab, project_drafts):
        self.lab = lab
        self.project_drafts = project_drafts
        self.root = lab.store.root / 'training-workspace' / 'simulation-data'
        self.tasks = {}
        self.processes = {}
        self.finalizing = set()

    @property
    def active(self):
        return any(not task.done() for task in self.tasks.values())

    def interpreter(self, kind):
        if kind == 'capture':
            return sys.executable
        if os.environ.get('TIERACT_WORKSPACE') == '1':
            app_root = os.environ.get('TIERACT_APP_ROOT')
            if not app_root:
                raise HTTPException(409, '工作区缺少已登记的运行目录。')
            path = Path(app_root) / '.venv-policy-v07' / 'bin/python'
        else:
            path = Path(os.environ.get('EMBODI_TRAINING_LEROBOT_PYTHON', ''))
        if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
            raise HTTPException(409, '没有配置独立 LeRobot 训练读取器解释器。')
        site_root = path.parent.parent / 'lib'
        if not any(site_root.glob('python*/site-packages/lerobot-*.dist-info')):
            raise HTTPException(409, '专用环境没有安装 LeRobot 训练读取器。')
        if not (smolvla_base_path() / 'config.json').is_file():
            raise HTTPException(409, '缺少 SmolVLA 基础配置的本地挂载。')
        return str(path)

    def runtime_available(self):
        if os.name != 'posix':
            raise HTTPException(409, '当前环境没有受监督的独立采集与训练运行器。')
        if os.environ.get('TIERACT_WORKSPACE') == '1':
            try:
                available = stat.S_ISSOCK(Path('/run/tieract-admission/native.sock').stat().st_mode)
            except OSError:
                available = False
            if os.environ.get('TIERACT_RESOURCE_ADMISSION') != '1' or not available:
                raise HTTPException(409, '工作区资源调度暂不可用。')
        elif os.environ.get('EMBODI_TRAINING_ISOLATED') != '1':
            raise HTTPException(409, '当前工作区没有注册受监督的独立采集与训练运行器。')
        if (self.root / 'cleanup-required').exists():
            raise HTTPException(409, '上一批独立执行器的停止清理尚未确认。')
        lease_path = self.root / 'execution.lock'
        if lease_path.is_file():
            import fcntl

            with lease_path.open('rb') as lease:
                try:
                    fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise HTTPException(409, '独立采集与冻结执行器仍持有租约。') from None

    def capabilities(self):
        result = {'backend': ENVIRONMENT, 'robot': 'so101', 'task_key': TEACHER_TASK,
                  'teacher': 'scripted-so101-motion-smoke', 'controls': {'max_episodes': 4, 'max_steps': 100},
                  'source_import': 'registered_collection_runs', 'purpose': 'development-loader-smoke'}
        for kind in ('capture', 'freeze', SMOLVLA):
            try:
                self.runtime_available()
                self.interpreter(kind)
                if kind == SMOLVLA and not (smolvla_base_path() / 'model.safetensors').is_file():
                    raise HTTPException(409, '缺少已验收的 SmolVLA 基础权重本地挂载。')
                result[kind] = {'ready': True}
            except HTTPException as exc:
                result[kind] = {'ready': False, 'reason': exc.detail}
        result[SMOLVLA]['scope'] = 'one-step'
        return result

    def registered(self, kind, key, project_id):
        pattern, file = (COLLECTION, 'collection.json') if kind == 'collection' else (DATASET, 'manifest.json')
        if re.fullmatch(pattern, key) is None:
            raise HTTPException(404, '指定记录不存在。')
        root = self.root.resolve()
        folder = (root / key).resolve()
        path = folder / file
        if folder.parent != root or folder.name != key or path.resolve().parent != folder:
            raise HTTPException(404, '指定记录不存在。')
        row = read_object(path)
        if row.get('id') != key or row.get('project_id') != project_id:
            raise HTTPException(404, '指定记录不存在。')
        return {**row, 'manifest_sha256':sha(path)} if kind == 'dataset' else row

    def get_job(self, store, job_id):
        try:
            return self.refresh(store, store.get('jobs', job_id))
        except FileNotFoundError:
            raise HTTPException(404, '训练数据作业不存在。') from None

    def update(self, store, row, **change):
        value = {**row, **change, 'updated_at': now()}
        if row['kind'] == SMOLVLA and value['status'] != row['status']:
            value['events'] = [*row['events'], {'status':value['status'], 'at':value['updated_at']}]
        store.put('jobs', value, row['id'])
        return value

    def receipt_path(self, job_id):
        return self.root / 'operation-receipts' / job_id / 'receipt.json'

    def saved_receipt(self, row, *, successful_exit=False):
        path = self.receipt_path(row['id'])
        if not path.is_file():
            return None
        try:
            value = read_object(path)
            if (value.get('job_id') != row['id'] or value.get('submission_hash') != row['submission_hash']
                    or value.get('status') not in TERMINAL):
                return None
            if value['status'] == 'completed':
                if row['kind'] == SMOLVLA:
                    if successful_exit:
                        return {k: value[k] for k in ('job_id','submission_hash','status','checkpoint_step','receipt_sha256')}
                    return None
                key = 'collection_id' if row['kind'] == 'capture' else 'dataset_id'
                kind = 'collection' if key == 'collection_id' else 'dataset'
                self.registered(kind, value[key], row['project_id'])
            return {k: v for k,v in value.items() if k in ('status','collection_id','dataset_id','error')}
        except (HTTPException, KeyError, TypeError):
            return None

    def refresh(self, store, row):
        if row.get('status') in (*OPEN, 'interrupted') and row['id'] not in self.tasks:
            if result := self.saved_receipt(row):
                return self.update(store, row, **result)
            if row['status'] in OPEN:
                return self.update(store, row, status='interrupted', error='服务重启后未找到已保存的执行回执。')
        return row

    def resume_verification(self, store, row):
        key = row['id']
        if row.get('status') == 'verifying' and key not in self.tasks:
            self.finalizing.add(key)
            self.tasks[key] = asyncio.create_task(self.finish_training(store,row))

    async def finish_training(self, store, row):
        key = row['id']
        try:
            result = await asyncio.to_thread(verified_result, self.lab.store, self.root, row, row['worker_evidence'])
            self.update(store,row,status='completed',**result)
        except (KeyError, OSError, ValueError, TypeError):
            self.update(store,row,status='failed',error='训练器完成退出，产物或数据集复核未通过。')
        finally:
            self.finalizing.discard(key)
            self.tasks.pop(key,None)

    def training_inputs(self, store, project_id, settings, body):
        dataset_id = settings.get('dataset_id')
        seed = settings.get('seed',319)
        if settings.get('algorithm') != 'smolvla' or not isinstance(dataset_id,str) or type(seed) is not int or not 0 <= seed < 2**32:
            raise HTTPException(409, '请先保存 SmolVLA 算法、冻结数据集与有效的训练种子。')
        jobs = (self.refresh(store,row) for row in store.list('jobs') if row.get('kind') == 'freeze')
        if not any(row['status'] == 'completed' and row.get('dataset_id') == dataset_id for row in jobs):
            raise HTTPException(404, '当前项目内的冻结数据集不存在。')
        inputs = {'project_id':project_id,'dataset_id':dataset_id,'dataset_manifest_sha256':body.dataset_manifest_sha256,
                  'seed':seed}
        try:
            frozen_dataset(self.root,inputs)
        except (OSError, ValueError):
            raise HTTPException(409, '冻结数据集身份或版本已变化，请重新读取。') from None
        return inputs

    async def submit(self, kind, project_id, draft_id, body):
        async with self.lab.lock:
            _, store = self.project_drafts(project_id)
            try:
                draft = store.get('drafts', draft_id)
            except FileNotFoundError:
                raise HTTPException(404, '工作区草稿不存在。') from None
            draft_kind = 'training' if kind == SMOLVLA else 'collection'
            if draft.get('kind') != draft_kind or draft.get('project_id') != project_id:
                raise HTTPException(409, '此操作与当前项目的草稿类型不一致。')
            if draft.get('revision') != body.expected_revision:
                raise HTTPException(409, '工作区草稿版本已变化，请重新读取后再执行。')
            settings = draft['settings']
            if kind == 'capture':
                task = settings.get('task_id') or settings.get('task_key')
                if settings.get('backend') != ENVIRONMENT or task != TEACHER_TASK:
                    raise HTTPException(409, '当前脚本教师仅适用 MuJoCo / SO-101 的 tabletop/reach_up。')
                if settings.get('split') != body.split or settings.get('episode_count') != len(body.seeds):
                    raise HTTPException(409, '采集用途或回合数与已保存草稿不同，请先保存草稿。')
                source = draft.get('source')
                if source and (source.get('task_key') != task or source.get('split_role') != body.split):
                    raise HTTPException(409, '补采的任务和分区必须沿用原评测的冻结来源。')
                inputs = {'backend': ENVIRONMENT, 'task_id': TEACHER_TASK, 'split': body.split,
                          'seeds': body.seeds, 'steps_per_episode': body.steps_per_episode}
                if source:
                    inputs['source_provenance'] = source
            elif kind == SMOLVLA:
                inputs = self.training_inputs(store,project_id,settings,body)
            else:
                inputs = {key: [(ref.collection_id,ref.run_id) for ref in getattr(body,key)]
                          for key in ('train_sources','validation_sources')}
                all_sources = inputs['train_sources'] + inputs['validation_sources']
                if len(set(all_sources)) != len(all_sources):
                    raise HTTPException(409, '训练和验证不能选中同一登记回合。')
                for collection_id, run_id in all_sources:
                    try:
                        collected_source(self.root, project_id, collection_id, run_id)
                    except (ValueError, OSError):
                        raise HTTPException(409, '采集来源未登记为当前项目的完整回合。') from None
            submitted = digest({'kind': kind, 'draft': draft, 'input': inputs})
            retryable_statuses = {'failed', 'cancelled', 'timed_out', 'interrupted', 'cleanup_pending'}
            for row in store.list('jobs'):
                if row.get('submission_hash') == submitted:
                    current = self.refresh(store, row)
                    if current.get('status') in retryable_statuses:
                        continue
                    self.resume_verification(store, current)
                    return self.refresh(store, current)
            self.runtime_available()
            interpreter = self.interpreter(kind)
            if kind == SMOLVLA and not (smolvla_base_path() / 'model.safetensors').is_file():
                raise HTTPException(409, '缺少已验收的 SmolVLA 基础权重本地挂载。')
            try:
                self.lab.idle()
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from None
            if self.active:
                raise HTTPException(409, '已有独立数据作业持有运行器。')
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            stamp = now()
            row = store.create_record('jobs', {'project_id':project_id, 'draft_id':draft_id,
                'draft_revision':body.expected_revision, 'kind':kind, 'status':'queued', 'input':inputs,
                'submission_hash':submitted, 'created_at':stamp, 'updated_at':stamp,
                **({'name':draft['name'], 'dataset_id':inputs['dataset_id'],
                    'dataset_manifest_sha256':inputs['dataset_manifest_sha256'],
                    'events':[{'status':'queued','at':stamp}]} if kind == SMOLVLA else {})})
            if kind == 'capture':
                collection_id = 'collection-' + uuid4().hex
                row = self.update(store,row,collection_id=collection_id)
                inputs = {**inputs,'collection_id':collection_id,'draft_id':draft_id,'revision':str(body.expected_revision)}
                CollectionRequest(project_id=project_id,**inputs).validate()
            self.tasks[row['id']] = asyncio.create_task(self.execute(store,row,interpreter,{**inputs,'project_id':project_id}))
            return row

    async def execute(self, store, row, interpreter, inputs):
        key = row['id']
        child = None
        timeout = TIMEOUT_SECONDS if row['kind'] == SMOLVLA else 180
        try:
            row = store.get('jobs',key)
            if row['status'] == 'cancelling':
                self.update(store,row,status='cancelled')
                return
            row = self.update(store,row,status='waiting_resource' if os.environ.get('TIERACT_WORKSPACE') == '1' else 'running')
            receipt = self.receipt_path(key)
            receipt.parent.mkdir(mode=0o700, parents=True, exist_ok=False)
            payload = {'root':str(self.root),'job_id':key,'receipt':str(receipt),'input':inputs,
                       'submission_hash':row['submission_hash'],'kind':row['kind']}
            from .simulation import ROOT
            env = {**os.environ,'PYTHONPATH':str(ROOT),'PYTHONDONTWRITEBYTECODE':'1',
                   'HF_HUB_OFFLINE':'1','HF_DATASETS_OFFLINE':'1','TOKENIZERS_PARALLELISM':'false'}
            command = guarded_command([interpreter, '-B', '-m', 'server.training_execution_cli'])
            with (receipt.parent / 'worker.log').open('xb') as log:
                child = await asyncio.create_subprocess_exec(
                    *command, stdin=asyncio.subprocess.PIPE, stdout=log, stderr=log, cwd=ROOT, env=env,
                )
                self.processes[key] = child
                if store.get('jobs',key)['status'] == 'cancelling':
                    with suppress(ProcessLookupError):
                        child.terminate()
                processing = asyncio.create_task(child.communicate(json.dumps(payload).encode()))
                try:
                    async with asyncio.timeout(timeout):
                        while not processing.done():
                            await asyncio.wait((processing,), timeout=.25)
                            row = store.get('jobs', key)
                            if row['status'] == 'waiting_resource' and (receipt.parent / 'started.json').is_file():
                                self.update(store, row, status='running')
                        processing.result()
                finally:
                    if not processing.done():
                        processing.cancel()
                        with suppress(asyncio.CancelledError):
                            await processing
            row = store.get('jobs',key)
            result = self.saved_receipt(row,successful_exit=child.returncode==0)
            if row['kind'] == SMOLVLA:
                async with self.lab.lock:
                    row = store.get('jobs',key)
                    if row['status'] == 'cancelling':
                        self.update(store,row,status='cancelled')
                        return
                    if result is not None and result['status'] == 'completed':
                        row = self.update(store,row,status='verifying',worker_evidence=result)
                        self.finalizing.add(key)
                if row['status'] == 'verifying':
                    await self.finish_training(store,row)
                    return
            if result is None:
                if row['status'] == 'cancelling':
                    result = {'status': 'cancelled'}
                elif child.returncode == 75:
                    result = {'status': 'failed', 'error': '工作区资源未获调度许可，本次作业尚未执行。'}
                else:
                    result = {'status':'failed','error':'隔离运行器已退出，未留下可验证回执。'}
            self.update(store,row,**result)
        except TimeoutError:
            await self.stop(child)
            row = store.get('jobs',key)
            self.update(store,row,status='timed_out',error=f'独立运行器达到 {timeout} 秒上限。')
        except asyncio.CancelledError:
            await self.stop(child)
            row = store.get('jobs',key)
            self.update(store,row,status='interrupted',error='服务结束，独立运行器已停止。')
            raise
        except (OSError, ValueError, ResourceAdmissionError):
            await self.stop(child)
            self.update(store,store.get('jobs',key),status='failed',error='无法启动受控的独立训练数据运行器。')
        finally:
            self.processes.pop(key,None)
            self.tasks.pop(key,None)

    @staticmethod
    async def stop(child):
        if child is None or child.returncode is not None:
            return
        with suppress(ProcessLookupError):
            child.terminate()
        try:
            await asyncio.wait_for(child.wait(),12)
        except TimeoutError:
            with suppress(ProcessLookupError):
                child.kill()
            await child.wait()

    async def cancel(self, store, job_id):
        async with self.lab.lock:
            row = self.get_job(store,job_id)
            if row['status'] not in ('running','queued','waiting_resource'):
                return row
            row = self.update(store,row,status='cancelling',cancel_requested_at=now())
            child = self.processes.get(job_id)
            if child is not None and child.returncode is None:
                with suppress(ProcessLookupError):
                    child.terminate()
            return row

    async def close(self):
        tasks = list(self.tasks.items())
        for key, task in tasks:
            if key not in self.finalizing:
                task.cancel()
        if tasks:
            await asyncio.gather(*(task for _,task in tasks), return_exceptions=True)


def mount_training_data_jobs(routes, lab, project_drafts):
    operations = TrainingDataJobs(lab,project_drafts)

    @routes.get(PREFIX + '/capture-capabilities')
    async def capabilities(request: Request):
        lab.authorize(request)
        return operations.capabilities()

    @routes.post(PROJECT + '/drafts/{draft_id}/capture', status_code=202)
    async def start_capture(project_id: str, draft_id: str, body: CaptureInput, request: Request):
        lab.authorize(request)
        return await operations.submit('capture', project_id,draft_id,body)

    @routes.post(PROJECT + '/drafts/{draft_id}/freeze', status_code=202)
    async def start_freeze(project_id: str, draft_id: str, body: FreezeInput, request: Request):
        lab.authorize(request)
        return await operations.submit('freeze', project_id,draft_id,body)

    @routes.post(PROJECT + '/drafts/{draft_id}/train-smolvla', status_code=202)
    async def start_smolvla(project_id: str, draft_id: str, body: SmolVLAInput, request: Request):
        lab.authorize(request)
        return await operations.submit(SMOLVLA,project_id,draft_id,body)

    @routes.get(PROJECT + '/jobs')
    async def list_jobs(project_id: str, request: Request):
        lab.authorize(request)
        _, store = project_drafts(project_id)
        rows = [operations.refresh(store,row) for row in store.list('jobs')
                if row.get('kind') in ('capture','freeze',SMOLVLA)]
        for row in rows:
            operations.resume_verification(store,row)
        return rows

    @routes.get(PROJECT + '/jobs/{job_id}')
    async def get_job(project_id: str, job_id: str, request: Request):
        lab.authorize(request)
        _, store = project_drafts(project_id)
        row = operations.get_job(store,job_id)
        operations.resume_verification(store,row)
        return row

    @routes.post(PROJECT + '/jobs/{job_id}/cancel')
    async def cancel_job(project_id: str, job_id: str, request: Request):
        lab.authorize(request)
        _, store = project_drafts(project_id)
        return await operations.cancel(store,job_id)

    @routes.get(PROJECT + '/collections')
    async def list_collections(project_id: str, request: Request):
        lab.authorize(request)
        _, store = project_drafts(project_id)
        result = []
        for job in store.list('jobs'):
            if job.get('collection_id'):
                with suppress(HTTPException):
                    result.append(operations.registered('collection',job['collection_id'],project_id))
        return result

    @routes.get(PROJECT + '/collections/{collection_id}')
    async def get_collection(project_id: str, collection_id: str, request: Request):
        lab.authorize(request)
        project_drafts(project_id)
        return operations.registered('collection',collection_id,project_id)

    def source(project_id, collection_id, run_id):
        project_drafts(project_id)
        try:
            return collected_source(operations.root,project_id,collection_id,run_id)
        except (OSError, ValueError, ResourceAdmissionError):
            raise HTTPException(404, '此回合不属于当前项目的完整采集批次。') from None

    @routes.get(PROJECT + '/collections/{collection_id}/runs/{run_id}')
    async def get_run(project_id: str, collection_id: str, run_id: str, request: Request):
        lab.authorize(request)
        path = source(project_id,collection_id,run_id)
        try:
            row = await asyncio.to_thread(inspect_run,path)
        except (OSError, ValueError, KeyError):
            raise HTTPException(409, '采集回合未通过资产和执行回执校验。') from None
        base = f'/api/lab{PREFIX}/projects/{project_id}/collections/{collection_id}/runs/{run_id}/frames'
        return {**{k: row[k] for k in ('run_id','seed','task','state_id','native_success')},
                'split':row['role'],'transitions':len(row['frames']),
                'pairs':[{'round': frame['round'], 'before_time':frame['before']['time'], 'after_time':frame['after']['time'],
                          'control_steps':frame['receipt']['control_steps'],
                          'views':[{'name': name,'url':f"{base}/{frame['round']}/{name}"} for name in REQUIRED_CAMERAS]}
                         for frame in row['frames']]}

    @routes.get(PROJECT + '/collections/{collection_id}/runs/{run_id}/frames/{step}/{camera}')
    async def get_frame(project_id: str, collection_id: str, run_id: str, step: int,
                        camera: Literal['front','side','wrist'], request: Request):
        lab.authorize(request)
        path = source(project_id, collection_id, run_id)
        if not 1 <= step <= 100:
            raise HTTPException(404, '采集画面不存在。')
        try:
            summary = read_object(path/'summary.json')
            manifest = safe_path(path,summary['artifacts']['observation_manifest'])
            observation = next(r for r in jsonl(manifest) if r.get('step')==step and r.get('phase')=='before')
            entry = next(r for r in observation['cameras'] if r.get('name')==camera)
            ref = f'observations/{step:06d}/{camera}.jpg'
            if ref != entry['image_ref']:
                raise ValueError('采集画面引用不匹配。')
            image = safe_path(path,ref)
            if sha(image) != entry['image_sha256']:
                raise ValueError('采集画面摘要不匹配。')
        except (OSError, StopIteration, ValueError, KeyError):
            raise HTTPException(404, '采集画面不存在或未通过摘要校验。') from None
        return FileResponse(image, media_type='image/jpeg')

    @routes.get(PROJECT + '/datasets')
    async def list_datasets(project_id: str, request: Request):
        lab.authorize(request)
        _, store = project_drafts(project_id)
        rows = (operations.refresh(store,row) for row in store.list('jobs') if row.get('kind')=='freeze')
        result = {}
        for job in rows:
            if job['status']=='completed' and job.get('dataset_id') and job['dataset_id'] not in result:
                with suppress(HTTPException):
                    result[job['dataset_id']]=operations.registered('dataset',job['dataset_id'],project_id)
        return list(result.values())

    @routes.get(PROJECT + '/datasets/{dataset_id}')
    async def get_dataset(project_id: str, dataset_id: str, request: Request):
        lab.authorize(request)
        _, store = project_drafts(project_id)
        jobs = (operations.refresh(store,row) for row in store.list('jobs') if row.get('kind')=='freeze')
        if not any(job['status']=='completed' and job.get('dataset_id')==dataset_id for job in jobs):
            raise HTTPException(404, '冻结数据集不存在。')
        return operations.registered('dataset',dataset_id,project_id)

    return operations
