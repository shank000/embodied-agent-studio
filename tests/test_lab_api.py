import asyncio
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock
import httpx
from fastapi import FastAPI,HTTPException
from server.lab_store import Store,digest
from server.lab_api import LabService
from server.lab_remote import RemoteTrainer,RemoteConfig
from server.model_router import RouterConfig
from tests.test_lab_training import dataset


class FakeAgent:
 def __init__(self):self.config=__import__("server.agent",fromlist=["AgentConfig"]).AgentConfig(provider="compatible",harness="workbench",model="fixture-model",router=RouterConfig(enabled=True,targets=[{'id':x,'provider':'compatible','model':x,'base_url':'https://example.invalid/v1','weight':50,'api_key':'fixture-secret'} for x in ['a','b']]));self.lock=asyncio.Lock();self.configured=0
 def configure(self,c):self.config=c;self.configured+=1
 def runtime_model_config(self,selected=None):return (self.config if selected is None else selected).model_copy(deep=True)


class ApiTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.tmp=tempfile.TemporaryDirectory(); self.agent=FakeAgent();self.busy=False
  def authorize(r):
   if r.headers.get('origin')!='https://fixture.invalid':raise HTTPException(403,'fixture origin rejected')
  self.service=LabService(lambda:None,self.agent,SimpleNamespace(runtime_credentials={}),lambda:self.busy,authorize,Store(self.tmp.name))
  from server import artifacts
  for patcher in (mock.patch.object(artifacts,'METHODS',Path(self.tmp.name)/'methods'),mock.patch.object(artifacts,'version_materials',return_value=({'fixture':'sha'},{}))):
   patcher.start();self.addCleanup(patcher.stop)
  app=FastAPI();app.include_router(self.service.mount())
  self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://fixture',headers={'Origin':'https://fixture.invalid'})
 async def asyncTearDown(self):
  await self.service.close();await self.client.aclose();self.tmp.cleanup()
 async def routed_method(self,model=None):
  config=self.agent.config.model_dump(exclude={'api_key','harness_api_key'})
  if model:config['router']['targets'][0]['model']=model
  response=await self.client.post('/api/lab/methods',json={'recipe':{'name':'test router','mode':'agent','agent':config}})
  self.assertEqual(response.status_code,200,response.text)
  return self.service.router(response.json()['id'])
 async def test_no_data_validation_and_origin(self):
  r=await self.client.post('/api/lab/datasets',json=dataset()|{'samples':[]});self.assertEqual(r.status_code,422)
  r=await self.client.post('/api/lab/datasets',json=dataset(),headers={'Origin':'https://bad.invalid'});self.assertEqual(r.status_code,403)
  self.assertEqual(self.service.store.list('datasets'),[])
 async def test_import_train_export_manual_adopt_and_model_drift(self):
  router=await self.routed_method();data=dataset();data['action_contracts']=router['action_contracts']
  r=await self.client.post('/api/lab/datasets',json=data);self.assertEqual(r.status_code,200,r.text)
  key=r.json()['id'];r=await self.client.post('/api/lab/train',json={'dataset_id':key});await self.service.jobs.task
  job=self.service.store.get('jobs',r.json()['id']);policy=job['policy_id']
  self.assertEqual(self.agent.configured,0)
  body={'context':data['samples'][0]['context'],'actions':['a','b'],'router_hash':router['hash'],'method_id':router['method_id']}
  r=await self.client.post(f'/api/lab/policies/{policy}/adopt',json=body);self.assertEqual(r.status_code,200,r.text)
  self.assertNotEqual(r.json()['method']['id'],router['method_id']);self.assertEqual(self.agent.configured,0);self.assertEqual(self.agent.config.router.targets[0].api_key.get_secret_value(),'fixture-secret')
  r=await self.client.get('/api/lab/records/policies/'+policy);self.assertNotIn('fixture-secret',r.text)
  different=await self.routed_method('different-model');body.update(router_hash=different['hash'],method_id=different['method_id'])
  r=await self.client.post(f'/api/lab/policies/{policy}/adopt',json=body);self.assertEqual(r.status_code,400)
  self.assertIn('路由目标',r.text)
 async def test_lab_adoption_uses_its_frozen_harness_when_workbench_switches(self):
  from server.lab_training import train
  router=await self.routed_method();data=dataset();data['action_contracts']=router['action_contracts']
  key=self.service.store.put('policies',{'policy':train(data,{'dataset_id':'fixture'})})
  self.agent.config.router.enabled=False;self.agent.config.harness='codex_cli';self.agent.config.provider='codex'
  body={'context':data['samples'][0]['context'],'actions':['a','b'],'router_hash':router['hash'],'method_id':router['method_id']}
  r=await self.client.post(f'/api/lab/policies/{key}/adopt',json=body)
  self.assertEqual(r.status_code,200,r.text);self.assertEqual(self.agent.configured,0);self.assertFalse(self.agent.config.router.enabled)
 async def test_busy_and_forged_path(self):
  self.busy=True;r=await self.client.post('/api/lab/train',json={'dataset_id':'dataset-'+'f'*32});self.assertEqual(r.status_code,404)
  r=await self.client.get('/api/lab/records/jobs/job-'+'e'*32);self.assertEqual(r.status_code,404)
 async def test_rename_preserves_active_and_queued_job_names_after_progress_saves(self):
  records={}
  for status in ('running','queued'):
   key='job-'+('a' if status=='running' else 'b')*32
   row={'id':key,'kind':'evaluation','status':status,'spec':{'seeds':[42]},
        'frozen_plan':{'method_hash':'archived'},'plan_hash':'evidence'}
   self.service.store.put('jobs',row,key);records[status]=row
  self.service.jobs.current=records['running']
  self.service.jobs.pending.append({'job':records['queued'],'operation':None})
  try:
   for status,row in records.items():
    path='/api/lab/jobs/'+row['id']+'/rename'
    denied=await self.client.post(path,json={'name':'名称'},headers={'Origin':'https://bad.invalid'})
    self.assertEqual(denied.status_code,403)
    self.assertEqual((await self.client.post(path,json={'name':'跨\n行'})).status_code,422)
    renamed=await self.client.post(path,json={'name':'  中期对照 '+status+'  ','expected_name':None})
    self.assertEqual(renamed.status_code,200,renamed.text)
    self.service.jobs.save(row)
    actual=self.service.store.get('jobs',row['id'])
    self.assertEqual(actual['display_name'],'中期对照 '+status)
    self.assertEqual(actual['frozen_plan'],{'method_hash':'archived'})
    self.assertEqual(actual['spec'],{'seeds':[42]})
    self.assertEqual(actual['plan_hash'],'evidence')
    self.assertEqual((await self.client.post(path,json={'name':'覆盖旧名称','expected_name':None})).status_code,409)
   keys=[row['id'] for row in records.values()]
   self.assertFalse((await self.client.post('/api/lab/jobs/delete',json={'job_ids':keys})).is_success)
  finally:
   self.service.jobs.pending.clear()
 async def test_inspector_filters_all_rows_and_reads_one_complete_round(self):
  from server import runlog
  run_id='20261119T100000-abcdef0000'
  with mock.patch.object(runlog,'RUNS',Path(self.tmp.name)/'runs'):
   folder=runlog.RUNS/run_id;folder.mkdir(parents=True)
   import json
   events=[
    ('start',{'task':'Stack bowls.'}),
    ('round_start',{'round':3}),
    ('inference',{'round':3,'call_id':'model-call','model':'fixture','public_text':'Ready.',
                   'reasoning':{'text':'Saved summary.'},'started_at':'2026-11-19T10:00:02+00:00'}),
    ('round_end',{'round':3,'status':'complete'}),
    ('tool_call',{'round':9,'name':'actor_act','arguments':{'active_groups':['left']}}),
    ('round_start',{'round':9}),
    ('tool_result',{'round':9,'name':'actor_act','result':{'status':'queued'}}),
    ('round_end',{'round':9,'status':'complete'}),
    ('finish',{}),
   ]
   log=folder/'events.jsonl'
   log.write_text(''.join(json.dumps({'event':kind,'data':data,'timestamp':f'2026-11-19T10:00:0{i}+00:00'})+'\n'
                           for i,(kind,data) in enumerate(events)), encoding='utf-8')
   url='/api/lab/runs/'+run_id+'/interactions'
   response=await self.client.get(url,params={'index':'true'})
   self.assertEqual(response.status_code,200,response.text)
   data=response.json()
   self.assertEqual([(r['round'],r['model_count'],r['tool_count']) for r in data['index']],[(9,0,1),(3,1,0)])
   self.assertEqual(data['task_instruction'],'Stack bowls.')
   self.assertEqual(data['round']['round'],3)
   self.assertNotIn('execution_trace',data)
   response=await self.client.get(url,params={'round':9})
   data=response.json()
   self.assertNotIn('index',data)
   self.assertEqual(data['round']['tools'][0]['receipt']['data']['result']['status'],'queued')
   self.assertEqual(data['round']['tools'][0]['key'],'tool:9:1')
   response=await self.client.get(url,params={'view':'trace'})
   self.assertIn('tool:9:1',[s['id'] for s in response.json()['execution_trace']['spans']])
   self.assertEqual((await self.client.get(url,params={'round':0})).status_code,422)
   self.assertEqual((await self.client.get(url,params={'round':5})).json()['round'],None)
 async def test_plan_create_list_detail_and_launch_share_the_storage_identity(self):
  method_id='method-'+'d'*24
  method={'id':method_id,'method_id':method_id,'recipe':{'name':'回归测试','mode':'agent','agent':{},'controller':{'workflow':'lab'}}}
  catalog={'backend':'mujoco','models':['panda'],'protocol':'platform-catalog',
   'runtime':{'profile':'fixture'},'items':[{'key':'s/t0','scene_id':'s','task_id':'t0',
    'scene_name':'S','name':'T0','supported':True,'instruction':'fixture'}]}
  spec={'backend':'mujoco','robot':'panda','method_ids':[method_id],
   'tasks':['s/t0'],'seeds':[42],'record_video':False}
  with mock.patch('server.lab_api.evaluation_catalog',return_value=catalog),\
       mock.patch('server.artifacts.verify_method',return_value=method):
   created=await self.client.post('/api/lab/plans',json=spec)
  self.assertEqual(created.status_code,200,created.text)
  plan=created.json();key=plan['id'];self.assertTrue(plan['created_at'])
  stored=self.service.store.get('plans',key)
  self.assertNotIn('id',stored)  # Reproduce the actual persisted record format.
  listed=(await self.client.get('/api/lab/records/plans')).json()
  detail=(await self.client.get('/api/lab/records/plans/'+key)).json()
  self.assertEqual(listed[0]['id'],key);self.assertNotIn('attempts',listed[0])
  self.assertEqual(detail,{**stored,'id':key});self.assertEqual(len(detail['attempts']),1)
  self.assertEqual({name:plan[name] for name in detail},detail)
  with mock.patch.object(self.service,'_launch_plan',new_callable=mock.AsyncMock,return_value={'id':'job-fixture'}) as launch:
   started=await self.client.post('/api/lab/evaluate',json={'plan_id':detail['id'],'name':'  叠碗对照试验  '})
  self.assertEqual(started.status_code,200,started.text)
  self.assertEqual(launch.await_args.args[0],detail)
  self.assertEqual(launch.await_args.kwargs['display_name'],'叠碗对照试验')
  self.assertEqual(self.service.store.get('plans',key),stored)
 async def test_legacy_plan_details_recover_id_without_rewriting_data(self):
  stored={'created_at':'2026-11-15T00:00:00Z','attempts':[{'key':'s/t0','seed':42}]}
  key=self.service.store.put('plans',stored)
  before=self.service.store.path('plans',key).read_bytes()
  detail=await self.client.get('/api/lab/records/plans/'+key)
  self.assertEqual(detail.status_code,200,detail.text)
  self.assertEqual(detail.json(),dict(stored,id=key))
  self.assertEqual(self.service.store.path('plans',key).read_bytes(),before)
  self.assertEqual(len(self.service.store.list('plans')),1)
 async def test_training_and_lab_adoption_can_run_alongside_workbench(self):
  self.busy=True
  router=await self.routed_method();data=dataset();data['action_contracts']=router['action_contracts']
  r=await self.client.post('/api/lab/datasets',json=data);self.assertEqual(r.status_code,200,r.text)
  r=await self.client.post('/api/lab/train',json={'dataset_id':r.json()['id']});self.assertEqual(r.status_code,200,r.text)
  job_id=r.json()['id'];await self.service.jobs.task
  job=self.service.store.get('jobs',job_id);self.assertEqual(job['status'],'completed')
  body={'context':data['samples'][0]['context'],'actions':['a','b'],'router_hash':router['hash'],'method_id':router['method_id']}
  r=await self.client.post('/api/lab/policies/'+job['policy_id']+'/adopt',json=body)
  self.assertEqual(r.status_code,200,r.text);self.assertEqual(self.agent.configured,0)
 async def test_batch_delete_jobs_is_atomic_and_never_removes_active_or_unconfirmed(self):
  terminal=self.service.store.put('jobs',{'kind':'evaluation','status':'completed','created_at':'2026-11-13T00:00:00Z'})
  terminal_two=self.service.store.put('jobs',{'kind':'evaluation','status':'failed','created_at':'2026-11-13T00:01:00Z'})
  active=self.service.store.put('jobs',{'kind':'evaluation','status':'running','created_at':'2026-11-13T00:02:00Z'})
  unconfirmed=self.service.store.put('jobs',{'kind':'vla_remote','status':'unconfirmed','created_at':'2026-11-13T00:03:00Z'})
  for status in ('running','unconfirmed'):
   key=active if status=='running' else unconfirmed
   r=await self.client.post('/api/lab/jobs/delete',json={'job_ids':[terminal,key]})
   self.assertEqual(r.status_code,400,r.text)
   self.assertTrue(self.service.store.path('jobs',terminal).exists())
   self.assertTrue(self.service.store.path('jobs',key).exists())
  missing='job-'+'f'*32
  r=await self.client.post('/api/lab/jobs/delete',json={'job_ids':[terminal,missing]})
  self.assertEqual(r.status_code,404)
  self.assertTrue(self.service.store.path('jobs',terminal).exists())
  r=await self.client.post('/api/lab/jobs/delete',json={'job_ids':[terminal,terminal_two]})
  self.assertEqual(r.status_code,200,r.text)
  self.assertEqual(r.json(),{'deleted':[terminal,terminal_two],'evidence_retained':True})
  for key in (terminal,terminal_two):self.assertFalse(self.service.store.path('jobs',key).exists())
 async def test_csv_formula_and_unknown_preserved(self):
  key=self.service.store.put('jobs',{'attempts':[{'task_id':'=unsafe','status':'not_run','success':None}]})
  r=await self.client.get('/api/lab/jobs/'+key+'/csv');self.assertIn("'=unsafe",r.text);self.assertNotIn('True',r.text)
 async def test_retest_task_creates_new_job_with_original_seeds(self):
  self.busy=True  # Independent evaluation must not seize the workbench.
  method_id='method-'+'a'*24
  method={'id':method_id,'method_id':method_id,'recipe':{'mode':'agent','agent':{}}}
  catalog={'backend':'mujoco','models':['panda'],'protocol':'platform-catalog',
   'runtime':{'profile':'fixture'},'items':[{'key':'s/t0','scene_id':'s','task_id':'t0',
    'scene_name':'S','name':'T0','supported':True,'instruction':'fixture'}]}
  spec={'backend':'mujoco','robot':'panda','method_id':method_id,'method_ids':[method_id],
   'tasks':['s/t0'],'seeds':[1,2],'protocol':'platform-catalog','max_steps':30,
   'max_sim_time_s':60,'max_wall_time_s':3600,'record_video':False,'official_adapters':{}}
  original=self.service.store.put('jobs',{'kind':'evaluation','status':'failed','spec':spec,
   'suite':'platform-catalog','methods':{method_id:method},'attempts':[
    {'method_id':method_id,'key':'s/t0','task_id':'t0','seed':1,'status':'failed'},
    {'method_id':method_id,'key':'s/t0','task_id':'t0','seed':2,'status':'failed'}]})
  class Executor:
   async def run(self,plan,item,update):
    update('running',{})
    return {'status':'completed','success':True,'evaluation_valid':True,'elapsed_s':.1}
   async def close(self):pass
  self.service.preflight=lambda *_:{}
  self.service.executor_factory=lambda:Executor()
  with mock.patch('server.lab_api.evaluation_catalog',return_value=catalog),\
       mock.patch('server.artifacts.verify_method',return_value=method):
   r=await self.client.post(f'/api/lab/jobs/{original}/retest',
    json={'method_id':method_id,'task_key':'s/t0'})
  self.assertEqual(r.status_code,200,r.text)
  created=r.json()
  await self.service.jobs.task
  retested=self.service.store.get('jobs',created['id'])
  self.assertEqual(retested['status'],'completed')
  self.assertEqual({item['seed'] for item in retested['attempts']},{1,2})
  self.assertEqual(retested['selected_count'],1)
 async def test_retest_all_recreates_the_whole_task_seed_matrix(self):
  method_id='method-'+'b'*24
  method={'id':method_id,'method_id':method_id,'recipe':{'mode':'agent','agent':{}}}
  catalog={'backend':'mujoco','models':['panda'],'protocol':'platform-catalog',
   'runtime':{'profile':'fixture'},'items':[
    {'key':'s/t0','scene_id':'s','task_id':'t0','scene_name':'S','name':'T0','supported':True,'instruction':'fixture'},
    {'key':'s/t1','scene_id':'s','task_id':'t1','scene_name':'S','name':'T1','supported':True,'instruction':'fixture'}]}
  spec={'backend':'mujoco','robot':'panda','method_id':method_id,'method_ids':[method_id],
   'tasks':['s/t0','s/t1'],'seeds':[1,2],'protocol':'platform-catalog','max_steps':30,
   'max_sim_time_s':60,'max_wall_time_s':3600,'record_video':False,'official_adapters':{}}
  original=self.service.store.put('jobs',{'kind':'evaluation','status':'completed','spec':spec,
   'suite':'platform-catalog','methods':{method_id:method},'attempts':[
    {'method_id':method_id,'key':key,'task_id':key.split('/')[1],'seed':seed,'status':'failed'}
    for key in ('s/t0','s/t1') for seed in (1,2)] + [
    {'method_id':method_id,'key':'s/blocked','task_id':'blocked','seed':1,
     'status':'blocked','supported':False}]})
  class Executor:
   async def run(self,plan,item,update):
    update('running',{})
    return {'status':'completed','success':False,'evaluation_valid':True,'elapsed_s':.1}
   async def close(self):pass
  self.service.preflight=lambda *_:{}
  self.service.executor_factory=lambda:Executor()
  with mock.patch('server.lab_api.evaluation_catalog',return_value=catalog),\
       mock.patch('server.artifacts.verify_method',return_value=method):
   r=await self.client.post(f'/api/lab/jobs/{original}/retest-all',json={})
  self.assertEqual(r.status_code,200,r.text)
  created=r.json()
  await self.service.jobs.task
  retested=self.service.store.get('jobs',created['id'])
  self.assertEqual(retested['status'],'completed')
  self.assertEqual(len(retested['attempts']),4)
  self.assertEqual({(item['key'],item['seed']) for item in retested['attempts']},
   {('s/t0',1),('s/t0',2),('s/t1',1),('s/t1',2)})
 async def test_retest_failed_only_retries_failed_task_seed_pairs(self):
  method_id='method-'+'c'*24
  method={'id':method_id,'method_id':method_id,'recipe':{'mode':'agent','agent':{}}}
  catalog={'backend':'mujoco','models':['panda'],'protocol':'platform-catalog',
   'runtime':{'profile':'fixture'},'items':[
    {'key':'s/t0','scene_id':'s','task_id':'t0','scene_name':'S','name':'T0','supported':True,'instruction':'fixture'},
    {'key':'s/t1','scene_id':'s','task_id':'t1','scene_name':'S','name':'T1','supported':True,'instruction':'fixture'}]}
  spec={'backend':'mujoco','robot':'panda','method_id':method_id,'method_ids':[method_id],
   'tasks':['s/t0','s/t1'],'seeds':[1,2],'protocol':'platform-catalog','max_steps':30,
   'max_sim_time_s':60,'max_wall_time_s':3600,'record_video':False,'official_adapters':{}}
  original=self.service.store.put('jobs',{'kind':'evaluation','status':'completed','spec':spec,
   'suite':'platform-catalog','methods':{method_id:method},'attempts':[
    {'method_id':method_id,'key':'s/t0','task_id':'t0','seed':1,'status':'failed','error':'fixture failure'},
    {'method_id':method_id,'key':'s/t0','task_id':'t0','seed':2,'status':'completed'},
    {'method_id':method_id,'key':'s/t1','task_id':'t1','seed':1,'status':'timed_out',
     'limit_reached':'max_wall_time','error':'单任务墙钟预算已耗尽。'},
    {'method_id':method_id,'key':'s/t1','task_id':'t1','seed':2,'status':'failed','error':'fixture failure'}]})
  class Executor:
   async def run(self,plan,item,update):
    update('running',{})
    return {'status':'completed','success':True,'evaluation_valid':True,'elapsed_s':.1}
   async def close(self):pass
  self.service.preflight=lambda *_:{}
  self.service.executor_factory=lambda:Executor()
  with mock.patch('server.lab_api.evaluation_catalog',return_value=catalog),\
       mock.patch('server.artifacts.verify_method',return_value=method):
   r=await self.client.post(f'/api/lab/jobs/{original}/retest-failed',json={})
  self.assertEqual(r.status_code,200,r.text)
  created=r.json()
  await self.service.jobs.task
  retested=self.service.store.get('jobs',created['id'])
  self.assertEqual(retested['status'],'completed')
  self.assertEqual({(item['key'],item['seed']) for item in retested['attempts']},
   {('s/t0',1),('s/t1',2)})
 async def test_unknown_remote_submit_retained_no_repeat(self):
  calls=[]
  def transport(req):
   calls.append((req.method,req.url.path))
   if req.url.path=='/capabilities':return httpx.Response(200,json={'protocol':'tieract-vla-training-v1','training':True,'operations':['submit','query','cancel']})
   if req.method=='POST':raise httpx.ReadTimeout('fixture timeout')
   return httpx.Response(200,json={'protocol':'tieract-vla-training-v1','job_id':'fixture-remote','status':'running'})
  self.service.remote=RemoteTrainer(httpx.MockTransport(transport));self.service.remote.configure({'endpoint':'https://fixture.invalid','api_key':'hidden-fixture'})
  r=await self.client.post('/api/lab/vla/jobs',json={'dataset_ref':'fixture-dataset','base_model':'fixture'});self.assertEqual(r.status_code,400)
  rows=self.service.store.list('jobs');self.assertEqual(rows[0]['status'],'unconfirmed');self.assertNotIn('hidden-fixture',str(rows))
  r=await self.client.post('/api/lab/vla/jobs/'+rows[0]['id']+'/query',json={});self.assertEqual(r.status_code,200,r.text)
  self.assertEqual(len([c for c in calls if c[0]=='POST']),1)
 async def test_remote_restart_requires_original_endpoint(self):
  key=self.service.store.put('jobs',{'kind':'vla_remote','status':'running','remote_id':'fixture','endpoint_hash':digest('https://original.invalid')})
  self.service.recover();self.assertEqual(self.service.store.get('jobs',key)['status'],'unconfirmed')
  r=await self.client.post('/api/lab/vla/config',json={'endpoint':'https://different.invalid'});self.assertEqual(r.status_code,400)


