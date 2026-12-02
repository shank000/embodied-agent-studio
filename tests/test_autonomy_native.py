"""Opt-in actual CLI -> official MCP -> RobotToolSession -> MuJoCo acceptance.

Only the model HTTP response is a fixture. Images, IK, physics, observations,
task verification, official MCP transport and the native CLIs are real.
Run this module in its own process with EMBODIWORKS_AUTONOMY_NATIVE_TESTS=1.
"""
import asyncio
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from server.agent import AgentConfig
from server import autonomy_native
from server.autonomy_cli import run_claude_session, run_codex_session
from server.autonomy_dsh import run_dsh_session
from server.autonomy_mcp import robot_endpoint
from server.autonomy_tools import RobotToolSession
from server.policy import PolicyConfig
from server.runlog import RunLog

from tests.worker_health import isolate_worker_health as setUpModule


def _observations(value):
    if isinstance(value, dict):
        if isinstance(value.get('observation'), dict):
            yield value['observation']
        for item in value.values():
            yield from _observations(item)
    elif isinstance(value, list):
        for item in value:
            yield from _observations(item)
    elif isinstance(value, str) and value.startswith('{') and 'observation_id' in value:
        try:
            # Chat Completions joins MCP text blocks (JSON + camera labels)
            # into one string. Read the first JSON value, keeping real content.
            yield from _observations(json.JSONDecoder().raw_decode(value)[0])
        except ValueError:
            pass


class AdapterContractTests(unittest.TestCase):
    def test_stale_codex_adapter_is_rejected_before_simulation(self):
        config = AgentConfig(harness='uni_robot_agent', harness_mode='autonomous', provider='codex', model='fixture')

        async def stale_adapter(config, prompt, mcp_url, mcp_token, on_event, *, tool_names=()):
            pass

        with patch.object(autonomy_native, 'runtime_python') as runtime, \
             patch('server.autonomy_cli.run_codex_session', stale_adapter):
            with self.assertRaisesRegex(ValueError, '缺少 .*system_prompt'):
                autonomy_native.validate_adapter_contract(config)
        runtime.assert_called_once_with()

    def test_current_adapters_satisfy_official_harness_contract(self):
        for provider in ('codex', 'anthropic'):
            with self.subTest(provider=provider), patch.object(autonomy_native, 'runtime_python'):
                autonomy_native.validate_adapter_contract(
                    AgentConfig(harness='uni_robot_agent', harness_mode='autonomous', provider=provider, model='fixture'))


