"""Actual Worker/control functions with CPU transport fixtures, not native acceptance."""
import ast
import asyncio
from concurrent.futures import Future
from copy import deepcopy
import json
import math
from pathlib import Path
from queue import Queue,Empty
from threading import Event,Lock,Thread
import tempfile
import time
import traceback
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4
from fastapi import HTTPException
from server.loading import LoadingState,wait_for_loading
from server.resource_admission import ResourceAdmissionError
from server.lab_evaluation import NativeExecutor,freeze_plan
from server.lab_api import LabService
from server.lab_store import Store
from server.agent import AgentConfig,AgentController
from server.composition import CompositionController
from server.simulators import EVALUATORS
from tests.test_lab_jobs import SPEC,CAT,METHOD
from tests.test_lab_native_contract import WorkerFixture


def actual_app_node(name, namespace):
    # Execute the unchanged real class/function, without importing app's global
    # stores/controllers, loading an SDK or binding the interactive Worker.
    path=Path(__file__).parents[1]/'server/app.py'
    node=next(n for n in ast.parse(path.read_text(encoding='utf-8')).body if getattr(n,'name',None)==name)
    exec(compile(ast.Module(body=[node],type_ignores=[]),str(path),'exec'),namespace)
    return namespace[name]


class CPUBackend:
    """Only verifies transport ordering; its pixels are intentionally fixture data."""
    def __init__(self):
        self.paused=True;self.speed=1.;self.timestep=.01;self.generation=1;self.render_suspended=False
        self.model_id='panda';self.scene='default';self.task_id='default';self.seed=42;self.closed=False;self.order=[]
    def state(self):
        return {'ready':True,'backend':{'engine_id':'mujoco'},'actuators':[{'index':0}],
            'scene_id':self.scene,'model':self.model_id,'seed':self.seed,'generation':self.generation,
            'task_instruction':'CPU fixture only','evaluation':{'source':EVALUATORS['mujoco'][0],'task_id':self.task_id,'success':False}}
    def render(self):self.order.append(('render',self.scene));return ('fixture-frame-'+self.scene).encode()
    def command(self,p):
        self.order.append(('command',p['action']))
        if p['action']=='load':self.scene=p['scene_id'];self.task_id=p['task_id'];self.seed=p['seed'];self.model_id=p['model'];self.generation+=1
        if p['action']=='pause':self.paused=p['value']
        return {'ok':True}
    def close(self):self.closed=True


class ActualWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_actual_worker_load_publishes_selected_frame_before_controller(self):
        namespace=dict(globals(),record_runtime_health=lambda *a,**k:None,RUNTIMES={})
        Worker=actual_app_node('Worker',namespace);backend=CPUBackend();seen=[]
        class Controller:
            def __init__(self,worker,**kwargs):self.worker=worker;self.task=None
            async def start(self,request):
                seen.append((self.worker.snapshot.copy(),self.worker.jpeg,request.model_dump()))
                async def finalize():await asyncio.sleep(.01);seen.append('finalized')
                self.task=asyncio.create_task(finalize())
            def snapshot(self):return {'active':False,'status':'limit'}
            async def stop(self):pass
        executor=NativeExecutor(Worker,{})
        with patch.object(Worker,'create_backend',return_value=backend),patch('server.agent.AgentController',Controller):
            try:
                result=await asyncio.wait_for(executor.run(freeze_plan(SPEC,CAT,METHOD),
                    {'task_id':'t0','scene_id':'s','seed':1,'instruction':'fixture'},lambda *a:None),3)
                self.assertFalse(result['success']);self.assertEqual(seen[0][0]['scene_id'],'s')
                self.assertEqual(seen[0][1],b'fixture-frame-s');self.assertEqual(seen[-1],'finalized')
                self.assertLess(backend.order.index(('command','load')),backend.order.index(('render','s')))
                thread=executor.worker.thread
            finally:await executor.close()
        self.assertTrue(backend.closed);self.assertFalse(thread.is_alive())

    async def test_invalid_initial_robot_or_evaluator_never_starts_controller(self):
        for field,value in [('model','other-robot'),('evaluation',{'source':'untrusted','task_id':'t0'})]:
            with self.subTest(field=field):
                worker=WorkerFixture();worker.snapshot[field]=value;ex=NativeExecutor(lambda:worker,{})
                with self.assertRaisesRegex(ValueError,'未启动控制器'):
                    await ex.run(freeze_plan(SPEC,CAT,METHOD),{'task_id':'t0','scene_id':'s','seed':1},lambda *a:None)
                self.assertIsNone(ex.controller);await ex.close()

    async def test_stop_failure_still_shuts_down_owned_worker(self):
        worker=WorkerFixture();events=[]
        class Controller:
            async def stop(self):events.append('stop');raise RuntimeError('fixture finalize failed')
        ex=NativeExecutor(lambda:worker,{});ex.worker=worker;ex.controller=Controller()
        with self.assertRaisesRegex(RuntimeError,'finalize failed'):await ex.close()
        self.assertTrue(worker.shutdown.is_set());self.assertIsNone(ex.worker);self.assertEqual(events,['stop'])

    async def test_cancelled_child_finally_settles_without_leaving_running_attempt(self):
        worker=WorkerFixture();cancel=Event();finalized=[]
        class Controller:
            def __init__(self,*a,**k):self.task=None
            async def start(self,request):
                async def body():
                    try:await asyncio.sleep(60)
                    finally:finalized.append(True)
                self.task=asyncio.create_task(body());await asyncio.sleep(0)
                cancel.set();self.task.cancel()
                try:await self.task
                except asyncio.CancelledError:pass
            def snapshot(self):return {'active':False,'status':'stopped'}
            async def stop(self):pass
        ex=NativeExecutor(lambda:worker,{},cancel.is_set)
        with patch('server.agent.AgentController',Controller):
            result=await ex.run(freeze_plan(SPEC,CAT,METHOD),{'task_id':'t0','scene_id':'s','seed':1},lambda *a:None)
        self.assertEqual(result['status'],'cancelled');self.assertIsNone(result['success']);self.assertEqual(finalized,[True]);await ex.close()

    async def test_real_agent_stop_awaits_async_finally(self):
        events=[];controller=AgentController(WorkerFixture())
        async def body():
            try:await asyncio.sleep(60)
            finally:await asyncio.sleep(.01);events.append('video/log-finalized')
        controller.state['active']=True;controller.task=asyncio.create_task(body());await asyncio.sleep(0)
        await controller.stop()
        self.assertEqual(events,['video/log-finalized']);self.assertFalse(controller.state['active']);self.assertIsNone(controller.task)

    async def test_real_composition_stop_awaits_async_finally(self):
        events=[];controller=CompositionController(WorkerFixture())
        async def body():
            try:await asyncio.sleep(60)
            finally:await asyncio.sleep(.01);events.append('video/log-finalized')
        controller.state['active']=True;controller.task=asyncio.create_task(body());await asyncio.sleep(0)
        await controller.stop()
        self.assertEqual(events,['video/log-finalized']);self.assertFalse(controller.state['active']);self.assertIsNone(controller.task)

    async def test_environment_startup_has_its_own_bounded_deadline(self):
        clock=[0.];worker=WorkerFixture();worker.ready.clear();worker.loading=LoadingState(clock=lambda:clock[0])
        executor=NativeExecutor(lambda:worker,{})
        def update(*args):clock[0]+=700
        with patch('server.lab_evaluation.time',SimpleNamespace(monotonic=lambda:clock[0],perf_counter=lambda:clock[0])):
            with self.assertRaisesRegex(RuntimeError,'环境初始化超过 660 秒，未启动模型'):
                await executor.run(freeze_plan(SPEC|{'max_wall_time_s':1},CAT,METHOD),{'task_id':'t0','scene_id':'s','seed':1},update)
        self.assertIsNone(executor.controller);await executor.close()

    async def test_worker_load_does_not_consume_execution_budget(self):
        from server import agent
        from server.simulators import EVALUATORS
        worker=WorkerFixture();worker.ready.clear();worker.loading=LoadingState()
        worker.snapshot['evaluation']['source']=EVALUATORS['mujoco'][0];starts=[];updates=[]
        class Controller:
            def __init__(self,*args,**kwargs):self.task=None
            async def start(self,request):await asyncio.sleep(.7);starts.append(request)
            def snapshot(self):return {'active':False,'status':'limit'}
            async def stop(self):pass
        executor=NativeExecutor(lambda:worker,{})
        def update(*args):
            updates.append(args)
            if len(updates)==3:worker.ready.set()
        with patch.object(agent,'AgentController',Controller):
            result=await executor.run(freeze_plan(SPEC|{'max_wall_time_s':1},CAT,METHOD),
                {'task_id':'t0','scene_id':'s','seed':1},update)
        self.assertEqual(result['status'],'completed');self.assertEqual(len(starts),1);await executor.close()

    async def test_wall_budget_includes_blocked_controller_start(self):
        from server import agent
        worker=WorkerFixture();stopped=Event()
        class Controller:
            def __init__(self,*args,**kwargs):self.task=None
            async def start(self,request):await asyncio.Event().wait()
            def snapshot(self):return {'active':False,'status':'starting'}
            async def stop(self):stopped.set()
        executor=NativeExecutor(lambda:worker,{})
        with patch.object(agent,'AgentController',Controller):
            with self.assertRaisesRegex(TimeoutError,'墙钟预算'):
                await executor.run(freeze_plan(SPEC|{'max_wall_time_s':1},CAT,METHOD),{'task_id':'t0','scene_id':'s','seed':1},lambda *args:None)
        self.assertTrue(stopped.is_set());await executor.close()

    async def test_wall_budget_includes_recording_finalization(self):
        from server import agent
        worker=WorkerFixture();stopped=Event()
        class Controller:
            def __init__(self,*args,**kwargs):self.task=None
            async def start(self,request):self.task=asyncio.create_task(asyncio.sleep(3))
            def snapshot(self):return {'active':False,'status':'limit'}
            async def stop(self):
                stopped.set()
                if self.task and not self.task.done():self.task.cancel()
        executor=NativeExecutor(lambda:worker,{})
        with patch.object(agent,'AgentController',Controller):
            with self.assertRaisesRegex(TimeoutError,'墙钟预算'):
                await executor.run(freeze_plan(SPEC|{'max_wall_time_s':1},CAT,METHOD),{'task_id':'t0','scene_id':'s','seed':1},lambda *args:None)
        self.assertTrue(stopped.is_set());await executor.close()

    async def test_terminal_result_survives_budget_expiry_during_finalization(self):
        from server import agent
        from server.simulators import EVALUATORS
        worker=WorkerFixture();worker.snapshot['evaluation']['source']=EVALUATORS['mujoco'][0]
        expired=Event()
        class Budget:
            def __init__(self,*args,**kwargs):pass
            def restart(self):pass
            def elapsed(self):return 2. if expired.is_set() else 0.
            def remaining(self):
                if expired.is_set():raise TimeoutError('单任务墙钟预算已耗尽。')
                return 10.
        class Controller:
            def __init__(self,*args,**kwargs):self.task=None
            async def start(self,request):
                async def finalize():await asyncio.sleep(.01);expired.set()
                self.task=asyncio.create_task(finalize())
            def snapshot(self):return {'active':False,'status':'limit','run_id':None}
            async def stop(self):pass
        executor=NativeExecutor(lambda:worker,{})
        with patch.object(agent,'AgentController',Controller),patch('server.lab_evaluation.WallClockBudget',Budget):
            result=await executor.run(freeze_plan(SPEC,CAT,METHOD),{'task_id':'t0','scene_id':'s','seed':1},lambda *args:None)
        self.assertEqual(result['status'],'completed');self.assertTrue(result['evaluation_valid']);await executor.close()

    async def test_autonomy_session_uses_remaining_evaluation_budget(self):
        from server import agent
        from server.simulators import EVALUATORS
        worker=WorkerFixture();worker.snapshot['evaluation']['source']=EVALUATORS['mujoco'][0]
        seen=[]
        class Controller:
            def __init__(self,*args,**kwargs):self.task=None;self.config=None
            async def start(self,request):seen.append(self.config.autonomy_timeout_s)
            def snapshot(self):return {'active':False,'status':'limit'}
            async def stop(self):pass
        method=deepcopy(METHOD)
        method['recipe']={'mode':'agent','agent':{'provider':'openai','harness':'uni_robot_agent',
            'harness_mode':'autonomous','model':'gpt-5.1','base_url':'https://api.openai.invalid/v1',
            'autonomy_timeout_s':300}}
        plan=freeze_plan(SPEC|{'max_wall_time_s':3600},CAT,method)
        executor=NativeExecutor(lambda:worker,{'agent_api_key':'fixture-secret'})
        with patch.object(agent,'AgentController',Controller),patch('server.autonomy_native.runtime_python'), \
                patch('server.agent.codex_executable'),patch('server.lab_evaluation.time',
                SimpleNamespace(monotonic=lambda:0.0,perf_counter=lambda:0.0)):
            await executor.run(plan,{'task_id':'t0','scene_id':'s','seed':1},lambda *args:None)
        self.assertEqual(seen,[3600]);self.assertEqual(plan['method']['recipe']['agent']['autonomy_timeout_s'],300)
        await executor.close()


