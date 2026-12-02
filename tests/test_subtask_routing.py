import asyncio
from copy import deepcopy
from threading import RLock

import tempfile
import unittest
from pathlib import Path

from server.artifacts import MethodRecipe
from server.lab_store import digest
from server.subtask_routing import Config, Submission, Versions, bind_version
from server.subtask_episode import SegmentLease, RoutedEpisode, BoundaryError


def draft():
    model={'id':'a','name':'Agent','enabled':True,'role':'worker','kind':'VLM','provider':'compatible','model':'test',
           'endpoint':'','capabilities':['vision'],'priority':1,'maxTokens':512,'timeoutMs':3000,'temperature':0,
           'estimatedLatencyMs':100,'estimatedCost':0,'params':{}}
    executor={'id':'agent','name':'Direct','type':'agent','enabled':True,'agentModelId':'a','policyModelId':'',
              'backend':'robodojo','robot':'arx_x5','actionProfile':'robodojo_x5_joint','timeoutMs':1000,
              'estimatedLatencyMs':1,'estimatedCost':0,'params':{}}
    stage={'id':'pick','name':'Pick up the bowl','enabled':True,'match':'pick','primaryIds':['agent'],
           'fallbackIds':[],'confidenceThreshold':0.6,'params':{}}
    return {'schemaVersion':2,'name':'route','router':{'modelId':'','temperature':0,'maxTokens':512,'timeoutMs':3000,'prompt':'','params':{}},
            'models':[model],'subtask':{'executors':[executor],'stages':[stage],'maxCost':None,'maxLatencyMs':None},'params':{}}


MID='method-'+'1'*24
METHOD={'id':MID,'recipe':{'mode':'agent','name':'frozen','agent':{'provider':'compatible','model':'test','harness':'workbench','base_url':'https://example.org/v1'}}}


def version(cfg=None):
    body=Submission(config=Config.model_validate(cfg or draft()),bindings={'agent':MID})
    return bind_version(body,lambda _:METHOD)


INVALID = [
    lambda c:c['subtask']['stages'][0]['fallbackIds'].append('agent'),
    lambda c:c['subtask']['stages'][0]['primaryIds'].append('absent'),
    lambda c:c['subtask']['stages'][0].update(confidenceThreshold=1.1),
    lambda c:c['models'][0].update(enabled=False),
    lambda c:c['models'].append(c['models'][0]),
    lambda c:c['subtask'].update(maxCost=-1),
    lambda c:c['subtask']['executors'][0].update(timeoutMs=True),
    lambda c:c['params'].update(nested={'access_token':'should-not-be-stored'}),
    lambda c:c['subtask']['stages'][0].update(future_success=True),
]

def invalid_configuration(action):
    c=draft();action(c)
    with unittest.TestCase().assertRaises(ValueError): Config.model_validate(c)


def test_no_browser_connection_override(key,value):
    c=draft();c['models'][0][key]=value
    with unittest.TestCase().assertRaises(ValueError): version(c)


def test_content_addressed_idempotent_version(tmp_path):
    store=Versions(tmp_path); first=version()
    assert store.put(first)==store.put(version())==store.get(first['id'])
    assert first['bindings']['agent']['method_hash']==digest(METHOD)
    second=draft();second['name']='copy'
    assert store.put(version(second))['id']!=first['id']
    old=MethodRecipe(name='legacy',mode='agent',agent={}).model_dump(mode='json')
    assert 'subtask_route' not in old
    with unittest.TestCase().assertRaises(ValueError):store.get('../wrong')


class Worker:
    failure=None
    def __init__(self):
        self.lock=RLock()
        self.snapshot={'ready':True,'session_id':'s','generation':8,'scene_id':'box','model':'arx_x5','seed':42,
                       'time':0.,'paused':True,'task':{'status':'idle'},'backend':{'engine_id':'robodojo'},'evaluation':{}}
        self.commands=[]
        self.ack_stop=True
    async def execute(self,cmd):
        action=cmd['action'];self.commands.append(action)
        if action=='observe':return {'generation':8,'cameras':[]}
        if action=='stop' and self.ack_stop:self.snapshot.update(paused=True,task={'status':'cancelled'})
        if action=='policy_chunk':self.snapshot.update(paused=False,task={'status':'running'})
        return {}


class Log:
    id='run'
    def __init__(self):self.events=[]
    def write(self,k,v):self.events.append((k,deepcopy(v)))
    def save_observation(self,*a):return {}
    def finish(self,*a):pass


def episode():
    worker=Worker()
    ep=RoutedEpisode(worker,version(),{},dict(max_steps=3,max_sim_time_s=60,record_video=False,method_id=MID),
                     'stack bowls',{'seed':42})
    ep.initial=ep.read();ep.identity=('s',8,'arx_x5','box',42);ep.log=Log();ep.deadline=float('inf')
    return ep


