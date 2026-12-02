"""Request-level routing against real HTTP and native MuJoCo (model outputs are fixtures)."""
import asyncio
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from unittest.mock import patch

from pydantic import ValidationError
from server.agent import AgentConfig, AgentController, AgentStart, agent_secrets
from server.analysis import analyze_run
from server.model_router import RouterConfig, ProbabilityRouter, configured_quote, target_config
from server.costing import calculate_call_cost
from server.rounds import timeline
from server.recovery import RecoveryCoordinator
from tests.worker_health import isolate_worker_health as setUpModule


def configuration(url='http://127.0.0.1:9999/v1', seed=5):
    return AgentConfig(provider='compatible', harness='workbench', max_rounds=10, router={
        'enabled': True, 'seed': seed, 'targets': [
            {'id': name, 'model': name+'-fixture', 'weight': weight, 'provider': 'compatible',
             'base_url': url, 'api_key': name+'-secret-fixture',
             'price': {'input': rate, 'output': rate*2, 'cached_input': rate/10, 'source': 'Synthetic test quote'}}
            for name, weight, rate in [('qwen', 80, 1), ('astra', 20, 5)]]})


def uni_configuration(url='http://127.0.0.1:9999/v1'):
    return AgentConfig(provider='openai', harness='uni_robot_agent', harness_mode='autonomous',
        model='planner-fixture', base_url='https://api.openai.com/v1', router={
            'enabled': True, 'seed': 7, 'targets': [
                {'id': 'qwen', 'model': 'qwen-fixture', 'weight': 80, 'provider': 'openai',
                 'base_url': url, 'api_key': 'qwen-secret-fixture'},
                {'id': 'astra', 'model': 'astra-fixture', 'weight': 20, 'provider': 'openai',
                 'base_url': url, 'api_key': 'astra-secret-fixture'}]})


