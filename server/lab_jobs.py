"""One lab job owner per private backend, restart-safe evidence, explicit cancellation."""
import asyncio
from collections import deque
from copy import deepcopy
import json
from threading import Event
import time
import math
from uuid import uuid4
from .lab_store import Store, now, digest
from .lab_training import train, TrainSpec
from .lab_evaluation import WallClockLimitReached, aggregate, task_aggregates, plan_methods


ACTIVE={'queued','loading','waiting_resource','running','cancelling','submitting','unconfirmed'}
MAX_PENDING=32
PROGRESS_SAVE_INTERVAL_S=5.

def evaluation_display_name(plan):
    explicit = plan.get('display_name')
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()[:80]
    methods = plan.get('methods') or {}
    names = [
        (method.get('recipe') or {}).get('name') or method.get('name')
        for method in methods.values() if isinstance(method, dict)
    ]
    names = [name for name in names if isinstance(name, str) and name.strip()]
    if not names and isinstance(plan.get('method'), dict):
        name = (plan['method'].get('recipe') or {}).get('name') or plan['method'].get('name')
        if isinstance(name, str) and name.strip():
            names.append(name)
    if not names:
        return '任务测评'
    suffix = f' 等 {len(names)} 种方法' if len(names)>1 else ' · 测评'
    return names[0].strip()[:80-len(suffix)] + suffix


def _archived_cost(run_id):
    from .runlog import run_folder
    try:
        with (run_folder(run_id)/'summary.json').open(encoding='utf-8') as saved:
            summary=json.load(saved)
    except (OSError,ValueError):
        return
    if isinstance(summary,dict) and summary.get('run_id')==run_id and isinstance(summary.get('cost'),dict):
        return summary['cost']