class ModelFixture:
    def __init__(self, *, policy=False, port=0, reset_sessions=False, tool_prefix='mcp__robot__', responses_functions=False, uni_jobs=False):
        self.requests = []
        self.latest = []
        self.errors = []
        self.tool_requests = []
        self.policy_requests = []
        self.session_request_number = 0
        self.sequence = ('observe', 'call_tool', 'execute_action',
                         'run_policy' if policy else 'execute_action', 'verify_task', 'finish')
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))))
                if self.path == '/vision':
                    fixture.tool_requests.append({'body': body, 'authorization': self.headers.get('Authorization')})
                    data = json.dumps({'protocol': 'embodied-tool-v1', 'result': {'objects': ['red cube'], 'message': 'fixture vision result'}}).encode()
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if self.path == '/policy':
                    fixture.policy_requests.append({'body': body, 'authorization': self.headers.get('Authorization')})
                    actuators = body['observation']['actuators']
                    initial = [actuator['target'] for actuator in actuators]
                    actions = []
                    for increment in (.02, .04):
                        target = list(initial)
                        target[0] += increment
                        actions.append(target)
                    data = json.dumps({'protocol': 'embodied-policy-v1', 'action_type': 'actuator_targets',
                        'joint_names': [actuator['name'] for actuator in actuators], 'actions': actions,
                        'dt_s': .2, 'summary': 'Fixture two-frame joint motion chunk.'}).encode()
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if 'count_tokens' in self.path:
                    data = b'{"input_tokens":1}'
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                fixture.requests.append(body)
                if reset_sessions and not list(_observations(body)):
                    fixture.session_request_number = 0
                fixture.session_request_number += 1
                n = fixture.session_request_number
                name = fixture.sequence[min(n - 1, len(fixture.sequence) - 1)]
                arguments = {}
                if n > 1:
                    observed = list(_observations(body))
                    if not observed:
                        fixture.errors.append('Native CLI did not forward public robot observation.')
                    else:
                        latest = max(observed, key=lambda observation: observation['observation_id'])
                        fixture.latest.append(deepcopy(latest))
                        arguments = {'observation_id': latest['observation_id']}
                        if name == 'view_env_state':
                            arguments['step'] = 0
                        elif name == 'move':
                            position = list(latest['tcp']['position_m'])
                            position[2] += .02
                            arguments.update(targets=[{'arm': 'left', 'pose': [*position, 0., 0., 0.]}],
                                             max_steps=24)
                        elif name == 'execute_action':
                            position = list(latest['tcp']['position_m'])
                            position[2] += .02
                            arguments['action'] = {'status': 'move', 'frame': 'world', 'position_m': position,
                                'quaternion_wxyz': latest['tcp']['quaternion_wxyz'], 'gripper_open': 1.,
                                'duration_s': .5, 'explanation': 'Raise TCP by two centimetres using latest physical feedback.',
                                'robot_id': None, 'hand_joint_positions_rad': None}
                        elif name == 'call_tool':
                            arguments.update(name='vision_fixture', instruction='Inspect the three cameras.', input={})
                        elif name == 'run_policy':
                            arguments['instruction'] = 'Apply one bounded two-frame joint motion chunk.'
                        elif name == 'finish':
                            if uni_jobs:
                                arguments.update(status='success',
                                                 summary='Fixture claims completion; the environment must reject this claim.')
                            else:
                                arguments['explanation'] = (
                                    'Fixture claims completion; the environment must reject this claim.')
                        elif name == 'verify_task':
                            arguments['explanation'] = 'Fixture claims completion; the environment must reject this claim.'
                completed = n > len(fixture.sequence)
                events = None
                if '/chat/completions' in self.path:
                    delta = ({'role': 'assistant', 'content': 'The model claims success.'} if completed else
                        {'role': 'assistant', 'tool_calls': [{'index': 0, 'id': f'tool{n}', 'type': 'function',
                            'function': {'name': tool_prefix + name, 'arguments': json.dumps(arguments)}}]})
                    chunks = [{'id': f'chat{n}', 'object': 'chat.completion.chunk', 'model': body['model'], 'created': 0,
                               'choices': [{'index': 0, 'delta': delta, 'finish_reason': None}]},
                              {'id': f'chat{n}', 'object': 'chat.completion.chunk', 'model': body['model'], 'created': 0,
                               'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop' if completed else 'tool_calls'}],
                               'usage': {'prompt_tokens': 10, 'completion_tokens': 7, 'total_tokens': 17}}]
                    data = (''.join('data: ' + json.dumps(chunk) + '\n\n' for chunk in chunks) + 'data: [DONE]\n\n').encode()
                elif 'messages' in self.path:
                    block = ({'type': 'text', 'text': 'The model claims success.'} if completed else
                             {'type': 'tool_use', 'id': f'tool{n}', 'name': tool_prefix + name, 'input': {}})
                    events = [('message_start', {'message': {'id': f'msg{n}', 'type': 'message', 'role': 'assistant',
                        'model': body['model'], 'content': [], 'stop_reason': None, 'stop_sequence': None,
                        'usage': {'input_tokens': 10, 'output_tokens': 0, 'cache_read_input_tokens': 0, 'cache_creation_input_tokens': 0}}}),
                        ('content_block_start', {'index': 0, 'content_block': {**block, **({'text': ''} if completed else {})}}),
                        ('content_block_delta', {'index': 0, 'delta': {'type': 'text_delta', 'text': block['text']} if completed else
                                                {'type': 'input_json_delta', 'partial_json': json.dumps(arguments)}}),
                        ('content_block_stop', {'index': 0}),
                        ('message_delta', {'delta': {'stop_reason': 'end_turn' if completed else 'tool_use', 'stop_sequence': None},
                                           'usage': {'output_tokens': 7}}), ('message_stop', {})]
                else:
                    item = ({'id': f'msg{n}', 'type': 'message', 'status': 'completed', 'role': 'assistant',
                             'content': [{'type': 'output_text', 'text': 'The model claims success.', 'annotations': []}]}
                            if completed else {'id': f'fc{n}', 'type': 'custom_tool_call', 'call_id': f'c{n}',
                            'name': 'exec', 'namespace': 'functions', 'status': 'completed',
                            'input': f'const r = await tools.mcp__robot__{name}({json.dumps(arguments)}); '
                                     'for(const c of r.content){if(c.type==="image") image(c); else if(c.type==="text") text(c.text);}'})
                    if uni_jobs and not completed and name in ('move', 'execute_action', 'run_policy'):
                        item['input'] += ' for(const c of r.content){if(c.type==="text"){const j=JSON.parse(c.text); if(j.job_id){const done=await tools.mcp__robot__wait_for_tool({job_id:j.job_id,timeout:60}); for(const d of done.content){if(d.type==="image") image(d);else if(d.type==="text") text(d.text);}}}}'
                    if responses_functions and not completed:
                        item = {'id': f'fc{n}', 'type': 'function_call', 'call_id': f'c{n}', 'name': tool_prefix + name,
                                'status': 'completed', 'arguments': json.dumps(arguments)}
                    response = {'id': f'resp{n}', 'object': 'response', 'status': 'completed', 'model': body['model'],
                        'output': [item], 'usage': {'input_tokens': 10, 'output_tokens': 7, 'total_tokens': 17,
                                                  'input_tokens_details': {'cached_tokens': 0}},
                        'error': None, 'incomplete_details': None}
                    events = [('response.created', {'response': {**response, 'status': 'in_progress', 'output': []}}),
                        ('response.output_item.added', {'output_index': 0, 'item': {**item, 'status': 'in_progress'}}),
                        ('response.output_item.done', {'output_index': 0, 'item': item}),
                        ('response.completed', {'response': response})]
                    if responses_functions and not completed:
                        events.insert(2, ('response.function_call_arguments.done', {
                            'item_id': item['id'], 'output_index': 0, 'arguments': item['arguments']}))
                if events is not None:
                    data = ''.join(f'event: {kind}\ndata: {json.dumps({"type": kind, **value})}\n\n' for kind, value in events).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # Expected when the cancellation test stops its own CLI.

        self.server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@unittest.skipUnless(os.getenv('EMBODIWORKS_AUTONOMY_NATIVE_TESTS') == '1', 'opt-in CLI/MCP/MuJoCo native acceptance')
class NativeAutonomyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from server.app import Worker
        cls.worker = Worker()
        cls.worker.thread.start()
        if not cls.worker.ready.wait(30) or cls.worker.failure:
            cls.worker.shutdown.set()
            cls.worker.thread.join(5)
            raise AssertionError(cls.worker.failure or 'MuJoCo startup timed out')

    @classmethod
    def tearDownClass(cls):
        cls.worker.shutdown.set()
        cls.worker.thread.join(10)
        assert not cls.worker.thread.is_alive(), 'MuJoCo worker did not stop'

    async def scenario(self, kind, *, cancel=False, policy=False):
        await self.worker.execute({'action': 'load', 'model': 'panda', 'scene_id': 'tabletop', 'seed': 42, 'task_id': 'lift_red'})
        await self.worker.execute({'action': 'settle'})
        await self.worker.execute({'action': 'pause', 'value': True})
        with self.worker.lock:
            initial = deepcopy(self.worker.snapshot)
        fixture = ModelFixture(policy=policy)
        config = AgentConfig(provider={'codex': 'openai', 'claude': 'anthropic', 'dsh': 'compatible'}[kind],
            harness={'codex': 'codex_cli', 'claude': 'claude_code', 'dsh': 'dsh'}[kind], harness_mode='autonomous',
            model={'codex': 'gpt-6-astra', 'claude': 'claude-sonnet-4-6', 'dsh': 'native-fixture-model'}[kind], reasoning=None,
            base_url=fixture.base + ('/v1' if kind != 'claude' else ''), api_key='native-model-fixture',
            timeout_s=30, max_output_tokens=2048, max_rounds=None,
            autonomy_tools=[{'name': 'vision_fixture', 'model': 'fixture-vision', 'description': 'Local test vision service',
                             'endpoint': fixture.base + '/vision', 'api_key': 'private-tool-key'}])
        owner = SimpleNamespace(worker=self.worker, _accepting=True, observation_id=0,
            state={'active': True, 'status': 'thinking', 'history': [], 'max_rounds': None,
                   'max_sim_time_s': 30., 'max_environment_steps': 30, 'evaluator_stop': True})
        events = []
        execution_started = asyncio.Event()

        def event(value):
            events.append(value)

        try:
            with tempfile.TemporaryDirectory(prefix='native-autonomy-acceptance-') as folder, \
                    patch.dict(os.environ, {'CODEX_HOME': folder}):
                log = RunLog('agent', {'task': 'lift_red', 'native_acceptance': True}, directory=Path(folder))
                policy_config = PolicyConfig(kind='vla', model='fixture-vla', endpoint=fixture.base + '/policy',
                    api_key='private-policy-key', horizon=2, dt_s=.2) if policy else None
                session = RobotToolSession(owner, config, log, initial, policy_config)
                original = self.worker.execute
                commands = []

                async def instrument(command):
                    commands.append(deepcopy(command))
                    result = await original(command)
                    if command['action'] == 'move_tcp':
                        execution_started.set()
                    return result

                try:
                    with patch.object(self.worker, 'execute', side_effect=instrument):
                        async with robot_endpoint(session) as (url, token):
                            async with httpx.AsyncClient(trust_env=False) as client:
                                unauthorized = await client.post(url, json={'jsonrpc': '2.0', 'method': 'tools/list', 'id': 1})
                                self.assertEqual(unauthorized.status_code, 401)
                            fn = {'codex': run_codex_session, 'claude': run_claude_session, 'dsh': run_dsh_session}[kind]
                            task = asyncio.create_task(fn(config, 'Move the TCP up twice, then request environment verification.', url, token, event))
                            if cancel:
                                await asyncio.wait_for(execution_started.wait(), 20)
                                owner._accepting = False
                                await session.close()
                                task.cancel()
                                with self.assertRaises(asyncio.CancelledError):
                                    await asyncio.wait_for(task, 10)
                                before = len([command for command in commands if command['action'] == 'move_tcp'])
                                self.assertEqual(before, 1, 'Cancel only after real MuJoCo motion has begun')
                                self.assertIn('stop', [command['action'] for command in commands])
                                with self.assertRaises(asyncio.CancelledError):
                                    await session.call('execute_action', {'observation_id': 1, 'action': {}})
                                await asyncio.sleep(.2)
                                self.assertEqual(before, len([command for command in commands if command['action'] == 'move_tcp']))
                                self.assertNotEqual(owner.state['status'], 'verified')
                                self.assertEqual(events[-1]['status'], 'stopped')
                            else:
                                result = await asyncio.wait_for(task, 50)
                                self.assertEqual(result['status'], 'completed')
                                self.assertFalse(fixture.errors, str(fixture.errors) + '\n' + json.dumps(events, ensure_ascii=False)[:10000])
                                self.assertEqual(len(fixture.requests), 7)
                                self.assertEqual(len(fixture.tool_requests), 1)
                                self.assertEqual(fixture.tool_requests[0]['authorization'], 'Bearer private-tool-key')
                                self.assertEqual(len(fixture.tool_requests[0]['body']['observation']['cameras']), 3)
                                self.assertIn('fixture vision result', json.dumps(fixture.requests[2]))
                                self.assertNotIn('private-tool-key', json.dumps(fixture.requests))
                                motions = [command for command in commands if command['action'] == 'move_tcp']
                                self.assertEqual(len(motions), 1 if policy else 2)
                                self.assertGreater(fixture.latest[2]['time'], fixture.latest[1]['time'])
                                self.assertGreater(fixture.latest[3]['time'], fixture.latest[2]['time'])
                                if policy:
                                    self.assertEqual(len(fixture.policy_requests), 1)
                                    policy_request = fixture.policy_requests[0]
                                    self.assertEqual(policy_request['authorization'], 'Bearer private-policy-key')
                                    self.assertEqual(len(policy_request['body']['observation']['cameras']), 3)
                                    self.assertTrue(policy_request['body']['reset'])
                                    self.assertEqual(policy_request['body']['horizon'], 2)
                                    chunks = [command for command in commands if command['action'] == 'policy_chunk']
                                    self.assertEqual(len(chunks), 1)
                                    self.assertEqual(len(chunks[0]['actions']), 2)
                                    self.assertGreater(fixture.latest[3]['joints'][0]['position_rad'],
                                                       fixture.latest[2]['joints'][0]['position_rad'] + .005)
                                    self.assertNotIn('private-policy-key', json.dumps(fixture.requests))
                                else:
                                    self.assertGreater(fixture.latest[3]['tcp']['position_m'][2],
                                                       fixture.latest[0]['tcp']['position_m'][2] + .005)
                                self.assertEqual(owner.state['status'], 'unverified')
                                self.assertFalse(owner.state['verification']['accepted'])
                                self.assertTrue(session.finished.is_set())
                                archived = [json.loads(line) for line in log.path.read_text(encoding='utf-8').splitlines()]
                                self.assertEqual(len([record for record in archived if record['event'] == 'execution']), 2)
                                self.assertEqual(len([record for record in archived if record['event'] == 'completion_verification']), 2)
                                self.assertGreater(log.artifacts['observation_count'], 0)
                finally:
                    await session.close()
                    log.finish(owner.state)
        finally:
            fixture.close()

    def test_codex_actual_robot_feedback_and_environment_rejects_model_claim(self):
        asyncio.run(self.scenario('codex'))

    def test_claude_actual_robot_feedback_and_environment_rejects_model_claim(self):
        asyncio.run(self.scenario('claude'))

    def test_codex_cancel_revokes_real_robot_tool_execution(self):
        asyncio.run(self.scenario('codex', cancel=True))

    def test_dsh_actual_robot_feedback_and_environment_rejects_model_claim(self):
        asyncio.run(self.scenario('dsh'))

    def test_codex_configured_vla_chunk_executes_and_returns_real_feedback(self):
        asyncio.run(self.scenario('codex', policy=True))


if __name__ == '__main__':
    unittest.main()
