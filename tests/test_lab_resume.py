import asyncio
from copy import deepcopy
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import httpx
from fastapi import FastAPI, HTTPException
from server.lab_store import Store, digest, now
from server.lab_evaluation import freeze_plan, aggregate
from server.lab_resume import load_resume_plan, prepare_resume, validate_resume_environment
from server.lab_jobs import LabJobs
from server.lab_api import LabService
from tests.test_lab_api import FakeAgent

MID='method-'+'a'*24
METHOD={'id':MID,'recipe':{'mode':'agent','agent':{}}}
CAT={'backend':'mujoco','models':['panda'],'runtime':{'profile':'fixture'},'items':[
    {'key':f's/t{i}','scene_id':'s','task_id':f't{i}','supported':True} for i in range(6)]}
SPEC={'backend':'mujoco','robot':'panda','method_id':MID,'seeds':[42]}

def fixture(store, statuses=('completed','failed','timed_out','blocked','cancelled','not_run')):
    plan=freeze_plan(SPEC,CAT,METHOD,config_hash='old-workbench-config')
    plan['created_at']=now();store.put('plans',plan)
    rows=deepcopy(plan['attempts'])
    for i,status in enumerate(statuses):
        rows[i]['status']=status
        if status not in ('not_run','blocked'):
            rows[i].update(run_id=f'original-{i}',elapsed_s=2,started_at=now(),
                cost={'status':'complete','amount_usd':.1},usage={'total_tokens':10},timing={'inference_calls':1})
    rows[0].update(success=True,evaluation_valid=True)
    job={'id':'job-'+'b'*32,'kind':'evaluation','status':'cancelled','created_at':now(),
         'spec':deepcopy(plan['spec']),'plan_hash':digest(plan),'methods':deepcopy(plan['methods']),
         'attempts':rows,'ended_at':now()}
    store.put('jobs',job,job['id'])
    return plan,job

class ResumePlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name);self.plan,self.job=fixture(self.store)
    def tearDown(self):self.tmp.cleanup()
    def test_legacy_plan_envelopes_match_exactly(self):
        self.assertEqual(load_resume_plan(self.store,self.job),self.plan)
        record=self.store.list('plans')[0]
        for include_id in (False,True):
            for include_created in (False,True):
                plan=deepcopy(record)
                if not include_id:plan.pop('id')
                if not include_created:plan.pop('created_at')
                self.job['plan_hash']=digest(plan)
                self.assertEqual(load_resume_plan(self.store,self.job),plan)
    def test_preserves_all_terminal_results_and_archives_cancelled(self):
        before=deepcopy(self.job);resumed=prepare_resume(self.job,self.plan)
        self.assertEqual(self.job,before)
        self.assertEqual(resumed['attempts'][:4],before['attempts'][:4])
        self.assertEqual([a['status'] for a in resumed['attempts'][4:]],['not_run','not_run'])
        self.assertEqual(resumed['attempts'][4]['previous_attempts'][0]['run_id'],'original-4')
        for key in ('run_id','error','started_at','cost','usage','timing','elapsed_s'):
            self.assertIn(key,resumed['attempts'][4]) if key=='error' else self.assertNotIn(key,resumed['attempts'][4])
        self.assertNotIn('ended_at',resumed);self.assertEqual(resumed['resume_history'][0]['preserved'],4)
    def test_unknown_or_changed_states_reject_without_mutation(self):
        cases=[('status','running'),('status','completed'),('kind','vla_remote')]
        for key,value in cases:
            job=deepcopy(self.job);job[key]=value;before=deepcopy(job)
            with self.assertRaises(ValueError):prepare_resume(job,self.plan)
            self.assertEqual(job,before)
        for change in ('seed','key','method_id','scene_id'):
            job=deepcopy(self.job);job['attempts'][5][change]='changed'
            with self.assertRaises(ValueError):prepare_resume(job,self.plan)
        for status in ('running','waiting_resource','unknown'):
            job=deepcopy(self.job);job['attempts'][5]['status']=status
            with self.assertRaises(ValueError):prepare_resume(job,self.plan)
    def test_hash_missing_plan_changed_spec_and_no_unfinished_reject(self):
        for field,value in [('plan_hash','f'*64),('methods',{}),('spec',{})]:
            job=deepcopy(self.job);job[field]=value
            with self.assertRaises(ValueError):prepare_resume(job,self.plan)
        self.job['plan_hash']='0'*64
        with self.assertRaises(ValueError):load_resume_plan(self.store,self.job)
        job=deepcopy(self.job);job['plan_hash']=digest(self.plan)
        for item in job['attempts']:item['status']='completed'
        with self.assertRaises(ValueError):prepare_resume(job,self.plan)
    def test_repeated_resume_history_is_flat_and_costs_not_erased(self):
        first=prepare_resume(self.job,self.plan);first['status']='cancelled'
        first['attempts'][4].update(status='cancelled',run_id='second',cost={'status':'complete','amount_usd':.2},usage={'total_tokens':20},timing={'inference_calls':2})
        second=prepare_resume(first,self.plan);history=second['attempts'][4]['previous_attempts']
        self.assertEqual(len(history),2);self.assertFalse(any('previous_attempts' in row for row in history))
        metrics=aggregate(second['attempts'])
        self.assertEqual(metrics['planned'],6);self.assertEqual(metrics['successes'],1)
        self.assertAlmostEqual(metrics['cost_known_usd'],.6)
        self.assertEqual(metrics['tokens']['total_tokens']['known'],60)
        self.assertEqual(metrics['request_records']['known'],6)
        self.assertEqual(metrics['archived_executions'],2)
    def test_maintenance_stamp_recorded_but_versions_and_tasks_are_strict(self):
        catalog=deepcopy(CAT);catalog['runtime']['runtime_validation']={'fingerprint':'new-stamp'}
        evidence=validate_resume_environment(self.plan,catalog)
        self.assertTrue(evidence['maintenance_changed']);self.assertTrue(evidence['task_contract_verified'])
        changed=deepcopy(catalog);changed['items'][0]['instruction']='different task'
        with self.assertRaises(ValueError):validate_resume_environment(self.plan,changed)
        changed=deepcopy(catalog);changed['runtime']['version']='new version'
        with self.assertRaises(ValueError):validate_resume_environment(self.plan,changed)
        official=deepcopy(self.plan);official['suite']='official-protocol'
        with self.assertRaises(ValueError):validate_resume_environment(official,catalog)

class ResumeExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name);self.jobs=LabJobs(self.store)
        self.plan,self.job=fixture(self.store)
    async def asyncTearDown(self):
        if self.jobs.task and not self.jobs.task.done():await self.jobs.task
        self.tmp.cleanup()
    async def test_executes_only_unfinished_original_order_same_job(self):
        seen=[]
        class Executor:
            async def run(self,plan,item,update):
                seen.append((item['key'],item['seed'],plan['method']))
                return {'status':'completed','success':True,'evaluation_valid':True,'run_id':'new-'+item['task_id']}
            async def close(self):pass
        result=self.jobs.benchmark(self.plan,Executor,lambda _:METHOD,resume_job=self.job)
        self.assertEqual(result['id'],self.job['id'])
        await self.jobs.task;result=self.store.get('jobs',self.job['id'])
        self.assertEqual([x[0] for x in seen],['s/t4','s/t5'])
        self.assertTrue(all(x[1]==42 and x[2]==METHOD for x in seen))
        self.assertEqual(result['attempts'][:4],self.job['attempts'][:4]);self.assertEqual(len(self.store.list('jobs')),1)
    async def test_double_submission_rejected_before_second_executor(self):
        gate=asyncio.Event();seen=[]
        class Executor:
            async def run(self,p,item,update):seen.append(item['key']);await gate.wait();return {'status':'completed'}
            async def close(self):pass
        self.jobs.benchmark(self.plan,Executor,lambda _:METHOD,resume_job=self.job)
        with self.assertRaises(ValueError):self.jobs.benchmark(self.plan,Executor,lambda _:METHOD,resume_job=self.job)
        fresh=self.store.get('jobs',self.job['id'])
        with self.assertRaises(ValueError):self.jobs.benchmark(self.plan,Executor,lambda _:METHOD,resume_job=fresh)
        gate.set();await self.jobs.task;self.assertEqual(seen,['s/t4','s/t5'])
    async def test_stop_again_then_resume_never_runs_completed_slots(self):
        started=asyncio.Event();gate=asyncio.Event()
        class Executor:
            controller=None
            async def run(self,p,item,update):update('running',{'run_id':'second-run'});started.set();await gate.wait();return {'status':'completed'}
            async def close(self):pass
        self.jobs.benchmark(self.plan,Executor,lambda _:METHOD,resume_job=self.job);await started.wait()
        stopping=asyncio.create_task(self.jobs.stop(self.job['id']));await asyncio.sleep(0);gate.set();await stopping
        stopped=self.store.get('jobs',self.job['id']);self.assertEqual(stopped['attempts'][4]['status'],'cancelled')
        prepared=prepare_resume(stopped,self.plan)
        self.assertEqual(len(prepared['attempts'][4]['previous_attempts']),2)
        self.assertEqual(prepared['attempts'][:4],self.job['attempts'][:4]);self.assertEqual(prepared['resume_count'],2)
    async def test_restart_interruption_keeps_frozen_plan_and_evidence(self):
        resumed=prepare_resume(self.job,self.plan);resumed['status']='running';resumed['attempts'][4].update(status='loading',run_id='inflight')
        self.store.put('jobs',resumed,resumed['id']);self.jobs.recover()
        recovered=self.store.get('jobs',resumed['id']);self.assertEqual(recovered['status'],'interrupted')
        again=prepare_resume(recovered,load_resume_plan(self.store,recovered))
        self.assertEqual(again['attempts'][4]['previous_attempts'][-1]['run_id'],'inflight')
        self.assertEqual(again['attempts'][:4],self.job['attempts'][:4])
    async def test_cleanup_failure_and_changed_method_reject_without_write(self):
        self.jobs.cleanup_error='unconfirmed'
        with self.assertRaises(ValueError):self.jobs.benchmark(self.plan,None,lambda _:METHOD,resume_job=self.job)
        self.jobs.cleanup_error=None
        with self.assertRaises(ValueError):self.jobs.benchmark(self.plan,None,lambda _:{'changed':True},resume_job=self.job)
        self.assertEqual(self.store.get('jobs',self.job['id']),self.job)
    async def test_queued_resume_can_be_cancelled_without_losing_or_repeating_history(self):
        if not hasattr(self.jobs,'pending'):self.skipTest('This private runtime does not queue jobs')
        gate=asyncio.Event();seen=[]
        async def busy():await gate.wait()
        class Executor:
            async def run(self,p,item,update):seen.append(item['key']);return {'status':'completed'}
            async def close(self):pass
        self.jobs.launch('training',{},busy);first=self.jobs.task
        queued=self.jobs.benchmark(self.plan,Executor,lambda _:METHOD,resume_job=self.job)
        self.assertEqual(queued['status'],'queued');self.assertEqual(queued['queue_position'],1)
        with self.assertRaises(ValueError):self.jobs.benchmark(self.plan,Executor,lambda _:METHOD,resume_job=queued)
        await self.jobs.stop(queued['id']);self.assertFalse(seen)
        stopped=self.store.get('jobs',queued['id']);self.assertEqual(stopped['status'],'cancelled')
        self.assertEqual(len(stopped['attempts'][4]['previous_attempts']),1)
        gate.set();await first
        self.jobs.benchmark(self.plan,Executor,lambda _:METHOD,resume_job=stopped);await self.jobs.task
        final=self.store.get('jobs',queued['id']);self.assertEqual(seen,['s/t4','s/t5'])
        self.assertEqual(len(final['attempts'][4]['previous_attempts']),1)

class ResumeApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name);self.plan,self.job=fixture(self.store)
        self.agent=FakeAgent();self.executed=[];seen=self.executed
        class Executor:
            async def run(self,p,item,update):seen.append(item['key']);return {'status':'completed','success':True,'evaluation_valid':True}
            async def close(self):pass
        def authorize(request):
            if request.headers.get('Origin')!='https://fixture.invalid':raise HTTPException(403,'unauthorized')
        self.service=LabService(lambda:None,self.agent,SimpleNamespace(runtime_credentials={}),lambda:True,authorize,self.store,Executor)
        app=FastAPI();app.include_router(self.service.mount())
        self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://fixture',headers={'Origin':'https://fixture.invalid'})
    async def asyncTearDown(self):
        if self.service.jobs.task:await self.service.jobs.task
        await self.client.aclose();self.tmp.cleanup()
    async def test_endpoint_preserves_snapshot_and_ignores_unrelated_workbench_edits(self):
        with patch('server.lab_api.evaluation_catalog',return_value=CAT),patch('server.artifacts.verify_method',return_value=METHOD),patch.object(self.service,'preflight',return_value={}):
            response=await self.client.post(f"/api/lab/jobs/{self.job['id']}/resume")
            self.assertEqual(response.status_code,200,response.text);self.assertEqual(response.json()['id'],self.job['id'])
            await self.service.jobs.task
        self.assertEqual(self.executed,['s/t4','s/t5'])
    async def test_origin_missing_job_and_invalid_method_never_start(self):
        url=f"/api/lab/jobs/{self.job['id']}/resume"
        self.assertEqual((await self.client.post(url,headers={'Origin':'https://other.invalid'})).status_code,403)
        self.assertEqual((await self.client.post('/api/lab/jobs/job-'+'f'*32+'/resume')).status_code,404)
        with patch('server.lab_api.evaluation_catalog',return_value={**CAT,'runtime':{'profile':'changed'}}):
            response=await self.client.post(url);self.assertEqual(response.status_code,409)
        self.assertFalse(self.executed);self.assertEqual(self.store.get('jobs',self.job['id']),self.job)

if __name__=='__main__':unittest.main()