def test_stale_owner_rejected_after_stop_fresh_observation():
    async def check():
        ep=episode();first=ep.lease=SegmentLease(ep,1);first.deadline=float('inf')
        await first.execute({'action':'policy_chunk','generation':8})
        assert first.confirmed==0
        await ep.close_segment(first,None)
        assert ep.worker.commands==['policy_chunk','stop','observe'] and ep.observation_id==1
        ep.lease=SegmentLease(ep,1)
        with unittest.TestCase().assertRaises(BoundaryError): await first.execute({'action':'policy_chunk','generation':8})
        assert ep.worker.commands.count('policy_chunk')==1
    asyncio.run(check())


def test_only_physical_completion_counts_once():
    async def check():
        ep=episode();lease=ep.lease=SegmentLease(ep,1);lease.deadline=float('inf')
        with unittest.TestCase().assertRaises(BoundaryError): await lease.execute({'action':'policy_chunk','generation':7})
        with unittest.TestCase().assertRaises(ValueError): await lease.execute({'action':'load'})
        await lease.execute({'action':'policy_chunk','generation':8})
        lease.read_receipt();assert lease.confirmed==0
        ep.worker.snapshot.update(time=.04,paused=True,task={'status':'complete'})
        lease.read_receipt();lease.read_receipt();assert lease.confirmed==1
        with unittest.TestCase().assertRaises(ValueError):await lease.execute({'action':'policy_chunk','generation':8})
    asyncio.run(check())


def test_unconfirmed_stop_never_grants_next_owner():
    async def check():
        ep=episode();lease=ep.lease=SegmentLease(ep,1);lease.deadline=float('inf')
        await lease.execute({'action':'policy_chunk','generation':8});ep.worker.ack_stop=False
        with unittest.TestCase().assertRaises(BoundaryError):await ep.close_segment(lease,None)
        assert not lease.valid and 'observe' not in ep.worker.commands
    asyncio.run(check())


def test_ambiguous_motion_and_timeout_block_fallback():
    async def check():
        ep=episode();cfg=ep.version['config']['subtask'];ex=cfg['executors'][0]
        cfg['executors'].append({**ex,'id':'backup'})
        cfg['stages'][0]['fallbackIds']=['backup'];cfg['executors'][0]['timeoutMs']=30
        ep.version['bindings']['backup']=ep.version['bindings']['agent']
        starts=[]
        class Child:
            def __init__(self,lease):self.lease=lease
            async def start(self,arg):
                starts.append(self.lease)
                await self.lease.execute({'action':'policy_chunk','generation':8})
                ep.worker.ack_stop=False
            def snapshot(self):return {'active':True}
            async def stop(self):pass
        ep.controller=lambda key,lease,*args:(Child(lease),{})
        await ep.run()
        assert ep.state['status']=='error' and len(starts)==1
    asyncio.run(check())


def test_invoked_primary_failure_goes_directly_to_ordered_fallback():
    async def check():
        ep=episode();cfg=ep.version['config']['subtask'];ex=cfg['executors'][0]
        cfg['executors'] += [{**ex,'id':k} for k in ('second','backup')]
        cfg['stages'][0].update(primaryIds=['agent','second'],fallbackIds=['backup'])
        keys=[]
        async def run(key,*args):keys.append(key);return 'blocked' if key=='agent' else 'boundary'
        ep.attempt=run
        await ep.run()
        assert keys==['agent','backup']
    asyncio.run(check())


