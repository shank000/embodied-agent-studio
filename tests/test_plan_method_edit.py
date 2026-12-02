"""Editing a frozen multi-method plan through the same API as the plan dialog."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from tests import test_lab_api


class FrozenMethodEditing(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_lab_api.ApiTests.asyncSetUp
    asyncTearDown = test_lab_api.ApiTests.asyncTearDown

    async def test_edit_archived_method_and_keep_frozen_sibling_without_modifying_the_original(self):
        config = self.agent.config.model_dump(exclude={'api_key', 'harness_api_key'})
        config['router']['enabled'] = False
        config['router']['targets'] = []
        async def create(name):
            result = await self.client.post('/api/lab/methods', json={
                'recipe': {'name': name, 'mode': 'agent', 'agent': config}})
            self.assertEqual(result.status_code, 200, result.text)
            return result.json()['id']
        one, two, unrelated = await create('方法一'), await create('方法二'), await create('其他方法')
        spec = {'method_ids': [one, two], 'execution_order': 'method_first',
                'backend': 'mujoco', 'robot': 'panda', 'seeds': [42, 7]}
        catalog = {'backend': 'mujoco', 'models': ['panda'], 'protocol': 'platform-catalog',
                   'runtime': {'profile': 'fixture'},
                   'items': [{'key': 's/grasp', 'scene_id': 's', 'task_id': 'grasp',
                              'name': '抓取', 'supported': True}]}
        with patch('server.lab_api.evaluation_catalog', return_value=catalog):
            original = await self.client.post('/api/lab/plans', json=spec)
            self.assertEqual(original.status_code, 200, original.text)
            pid = original.json()['id']
            before = deepcopy(self.service.store.get('plans', pid))
            hidden = self.service.store.root / 'hidden-methods'
            hidden.mkdir(exist_ok=True)
            for mid in (one, two, unrelated):
                (hidden / mid).touch()
            path = f'/api/lab/methods/{one}'
            preview = await self.client.get(path, params={'plan_id': pid})
            self.assertEqual(preview.status_code, 200, preview.text)
            new_config = deepcopy(config)
            new_config['timeout_s'] = 461
            with patch('server.connection_probe.probe_agent_connection',return_value={'ok':True}) as probe:
                check = await self.client.post('/api/lab/methods/check/connection',
                                               params={'plan_id':pid},json={'recipe':{
                                                   'name':'验证','mode':'agent','agent':new_config,'parent_id':one}})
                self.assertEqual(check.status_code,200,check.text)
                self.assertTrue(check.json()['ok'])
                self.assertEqual(probe.await_args.args[0].timeout_s,461)
            edit = await self.client.post(path + '/derive', params={'plan_id': pid}, json={
                'recipe': {'name': '方法一 · 修改后', 'mode': 'agent', 'agent': new_config}})
            self.assertEqual(edit.status_code, 200, edit.text)
            new_id = edit.json()['id']
            self.assertNotEqual(new_id, one)
            clone = await self.client.post('/api/lab/plans', params={'source_plan_id': pid},
                                           json={**spec, 'method_ids': [new_id, two]})
            self.assertEqual(clone.status_code, 200, clone.text)
            new = clone.json()
            self.assertEqual([(a['method_id'], a['seed']) for a in new['attempts']],
                             [(new_id, 42), (new_id, 7), (two, 42), (two, 7)])
            self.assertEqual(new['methods'][new_id]['recipe']['agent']['timeout_s'], 461)
            self.assertEqual(self.service.store.get('plans', pid), before)
            rejected = await self.client.post('/api/lab/plans', params={'source_plan_id': pid},
                                              json={**spec, 'method_ids': [new_id, unrelated]})
            self.assertEqual(rejected.status_code, 400, rejected.text)

    async def test_workbench_routed_capability_read_uses_only_matching_workbench_keys(self):
        config = self.agent.config.model_dump(mode='json',exclude={'api_key','harness_api_key'})
        for target in config['router']['targets']:
            target.pop('api_key',None)
        config['router']['targets'][1]['base_url']='https://changed.invalid/v1'
        async def discover(body):
            self.assertEqual(body.router.targets[0].api_key.get_secret_value(),'fixture-secret')
            self.assertFalse(body.router.targets[1].api_key.get_secret_value())
            return {'models':[{'target_id':t.id} for t in body.router.targets]}
        with patch('server.model_capabilities.discover_router_capabilities',side_effect=discover):
            read = await self.client.post('/api/agent/router-capabilities',json=config)
            self.assertEqual(read.status_code,200,read.text)
            self.assertEqual([r['target_id'] for r in read.json()['models']],['a','b'])
            self.assertNotIn('fixture-secret',read.text)