class CredentialContractTests(unittest.TestCase):
    def test_lab_uses_own_method_credentials_and_never_serializes_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            agent=SimpleNamespace(config=AgentConfig(provider='compatible',harness='workbench',base_url='https://one.invalid/v1',model='fixture',api_key='memory-only-fixture-key'))
            method={'id':METHOD['id'],'recipe':{'mode':'agent','agent':{'provider':'compatible','harness':'workbench','base_url':'https://one.invalid/v1','model':'fixture'}}}
            composition=CompositionController(WorkerFixture())
            ns={'AgentConfig':AgentConfig,'agent':agent,'policy':SimpleNamespace(configs={}),
                'composition':composition,'verify_method':lambda _:deepcopy(method)}
            composition.method_resolver=actual_app_node('resolve_research_method',ns)
            service=LabService(lambda:None,agent,composition,lambda:False,lambda _:None,Store(directory))
            with patch('server.artifacts.verify_method',return_value=method):
                with self.assertRaisesRegex(ValueError, 'API Key'):
                    service.preflight(method,'panda')
                service.method_credentials[method['id']]={'agent_api_key':'evaluation-fixture-key'}
                credentials=service.preflight(method,'panda')
            self.assertEqual(credentials['agent_api_key'],'evaluation-fixture-key')
            self.assertNotIn('memory-only-fixture-key',json.dumps(method));self.assertEqual(service.store.list('jobs'),[])
            method['id']='method-'+'b'*24;method['recipe']['agent']['base_url']='https://two.invalid/v1'
            with patch('server.artifacts.verify_method',return_value=method),self.assertRaisesRegex(ValueError,'API Key'):service.preflight(method,'panda')
            self.assertNotIn('agent_api_key',composition.runtime_credentials.get(method['id'],{}))

    def test_changed_recipe_rejected_before_worker(self):
        with tempfile.TemporaryDirectory() as directory:
            composition=SimpleNamespace(runtime_credentials={},method_resolver=lambda _:{'changed':True})
            service=LabService(lambda:None,None,composition,lambda:False,lambda _:None,Store(directory))
            with patch('server.artifacts.verify_method',return_value={'changed':True}),self.assertRaisesRegex(ValueError,'冻结计划'):service.preflight(METHOD,'panda')

class AdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_startup_budget_excludes_real_admission_wait(self):
        clock=[0.];worker=WorkerFixture();worker.ready.clear();worker.loading=LoadingState(clock=lambda:clock[0])
        worker.loading.begin('startup',{'engine_id':'omnigibson'})
        worker.loading.resource_admission({'status':'waiting','reason':'fixture memory wait'})
        seen=[]
        def update(*args):
            seen.append(args)
            if len(seen)==1:clock[0]=700.
            else:worker.ready.set()
        executor=NativeExecutor(lambda:worker,{},lambda:True)
        with patch('server.lab_evaluation.time',SimpleNamespace(monotonic=lambda:clock[0],perf_counter=lambda:clock[0])):
            with self.assertRaisesRegex(InterruptedError,'未启动控制器'):
                await executor.run(freeze_plan(SPEC,CAT,METHOD),{'task_id':'t0','scene_id':'s','seed':1},update)
        self.assertEqual(len(seen),2);self.assertTrue(worker.loading.resource_cancelled());await executor.close()

    async def test_cancel_wait_obeys_existing_launch_linearization(self):
        worker=WorkerFixture();worker.loading=LoadingState();worker.loading.begin('startup')
        worker.loading.resource_admission({'status':'waiting'});ex=NativeExecutor(lambda:worker,{},lambda:True);ex.worker=worker
        self.assertTrue(ex.cancel_wait());self.assertFalse(worker.loading.commit_resource_launch())
        worker.loading.begin('startup');worker.loading.resource_admission({'status':'waiting'})
        self.assertTrue(worker.loading.commit_resource_launch());self.assertFalse(ex.cancel_wait())
        self.assertFalse(worker.loading.resource_cancelled());await ex.close()

    async def test_job_stop_signals_pending_admission_without_starting_controller(self):
        from server.lab_jobs import LabJobs
        with tempfile.TemporaryDirectory() as directory:
            jobs=LabJobs(Store(directory));started=asyncio.Event();released=asyncio.Event();seen=[]
            class Executor:
                controller=None
                async def run(self,*args):started.set();await released.wait();raise InterruptedError('fixture resource wait cancelled')
                def cancel_wait(self):seen.append('admission cancelled');released.set()
                async def close(self):seen.append('owned process exited')
            job=jobs.benchmark(freeze_plan(SPEC,CAT,METHOD),Executor,lambda _:METHOD)
            await started.wait();result=await asyncio.wait_for(jobs.stop(job['id']),3)
            self.assertEqual(result['status'],'cancelled');self.assertEqual(result['attempts'][0]['status'],'cancelled')
            self.assertIn('admission cancelled',seen);self.assertEqual(seen[-1],'owned process exited')