class RoutingTests(unittest.TestCase):
    def test_recognizer_uses_only_an_explicit_frozen_single_model(self):
        cfg=draft()
        cfg['router']['modelId']='a'
        cfg['models'][0]['role']='both'
        def bind(method=METHOD, **fields):
            body=Submission(config=Config.model_validate(cfg),bindings={'agent':MID},**fields)
            return bind_version(body,lambda _:method)
        ref=bind(recognizerExecutorId='agent')['recognizer']
        self.assertEqual((ref['method_id'],ref['method_hash'],ref['endpoint']),(MID,digest(METHOD),'https://example.org/v1'))
        routed=deepcopy(METHOD)
        routed['recipe']['agent']['router']={'enabled':True}
        for invalid in [{},{'recognizerExecutorId':'missing'},{'recognizerExecutorId':'agent','recognizerCatalogId':'duplicate'}]:
            with self.assertRaises(ValueError): bind(**invalid)
        with self.assertRaises(ValueError): bind(routed,recognizerExecutorId='agent')
        cfg['models'][0]['capabilities']=['text']
        with self.assertRaises(ValueError): bind(recognizerExecutorId='agent')

    def test_workspace_draft_namespace_is_independent_and_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            a=Path(tmp)/'a'; b=Path(tmp)/'b'
            self.assertRegex(Versions(a).draft_scope(),r'^[0-9a-f]{32}$')
            self.assertEqual(Versions(a).draft_scope(),Versions(a).draft_scope())
            self.assertNotEqual(Versions(a).draft_scope(),Versions(b).draft_scope())

    def test_estimate_reservations_and_legacy_content_hash(self):
        old=version()
        self.assertNotIn('decisionLimit',old)
        self.assertNotIn('budgetMode',old)
        self.assertEqual(old['id'],'route-'+digest({k:v for k,v in old.items() if k!='id'}))
        ep=episode()
        ep.version['config']['subtask']['maxCost']=0.25
        self.assertFalse(ep.reserve_estimate(0.10))
        ep.version['budgetMode']='planning_estimate'
        self.assertTrue(ep.reserve_estimate(0.15))
        self.assertFalse(ep.reserve_estimate(0.11))
        self.assertTrue(ep.reserve_estimate(0.10))
        self.assertAlmostEqual(ep.reserved_usd,0.25)
        ep.version['config']['subtask']['maxCost']=0
        self.assertFalse(ep.reserve_estimate(0))

    def test_skipped_unaffordable_primary_and_bounded_decisions(self):
        async def check():
            ep=episode()
            ep.version.update(budgetMode='planning_estimate',decisionLimit=1)
            cfg=ep.version['config']['subtask'];cfg['maxCost']=0.2
            primary=cfg['executors'][0];primary['estimatedCost']=0.5
            cfg['executors'].append({**primary,'id':'backup','estimatedCost':0.04})
            stage=cfg['stages'][0];stage['fallbackIds']=['backup']
            cfg['stages'].append({**stage,'id':'later'})
            actual=[]
            async def attempt(key,candidate,stage,phase):
                actual.append((key,phase));return 'boundary'
            ep.attempt=attempt
            await ep.run()
            self.assertEqual(actual,[('backup','fallback')])
            self.assertEqual(ep.state['status'],'limit')
            self.assertAlmostEqual(ep.reserved_usd,0.04)
            decision=next(e for t,e in ep.log.events if t=='subtask_decision')
            skipped=next(e for t,e in ep.log.events if t=='subtask_skipped')
            self.assertEqual(skipped['decision_id'],decision['decision_id'])
        asyncio.run(check())

    def test_child_failure_is_recorded_as_an_execution_error(self):
        async def check():
            ep=episode()
            class Child:
                async def start(self,_):pass
                async def stop(self):pass
                def snapshot(self):return {'status':'error','active':False,'run_id':'child','message':'transport error'}
            ep.controller=lambda *args:(Child(),{})
            await ep.run()
            self.assertEqual(ep.state['status'],'error')
            self.assertEqual(ep.rows[0]['reason'],'transport error')
            self.assertEqual(ep.rows[0]['confirmed'],0)
            self.assertEqual(ep.rows[0]['decision_id'],'run:segment:1')
        asyncio.run(check())

    def test_workspace_routes_and_explicit_registration(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from unittest.mock import patch
        from types import SimpleNamespace
        import server.artifacts as artifacts
        from server.subtask_routing import mount_subtask_routing
        with tempfile.TemporaryDirectory() as directory:
            app=FastAPI();calls=[]
            lab=SimpleNamespace(store=SimpleNamespace(root=Path(directory)),in_library=lambda m:True,
                                evaluation_method=lambda mid: METHOD if mid==MID else self.fail('foreign method'))
            models=SimpleNamespace(model_connection=None,overview=lambda:{'models':[],'providers':[]})
            mount_subtask_routing(app,lab,lambda req:calls.append(req.method),models)
            client=TestClient(app)
            path='/api/subtask-routing/'
            with patch.object(artifacts,'list_methods',return_value=[METHOD]),patch.object(artifacts,'METHODS',Path(directory)/'methods'):
                # Use the real candidate listing and actual method registration separately.
                body={'config':draft(),'bindings':{'agent':MID}}
                checked=client.post(path+'validate',json=body)
                self.assertEqual(checked.status_code,200,checked.text)
                saved=client.post(path+'versions',json=body);self.assertEqual(saved.status_code,201,saved.text)
                key=saved.json()['id']
                self.assertEqual(client.get(path+'versions/'+key).json(),saved.json())
                result=client.post(path+'versions/'+key+'/register')
                self.assertEqual(result.status_code,200,result.text)
                self.assertEqual(result.json()['mode'],'subtask_router')
                self.assertEqual(artifacts.get_method(result.json()['id'])['recipe']['subtask_route'],saved.json())
                self.assertEqual(client.post(path+'versions',json={**body,'bindings':{}}).status_code,422)
                self.assertIn('POST',calls)
    def test_validation(self):
        for change in INVALID:
            with self.subTest(change=change): invalid_configuration(change)
    def test_binding(self):
        for key,value in [('provider','other'),('model','wrong'),('endpoint','https://other.example/v1')]:
            with self.subTest(key=key): test_no_browser_connection_override(key,value)
    def test_versions(self):
        with tempfile.TemporaryDirectory() as directory: test_content_addressed_idempotent_version(Path(directory))
    test_stale_owner_rejected_after_stop_fresh_observation=staticmethod(test_stale_owner_rejected_after_stop_fresh_observation)
    test_only_physical_completion_counts_once=staticmethod(test_only_physical_completion_counts_once)
    test_unconfirmed_stop_never_grants_next_owner=staticmethod(test_unconfirmed_stop_never_grants_next_owner)
    test_ambiguous_motion_and_timeout_block_fallback=staticmethod(test_ambiguous_motion_and_timeout_block_fallback)
    test_invoked_primary_failure_goes_directly_to_ordered_fallback=staticmethod(test_invoked_primary_failure_goes_directly_to_ordered_fallback)
