"""Strict uni contracts: real HTTP boundary, complete history, roles and recipes."""
import asyncio
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from server.agent import AgentConfig, AgentController, AgentStart
from server.autonomy_cli import run_codex_session
from server.provider_gateway import ProviderGateway
from server.uni_context import select_context, UniContextOptions
from server.uni_context_vendor.history import ContextRequest
from server.uni_context_vendor.policies.sliding_window import SlidingWindowPolicy, ContextBudgetExceeded
from server.uni_recipe import uni_recipe_profile
from server.lab_methods import method_summary, rebind_credentials


def history(n=28, length=800):
    items = [{'type': 'message', 'role': 'user', 'content': 'preserve original task'}]
    for i in range(n):
        items += [{'type': 'function_call', 'name': 'move', 'call_id': str(i), 'arguments': '{}'},
                  {'type': 'function_call_output', 'call_id': str(i), 'output': [
                      {'type': 'input_text', 'text': str(i) + ':' + 'x' * length},
                      {'type': 'input_image', 'image_url': 'data:image/png;base64,fixture'}]}]
    return {'model': 'fixture', 'instructions': 'robot instructions', 'tools': [], 'input': items}


class ContextTests(unittest.TestCase):
    def test_vendor_is_pinned_byte_for_byte_except_namespace(self):
        folder = Path(__file__).parents[1] / 'server/uni_context_vendor'
        manifest = json.loads((folder / 'UPSTREAM.json').read_text())
        self.assertEqual(manifest['revision'], 'd5e8085cebc05e59aaf9e237e24c7a59b1a59708')
        for name, hashes in manifest['files'].items():
            blob = (folder / name).read_bytes()
            self.assertEqual(hashlib.sha256(blob).hexdigest(), hashes['local_sha256'])
            upstream = blob.replace(b'server.uni_context_vendor', b'uni_robot_agent.context')
            self.assertEqual(hashlib.sha256(upstream).hexdigest(), hashes['upstream_sha256'])

    def test_complete_policy_matches_official_and_pairs_survive_pressure(self):
        body = history(); original = deepcopy(body)
        options = UniContextOptions(max_estimated_input_tokens=6000, target_estimated_input_tokens=3000)
        effective, metadata = select_context(body, 'responses', options=options)
        expected = SlidingWindowPolicy(**options.model_dump()).select(ContextRequest(body))
        self.assertEqual(effective, expected.request.body)
        self.assertEqual(body, original)
        self.assertGreater(len(metadata['dropped_item_ids']), 0)
        self.assertEqual(effective['input'][0], original['input'][0])
        calls = [i['call_id'] for i in effective['input'] if i.get('type') == 'function_call']
        results = [i['call_id'] for i in effective['input'] if i.get('type') == 'function_call_output']
        self.assertEqual(calls, results)
        self.assertEqual(calls[-4:], ['24', '25', '26', '27'])
        self.assertEqual(select_context(body, 'responses', options=options)[0], effective)

    def test_images_evict_in_official_batches_independent_of_text_pressure(self):
        effective, meta = select_context(history(24, 2), 'responses')
        self.assertEqual(meta['reason'], 'image_window')
        images = [p for i in effective['input'] for p in i.get('output', []) if p['type'] == 'input_image']
        self.assertEqual(len(images), 4)
        self.assertEqual(len(effective['input']), 49)

    def test_provider_owned_history_and_untrimmable_context_fail_closed(self):
        with self.assertRaisesRegex(ValueError, 'previous_response_id'):
            select_context({**history(), 'previous_response_id': 'server-owned'}, 'responses')
        with self.assertRaises(ContextBudgetExceeded):
            select_context({'input': [{'role': 'user', 'content': 'x' * 15000}]}, 'responses',
                           options=UniContextOptions(max_estimated_input_tokens=2000, target_estimated_input_tokens=1000))

    def test_compaction_preserves_text_blocks_but_still_applies_image_window(self):
        body = history()
        effective, meta = select_context(body, 'responses', endpoint='responses/compact',
            options=UniContextOptions(max_estimated_input_tokens=2000, target_estimated_input_tokens=1000))
        self.assertEqual(len(effective['input']), len(body['input']))
        self.assertEqual(meta['reason'], 'preserve_history')
        self.assertNotEqual(effective, body)

    def test_messages_native_fields_signatures_and_pairing_survive(self):
        messages = [{'role': 'user', 'content': 'task'}]
        for i in range(28):
            messages += [{'role': 'assistant', 'content': [
                {'type': 'thinking', 'thinking': 'private signed content', 'signature': 'signed-' + str(i)},
                {'type': 'tool_use', 'id': str(i), 'name': 'move', 'input': {'x': i}}]},
                {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': str(i), 'is_error': False,
                    'content': [{'type': 'text', 'text': 'x' * 1000},
                                {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': 'fixture'}}]}]}]
        body = {'messages': messages, 'system': [{'type': 'text', 'text': 'system'}], 'max_tokens': 1234}
        original = deepcopy(body)
        effective, meta = select_context(body, 'messages', options=UniContextOptions(
            max_estimated_input_tokens=6000, target_estimated_input_tokens=3000))
        self.assertEqual(body, original)
        self.assertEqual(effective['system'], body['system'])
        self.assertEqual(effective['max_tokens'], 1234)
        self.assertEqual(effective['messages'][0], messages[0])
        calls = [p['id'] for m in effective['messages'] for p in m['content'] if isinstance(p, dict) and p['type'] == 'tool_use']
        outputs = [p['tool_use_id'] for m in effective['messages'] for p in m['content'] if isinstance(p, dict) and p['type'] == 'tool_result']
        self.assertEqual(calls, outputs)
        for m in effective['messages']:
            if m['role'] == 'assistant':
                self.assertIn(m, messages)
        self.assertEqual(meta['protocol_adapter'], 'messages_projection_v1')
        self.assertTrue(meta['dropped_item_ids'])

    def test_messages_no_pressure_is_lossless_including_user_images(self):
        body = {'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': 'task'},
            {'type': 'image', 'source': {'data': 'user-image'}}]}, {'role': 'assistant', 'content': [
            {'type': 'thinking', 'thinking': 'text', 'signature': 'signature'}, {'type': 'text', 'text': 'answer'}]}],
            'system': 'sys', 'temperature': .3}
        self.assertEqual(select_context(body, 'messages')[0], body)


