"""Isolated CPU contracts. No external model, SDK or production workspace calls."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import httpx
from fastapi import FastAPI
from server.lab_evaluation import freeze_plan,aggregate,NativeExecutor,catalog_contract
from server.lab_store import Store,digest
from server.lab_jobs import LabJobs
from server.lab_api import LabService
from server.lab_methods import agent_config,credentials_for,public_state
from server.lab_remote import RemoteTrainer,validate_schema,validate_parameters
from server.agent import AgentConfig
from server.policy import PolicyConfig
from server.artifacts import MethodRecipe
from tests.test_lab_api import FakeAgent
from tests.test_lab_jobs import SPEC,CAT,METHOD
from tests.test_lab_native_contract import WorkerFixture

MID2='method-'+'b'*24

class MatrixTests(unittest.TestCase):
 def test_same_tasks_seeds_budgets_complete_cross_product(self):
  methods=[METHOD,dict(METHOD,id=MID2)]
  p=freeze_plan(SPEC|{'method_ids':[METHOD['id'],MID2]},CAT,methods,'config')
  self.assertEqual(p['schema_version'],'tieract-bench-plan-v2');self.assertEqual(len(p['attempts']),12)
  self.assertEqual({(a['key'],a['seed'],a['method_id']) for a in p['attempts']},{(f's/t{i}',s,m) for i in range(3) for s in (1,2) for m in (METHOD['id'],MID2)})
  methods[0]['test-transient']=True
  try:self.assertNotIn('test-transient',p['methods'][METHOD['id']])
  finally:METHOD.pop('test-transient')
 def test_unknown_validity_and_incomplete_are_not_final_success(self):
  rows=[{'key':'t','status':'completed','success':True},{'key':'t','status':'not_run'}]
  a=aggregate(rows);self.assertIsNone(a['final_success_rate']);self.assertEqual(a['valid_evaluations'],0);self.assertEqual(a['successes'],0)
 def test_known_cost_unknown_tokens_and_scores_do_not_mix(self):
  rows=[{'key':'a','status':'completed','evaluation_valid':True,'success':True,'score':10,'score_definition':'a/native','cost':{'status':'complete','amount_usd':0},'usage':{'input_tokens':3},'timing':{'inference_calls':1}},
        {'key':'b','status':'failed','score':99,'score_definition':'b/native','cost':{},'usage':None}]
  a=aggregate(rows);self.assertEqual(a['final_success_rate'],.5);self.assertEqual(a['cost_known_usd'],0);self.assertEqual(a['cost_unknown_attempts'],1)
  self.assertEqual(a['tokens']['total_tokens']['missing_attempts'],2);self.assertEqual(len(a['native_scores']),1);self.assertEqual(a['request_records']['known'],1)
 def test_catalog_identity_ignores_only_runtime_timestamp(self):
  a=deepcopy(CAT);b=deepcopy(CAT);b['runtime']['last_success']='later';self.assertEqual(catalog_contract(a),catalog_contract(b))
  b['items'][0]['supported']=False;self.assertNotEqual(catalog_contract(a),catalog_contract(b))
 def test_autonomous_allowed_only_as_pure_agent(self):
  MethodRecipe(name='autonomous',mode='agent',agent={'harness_mode':'autonomous'})
  with self.assertRaises(ValueError):MethodRecipe(name='bad',mode='hybrid',agent={'harness_mode':'autonomous'})
 def test_official_incompatible_keeps_all_blocked_items(self):
  from server.lab_official import prepare_attempts
  from server.lab_evaluation import BenchSpec
  spec=BenchSpec(**(SPEC|{'backend':'libero','protocol':'official-protocol'}));items=deepcopy(CAT['items'])
  for item in items:item['method_id']=METHOD['id']
  prepare_attempts(spec,items);self.assertEqual(len(items),3);self.assertTrue(all(x['supported'] is False for x in items))
 def test_official_research_runtime_cannot_claim_5_1(self):
  from server.lab_official import prepare_attempts
  from server.lab_evaluation import BenchSpec
  spec=BenchSpec(**(SPEC|{'backend':'robodojo','robot':'arx_x5','seeds':[0],'protocol':'official-protocol'}))
  rows=[{'key':'stack_bowls','task_id':'stack_bowls','seed':0,'method_id':METHOD['id']}]
  with patch('server.robodojo.runtime_config',return_value={'profile':'isaacsim62-research'}),patch('server.robodojo.readiness',return_value={'ready':True}):prepare_attempts(spec,rows)
  self.assertFalse(rows[0]['supported']);self.assertIn('不等价',rows[0]['reason'])
 def test_research_runtime_advertises_platform_but_blocks_official_catalog(self):
  from server.lab_evaluation import platform_catalog
  from server.lab_official import official_catalog
  runtime={'backends':[{'id':'robodojo','profile':'isaacsim62-research','isaacsim_version':'6.2.0',
                        'benchmark_equivalent':False,'dependencies_ready':True}]}
  with patch('server.simulators.supported_catalog',return_value=({'arx_x5':{}},{'fixture':{'tasks':['stack_bowls'],'supported':True}},{'stack_bowls':{'supported':True}})), \
       patch('server.simulators.catalog',return_value=runtime), \
       patch('server.robodojo.runtime_config',return_value={'profile':'isaacsim62-research'}), \
       patch('server.robodojo.readiness',return_value={'ready':True}):
   platform=platform_catalog('robodojo');official=official_catalog('robodojo')
  self.assertTrue(platform['protocols']['platform-catalog']['available'])
  self.assertFalse(platform['protocols']['official-protocol']['available'])
  self.assertFalse(platform['protocols']['official-protocol']['planning_available'])
  self.assertIn('不等价',platform['protocols']['official-protocol']['reason'])
  self.assertEqual(len(official['items']),54);self.assertTrue(all(item['supported'] is False for item in official['items']))
  self.assertFalse(official['protocols']['official-protocol']['planning_available'])
  self.assertIn('不等价',official['items'][0]['reason'])

class ControllerTests(unittest.IsolatedAsyncioTestCase):
 async def test_agent_action_autonomous_router_and_policy_use_own_controllers(self):
  seen=[]
  class Controller:
   def __init__(self,worker,**kw):self.task=None;self.kind=type(self).__name__
   def configure(self,c):self.config=c
   async def start(self,r):seen.append((self.kind,self.config,r))
   async def stop(self):pass
   def snapshot(self):return {'active':False,'status':'limit'}
  class Agent(Controller):pass
  class Policy(Controller):pass
  class Hybrid(Controller):
   async def start(self,r):seen.append(('Hybrid',None,r))
  for mode,harness in [('agent','action'),('agent','autonomous'),('policy','action'),('hybrid','action')]:
   recipe={'mode':mode,'agent':{'harness_mode':harness,'harness':'workbench','provider':'compatible','router':{'enabled':True,'targets':[{'id':'a','provider':'compatible','model':'x','base_url':'https://x.invalid/v1','weight':1}]}},'policy':{'kind':'vla','model':'x','endpoint':'https://x.invalid/policy'}}
   if harness=='autonomous':recipe['agent'].update(harness='codex_cli',provider='codex',router={'enabled':False,'targets':[]})
   plan=freeze_plan(SPEC,CAT,dict(METHOD,recipe=recipe));worker=WorkerFixture();executor=NativeExecutor(lambda:worker,{'router_api_keys':{'a':'fixture-router-key'}})
   with patch('server.agent.AgentController',Agent),patch('server.policy.PolicyController',Policy),patch('server.composition.CompositionController',Hybrid):
    try:result=await executor.run(plan,{'task_id':'t0','scene_id':'s','seed':1},lambda *a:None)
    finally:await executor.close()
   self.assertTrue(result['evaluation_valid']);self.assertFalse(result['success']);self.assertTrue(worker.shutdown.is_set())
  self.assertEqual([s[0] for s in seen],['Agent','Agent','Policy','Hybrid'])
  self.assertEqual(seen[0][1].router.targets[0].api_key.get_secret_value(),'fixture-router-key')
  self.assertEqual(seen[1][1].harness_mode,'autonomous');self.assertEqual(seen[2][1].max_chunks,30)
 async def test_matrix_job_dispatch_and_old_plan_remain_supported(self):
  seen=[]
  class Executor:
   async def run(self,p,i,u):seen.append(p['spec']['method_id']);return {'status':'completed','evaluation_valid':True,'success':False}
   async def close(self):pass
  with tempfile.TemporaryDirectory() as d:
   jobs=LabJobs(Store(d));methods={METHOD['id']:METHOD,MID2:dict(METHOD,id=MID2)}
   plan=freeze_plan(SPEC|{'method_ids':list(methods),'tasks':['s/t1'],'seeds':[1]},CAT,list(methods.values()))
   job=jobs.benchmark(plan,Executor,methods.__getitem__);await jobs.task
   result=jobs.store.get('jobs',job['id']);self.assertEqual(seen,list(methods));self.assertEqual(len(result['tasks']),2)
   old=freeze_plan(SPEC|{'tasks':['s/t1'],'seeds':[1]},CAT,METHOD)
   for k in ('methods','method_hashes'):old.pop(k)
   old['schema_version']='tieract-bench-plan-v1';job=jobs.benchmark(old,Executor,methods.__getitem__);await jobs.task
   self.assertEqual(jobs.store.get('jobs',job['id'])['status'],'completed')

class CaptureApiTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.temp=tempfile.TemporaryDirectory();self.agent=FakeAgent();self.saved=0
  self.policy=SimpleNamespace(configs={'vla':PolicyConfig(kind='vla',model='fixture-vla',endpoint='https://fixture.invalid/policy',api_key='fixture-policy-key')})
  self.service=LabService(lambda:None,self.agent,SimpleNamespace(runtime_credentials={}),lambda:False,lambda _:None,Store(Path(self.temp.name)/'lab'),policy=self.policy,persist=lambda:setattr(self,'saved',self.saved+1))
  from server import artifacts
  self.patches=[patch.object(artifacts,'METHODS',Path(self.temp.name)/'methods'),patch.object(artifacts,'version_materials',return_value=({'fixture':'sha'},{}))]
  for p in self.patches:p.start()
  app=FastAPI();app.include_router(self.service.mount());self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://fixture')
 async def asyncTearDown(self):
  await self.client.aclose();await self.service.close()
  for p in self.patches:p.stop()
  self.temp.cleanup()
 async def capture(self):
  recipe={'name':'Router baseline','mode':'agent','agent':self.agent.config.model_dump(exclude={'api_key','harness_api_key'})}
  res=await self.client.post('/api/lab/methods',json={'recipe':recipe,'credentials':{'router_api_keys':{'a':'lab-secret-a','b':'lab-secret-b'}}})
  self.assertEqual(res.status_code,200,res.text);return res.json()['id']
 async def test_frozen_router_has_only_lab_keys_and_no_workbench_write(self):
  mid=await self.capture();self.assertEqual(self.saved,0)
  self.assertEqual(self.service.method_credentials.get(mid)['router_api_keys'],{'a':'lab-secret-a','b':'lab-secret-b'})
  for f in Path(self.temp.name).rglob('*.json'):self.assertNotIn('lab-secret-',f.read_text())
  from server.artifacts import verify_method
  method=verify_method(mid)
  config=agent_config(method['recipe']['agent'],self.service.preflight(method,'panda'))
  self.assertEqual(config.router.targets[0].api_key.get_secret_value(),'lab-secret-a')
  self.assertEqual(self.agent.config.router.targets[0].api_key.get_secret_value(),'fixture-secret')
 async def test_implicit_capture_is_rejected_without_echoing_workbench(self):
  result=(await self.client.get('/api/lab/methods')).json()
  self.assertEqual(result['methods'],[])
  response=await self.client.post('/api/lab/methods/capture',json={'name':'old','config_hash':'a'*64})
  self.assertEqual(response.status_code,422)
 async def test_workbench_change_cannot_invalidate_saved_plan(self):
  mid=await self.capture()
  with patch('server.lab_api.evaluation_catalog',return_value=CAT):
   res=await self.client.post('/api/lab/plans',json=SPEC|{'method_id':mid});self.assertEqual(res.status_code,200,res.text)
   before=self.service.store.path('plans',res.json()['id']).read_bytes()
   self.agent.config.model='new-config'
   with patch.object(self.service.jobs,'benchmark',return_value={'id':'fixture'}) as run:
    result=await self.client.post('/api/lab/evaluate',json={'plan_id':res.json()['id']})
    self.assertEqual(result.status_code,200,result.text);run.assert_called_once()
   self.assertEqual(self.service.store.path('plans',res.json()['id']).read_bytes(),before)
 async def test_zero_runnable_official_plan_is_rejected_before_job(self):
  mid=await self.capture()
  cat={'backend':'robodojo','protocol':'official-protocol','models':['arx_x5'],'scope':'fixture',
       'runtime':{'id':'robodojo','profile':'isaacsim62-research','isaacsim_version':'6.2.0','benchmark_equivalent':False},
       'items':[{'key':'stack_bowls','task_id':'stack_bowls','scene_id':'stack_bowls','supported':True}],'protocols':{}}
  spec=SPEC|{'backend':'robodojo','robot':'arx_x5','method_id':mid,'seeds':[0],'protocol':'official-protocol'}
  with patch('server.lab_official.official_catalog',return_value=cat), \
       patch('server.robodojo.runtime_config',return_value={'profile':'isaacsim62-research'}), \
       patch('server.robodojo.readiness',return_value={'ready':True}):
   frozen=await self.client.post('/api/lab/plans',json=spec);self.assertEqual(frozen.status_code,200,frozen.text)
   self.assertTrue(all(item['supported'] is False and '不等价' in item['reason'] for item in frozen.json()['attempts']))
   result=await self.client.post('/api/lab/evaluate',json={'plan_id':frozen.json()['id']})
  self.assertEqual(result.status_code,409,result.text);self.assertIn('不等价',result.text);self.assertIn('不会自动改写',result.text)
  self.assertIsNone(self.service.jobs.task);self.assertEqual(self.service.store.list('jobs'),[])
 async def test_changed_target_endpoint_never_inherits_other_target_key(self):
  recipe={'agent':self.agent.config.model_dump()};recipe['agent']['router']['targets'][0]['base_url']='https://elsewhere.invalid/v1'
  creds=credentials_for(recipe,self.agent,self.policy);self.assertNotIn('a',creds['router_api_keys']);self.assertIn('b',creds['router_api_keys'])
 async def test_policy_capture_no_key_export(self):
  cfg=self.policy.configs['vla'].model_dump(exclude={'api_key'})
  res=await self.client.post('/api/lab/methods',json={'recipe':{'name':'VLA','mode':'policy','policy':cfg},'credentials':{'policy_api_key':'lab-policy-key'}})
  self.assertEqual(res.status_code,200,res.text);self.assertNotIn('lab-policy-key',res.text)
  self.assertEqual(self.service.method_credentials.get(res.json()['id'])['policy_api_key'],'lab-policy-key')
 async def test_method_detail_derivation_is_public_and_source_stays_immutable(self):
  mid=await self.capture();detail_response=await self.client.get(f'/api/lab/methods/{mid}')
  self.assertEqual(detail_response.status_code,200,detail_response.text);detail=detail_response.json()
  self.assertEqual(detail['id'],mid);self.assertEqual(detail['evolution_generation'],0);self.assertIn('recipe',detail)
  self.assertNotIn('fixture-secret',detail_response.text);source_recipe=deepcopy(detail['recipe'])
  recipe=deepcopy(source_recipe);recipe['controller']={'fixture_note':'child-only'}
  result=await self.client.post(f'/api/lab/methods/{mid}/derive',json={'name':'Router child','change_summary':'调整说明','recipe':recipe})
  self.assertEqual(result.status_code,200,result.text);child=result.json()
  self.assertNotEqual(child['id'],mid);self.assertEqual(child['parent_id'],mid);self.assertEqual(child['evolution_generation'],1)
  self.assertEqual(child['change_summary'],'调整说明');self.assertEqual(child['recipe']['controller'],{'fixture_note':'child-only','workflow':'lab'})
  source=(await self.client.get(f'/api/lab/methods/{mid}')).json();self.assertEqual(source['recipe'],source_recipe)
  self.assertNotIn('fixture-secret',result.text)
  versions=(await self.client.get('/api/lab/methods')).json()['methods'];self.assertEqual({row['id'] for row in versions},{mid,child['id']})
  unsafe=deepcopy(source_recipe);unsafe['agent']['api_key']='must-not-persist'
  rejected=await self.client.post(f'/api/lab/methods/{mid}/derive',json={'name':'unsafe','recipe':unsafe})
  self.assertEqual(rejected.status_code,400);self.assertNotIn('must-not-persist',rejected.text);self.assertEqual(len((await self.client.get('/api/lab/methods')).json()['methods']),2)
 async def test_batch_delete_method_versions_preserves_active_versions(self):
  mid=await self.capture();source=await self.client.get(f'/api/lab/methods/{mid}');child=await self.client.post(
   f'/api/lab/methods/{mid}/derive',json={'name':'child','change_summary':'delete contract','recipe':source.json()['recipe']})
  child_id=child.json()['id']
  self.service.jobs.current={'id':'job-'+'d'*32,'status':'running','methods':{child_id:{}}}
  active=await self.client.post('/api/lab/methods/delete',json={'method_ids':[child_id]})
  self.assertEqual(active.status_code,400);self.assertIn('正在使用',active.text)
  self.service.jobs.current=None
  duplicate=await self.client.post('/api/lab/methods/delete',json={'method_ids':[child_id,child_id]})
  self.assertEqual(duplicate.status_code,400)
  parent=await self.client.post('/api/lab/methods/delete',json={'method_ids':[mid]})
  self.assertEqual(parent.status_code,200,parent.text)
  self.assertIn(child_id,{row['id'] for row in (await self.client.get('/api/lab/methods')).json()['methods']})
  deleted=await self.client.post('/api/lab/methods/delete',json={'method_ids':[child_id]})
  self.assertEqual(deleted.status_code,200,deleted.text)
  self.assertEqual(deleted.json(),{'deleted':[child_id],'credentials_removed':True})
  self.assertEqual((await self.client.get('/api/lab/methods')).json()['methods'],[])
  self.assertNotIn(mid,self.service.method_credentials);self.assertNotIn(child_id,self.service.method_credentials)

class RemoteV2Tests(unittest.IsolatedAsyncioTestCase):
 async def test_capability_rejects_undeclared_type_without_post(self):
  posts=[]
  def handler(r):
   if r.method=='POST':posts.append(r)
   return httpx.Response(200,json={'protocol':'tieract-vla-training-v1','training':True,'operations':['submit','query','cancel']})
  trainer=RemoteTrainer(httpx.MockTransport(handler));trainer.configure({'endpoint':'https://fixture.invalid'})
  with self.assertRaisesRegex(ValueError,'未声明'):await trainer.submit({'training_type':'llm','dataset_ref':'data','base_model':'x'},'job-'+'a'*32)
  self.assertEqual(posts,[])
 async def test_v2_parameters_job_reference_and_legacy_payload(self):
  bodies=[]
  def handler(r):
   if r.url.path=='/capabilities':return httpx.Response(200,json={'protocol':'tieract-training-v2','training':True,'operations':['submit','query','cancel'],'training_types':['wam','llm','router'],'parameter_schemas':{'llm':{'type':'object','properties':{'lr':{'type':'number','minimum':0,'maximum':1}},'required':['lr']}}})
   bodies.append(json.loads(r.content));return httpx.Response(200,json={'protocol':'tieract-training-v2','job_id':'fixture','status':'completed','metrics':{'loss':.1},'artifact_ref':'artifact-sha256-fixture'})
  trainer=RemoteTrainer(httpx.MockTransport(handler));trainer.configure({'endpoint':'https://fixture.invalid'})
  result=await trainer.submit({'training_type':'llm','dataset_ref':'dataset','base_model':'x','parameters':{'lr':.001}},'job-'+'a'*32)
  self.assertEqual(result['artifact_ref'],'artifact-sha256-fixture');self.assertEqual(bodies[0]['training_type'],'llm')
  with self.assertRaises(ValueError):await trainer.submit({'training_type':'llm','dataset_ref':'dataset','base_model':'x','parameters':{'lr':2}},'job-'+'b'*32)
  self.assertEqual(len(bodies),1)
 def test_schema_rejects_arbitrary_code_and_nested_objects(self):
  for bad in [{'$ref':'https://x.invalid'}, {'properties':{'x':{'type':'object'}}}]:
   with self.assertRaises(ValueError):validate_schema(bad)
  with self.assertRaises(ValueError):validate_parameters({'command':'sh'}, {})

class TrainingSelectionTests(unittest.IsolatedAsyncioTestCase):
 async def test_task_filter_retains_episode_split_and_kind_validation(self):
  from tests.test_lab_training import dataset
  with tempfile.TemporaryDirectory() as d:
   jobs=LabJobs(Store(d));data=dataset();key=jobs.store.put('datasets',{'data':data})
   task=data['samples'][0]['context'];selection='/'.join(task[k] for k in ('backend','robot','task_id'))
   with self.assertRaisesRegex(ValueError,'训练对象'):jobs.training({'dataset_id':key,'selection_kind':'tool' if data['selection_kind']!='tool' else 'router_target'})
   with self.assertRaisesRegex(ValueError,'不属于'):jobs.training({'dataset_id':key,'task_keys':['unknown/task/key']})
   result=jobs.training({'dataset_id':key,'selection_kind':data['selection_kind'],'task_keys':[selection]});await jobs.task
   row=jobs.store.get('jobs',result['id']);self.assertEqual(row['status'],'completed')
   policy=jobs.store.get('policies',row['policy_id'])['policy'];self.assertTrue(set(policy['split']['train_episodes']).isdisjoint(policy['split']['holdout_episodes']))
   self.assertEqual(policy['algorithm'],'tabular-contextual-mean-v1');self.assertEqual(policy['spec']['task_keys'],[selection])

class StaticWiringTests(unittest.TestCase):
 def test_production_lab_receives_policy_controller_and_shared_wrapper_is_opt_in(self):
  import ast
  root=Path(__file__).parents[1]
  tree=ast.parse((root/'server/app.py').read_text())
  node=next(n for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='LabService')
  policy=next(k.value for k in node.keywords if k.arg=='policy');self.assertEqual(policy.id,'policy')
  from server.composition import CompositionController
  self.assertIsNone(CompositionController(None).agent_config_resolver)
 def test_public_references_use_original_units_sources_and_do_not_include_private_rows(self):
  data=json.loads((Path(__file__).parents[1]/'server/lab_references.json').read_text())
  self.assertEqual(len(data['groups']),4)
  leaderboard=next(g for g in data['groups'] if g.get('track')=='sim')
  self.assertEqual(leaderboard['rows'][0]['Score (0–100)'],61.9)
  behavior=next(g for g in data['groups'] if g['benchmark']=='BEHAVIOR')
  self.assertAlmostEqual(behavior['rows'][0]['Q (0–1)'],.682838813963814)
  paper=next(g for g in data['groups'] if g['version']=='arXiv:2611.01560 / Table 1')
  self.assertEqual(sum('group' in row for row in paper['rows']),2)
  self.assertEqual(len(paper['rows'])-2,14)
  self.assertEqual(sum(row.get('kind')=='primary' for row in paper['rows']),3)
  self.assertEqual(sum(row.get('kind')=='reference' for row in paper['rows']),3)
  self.assertEqual(next(row for row in paper['rows'] if row.get('model')=='Qwen3.8-Flash-Next' and row.get('harness')=='uni-robot-agent')['Avg. SR / Score'],'25.00 / 31.39')
  for g in data['groups']:
   self.assertTrue(g['source'].startswith('https://'));self.assertEqual(len(g['source_sha256']),64)
   for row in g['rows']:self.assertNotIn('run_id',row)

class OfficialMetricsTests(unittest.TestCase):
 def test_native_batch_counts_are_not_boolean_task_success_or_cross_task_average(self):
  from server.lab_official import native_metrics
  item={'method_id':METHOD['id'],'task_id':'stack_bowls','key':'stack_bowls','status':'completed','attempt_unit':'task_seed_native_batch','native_expected_episodes':25,'native_score_definition':'robodojo/stack_bowls/reward (0–1)'}
  rows=[{'benchmark':{'episodes':[{'native_success':True,'score':1.},{'native_success':False,'score':.4}]}}]
  item['native_metrics']=native_metrics('robodojo',item,rows)
  other={**item,'task_id':'push_T','key':'push_T','native_score_definition':'robodojo/push_T/reward (0–1)','status':'blocked'};other.pop('native_metrics')
  result=aggregate([item,other]);self.assertIsNone(result['final_success_rate']);self.assertEqual(result['valid_evaluations'],0)
  groups=result['official_episode_groups'];self.assertEqual(len(groups),2);self.assertEqual(groups[0]['planned_episodes'],25);self.assertEqual(groups[0]['valid_episodes'],2);self.assertAlmostEqual(groups[0]['mean_score'],.7);self.assertEqual(groups[1]['valid_episodes'],0)

class EvidenceBoundaryTests(unittest.TestCase):
 def test_partial_known_cost_is_preserved_without_claiming_full_cost(self):
  a=aggregate([{'key':'t','status':'completed','evaluation_valid':True,'success':False,'cost':{'status':'partial','amount_usd':None,'known_amount_available':True,'known_amount_usd':.07}}])
  self.assertEqual(a['cost_known_usd'],.07);self.assertEqual(a['cost_unknown_attempts'],1);self.assertFalse(a['cost_complete'])
 def test_tool_credentials_match_endpoint_without_public_serialization(self):
  agent=SimpleNamespace(config=AgentConfig(provider='compatible',harness='workbench',autonomy_tools=[{'name':'fixture','model':'x','description':'fixture','endpoint':'https://x.invalid','api_key':'tool-memory-key'}]))
  recipe={'agent':public_state(agent)['agent']};creds=credentials_for(recipe,agent)
  restored=agent_config(recipe['agent'],creds);self.assertEqual(restored.autonomy_tools[0].api_key.get_secret_value(),'tool-memory-key');self.assertNotIn('tool-memory-key',json.dumps(recipe))
  recipe['agent']['autonomy_tools'][0]['endpoint']='https://changed.invalid';self.assertEqual(credentials_for(recipe,agent)['tool_api_keys'],{})
 def test_remote_invalid_bound_types_are_validation_errors(self):
  for schema in [{'properties':{'lr':{'type':'number','minimum':'zero'}}},{'properties':{'x':{'type':'string','enum':5}}},{'properties':{'x':{'type':'string','maxLength':-1}}}]:
   with self.assertRaises(ValueError):validate_schema(schema)

class OfficialCatalogContractTests(unittest.TestCase):
 def test_behavior_official_case_sensitive_names_are_not_dropped(self):
  from server.behavior_benchmark import _task_names,BehaviorBenchmarkSpec
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'2026-challenge-task-instances/metadata/B100_task_misc.csv';p.parent.mkdir(parents=True)
   tasks=['putting_away_Halloween_decorations','hiding_Easter_eggs','putting_up_Christmas_decorations_inside','turning_on_radio']
   p.write_text('Task\n'+'\n'.join(tasks)+'\n../escape\n',encoding='utf-8')
   self.assertEqual(_task_names({'data_path':d}),sorted(tasks))
   for t in tasks:self.assertEqual(BehaviorBenchmarkSpec(task_name=t).task_name,t)
   with self.assertRaises(ValueError):BehaviorBenchmarkSpec(task_name='../escape')
 def test_behavior_adapter_uses_real_record_video_and_instance_contract(self):
  from server.lab_official import prepare_attempts
  from server.lab_evaluation import BenchSpec
  spec=BenchSpec(**(SPEC|{'backend':'omnigibson','robot':'r1pro','protocol':'official-protocol','seeds':[0],
     'official_adapters':{METHOD['id']:{'policy_name':'fixture','policy_host':'127.0.0.1','policy_port':8001,'declaration':'fixture mapping'}}}))
  rows=[{'key':'hiding_Easter_eggs','task_id':'hiding_Easter_eggs','seed':0,'method_id':METHOD['id'],'supported':True}]
  with patch('server.behavior_benchmark.readiness',return_value={'ready':True}):prepare_attempts(spec,rows)
  self.assertTrue(rows[0]['supported']);self.assertTrue(rows[0]['official_request']['record_video']);self.assertEqual(rows[0]['official_request']['instance_indices'],[0]);self.assertEqual(rows[0]['official_request']['mode'],'public_test')

class InteractiveOwnershipTests(unittest.TestCase):
 def test_live_manual_action_and_repair_are_not_taken_over_by_lab(self):
  from threading import Lock
  from tests.test_lab_worker_integration import actual_app_node
  worker=SimpleNamespace(lock=Lock(),snapshot={'task':{'status':'running'},'backend':{'engine_id':'omnigibson'}},switching=False,recorder=None)
  repair={'active':False};controller=SimpleNamespace(state={'active':False})
  ns={'worker':worker,'agent':controller,'policy':controller,'comparison':controller,'research_active':lambda:False,'repair':SimpleNamespace(snapshot=lambda:repair)}
  busy=actual_app_node('lab_busy',ns);self.assertTrue(busy());worker.snapshot['task']['status']='idle';self.assertFalse(busy());repair['active']=True;self.assertTrue(busy())
  guard=actual_app_node('lab_official_guard',ns)
  with self.assertRaisesRegex(ValueError,'MuJoCo'):guard('omnigibson')
  self.assertEqual(worker.snapshot['backend']['engine_id'],'omnigibson')

class InvalidRecipeSecretTests(unittest.TestCase):
 def test_validation_error_does_not_print_restored_secret(self):
  with self.assertRaises(ValueError) as error:
   agent_config({'provider':'compatible','model':'invalid whitespace model'},{'agent_api_key':'fixture-sensitive-raw-key','agent_harness_api_key':'fixture-sensitive-harness-key'})
  self.assertNotIn('fixture-sensitive-raw-key',str(error.exception));self.assertNotIn('fixture-sensitive-harness-key',str(error.exception))
