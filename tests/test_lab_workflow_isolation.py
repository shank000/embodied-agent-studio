from pathlib import Path
import os
import stat
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace

from fastapi import FastAPI
import httpx
from server import artifacts
from server.agent import AgentConfig
from server.lab_api import LabService
from server.lab_store import Store
from server.lab_method_workflow import LabMethodKeys


class MethodIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name)
        for change in (
            patch.object(artifacts,'METHODS',path/'methods'),
            patch.object(artifacts,'version_materials',return_value=({'fixture':'revision'},{})),
            patch.dict(os.environ,{'TIERACT_WORKSPACE':'1'}),
        ):
            change.start()
            self.addCleanup(change.stop)
        self.store = Store(path/'lab')
        self.host = AgentConfig(provider='compatible', harness='workbench', model='same',
                                base_url='https://fixture.invalid', api_key='workbench-credential')
        self.service = LabService(lambda:None,SimpleNamespace(config=self.host),
                                  SimpleNamespace(runtime_credentials={}),lambda:True,lambda r:None,self.store)
        app = FastAPI()
        app.include_router(self.service.mount())
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://fixture')
        self.addAsyncCleanup(self.service.close)
        self.addAsyncCleanup(self.client.aclose)

    def recipe(self):
        return {'name':'方法','mode':'agent','agent':self.host.model_dump(exclude={'api_key','harness_api_key'})}

    async def post(self,path,body):
        r = await self.client.post('/api/lab/'+path,json=body)
        self.assertEqual(r.status_code,200,r.text)
        return r.json()

    async def test_standalone_key_rebinding_and_endpoint_change(self):
        recipe=self.recipe()
        saved=await self.post('methods',{'recipe':recipe})
        mid=saved['id']
        with self.assertRaises(ValueError):
            self.service.preflight(artifacts.verify_method(mid),'panda')
        signed=await self.post('methods/'+mid+'/credentials',{'agent_api_key':'lab-fake-key'})
        self.assertTrue(signed['agent_api_key'])
        self.assertEqual(self.service.preflight(artifacts.verify_method(mid),'panda')['agent_api_key'],'lab-fake-key')
        file=self.store.root/'private-method-keys'/(mid+'.json')
        self.assertEqual(stat.S_IMODE(file.stat().st_mode),0o600)
        self.assertEqual(LabMethodKeys(file.parent).get(mid)['agent_api_key'],'lab-fake-key')
        api=AsyncMock(return_value={'checks':[]})
        with patch('server.connection_probe.probe_agent_connection',api):
            await self.post('methods/check/connection',{'recipe':{**saved['recipe'],'parent_id':mid}})
        self.assertEqual(api.await_args.args[0].api_key.get_secret_value(),'lab-fake-key')
        changed={**saved['recipe'],'agent':{**saved['recipe']['agent'],'base_url':'https://other.invalid'}}
        child=await self.post('methods/'+mid+'/derive',{'name':'另一服务','recipe':changed})
        self.assertFalse(child['credential_flags'].get('agent_api_key'))
        self.assertEqual(self.host.api_key.get_secret_value(),'workbench-credential')
        self.assertNotIn('lab-fake-key',(await self.client.get('/api/lab/methods/'+mid)).text)

    async def test_legacy_frozen_evaluation_and_workbench_libraries(self):
        legacy=artifacts.register_method(self.recipe())
        second=artifacts.register_method({**self.recipe(),'name':'仅工作台'})
        frozen=self.store.put('plans',{'spec':{'method_id':legacy['id']},'method':legacy,'workbench_config_hash':'historical'})
        path=self.store.path('plans',frozen)
        before=path.read_bytes()
        self.assertEqual([r['id'] for r in (await self.client.get('/api/lab/methods')).json()['methods']],[legacy['id']])
        hidden=await self.client.get('/api/lab/methods/'+second['id'])
        self.assertEqual(hidden.status_code,404)
        saved=await self.post('methods',{'recipe':self.recipe()})
        self.assertNotEqual(saved['id'],legacy['id'])
        self.assertNotIn(saved['id'],[r['id'] for r in artifacts.list_methods()])
        response=await self.client.post('/api/lab/methods/delete',json={'method_ids':[second['id']]})
        self.assertEqual(response.status_code,404)
        await self.post('methods/delete',{'method_ids':[legacy['id']]})
        self.assertEqual(artifacts.get_method(legacy['id']),legacy)
        historical='methods/'+legacy['id']+'/credentials?plan_id='+frozen
        await self.post(historical,{'agent_api_key':'historical-lab-key'})
        self.assertEqual(self.service.preflight(legacy,'panda')['agent_api_key'],'historical-lab-key')
        wrong=await self.client.post('http://fixture/api/lab/methods/'+second['id']+'/credentials?plan_id='+frozen,
                                     json={'agent_api_key':'forbidden'})
        self.assertEqual(wrong.status_code,400)
        self.assertEqual(path.read_bytes(),before)

    async def test_bad_key_request_does_not_echo_input_or_create_a_partial_method(self):
        bad='private-value-must-stay-local'
        result=await self.client.post('/api/lab/methods',json={'recipe':self.recipe(),'credentials':bad})
        self.assertEqual(result.status_code,422)
        self.assertNotIn(bad,result.text)
        result=await self.client.post('/api/lab/methods',json={'recipe':self.recipe(),'credentials':{'router_api_keys':{'unconfigured':bad}}})
        self.assertEqual(result.status_code,400)
        self.assertNotIn(bad,result.text)
        self.assertEqual(artifacts.list_methods(include_lab=True),[])

    async def test_router_verification_uses_only_draft_or_bound_target_keys(self):
        recipe=self.recipe()
        targets=[{'id':name,'weight':weight,'model':'same','provider':'compatible','base_url':'https://fixture.invalid'} for name,weight in [('a',1),('b',2),('idle',0)]]
        recipe['agent']['router']={'enabled':True,'targets':targets}
        saved=await self.post('methods',{'recipe':recipe,'credentials':{'router_api_keys':{'a':'lab-a','b':'lab-b'}}})
        caps=AsyncMock(side_effect=lambda cfg:{'model':cfg.model,'verified':True})
        with patch('server.model_capabilities.discover_model_capabilities',caps):
            out=await self.post('methods/check/capabilities',{'recipe':{**saved['recipe'],'parent_id':saved['id']},
                                'credentials':{'router_api_keys':{'b':'explicit-new-b'}}})
        self.assertEqual(len(out['models']),2)
        self.assertEqual([it.args[0].api_key.get_secret_value() for it in caps.await_args_list],['lab-a','explicit-new-b'])
        self.assertEqual(self.service.method_credentials.get(saved['id'])['router_api_keys']['b'],'lab-b')

    async def test_unavailable_reviewer_is_rejected_before_a_worker_starts(self):
        recipe=self.recipe()
        recipe['agent'].update(harness='uni_robot_agent',harness_mode='autonomous',
                               provider='codex',autonomy_actor_enabled=True,autonomy_actor_review=True)
        bad=await self.client.post('/api/lab/methods',json={'recipe':recipe})
        self.assertEqual(bad.status_code,400)
        self.assertIn('动作复核',bad.text)
        recipe['agent']['autonomy_actor_review']=False
        explicit=await self.post('methods',{'recipe':recipe})
        self.assertFalse(explicit['recipe']['agent']['autonomy_actor_review'])