class LabJobs:
    def __init__(self,store=None):
        self.store=store or Store(); self.task=None; self.current=None; self.pending=deque()
        self.cancelled=Event(); self.cleanup_error=None; self.secrets=[]; self._job_secrets={}
        self.closing=False
        self.attempt_task=None; self.completed_attempt_at_stop=None
        self._save_lock=None

    def _get_save_lock(self):
        if self._save_lock is None:
            self._save_lock = asyncio.Lock()
        return self._save_lock

    def _register_job_secrets(self, job_id, secrets):
        values = [s for s in secrets if isinstance(s, str) and s]
        if values:
            self._job_secrets[job_id] = list(dict.fromkeys(values))
        self._rebuild_secrets()

    def _release_job_secrets(self, job_id):
        self._job_secrets.pop(job_id, None)
        self._rebuild_secrets()

    def _rebuild_secrets(self):
        live_ids = set()
        if self.current and self.current.get('id') and self.current.get('status') in ACTIVE:
            live_ids.add(self.current['id'])
        for entry in self.pending:
            jid = (entry.get('job') or {}).get('id')
            if jid:
                live_ids.add(jid)
        for stale in list(self._job_secrets):
            if stale not in live_ids:
                self._job_secrets.pop(stale, None)
        merged = []
        for jid in live_ids:
            merged.extend(self._job_secrets.get(jid, ()))
        self.secrets = list(dict.fromkeys(merged))

    def recover(self):
        rows = self.store.list('jobs')
        for row in rows:
            if row.get('status') in ACTIVE:
                stamp=now()
                row.update(status='interrupted',ended_at=stamp,updated_at=stamp,queue_position=None,
                           error='后端重启；已有结果保留，续测需显式发起。')
                for item in row.get('attempts',[]):
                    if item['status'] in ACTIVE:
                        item.update(status='interrupted',success=None,evaluation_valid=False,error='执行期间后端重启。')
                        item.pop('resource_wait',None)
                        if item.get('phase')=='resource_wait': item.pop('phase')
                if 'attempts' in row:
                    row['aggregate']=aggregate(row['attempts'])
                    row['tasks']=task_aggregates([item for item in row['attempts'] if 'key' in item])
                self.store.put('jobs',row,row['id'])
        pending_merges = [row for row in rows if row.get('retest_merge_status') == 'pending']
        for row in sorted(pending_merges, key=lambda item: (item.get('ended_at') or '', item['id'])):
            self._finish_retest(row)

    def has_active_retest(self, source_id):
        jobs = [self.current, *(entry['job'] for entry in self.pending)]
        return any(job and job.get('status') in ACTIVE and job.get('retest_origin_job_id') == source_id
                   for job in jobs)

    def _confirm_retest_origin(self, retest):
        source = self.store.get('jobs', retest['retest_origin_job_id'])
        if (source.get('kind') != 'evaluation' or source.get('status') in ACTIVE
                or source.get('plan_hash') != retest.get('retest_origin_plan_hash')):
            raise ValueError('原测评状态或冻结计划已变化，请刷新后重测。')

    def _finish_retest(self, job):
        if not job.get('retest_origin_job_id') or job.get('status') in ACTIVE:
            return
        from .lab_retest import reconcile_retest
        try:
            # Persist the child first and merge only sanitized, durable output.
            stored = self.store.get('jobs', job['id'])
            receipt = reconcile_retest(self.store, stored, ACTIVE)
            job.pop('retest_merge_message', None)
            job.update(receipt)
            self.save(job)
        except OSError:
            # A later process recovery can safely retry the idempotent merge.
            return

    def _save_terminal(self, job):
        self.save(job)
        self._finish_retest(job)

    async def _finish_retest_async(self, job):
        if not job.get('retest_origin_job_id') or job.get('status') in ACTIVE:
            return
        from .lab_retest import reconcile_retest
        try:
            stored = await asyncio.to_thread(self.store.get, 'jobs', job['id'])
            receipt = await asyncio.to_thread(reconcile_retest, self.store, stored, ACTIVE)
            job.pop('retest_merge_message', None)
            job.update(receipt)
            await self._save_async(job)
        except OSError:
            return

    async def _save_terminal_async(self, job):
        await self._save_async(job)
        await self._finish_retest_async(job)

    def idle(self):
        self.can_submit()
        if self.active() or self.pending:
            raise ValueError('实验室已有运行或排队中的作业；新评测可以排队，其他操作须等待现有作业结束。')

    def active(self):
        return bool(self.task and not self.task.done())

    def can_submit(self):
        if self.cleanup_error: raise ValueError('上次资源清理未确认：'+self.cleanup_error)
        if self.closing: raise ValueError('实验室正在关闭，未接收新作业。')

    def _prepare_save(self, job=None):
        job=self.current if job is None else job
        job['updated_at']=now()
        if 'attempts' in job:
            job['aggregate']=aggregate(job['attempts'])
            job['tasks']=task_aggregates(job['attempts'])
        from .artifacts import is_secret_key
        active_secrets = tuple(dict.fromkeys([*self.secrets, *self._job_secrets.get(job.get('id'), ())]))
        def clean(value):
            if isinstance(value,dict): return {k:clean(v) for k,v in value.items() if not is_secret_key(k)}
            if isinstance(value,list): return [clean(v) for v in value]
            if isinstance(value,float) and not math.isfinite(value): return None
            if isinstance(value,str) and active_secrets:
                for secret in active_secrets:
                    if secret: value=value.replace(secret,'[已隐藏密钥]')
            return value
        return job['id'], clean(job)

    def save(self, job=None):
        job_id, cleaned = self._prepare_save(job)
        self.store.put('jobs', cleaned, job_id)

    async def _save_async(self, job=None):
        async with self._get_save_lock():
            job_id, cleaned = self._prepare_save(job)
            await asyncio.to_thread(self.store.put, 'jobs', cleaned, job_id)

    def _renumber(self):
        for position,entry in enumerate(self.pending,1):
            entry['job']['queue_position']=position
            self.save(entry['job'])

    def _activate(self,job,operation):
        self.current=job; self.cancelled=Event()
        self.attempt_task=None; self.completed_attempt_at_stop=None
        job.update(status='running',queue_position=None)
        self._rebuild_secrets()
        self.save(job)
        async def owned():
            try:
                await operation()
                if job['status'] in ACTIVE:
                    job['status']='cancelled' if self.cancelled.is_set() else 'completed'
            except (asyncio.CancelledError,InterruptedError):
                job.update(status='cancelled',error='作业已停止；已有证据保留。')
            except Exception as exc:
                job.update(status='failed',error=str(exc))
            finally:
                job['ended_at']=now()
                await self._save_terminal_async(job)
                self._release_job_secrets(job['id'])
                if not self.closing:
                    self._promote()
        self.task=asyncio.create_task(owned())
        return deepcopy(job)

    def _promote(self):
        if not self.pending: return None
        if self.cleanup_error:
            while self.pending:
                job=self.pending.popleft()['job']
                job.update(status='failed',success=None,error='前序资源没有完成清理，后续排队作业未启动。',
                           ended_at=now(),queue_position=None)
                self._save_terminal(job)
                self._release_job_secrets(job['id'])
            return None
        entry=self.pending.popleft(); self._renumber()
        return self._activate(entry['job'],entry['operation'])

    def launch(self,kind,spec,operation,*,allow_queue=False,job_secrets=(),**extra):
        self.can_submit()
        if self.active() and not allow_queue: self.idle()
        job={'id':'job-'+uuid4().hex,'kind':kind,'status':'queued','created_at':now(),
             'spec':deepcopy(spec),**extra}
        if job_secrets:
            self._job_secrets[job['id']] = list(dict.fromkeys(s for s in job_secrets if isinstance(s, str) and s))
        if self.active() or self.pending:
            if len(self.pending)>=MAX_PENDING:
                self._job_secrets.pop(job['id'], None)
                raise ValueError('当前工作区排队作业已满，请等待或停止已有作业。')
            job['queue_position']=len(self.pending)+1
            self.pending.append({'job':job,'operation':operation})
            self._rebuild_secrets()
            self.save(job)
            return deepcopy(job)
        return self._activate(job,operation)

    async def stop(self,key):
        if self.current and self.current['id']==key and self.active():
            job=self.current
            if job.get('status') not in ACTIVE:
                await asyncio.shield(self.task)
                return await asyncio.to_thread(self.store.get, 'jobs', key)
            if not self.cancelled.is_set() and self.attempt_task is not None and self.attempt_task.done():
                # Keep a terminal result produced before the stop request, even
                # when the owner has not yet processed the completed task.
                self.completed_attempt_at_stop=self.attempt_task
            self.cancelled.set()
            async with self._get_save_lock():
                if job.get('status') in ACTIVE:
                    job['status']='cancelling'
                    job_id, cleaned = self._prepare_save(job)
                    await asyncio.to_thread(self.store.put, 'jobs', cleaned, job_id)
            # Operation owns its cleanup. Never cancel an in-flight native load and lose its PID.
            await asyncio.shield(self.task)
            return await asyncio.to_thread(self.store.get, 'jobs', key)
        for index,entry in enumerate(self.pending):
            if entry['job']['id']!=key: continue
            job=self.pending[index]['job']; del self.pending[index]
            job.update(status='cancelled',success=None,error='排队作业已取消；未启动仿真。',
                       ended_at=now(),queue_position=None)
            await self._save_terminal_async(job)
            self._release_job_secrets(job['id'])
            self._renumber()
            return await asyncio.to_thread(self.store.get, 'jobs', key)
        raise ValueError('该作业不在本进程运行；已结束记录不能重新停止。')

    async def close(self):
        self.closing=True
        if self.current and self.active(): await self.stop(self.current['id'])
        while self.pending:
            job=self.pending.popleft()['job']
            job.update(status='interrupted',success=None,error='后端关闭；排队作业未启动。',
                       ended_at=now(),queue_position=None)
            await self._save_terminal_async(job)
            self._release_job_secrets(job['id'])
        self._job_secrets.clear()
        self.secrets = []

    def training(self,spec):
        spec=TrainSpec.model_validate(spec); dataset=self.store.get('datasets',spec.dataset_id)['data']
        if spec.selection_kind and spec.selection_kind!=dataset['selection_kind']: raise ValueError('训练对象与数据集选择对象不一致。')
        if spec.task_keys:
            known={s['context']['backend']+'/'+s['context']['robot']+'/'+s['context']['task_id'] for s in dataset['samples']}
            if len(set(spec.task_keys))!=len(spec.task_keys) or not set(spec.task_keys)<=known: raise ValueError('训练任务不属于数据集。')
            dataset={**deepcopy(dataset),'samples':[s for s in dataset['samples'] if s['context']['backend']+'/'+s['context']['robot']+'/'+s['context']['task_id'] in spec.task_keys]}
        if spec.method_id:
            from .artifacts import verify_method
            verify_method(spec.method_id)
        # Training is still the existing estimator; filtering precedes episode split.
        async def operation():
            policy=await asyncio.to_thread(train,dataset,spec.model_dump(),self.cancelled.is_set)
            if self.cancelled.is_set(): raise InterruptedError()
            key=self.store.put('policies',{'created_at':now(),'policy':policy})
            self.current['policy_id']=key; self.current['metrics']=policy['metrics']
        return self.launch('training',spec.model_dump(),operation)

    def benchmark(self,plan,executor_factory,verify_method,secrets=(),*,resume_job=None,resume_environment=None,
                  display_name=None,retest=None):
        self.can_submit()
        job_secret_list = list(dict.fromkeys(s for s in secrets if isinstance(s, str) and s))
        if retest is not None:
            self._confirm_retest_origin(retest)
        methods=plan_methods(plan)
        for mid,method in methods.items():
            if digest(verify_method(mid))!=digest(method): raise ValueError('方法与冻结计划不一致，请重新创建计划。')
        resumed=None
        if resume_job is not None:
            from .lab_resume import prepare_resume
            stored=self.store.get('jobs',resume_job['id'])
            if digest(stored)!=digest(resume_job):
                raise ValueError('测评状态已变化，请刷新后再续测。')
            if self.has_active_retest(stored['id']):
                raise ValueError('原测评仍有运行或排队中的子任务重测，请在重测结束后续测。')
            resumed=prepare_resume(stored,plan)
            if resumed.get('retest_origin_job_id'):
                self._confirm_retest_origin(resumed)
                resumed['retest_merge_status'] = 'pending'
            if resume_environment:
                resumed['resume_history'][-1]['environment']=deepcopy(resume_environment)
                resumed['maintenance_changed']=bool(stored.get('maintenance_changed') or resume_environment.get('maintenance_changed'))
        async def operation():
            attempts = self.current['attempts']
            shared_executor = None
            engine = (plan.get('spec') or {}).get('backend')
            robot = (plan.get('spec') or {}).get('robot')
            try:
                for index, item in enumerate(attempts):
                    if self.cancelled.is_set(): break
                    if item['status']!='not_run': continue
                    if not item.get('supported',True):
                        item.update(status='blocked',error=item.get('reason') or '当前运行时不支持。')
                        await self._save_async()
                        continue
                    mid=item.get('method_id',plan['spec']['method_id'])
                    attempt_plan={**plan,'method':methods[mid],'spec':{**plan['spec'],'method_id':mid}}
                    verified = await asyncio.to_thread(verify_method, mid)
                    if digest(verified)!=digest(methods[mid]):
                        raise ValueError('运行期间方法版本校验失败；剩余计划保持未运行。')
                    has_more_runnable = any(
                        later.get('status') == 'not_run' and later.get('supported', True)
                        for later in attempts[index + 1:]
                    )
                    if (shared_executor is not None
                            and shared_executor.can_reuse_worker(engine, robot)):
                        executor = shared_executor
                    else:
                        if shared_executor is not None:
                            try:
                                await shared_executor.close()
                            except Exception as exc:
                                self.cleanup_error = type(exc).__name__
                                raise ValueError('资源释放未确认，后续用例未启动。') from exc
                            finally:
                                shared_executor = None
                        executor = executor_factory()
                    reusable = hasattr(executor, 'release_attempt') and hasattr(executor, 'can_reuse_worker')
                    if reusable and has_more_runnable:
                        executor.retain_local_service = True
                    started=time.monotonic(); run_task=None; attempt_failed=False
                    def update(status,details):
                        item['status']=status
                        # Persist only bounded progress, not controller histories or credentials.
                        if not isinstance(details,dict):
                            item['phase']=None
                            return
                        item['phase']=details.get('phase') or details.get('stage') or details.get('status')
                        wait=details.get('resource_wait')
                        if isinstance(wait,dict) and wait.get('status')=='waiting':
                            fields={key:wait.get(key) for key in
                                    ('resource','engine','position','reason','started_at','elapsed_s','code','gpu_accounting')
                                    if wait.get(key) is not None}
                            item['status']='waiting_resource'; item['phase']='resource_wait'; item['resource_wait']=fields
                        elif 'resource_wait' in item:
                            item.pop('resource_wait',None)
                        if details.get('run_id'): item['run_id']=details['run_id']
                        round_number=details.get('round',details.get('step'))
                        if type(round_number) is int and round_number>=1: item['round']=round_number
                        elapsed=details.get('elapsed_s')
                        if type(elapsed) in (int,float) and math.isfinite(elapsed) and elapsed>=0:
                            item['elapsed_s']=elapsed
                        timing=details.get('timing')
                        if isinstance(timing,dict):
                            fields={key:value for key,value in timing.items()
                                    if key in ('inference_calls','inference_unknown_calls','active_request_calls',
                                               'active_session_calls','inference_elapsed_s','current_inference_s','active_calls')
                                    and type(value) in (int,float) and math.isfinite(value) and value>=0}
                            if fields: item['timing']=fields
                    try:
                        item['status']='loading'; item['started_at']=now()
                        item['execution_runtime']=deepcopy((resume_environment or {}).get('runtime_after',plan.get('runtime_identity')))
                        await self._save_async()
                        run_task=asyncio.create_task(executor.run(attempt_plan,item,update))
                        self.attempt_task=run_task
                        last_saved=time.monotonic()
                        saved_state=(item['status'],item.get('phase'),item.get('round'),item.get('run_id'))
                        while not run_task.done():
                            if self.cancelled.is_set():
                                # Cancel only pre-launch admission through the existing handshake.
                                # An already launched SDK still owns its initialization/cleanup.
                                cancel_wait=getattr(executor,'cancel_wait',None)
                                if cancel_wait is not None: cancel_wait()
                                if getattr(executor,'controller',None) is not None: await executor.controller.stop()
                            current_state=(item['status'],item.get('phase'),item.get('round'),item.get('run_id'))
                            now_clock = time.monotonic()
                            status_changed = current_state[0] != saved_state[0] or current_state[3] != saved_state[3]
                            dirty = current_state != saved_state
                            if (status_changed
                                    or (dirty and now_clock - last_saved >= 1.0)
                                    or (now_clock - last_saved >= PROGRESS_SAVE_INTERVAL_S)):
                                await self._save_async()
                                last_saved = time.monotonic()
                                saved_state = current_state
                            await asyncio.sleep(.25)
                        result=await run_task
                        item.update({key:value for key,value in result.items() if key!='timing' or value is not None})
                        if self.cancelled.is_set() and self.completed_attempt_at_stop is not run_task:
                            item.update(status='cancelled',success=None,evaluation_valid=False)
                        if item.get('status') in ('failed', 'cancelled', 'interrupted'):
                            attempt_failed = True
                    except asyncio.CancelledError:
                        attempt_failed = True
                        if run_task is None or not run_task.cancelled() or asyncio.current_task().cancelling():
                            raise
                        # An executor can cancel itself without the user requesting
                        # a stop. Classify that attempt before releasing ownership.
                        stopped=self.cancelled.is_set() and self.completed_attempt_at_stop is not run_task
                        item.update(status='cancelled' if stopped else 'failed',success=None,evaluation_valid=False,
                                    error='执行已停止。' if stopped else '仿真执行意外取消，未确认本次结果。')
                    except WallClockLimitReached as exc:
                        attempt_failed = True
                        # A frozen maximum-duration boundary ends this attempt as
                        # incomplete; it is not an execution or infrastructure error.
                        item.update(status='timed_out',success=None,error=str(exc),limit_reached='max_wall_time',
                                    limit_s=getattr(exc,'limit_s',None))
                    except Exception as exc:
                        attempt_failed = True
                        stopped=self.cancelled.is_set() and self.completed_attempt_at_stop is not run_task
                        item.update(status='cancelled' if stopped else 'failed',success=None,error=str(exc))
                    finally:
                        keep_warm = (
                            reusable and has_more_runnable and not attempt_failed
                            and not self.cancelled.is_set() and executor.can_reuse_worker(engine, robot)
                        )
                        try:
                            if keep_warm:
                                await executor.release_attempt(keep_worker=True)
                                shared_executor = executor
                            else:
                                shared_executor = None
                                await executor.close()
                        except Exception as exc:
                            shared_executor = None
                            self.cleanup_error=type(exc).__name__;  item.update(status='failed',success=None,error='资源释放失败：'+str(exc))
                        run_id=item.get('run_id')
                        if not item.get('cost') and isinstance(run_id,str):
                            cost=await asyncio.to_thread(_archived_cost,run_id)
                            if cost: item['cost']=cost
                        self.attempt_task=None; self.completed_attempt_at_stop=None
                        item['elapsed_s']=time.monotonic()-started
                        await self._save_async()
                    if self.cleanup_error: raise ValueError('资源释放未确认，后续用例未启动。')
                self.current['status']='cancelled' if self.cancelled.is_set() else 'completed'
            finally:
                if shared_executor is not None:
                    try:
                        await shared_executor.close()
                    except Exception as exc:
                        self.cleanup_error = self.cleanup_error or type(exc).__name__
        if resumed is not None:
            if job_secret_list:
                self._job_secrets[resumed['id']] = job_secret_list
            if self.active() or self.pending:
                if len(self.pending)>=MAX_PENDING:
                    self._job_secrets.pop(resumed['id'], None)
                    raise ValueError('当前工作区排队作业已满，请稍后续测。')
                resumed['queue_position']=len(self.pending)+1
                self.pending.append({'job':resumed,'operation':operation})
                self._rebuild_secrets()
                self.save(resumed)
                return deepcopy(resumed)
            return self._activate(resumed,operation)
        return self.launch('evaluation',plan['spec'],operation,plan_hash=digest(plan),frozen_plan=deepcopy(plan),
            display_name=display_name or evaluation_display_name(plan),
            catalog_count=plan['catalog_count'],selected_count=plan['selected_count'],
            methods=deepcopy(methods),suite=plan.get('suite','platform-catalog'),official_benchmark=plan.get('official_benchmark',False),
            benchmark_equivalent=False,attempts=deepcopy(plan['attempts']),allow_queue=True,
            job_secrets=job_secret_list,**(retest or {}))