class GatewayContracts(unittest.IsolatedAsyncioTestCase):
    async def test_all_direct_protocols_apply_policy_before_upstream(self):
        for provider in ('codex', 'openai', 'compatible', 'anthropic'):
            with self.subTest(provider=provider):
                config = AgentConfig(provider=provider, harness='uni_robot_agent', harness_mode='autonomous',
                    model='fixture', base_url='https://fixture.example', api_key='upstream-secret')
                gateway = ProviderGateway(config)
                delivered = []
                def upstream(req):
                    delivered.append(req)
                    if provider == 'compatible':
                        data = {'id': 'c', 'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': 'ok'}}]}
                    elif provider == 'anthropic':
                        data = {'id': 'm', 'type': 'message', 'content': []}
                    else:
                        data = {'id': 'r', 'output': []}
                    class Body(httpx.AsyncByteStream):
                        async def __aiter__(self):
                            yield json.dumps(data).encode()
                    return httpx.Response(200, headers={'content-type': 'application/json'}, stream=Body())
                async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as outbound:
                    gateway._client = outbound
                    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gateway._app), base_url='http://127.0.0.1') as client:
                        headers = ({'x-tieract-gateway': gateway.token, 'Authorization': 'Bearer native-login', 'chatgpt-account-id': 'fixture-account'}
                                   if provider == 'codex' else {'Authorization': 'Bearer ' + gateway.token})
                        body = history(24, 2) if provider != 'anthropic' else {'messages': [{'role': 'user', 'content': 'task'}]}
                        endpoint = '/r/messages/v1/messages' if provider == 'anthropic' else '/r/responses/v1/responses'
                        rejected = await client.post(endpoint, json={**body, 'previous_response_id': 'implicit'}, headers=headers)
                        self.assertEqual(rejected.status_code, 400)
                        self.assertEqual(delivered, [])
                        response = await client.post(endpoint, json=body, headers=headers)
                        self.assertEqual(response.status_code, 200, response.text)
                        request = delivered[-1]
                        self.assertNotIn('x-tieract-gateway', request.headers)
                        if provider == 'codex':
                            self.assertEqual(str(request.url), 'https://chatgpt.com/backend-api/codex/responses')
                            self.assertEqual(request.headers['authorization'], 'Bearer native-login')
                            self.assertNotIn('max_output_tokens', json.loads(request.content))
                        if provider in ('codex', 'openai'):
                            self.assertIn('[image omitted:', request.content.decode())

    async def test_codex_system_role_and_gateway_secret_use_separate_channels(self):
        config = AgentConfig(provider='codex', harness='uni_robot_agent', harness_mode='autonomous',
            model='fixture', base_url='http://127.0.0.1:12345/r/responses/v1', api_key='gateway-secret')
        observed = {}
        async def run(args, env, folder, prompt, events):
            observed.update(args=args, env=env, prompt=prompt)
            instruction = next(arg for arg in args if arg.startswith('model_instructions_file='))
            observed['system'] = Path(json.loads(instruction.split('=', 1)[1])).read_text()
            return {'status': 'completed'}
        with patch('server.autonomy_cli._run', run), patch('server.agent.codex_executable', return_value='codex'):
            await run_codex_session(config, 'task only', 'http://127.0.0.1:1234/mcp', 'mcp-secret', lambda e: None, system_prompt='robot system')
        self.assertEqual(observed['prompt'], 'task only')
        self.assertEqual(observed['system'], 'robot system')
        self.assertEqual(observed['env']['TIERACT_UNI_GATEWAY_KEY'], 'gateway-secret')
        self.assertNotIn('gateway-secret', ' '.join(observed['args']))
        self.assertIn('requires_openai_auth=true', ' '.join(observed['args']))
        self.assertIn('supports_websockets=false', ' '.join(observed['args']))

    async def test_uni_disables_evaluator_stop_before_engine_run_limits_and_logging(self):
        from tests.test_autonomy import Worker
        worker = Worker()
        controller = AgentController(worker)
        controller.config = AgentConfig(provider='openai', harness='uni_robot_agent', harness_mode='autonomous', model='fixture', api_key='fixture')
        observed = {}
        async def run(one_round):
            observed.update(controller.state)
        with patch('server.agent.validate_agent_access'), patch.object(controller, 'run', run):
            await controller.start(AgentStart(task='task', evaluator_stop=True, max_sim_time_s=47, max_environment_steps=19))
            await controller.task
        self.assertIs(observed['evaluator_stop'], False)
        self.assertEqual(observed['max_sim_time_s'], 47)
        self.assertEqual(observed['max_environment_steps'], 19)