class RemoteTests(unittest.IsolatedAsyncioTestCase):
 async def test_protocol_credentials_no_redirect_and_cancel(self):
  calls=[]
  def reply(req):
   calls.append(req);self.assertEqual(req.headers['Authorization'],'Bearer fixture-key')
   if req.url.path.endswith('/capabilities'):return httpx.Response(200,json={'protocol':'tieract-vla-training-v1','training':True,'operations':['submit','query','cancel']})
   return httpx.Response(200,json={'protocol':'tieract-vla-training-v1','job_id':'fixture','status':'cancelled' if req.url.path.endswith('/cancel') else 'running','metrics':{'steps':1},'api_key':'secret-must-not-return'})
  r=RemoteTrainer(httpx.MockTransport(reply));r.configure({'endpoint':'https://fixture.invalid','api_key':'fixture-key'})
  j=await r.submit({'dataset_ref':'fixture','base_model':'fixture'},'job-'+'1'*32);self.assertEqual(j['status'],'running');self.assertNotIn('api_key',j)
  self.assertEqual((await r.cancel('fixture'))['status'],'cancelled');self.assertEqual(len(calls),3)
  r.transport=httpx.MockTransport(lambda _:httpx.Response(302,headers={'location':'https://other.invalid'}))
  with self.assertRaisesRegex(ValueError,'302'):await r.ready()
 async def test_reject_unknown_protocol_nonfinite_metrics_and_url_credentials(self):
  with self.assertRaises(ValueError):RemoteConfig(endpoint='https://user:pass@fixture.invalid')
  with self.assertRaises(ValueError):RemoteTrainer.status({'job_id':'x','status':'completed','metrics':{'loss':float('nan')}})
  with self.assertRaises(ValueError):RemoteTrainer.status({'job_id':'../x','status':'completed'})
