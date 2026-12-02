"""CPU boundary fixtures; never starts an SDK, robot, external HTTP, or renderer."""
import asyncio
from copy import deepcopy
from threading import Lock,Event
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
from server.lab_evaluation import NativeExecutor,platform_catalog
from tests.test_lab_jobs import METHOD,SPEC,freeze_plan,CAT


class ThreadFixture:
 def start(self):pass
 def is_alive(self):return False
 def join(self,*a):pass
class WorkerFixture:
 def __init__(self):
  self.lock=Lock();self.ready=Event();self.ready.set();self.shutdown=Event();self.thread=ThreadFixture();self.failure=None;self.jpeg=b'fixture-not-native-jpeg';self.commands=[]
  self.snapshot={'ready':True,'backend':{'engine_id':'mujoco'},'model':'panda','scene_id':'s','seed':1,'evaluation':{'source':'mujoco_privileged_state','task_id':'t0','success':False},'task':{'instruction':'fixture only'}}
 async def execute(self,cmd):self.commands.append(cmd)


class NativeContract(unittest.IsolatedAsyncioTestCase):
 async def test_cold_environment_load_does_not_exhaust_short_task_budget(self):
  from server import agent
  from server.simulators import EVALUATORS
  from server.loading import LoadingState
  worker=WorkerFixture();worker.ready.clear()
  worker.loading=LoadingState()
  worker.snapshot['evaluation']['source']=EVALUATORS['mujoco'][0]
  worker.thread.start=lambda:asyncio.get_running_loop().call_later(1.1,worker.ready.set)
  started=[]
  class Controller:
   def __init__(self,*a,**kw):pass
   async def start(self,request):started.append(request)
   def snapshot(self):return {'active':False,'status':'model_done','usage':[]}
   async def stop(self):pass
  spec={**SPEC,'max_wall_time_s':1};ex=NativeExecutor(lambda:worker,{})
  with patch.object(agent,'AgentController',Controller):
   result=await ex.run(freeze_plan(spec,CAT,METHOD),{'task_id':'t0','scene_id':'s','seed':1,'instruction':'fixture'},lambda *a:None)
  self.assertEqual(len(started),1);self.assertEqual(result['status'],'completed');await ex.close()

 async def test_stale_harness_contract_fails_before_worker_start(self):
  method=deepcopy(METHOD);method['recipe']['agent']={
   'provider':'codex','harness':'uni_robot_agent','harness_mode':'autonomous','model':'gpt-5'}
  factory=Mock(side_effect=AssertionError('heavy worker must not start'))
  ex=NativeExecutor(factory,{})
  with patch('server.agent.validate_agent_access'), \
       patch('server.autonomy_native.validate_adapter_contract',side_effect=ValueError('missing system_prompt')):
   with self.assertRaisesRegex(ValueError,'system_prompt'):
    await ex.run(freeze_plan(SPEC,CAT,method),{'task_id':'t0','scene_id':'s','seed':1,'instruction':'fixture'},lambda *a:None)
  factory.assert_not_called()
 async def test_invalid_agent_access_fails_before_worker_start(self):
  method=deepcopy(METHOD);method['recipe']['agent']={
   'provider':'codex','harness':'uni_robot_agent','harness_mode':'autonomous','model':'gpt-5'}
  factory=Mock(side_effect=AssertionError('heavy worker must not start'))
  ex=NativeExecutor(factory,{})
  with patch('server.agent.validate_agent_access',side_effect=ValueError('模型凭据无效')):
   with self.assertRaisesRegex(ValueError,'凭据无效'):
    await ex.run(freeze_plan(SPEC,CAT,method),{'task_id':'t0','scene_id':'s','seed':1,'instruction':'fixture'},lambda *a:None)
  factory.assert_not_called()
 async def test_invalid_method_config_fails_before_worker_start(self):
  method=deepcopy(METHOD);method['recipe']['agent']={'max_output_tokens':1}
  factory=Mock(side_effect=AssertionError('heavy worker must not start'))
  ex=NativeExecutor(factory,{})
  with self.assertRaisesRegex(ValueError,'max_output_tokens'):
   await ex.run(freeze_plan(SPEC,CAT,method),{'task_id':'t0','scene_id':'s','seed':1,'instruction':'fixture'},lambda *a:None)
  factory.assert_not_called()
  self.assertIsNone(ex.worker)
 async def test_cancel_after_load_never_starts_controller(self):
  worker=WorkerFixture();ex=NativeExecutor(lambda:worker,{},lambda:True)
  with self.assertRaisesRegex(InterruptedError,'未启动控制器'):
   await ex.run(freeze_plan(SPEC,CAT,METHOD),{'task_id':'t0','scene_id':'s','seed':1,'instruction':'fixture'},lambda *a:None)
  self.assertIsNone(ex.controller);await ex.close();self.assertTrue(worker.shutdown.is_set())
 async def test_wrong_native_task_rejected_before_model(self):
  worker=WorkerFixture();ex=NativeExecutor(lambda:worker,{})
  with self.assertRaisesRegex(ValueError,'不一致'):
   await ex.run(freeze_plan(SPEC,CAT,METHOD),{'task_id':'wrong','scene_id':'s','seed':1,'instruction':'fixture'},lambda *a:None)
  self.assertIsNone(ex.controller);await ex.close()
 async def test_actual_catalog_shape_and_architecture_block(self):
  with patch('server.simulators.supported_catalog',return_value=({'panda':{}},{'s':{'tasks':['t']}},{'t':{'name':'fixture','instruction':'fixture'}})),patch('server.simulators.catalog',return_value={'backends':[{'id':'mujoco','status':'unsupported','dependencies_ready':False,'error':'fixture ARM block'}]}):
   cat=platform_catalog('mujoco');self.assertEqual(cat['models'],['panda']);self.assertFalse(cat['items'][0]['supported']);self.assertEqual(cat['items'][0]['reason'],'fixture ARM block')
 async def test_exact_final_evaluator_not_model_claim(self):
  from server import agent
  from server.simulators import EVALUATORS
  worker=WorkerFixture();worker.snapshot['evaluation']['source']=EVALUATORS['mujoco'][0]
  worker.snapshot['evaluation']['initial_state']={'load_timing':{'kit_app_s':2.5,'native_reset_s':7.5}}
  class Controller:
   def __init__(self,*a,**kw):pass
   async def start(self,request):self.request=request
   def snapshot(self):return {'active':False,'status':'model_done','usage':[]}
   async def stop(self):pass
  ex=NativeExecutor(lambda:worker,{})
  with patch.object(agent,'AgentController',Controller):
   r=await ex.run(freeze_plan(SPEC,CAT,METHOD),{'task_id':'t0','scene_id':'s','seed':1,'instruction':'fixture'},lambda *a:None)
  self.assertEqual(r['status'],'completed');self.assertFalse(r['success'])
  self.assertEqual({k:r['load_timing'][k] for k in ('kit_app_s','native_reset_s')},{'kit_app_s':2.5,'native_reset_s':7.5})
  self.assertGreaterEqual(r['load_timing']['worker_ready_s'],0.);await ex.close()

 async def test_terminal_state_waits_for_recording_finalization(self):
  from server import agent
  from server.simulators import EVALUATORS
  worker=WorkerFixture();worker.snapshot['evaluation']['source']=EVALUATORS['mujoco'][0];finished=[]
  class Controller:
   def __init__(self,*a,**kw):self.task=None
   async def start(self,request):
    async def finalize():await asyncio.sleep(.01);finished.append('video-and-log-finished')
    self.task=asyncio.create_task(finalize())
   def snapshot(self):return {'active':False,'status':'limit','usage':[]}
   async def stop(self):pass
  ex=NativeExecutor(lambda:worker,{})
  with patch.object(agent,'AgentController',Controller):
   await ex.run(freeze_plan(SPEC,CAT,METHOD),{'task_id':'t0','scene_id':'s','seed':1,'instruction':'fixture'},lambda *a:None)
  self.assertEqual(finished,['video-and-log-finished']);await ex.close()
