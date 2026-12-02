
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
import tempfile
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import httpx
from pydantic import ValidationError

from server.agent import AgentConfig
from server.model_api_reference import connection_digest
from server.model_router import ProbabilityRouter, RouterConfig, router_summary
from server.provider_gateway import ProviderGateway


class Log:
    id = 'routing-fixture'
    current_round = 2

    def __init__(self):
        self.starts, self.ends = [], []

    def begin_inference(self, record, started):
        self.starts.append(dict(record))

    def end_inference(self, record):
        self.ends.append(dict(record))


class Upstream(BaseHTTPRequestHandler):
    def do_POST(self):
        server = self.server
        request = json.loads(self.rfile.read(int(self.headers['content-length'])))
        server.requests.append((self.path, request, self.headers['authorization']))
        name = request['model']
        choice = server.selector_choice if name == 'selector-fixture' else 'done'
        if name == 'selector-fixture' and server.delay:
            time.sleep(server.delay)
        text = json.dumps({'target_id': choice}) if name == 'selector-fixture' else choice
        content = request['messages'][-1]['content']
        if name == 'expert-fixture' and isinstance(content, list) and 'text' in content[0]:
            obs = json.JSONDecoder().raw_decode(content[0]['text'])[0]['observation']
            pose = obs['tcp']
            pose['position_m'][2] += .002
            text = json.dumps({'status': 'move', **pose, 'gripper_open': 1, 'duration_s': .5,
                               'explanation': 'Fixture boundary motion.'})
        result = json.dumps({'id': 'chat-fixture', 'model': name, 'choices': [{
            'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': text}}],
            'usage': {'prompt_tokens': 11, 'completion_tokens': 7, 'total_tokens': 18}}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        try:
            self.wfile.write(result)
        except BrokenPipeError:
            pass

    def log_message(self, *_):
        pass


class StrategyTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.origin = ThreadingHTTPServer(('127.0.0.1', 0), Upstream)
        cls.thread = threading.Thread(target=cls.origin.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.origin.shutdown()
        cls.origin.server_close()
        cls.thread.join(5)

    def setUp(self):
        self.origin.requests = []
        self.origin.selector_choice = 'expert'
        self.origin.delay = 0

    def router(self, **fields):
        targets = [{'id': key, 'model': key + '-fixture', 'provider': 'compatible',
                    'weight': weight, 'api_key': f'{key}-secret-fixture',
                    'base_url': f'http://127.0.0.1:{self.origin.server_port}/v1',
                    'note': f'routing notes for {key}',
                    'price': {'input': 1, 'output': 2, 'source': 'Fixture USD per m tokens'}}
                   for key, weight in [('selector', 1), ('expert', 1), ('inactive', 0)]]
        selector = targets[0]
        selector['catalog_ref'] = dict(managed=True, model_id='model-'+'a'*24, provider_id='provider-'+'b'*24,
                                       revision=1, provider_revision=1, settings_sha256=connection_digest(selector))
        return {'enabled': True, 'seed': 9, 'strategy': 'decision_model',
                'decision_target_id': 'selector', 'targets': targets, **fields}

    async def test_weighted_legacy_request_is_identical_to_legacy_select(self):
        route = RouterConfig.model_validate(self.router(strategy='weighted', decision_target_id=None))
        legacy, active = ProbabilityRouter(route), ProbabilityRouter(route)
        self.assertNotIn('strategy', route.model_dump())
        self.assertEqual([legacy.select(route) for _ in range(5)],
                         [await active.select_for_request(route, {}) for _ in range(5)])
        self.assertEqual(self.origin.requests, [])

    async def test_priority_chooses_first_enabled_table_row(self):
        raw = self.router(strategy='priority')
        raw['targets'] = [raw['targets'][2], raw['targets'][1], raw['targets'][0]]
        route = RouterConfig.model_validate(raw)
        selected, trace = await ProbabilityRouter(route).select_for_request(route, {})
        self.assertEqual((selected.id, trace['applied_strategy']), ('expert', 'priority'))
        self.assertEqual(self.origin.requests, [])

    async def test_decision_requires_managed_enabled_chat_model(self):
        for update in ({'weight': 0}, {'catalog_ref': None}, {'provider': 'openai'}):
            raw = self.router()
            raw['targets'][0].update(update)
            with self.assertRaises(ValidationError):
                RouterConfig.model_validate(raw)

    async def test_model_selects_allowlisted_target_and_selector_usage_is_attributed(self):
        route = RouterConfig.model_validate(self.router())
        log = Log()
        selected, trace = await ProbabilityRouter(route).select_for_request(route, {'recent_user_images': 3}, log=log)
        self.assertEqual(selected.id, 'expert')
        self.assertEqual(trace['applied_strategy'], 'decision_model')
        self.assertIsNone(trace['probability'])
        self.assertEqual(len(log.ends), 1)
        self.assertEqual(log.ends[0]['request_kind'], 'auxiliary_routing_decision')
        self.assertEqual(log.ends[0]['probability_router']['target_id'], 'selector')
        self.assertEqual(log.ends[0]['model'], 'selector-fixture')
        self.assertEqual(log.ends[0]['total_tokens'], 18)
        self.assertGreater(log.ends[0]['cost']['known_amount_usd'], 0)
        _, body, auth = self.origin.requests[0]
        self.assertEqual(auth, 'Bearer selector-secret-fixture')
        self.assertNotIn('tools', body)
        self.assertNotIn('inactive', json.dumps(body))
        self.assertNotIn('expert-secret-fixture', json.dumps(body))

    async def test_invalid_or_inactive_decision_uses_seeded_fallback_with_usage(self):
        self.origin.selector_choice = 'inactive'
        route = RouterConfig.model_validate(self.router())
        log = Log()
        expected, _ = ProbabilityRouter(route).select(route)
        chosen, trace = await ProbabilityRouter(route).select_for_request(route, {}, log=log)
        self.assertEqual(chosen, expected)
        self.assertEqual(trace['fallback_reason'], 'decision_target_invalid')
        self.assertEqual(trace['applied_strategy'], 'weighted')
        self.assertEqual(log.ends[0]['total_tokens'], 18)

    async def test_decision_timeout_uses_priority_and_auxiliary_skips_decision(self):
        self.origin.delay = .15
        route = RouterConfig.model_validate(self.router(decision_fallback='priority'))
        router = ProbabilityRouter(route)
        with patch('server.model_router.DECISION_TIMEOUT_S', .05):
            chosen, trace = await router.select_for_request(route, {})
        self.assertEqual((chosen.id, trace['applied_strategy']), ('selector', 'priority'))
        self.assertEqual(trace['fallback_reason'], 'decision_timeout')
        count = len(self.origin.requests)
        _, trace = await router.select_for_request(route, {}, generation=False)
        self.assertEqual((trace['index'], trace['fallback_reason']), (2, 'auxiliary_request'))
        self.assertEqual(len(self.origin.requests), count)

    async def test_cancelled_selector_does_not_execute_backup(self):
        route = RouterConfig.model_validate(self.router())
        router = ProbabilityRouter(route)
        self.origin.delay = .15
        log = Log()
        selected = asyncio.create_task(router.select_for_request(route, {}, log=log))
        await asyncio.sleep(.015)
        selected.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await selected
        self.assertEqual(log.ends[0]['status'], 'cancelled')

    async def test_qwen_gateway_decides_once_routes_request_and_keeps_context_local(self):
        # Native Qwen requires HTTPS in production. The owned fixture uses
        # loopback HTTP so it can inspect exactly what the two hops received.
        with patch('server.qwen_code_harness.validate_qwen_router_targets'):
            config = AgentConfig(harness='qwen_code', harness_mode='autonomous',
                provider='compatible', model='fixture', base_url='https://example.invalid/v1', router=self.router())
            log = Log()
            async with ProviderGateway(config, log=log) as gateway:
                loopback = gateway.client_config(config)
                async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
                    result = await client.post(loopback.base_url+'/chat/completions', json={
                        'model': 'fixture', 'stream': False,
                        'messages': [{'role': 'system', 'content': 'PRIVATE_SYSTEM_FIXTURE'},
                                     {'role': 'user', 'content': 'PRIVATE_USER_FIXTURE'}]},
                        headers={'Authorization': 'Bearer '+gateway.token})
            self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual([request[1]['model'] for request in self.origin.requests],
                         ['selector-fixture', 'expert-fixture'])
        self.assertNotIn('PRIVATE_', json.dumps(self.origin.requests[0][1]))
        self.assertIn('PRIVATE_USER_FIXTURE', json.dumps(self.origin.requests[1][1]))
        self.assertEqual(log.ends[-1]['probability_router']['target_id'], 'expert')
        self.assertEqual(log.ends[-1]['total_tokens'], 18)
        summary = router_summary(log.ends, config.router.model_dump())
        self.assertEqual((summary['calls'], summary['decision_calls']), (1, 1))
        self.assertEqual(summary['strategies'], ['decision_model'])
        self.assertTrue(all(row['probabilities'] == [] for row in summary['targets']))


    async def test_workbench_mujoco_invokes_selector_then_moves_with_chosen_model(self):
        from server.agent import AgentController, AgentStart
        from server.app import Worker
        from server.analysis import analyze_run
        from server.simulation import VENDOR

        assets = Path(os.environ.get('TIERACT_TEST_MENAGERIE', str(VENDOR)))
        if not (assets / 'franka_emika_panda/panda.xml').exists():
            self.skipTest('No MuJoCo Menagerie fixture in this environment')
        with tempfile.TemporaryDirectory(prefix='strategy-workbench-') as folder, \
                patch.dict('os.environ', {'EMBODI_RUNTIME_HEALTH_DIR': folder}), \
                patch('server.runlog.RUNS', Path(folder)), patch('server.simulation.VENDOR', assets):
            worker = Worker()
            worker.thread.start()
            try:
                self.assertTrue(await asyncio.to_thread(worker.ready.wait, 30))
                self.assertIsNone(worker.failure)
                await worker.execute({'action': 'load', 'model': 'panda', 'scene_id': 'tabletop', 'seed': 42})
                await worker.execute({'action': 'settle'})
                controller = AgentController(worker)
                config = AgentConfig(provider='compatible', harness='workbench', router=self.router())
                await controller.start(AgentStart(task='PRIVATE_MUJOCO_TASK_FIXTURE', one_round=True, max_sim_time_s=20),
                                       runtime_config=config)
                await asyncio.wait_for(controller.task, 30)
                self.assertEqual(len(controller.state['history']), 1, controller.state)
                summary = analyze_run(controller.state['run_id'])['probability_router']
                self.assertEqual((summary['calls'], summary['decision_calls']), (1, 1))
                self.assertEqual([request[1]['model'] for request in self.origin.requests],
                                 ['selector-fixture', 'expert-fixture'])
                self.assertNotIn('PRIVATE_MUJOCO_TASK_FIXTURE', json.dumps(self.origin.requests[0][1]))
            finally:
                worker.shutdown.set()
                await asyncio.to_thread(worker.thread.join, 10)


if __name__ == '__main__':
    unittest.main()