class RecipeTests(unittest.TestCase):
    def test_native_endings_remain_effective_without_oracle_stopping(self):
        from server.task_verification import environment_stop
        from server.simulators import EVALUATORS
        snapshot = {'ready': True, 'backend': {'engine_id': 'mujoco'},
                    'evaluation': {'source': EVALUATORS['mujoco'][0], 'success': True}}
        self.assertIsNone(environment_stop(snapshot, evaluator_stop=False))
        snapshot['evaluation'].update(success=False, task_graph={'terminal_failure': True})
        self.assertIsNone(environment_stop(snapshot, evaluator_stop=False))
        self.assertEqual(environment_stop(snapshot)['status'], 'failed')
        snapshot['evaluation']['terminated'] = True
        self.assertEqual(environment_stop(snapshot, evaluator_stop=False)['status'], 'failed')
        snapshot['evaluation'].update(success=True)
        self.assertEqual(environment_stop(snapshot, evaluator_stop=False)['status'], 'verified')

    def test_all_uni_providers_use_request_accounting_without_cli_double_counting(self):
        from server.autonomy import SessionTelemetry
        from unittest.mock import Mock
        for provider in ('codex', 'openai', 'compatible', 'anthropic'):
            config = AgentConfig(harness='uni_robot_agent', harness_mode='autonomous', provider=provider)
            log = Mock()
            owner = SimpleNamespace(state={})
            trace = SessionTelemetry(owner, config, log, None)
            self.assertFalse(trace.session_aggregate)
            log.begin_inference.assert_not_called()

    def test_profile_follows_frozen_actor_and_router_not_display_name(self):
        pure = AgentConfig(harness='uni_robot_agent', harness_mode='autonomous', provider='openai', model='m')
        self.assertEqual(uni_recipe_profile(pure)['label'], 'Direct')
        pure.autonomy_actor_enabled = True
        self.assertEqual(uni_recipe_profile(pure)['label'], 'Hybrid')
        pure.router.enabled = True
        self.assertEqual(uni_recipe_profile(pure)['label'], 'Hybrid · Router 扩展')
        self.assertFalse(uni_recipe_profile(pure)['single_model_baseline'])

    def test_derived_direct_preserves_original_and_credential_binding(self):
        source = {'agent': AgentConfig(harness='uni_robot_agent', harness_mode='autonomous', provider='compatible',
            model='qwen', base_url='https://example.com', autonomy_actor_enabled=True).model_dump()}
        original = deepcopy(source)
        target = deepcopy(source); target['agent']['autonomy_actor_enabled'] = False
        credentials = {'agent_api_key': 'secret'}
        self.assertEqual(rebind_credentials(credentials, source, target)['agent_api_key'], 'secret')
        self.assertEqual(source, original)
        self.assertEqual(uni_recipe_profile(target['agent'])['mode'], 'Direct')


if __name__ == '__main__':
    unittest.main()
