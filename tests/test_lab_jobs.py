import asyncio
from copy import deepcopy
import json
import tempfile
import unittest
from server.lab_store import Store,digest
from server.lab_jobs import LabJobs
from server.lab_evaluation import freeze_plan,aggregate
from tests.test_lab_training import dataset


CAT={'models':['panda'],'runtime':{'profile':'fixture'},'items':[
 {'key':f's/t{i}','scene_id':'s','task_id':f't{i}','supported':True} for i in range(3)]}
METHOD={'id':'method-'+'a'*24,'recipe':{'mode':'agent','agent':{}}}
SPEC={'backend':'mujoco','robot':'panda','method_id':METHOD['id'],'seeds':[1,2]}


class StoreTests(unittest.TestCase):
 def test_traversal_and_isolation(self):
  with tempfile.TemporaryDirectory() as d,tempfile.TemporaryDirectory() as e:
   a=Store(d);b=Store(e);key=a.put('datasets',{'private':'fixture'})
   with self.assertRaises(FileNotFoundError):b.get('datasets',key)
   with self.assertRaises(ValueError):a.get('datasets','../secret')
   with self.assertRaises(ValueError):a.get('../runs',key)
 def test_corrupt_record_preserved_without_blocking_other_history(self):
  with tempfile.TemporaryDirectory() as root:
   store=Store(root);key=store.put('jobs',{'status':'completed'})
   broken='job-'+'f'*32;store.path('jobs',broken).write_text('{bad',encoding='utf-8')
   rows=store.list('jobs');self.assertEqual(len(rows),2)
   self.assertEqual(next(r for r in rows if r['id']==key)['status'],'completed')
   self.assertEqual(next(r for r in rows if r['id']==broken)['status'],'invalid')
   self.assertEqual(store.path('jobs',broken).read_text(),'{bad')
 def test_live_records_use_compact_json_without_changing_contract(self):
  with tempfile.TemporaryDirectory() as root:
   store=Store(root);value={'status':'running','attempts':[{'task_id':'fixture','status':'loading'}]}
   key=store.put('jobs',value)
   raw=store.path('jobs',key).read_text(encoding='utf-8')
   self.assertTrue(raw.startswith('{"status"'))
   self.assertNotIn('\n  ',raw)
   self.assertEqual(json.loads(raw),value)
 def test_all_coverage_weighted_denominator(self):
  p=freeze_plan(SPEC,CAT,METHOD);self.assertEqual(len(p['attempts']),6)
  self.assertEqual(p['coverage'],'all_catalog');self.assertFalse(p['official_benchmark'])
  rows=p['attempts'];rows[0].update(status='completed',success=True,evaluation_valid=True);rows[1].update(status='failed')
  a=aggregate(rows);self.assertIsNone(a['success_rate']);self.assertEqual(a['planned'],6);self.assertEqual(a['successes'],1);self.assertEqual(a['unfinished'],4);self.assertEqual(a['completed_success_rate'],1)
  self.assertFalse(a['cost_complete'])
 def test_method_and_catalog_frozen(self):
  cat=deepcopy(CAT);p=freeze_plan(SPEC,cat,METHOD);cat['items'][0]['task_id']='changed'
  self.assertEqual(p['attempts'][0]['task_id'],'t0')
  with self.assertRaises(ValueError):freeze_plan(SPEC|{'tasks':[]},CAT,METHOD)
  with self.assertRaises(ValueError):freeze_plan(SPEC|{'tasks':['unknown']},CAT,METHOD)
 def test_lab_step_budget_has_no_upper_bound(self):
  plan=freeze_plan(SPEC|{'max_steps':1000000},CAT,METHOD)
  self.assertEqual(plan['spec']['max_steps'],1000000)


class JobTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name);self.jobs=LabJobs(self.store)
 async def asyncTearDown(self):
  await self.jobs.close()
  self.tmp.cleanup()
 async def test_training_real_small_cpu_export(self):
  key=self.store.put('datasets',{'data':dataset()});r=self.jobs.training({'dataset_id':key})
  await self.jobs.task;job=self.store.get('jobs',r['id']);self.assertEqual(job['status'],'completed')
  self.assertEqual(self.store.get('policies',job['policy_id'])['policy']['algorithm'],'tabular-contextual-mean-v1')
 async def test_restart_keeps_partial_records(self):
  key=self.store.put('jobs',{'status':'running','attempts':[{'status':'completed','success':True,'evaluation_valid':True},{'status':'running','success':None}]})
  self.jobs.recover();r=self.store.get('jobs',key)
  self.assertEqual(r['status'],'interrupted');self.assertEqual(r['attempts'][1]['status'],'interrupted');self.assertEqual(r['aggregate']['success_rate'],.5)
 async def test_fail_continue_and_release(self):
  class Exec:
   closed=0
   async def run(self,p,item,update):
    if item['task_id']=='t0':raise ValueError('fixture load failure')
    return {'status':'completed','success':True,'evaluation_valid':True}
   async def close(self):Exec.closed+=1
  p=freeze_plan(SPEC,CAT,METHOD);r=self.jobs.benchmark(p,Exec,lambda _:METHOD)
  await self.jobs.task;j=self.store.get('jobs',r['id']);self.assertEqual(Exec.closed,6)
  self.assertEqual(j['aggregate']['statuses'],{'completed':4,'failed':2});self.assertEqual(j['aggregate']['success_rate'],4/6)
 async def test_cancel_keeps_notrun_and_busy(self):
  gate=asyncio.Event();started=asyncio.Event()
  class Exec:
   controller=None
   async def run(self,p,item,update):started.set();await gate.wait();return {'status':'completed','success':True,'evaluation_valid':True}
   async def close(self):pass
  r=self.jobs.benchmark(freeze_plan(SPEC,CAT,METHOD),Exec,lambda _:METHOD);await started.wait()
  with self.assertRaises(ValueError):self.jobs.idle()
  stop=asyncio.create_task(self.jobs.stop(r['id']));await asyncio.sleep(0);gate.set();await stop
  j=self.store.get('jobs',r['id']);self.assertEqual(j['status'],'cancelled');self.assertEqual(j['aggregate']['statuses'],{'cancelled':1,'not_run':5})
 async def test_live_call_progress_and_round_are_persisted(self):
  gate=asyncio.Event();started=asyncio.Event();run_id='20261109T000000-abcdef0123'
  class Exec:
   async def run(self,p,item,update):
    update('running',{'phase':'policy_inference','round':4,'run_id':run_id,'elapsed_s':12.5,
      'timing':{'inference_calls':7,'active_calls':1,'active_request_calls':1,
                'inference_unknown_calls':0,'current_inference_s':2.5,'api_key':'fixture-secret'}})
    started.set();await gate.wait()
    return {'status':'completed','success':True,'evaluation_valid':True,'timing':{'inference_calls':8}}
   async def close(self):pass
  r=self.jobs.benchmark(freeze_plan(SPEC,CAT,METHOD),Exec,lambda _:METHOD);await started.wait();self.jobs.save()
  item=self.store.get('jobs',r['id'])['attempts'][0]
  self.assertEqual(item['round'],4);self.assertEqual(item['run_id'],run_id);self.assertEqual(item['elapsed_s'],12.5)
  self.assertEqual(item['timing'],{'inference_calls':7,'active_calls':1,'active_request_calls':1,
                                   'inference_unknown_calls':0,'current_inference_s':2.5})
  self.assertEqual(item['phase'],'policy_inference');self.assertNotIn('fixture-secret',str(item))
  gate.set();await self.jobs.task
  item=self.store.get('jobs',r['id'])['attempts'][0]
  self.assertEqual(item['timing'],{'inference_calls':8})
 async def test_resource_wait_is_visible_and_returns_to_loading_after_grant(self):
  gate=asyncio.Event();started=asyncio.Event()
  class Exec:
   async def run(self,p,item,update):
    update('loading',{'status':'loading','stage':'runtime','resource_wait':{
      'status':'waiting','resource':'heavy','engine':'robodojo','position':2,
      'reason':'等待前序重型资源申请。','elapsed_s':12.5,'gpu_accounting':'unverified'}})
    started.set();await gate.wait()
    update('loading',{'status':'loading','stage':'scene'})
    return {'status':'completed','success':True,'evaluation_valid':True}
   async def close(self):pass
  plan=freeze_plan(SPEC|{'tasks':['s/t0'],'seeds':[1]},CAT,METHOD)
  r=self.jobs.benchmark(plan,Exec,lambda _:METHOD);await started.wait();self.jobs.save()
  waiting=self.store.get('jobs',r['id'])['attempts'][0]
  self.assertEqual(waiting['status'],'waiting_resource')
  self.assertEqual(waiting['resource_wait']['position'],2)
  self.assertEqual(waiting['resource_wait']['reason'],'等待前序重型资源申请。')
  gate.set();await self.jobs.task
  granted=self.store.get('jobs',r['id'])['attempts'][0]
  self.assertEqual(granted['status'],'completed');self.assertNotIn('resource_wait',granted)
 async def test_second_evaluation_queues_then_promotes_after_first(self):
  gate=asyncio.Event();started=asyncio.Event();calls=[]
  class Exec:
   def __init__(self):self.run_id=None
   async def run(self,p,item,update):
    calls.append(p['spec']['method_id'])
    if len(calls)==1:started.set();await gate.wait()
    return {'status':'completed','success':True,'evaluation_valid':True}
   async def close(self):pass
  plan=freeze_plan(SPEC|{'tasks':['s/t0'],'seeds':[1]},CAT,METHOD)
  first=self.jobs.benchmark(plan,Exec,lambda _:METHOD);await started.wait()
  second=self.jobs.benchmark(plan,Exec,lambda _:METHOD)
  self.assertEqual(second['status'],'queued');self.assertEqual(second['queue_position'],1)
  self.assertEqual(len(self.jobs.pending),1)
  with self.assertRaises(ValueError):self.jobs.idle()
  first_task=self.jobs.task;gate.set();await first_task
  self.assertEqual(self.jobs.current['id'],second['id']);await self.jobs.task
  self.assertEqual(self.store.get('jobs',first['id'])['status'],'completed')
  self.assertEqual(self.store.get('jobs',second['id'])['status'],'completed')
  self.assertEqual(len(calls),2)
 async def test_queued_evaluation_can_be_cancelled_without_starting(self):
  gate=asyncio.Event();started=asyncio.Event()
  class Exec:
   async def run(self,p,item,update):
    started.set();await gate.wait();return {'status':'completed','success':True,'evaluation_valid':True}
   async def close(self):pass
  plan=freeze_plan(SPEC|{'tasks':['s/t0'],'seeds':[1]},CAT,METHOD)
  first=self.jobs.benchmark(plan,Exec,lambda _:METHOD);await started.wait()
  second=self.jobs.benchmark(plan,Exec,lambda _:METHOD)
  cancelled=await self.jobs.stop(second['id'])
  self.assertEqual(cancelled['status'],'cancelled');self.assertEqual(len(self.jobs.pending),0)
  gate.set();await self.jobs.task
  self.assertEqual(self.store.get('jobs',first['id'])['status'],'completed')
  self.assertEqual(self.store.get('jobs',second['id'])['status'],'cancelled')
 async def test_method_drift_no_executor(self):
  with self.assertRaises(ValueError):self.jobs.benchmark(freeze_plan(SPEC,CAT,METHOD),None,lambda _:{'changed':True})
 async def test_cleanup_failure_blocks_next(self):
  class Exec:
   async def run(self,*a):return {'status':'completed','success':True,'evaluation_valid':True}
   async def close(self):raise RuntimeError('fixture process still alive')
  r=self.jobs.benchmark(freeze_plan(SPEC,CAT,METHOD),Exec,lambda _:METHOD);await self.jobs.task
  j=self.store.get('jobs',r['id']);self.assertEqual(j['status'],'failed');self.assertEqual(j['aggregate']['statuses'],{'failed':1,'not_run':5})
  with self.assertRaises(ValueError):self.jobs.idle()

 async def test_error_redacts_runtime_secret(self):
  class Exec:
   async def run(self,*args):raise ValueError('failure with fixture-runtime-key')
   async def close(self):pass
  r=self.jobs.benchmark(freeze_plan(SPEC,CAT,METHOD),Exec,lambda _:METHOD,secrets=['fixture-runtime-key'])
  await self.jobs.task
  row=self.store.get('jobs',r['id']);self.assertNotIn('fixture-runtime-key',str(row));self.assertIn('[已隐藏密钥]',str(row))