class ProbabilityContractTests(unittest.TestCase):
    def test_uni_robot_agent_router_supports_mixed_responses_and_chat(self):
        from server.provider_gateway import validate_router_pool
        config = uni_configuration()
        self.assertEqual(validate_router_pool(config), 'responses')
        raw = config.model_dump()
        raw['router']['targets'][0]['provider'] = 'compatible'
        mixed = AgentConfig.model_validate(raw)
        self.assertEqual(validate_router_pool(mixed), 'responses')
        raw = config.model_dump()
        raw['router']['targets'][1]['provider'] = 'anthropic'
        with self.assertRaises(ValidationError):
            AgentConfig.model_validate(raw)
        direct = AgentConfig(provider='compatible', harness='uni_robot_agent', harness_mode='autonomous',
                             model='deepseek-flash', base_url='https://api.deepseek.com',
                             api_key='fixture')
        self.assertFalse(direct.router.enabled)
        for harness, mode in (('codex_cli', 'autonomous'), ('workbench', 'autonomous'), ('strands', 'autonomous')):
            with self.subTest(harness=harness):
                with self.assertRaises(ValidationError):
                    AgentConfig(harness=harness, provider='openai', harness_mode=mode, router=config.router)

    def test_independent_draws_reproducible_without_five_request_quota(self):
        c = configuration().router
        one, two = ProbabilityRouter(c), ProbabilityRouter(c)
        a = [one.select(c)[1] for _ in range(20000)]
        b = [two.select(c)[1] for _ in range(20000)]
        self.assertEqual(a, b)
        self.assertEqual(Counter(r['target_id'] for r in a[:10]), {'qwen': 7, 'astra': 3})
        n = sum(r['target_id'] == 'astra' for r in a)
        self.assertLess(abs(n-4000), 240)  # >4 sigma; broad preregistered distribution check.
        self.assertTrue(all(r['probability'] == (.8 if r['target_id'] == 'qwen' else .2) for r in a))

    def test_zero_weights_and_invalid_configs(self):
        raw = configuration().router.model_dump()
        raw['targets'][0]['weight'] = 0
        c = RouterConfig(**raw)
        sampler = ProbabilityRouter(c)
        self.assertEqual({sampler.select(c)[0].id for _ in range(50)}, {'astra'})
        for weights in ([0, 0], [-1, 1], [float('nan'), 1], [float('inf'), 1]):
            raw['targets'][0]['weight'], raw['targets'][1]['weight'] = weights
            with self.assertRaises(ValidationError): RouterConfig(**raw)
        for harness, provider, mode in [('codex_cli', 'codex', 'action'), ('dsh', 'compatible', 'action'), ('workbench','openai','autonomous')]:
            with self.assertRaises(ValidationError):
                AgentConfig(harness=harness, provider=provider, harness_mode=mode, router=configuration().router)

    def test_nested_credentials_save_read_switch_and_recovery(self):
        controller = AgentController(None)
        cfg = configuration()
        public = controller.configure(cfg)
        text = json.dumps(public)
        self.assertNotIn('secret-fixture', text)
        self.assertTrue(all(t['has_api_key'] for t in public['router']['targets']))
        again = AgentConfig(**cfg.model_dump(exclude={'api_key','harness_api_key'}))
        controller.configure(again)
        self.assertIn('qwen-secret-fixture', agent_secrets(controller.config))
        recovered, _ = RecoveryCoordinator._settings(controller.config, {'settings': {'timeout_s': 200}}, target_id='qwen')
        self.assertEqual(recovered.router.targets[0].api_key.get_secret_value(), 'qwen-secret-fixture')
        self.assertEqual(recovered.router.targets[0].timeout_s, 200)
        self.assertEqual(recovered.router.targets[1].timeout_s, 120)
        again = AgentConfig.model_validate(controller.config.model_dump())
        again.router.targets[0].base_url = 'https://different.example/v1'
        public = controller.configure(again)
        self.assertFalse(public['router']['targets'][0]['has_api_key'])
        self.assertTrue(public['router']['targets'][1]['has_api_key'])

    def test_explicit_service_price_and_missing_usage_remain_distinct(self):
        c = configuration(); target = c.router.targets[0]
        call = {'usage': {'prompt_tokens':1000,'completion_tokens':100,'prompt_tokens_details':{'cached_tokens':200}}}
        quote = configured_quote(target)
        cost = calculate_call_cost(call, quote)
        self.assertAlmostEqual(cost['amount_usd'], .00102)
        self.assertEqual(cost['basis'], 'user_configured_snapshot')
        self.assertTrue(any('用户配置' in w for w in cost['warnings']))
        self.assertIsNone(calculate_call_cost({'usage':None}, quote)['amount_usd'])
        self.assertFalse(target_config(c, target).router.enabled)
        self.assertEqual(target_config(c, target).api_key.get_secret_value(), 'qwen-secret-fixture')

    def test_router_ignores_inactive_single_model_effort_and_repairs_selected_model(self):
        config = configuration()
        config.reasoning_native, config.reasoning = True, 'old-model-effort'
        with patch('server.model_capabilities.cached_model_capabilities', return_value={'levels':['high']}) as capability:
            AgentController(None).configure(config)
            capability.assert_not_called()
            updated, _ = RecoveryCoordinator._settings(config, {'settings':{'reasoning':'high'}}, target_id='qwen')
            self.assertEqual(capability.call_args.args[0].model, 'qwen-fixture')
            self.assertEqual(updated.router.targets[0].reasoning,'high')
            self.assertIsNone(updated.router.targets[1].reasoning)
            with self.assertRaisesRegex(ValueError, '原生等级'):
                RecoveryCoordinator._settings(config, {'settings':{'reasoning':'bad-effort'}}, target_id='astra')


class RoutedMuJoCoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from server.app import Worker
        cls.tmp = tempfile.TemporaryDirectory(prefix='router-native-')
        cls.root = Path(cls.tmp.name)
        cls.run_patch = patch('server.runlog.RUNS', cls.root); cls.run_patch.start()
        cls.requests = []; cls.fail_next = False
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                prompt = body['messages'][1]['content'][0]['text'].split('\nJSON schema:')[0]
                obs = json.loads(prompt)['observation']
                cls.requests.append({'model':body['model'], 'images':sum(p['type']=='image_url' for p in body['messages'][1]['content']),
                    'task':json.loads(prompt).get('task'), 'observed_time':obs['time']})
                if cls.fail_next:
                    cls.fail_next = False
                    self.send_response(503); self.send_header('Content-Type','application/json'); self.end_headers()
                    self.wfile.write(json.dumps({'error':{'message':'Explicit fixture outage'}}).encode()); return
                pose = obs['tcp']; pose['position_m'][2] += .002
                action = {'status':'move', **pose, 'gripper_open':1, 'duration_s':.5, 'explanation':'Synthetic boundary action, not an LLM result.'}
                payload = {'id':'fixture', 'object':'chat.completion', 'created':0, 'model':body['model'],
                    'choices':[{'index':0,'finish_reason':'stop','message':{'role':'assistant','content':json.dumps(action)}}],
                    'usage':{'prompt_tokens':1000,'completion_tokens':100,'total_tokens':1100,'prompt_tokens_details':{'cached_tokens':200}}}
                self.send_response(200); self.send_header('Content-Type','application/json'); self.end_headers()
                self.wfile.write(json.dumps(payload).encode())
        cls.http = ThreadingHTTPServer(('127.0.0.1',0),Handler)
        cls.http_thread = threading.Thread(target=cls.http.serve_forever,daemon=True); cls.http_thread.start()
        cls.worker = Worker(); cls.worker.thread.start()
        assert cls.worker.ready.wait(40) and cls.worker.failure is None, cls.worker.failure

    @classmethod
    def tearDownClass(cls):
        cls.worker.shutdown.set(); cls.worker.thread.join(10)
        cls.http.shutdown(); cls.http.server_close(); cls.http_thread.join(5)
        cls.run_patch.stop(); cls.tmp.cleanup()

    def run_task(self, retry=False):
        async def check():
            self.requests.clear()
            await self.worker.execute({'action':'load','model':'panda','scene_id':'tabletop','seed':42})
            await self.worker.execute({'action':'settle'})
            controller = AgentController(self.worker)
            config = configuration(f'http://127.0.0.1:{self.http.server_port}/v1')
            if retry: config.max_rounds=1
            controller.configure(config)
            if retry:
                type(self).fail_next=True
                class ExplicitRetry:
                    async def call(_,owner,phase,operation,observation,config):
                        try: return await operation('',config)
                        except Exception:
                            return await operation('Retry the failed provider request.',config)
                controller.recovery=ExplicitRetry()
            await controller.start(AgentStart(task='接口与原生 MuJoCo 验收：末端小步上移，保持夹爪。', max_sim_time_s=20))
            await asyncio.wait_for(controller.task,90)
            return controller
        return asyncio.run(check())

    def test_native_physics_http_routing_telemetry_and_analysis(self):
        controller = self.run_task()
        self.assertEqual(controller.state['status'],'limit',controller.state)
        report = analyze_run(controller.state['run_id'])
        summary=report['probability_router']
        self.assertEqual(summary['calls'],10)
        counts=Counter(r['model'] for r in self.requests)
        self.assertEqual(counts, {'qwen-fixture':7,'astra-fixture':3})
        self.assertTrue(all(r['images']==3 for r in self.requests))
        self.assertGreater(self.requests[-1]['observed_time'],self.requests[0]['observed_time'])
        self.assertEqual(report['total']['input_tokens'],10000)
        self.assertAlmostEqual(report['cost']['amount_usd'],7*.00102+3*.00510)
        rows=timeline(controller.state['run_id'])
        self.assertEqual(len(rows['rounds']),10)
        self.assertEqual(sum(s['lane']=='model' for s in rows['execution_trace']['spans']),10)
        self.assertEqual(sum(s['label']=='move_tcp' for s in rows['execution_trace']['spans']),10)
        self.assertTrue(all(r['after']['evaluation_valid'] for r in rows['rounds']))
        self.assertFalse(any(r['after']['success'] for r in rows['rounds']))
        raw=(self.root/controller.state['run_id']/'events.jsonl').read_text(encoding='utf-8')
        self.assertNotIn('secret-fixture',raw)
        if os.environ.get('TIERACT_ROUTER_ACCEPTANCE_DIR'):
            out=Path(os.environ['TIERACT_ROUTER_ACCEPTANCE_DIR']);out.mkdir(parents=True,exist_ok=True)
            shutil.copytree(self.root/controller.state['run_id'],out/controller.state['run_id'])
            (out/'native-http-fixture-report.json').write_text(json.dumps({'scope':'Real MuJoCo and HTTP; synthetic model responses and prices, not Qwen/Astra performance or actual spend.', 'analysis':report,'timeline':rows},ensure_ascii=False,indent=2),encoding='utf-8')

    def test_explicit_retry_resamples_and_records_failed_http_request(self):
        controller=self.run_task(retry=True)
        report=analyze_run(controller.state['run_id'])
        calls=report['rounds']
        self.assertEqual(len(self.requests),2,'SDK must not retry invisibly')
        self.assertEqual([c['status'] for c in calls],['error','complete'])
        self.assertEqual([c['probability_router']['index'] for c in calls],[1,2])
        self.assertNotEqual(calls[0]['probability_router']['draw'],calls[1]['probability_router']['draw'])
        self.assertEqual(report['probability_router']['calls'],2)
        self.assertIsNone(calls[0]['cost']['amount_usd'])
        self.assertEqual(len(controller.state['history']),1,'No physical command is replayed on a request retry')


if __name__=='__main__': unittest.main()
