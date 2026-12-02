"""Native session adapters; opt-in CLI tests use loopback model/MCP fixtures only.

EMBODIWORKS_AUTONOMY_CLI_TESTS=1 .venv/Scripts/python -m unittest tests.test_autonomy_cli
"""
import asyncio
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from PIL import Image

from server.agent import AgentConfig
from server.autonomy_cli import ROBOT_TOOLS, _SessionEvents, _run, _validate_mcp, run_claude_session, run_codex_session
from server.robot_harness_worker import planner_prompt


class AutonomousCliTests(unittest.IsolatedAsyncioTestCase):
    def config(self, **values):
        return AgentConfig(provider='openai', harness='codex_cli', model='gpt-6-astra', reasoning=None,
                           api_key='model-secret', **values)

    def test_only_loopback_receives_session_key(self):
        for url in ('https://example.com/mcp', 'http://127.0.0.1.evil/mcp', 'http://user@localhost/mcp',
                    'http://localhost/mcp?token=secret'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                _validate_mcp(url, 'session-secret')
        _validate_mcp('http://127.0.0.1:8193/mcp', 'session-secret')

    def test_public_events_do_not_invent_per_request_usage_or_expose_media_secrets(self):
        outputs = []
        events = _SessionEvents('claude_code', self.config(), outputs.append, ('model-secret', 'mcp-secret'))
        events.consume({'type': 'assistant', 'message': {'id': 'm1',
            'usage': {'input_tokens': 10, 'output_tokens': 0}, 'content': [
                {'type': 'thinking', 'thinking': 'private-reasoning', 'signature': 'private-signature'},
                {'type': 'redacted_thinking', 'data': 'private-redacted'},
                {'type': 'tool_use', 'id': 't1', 'name': 'mcp__robot__observe', 'input': {}}]}})
        events.consume({'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't1',
            'content': [{'type': 'image', 'source': {'data': 'huge-base64'}},
                        {'type': 'text', 'text': 'model-secret mcp-secret'}]}]}})
        self.assertIsNone(events.output()['usage'])
        self.assertEqual([item['type'] for item in outputs], ['tool_call', 'tool_result'])
        public = json.dumps(outputs)
        for secret in ('huge-base64', 'private-signature', 'private-redacted', 'private-reasoning', 'model-secret', 'mcp-secret'):
            self.assertNotIn(secret, public)
        events.consume({'type': 'result', 'subtype': 'success', 'result': 'done',
            'usage': {'input_tokens': 20, 'output_tokens': 8, 'cache_read_input_tokens': 3, 'cache_creation_input_tokens': 2},
            'modelUsage': {'selected': {'inputTokens': 20}}, 'total_cost_usd': .1, 'duration_api_ms': 2500})
        self.assertEqual(events.output()['usage']['total_tokens'], 33)
        self.assertEqual(events.output()['usage_scope'], 'harness_session')
        self.assertEqual(events.output()['cli_api_duration_s'], 2.5)

    async def test_failure_retains_usage_and_real_reason_with_secret_redaction(self):
        outputs = []
        events = _SessionEvents('codex_cli', self.config(), outputs.append, ('model-secret',))
        script = "import json,sys; print(json.dumps({'type':'turn.completed','usage':{'output_tokens':8}})); print(json.dumps({'type':'turn.failed','error':{'message':'provider refused model-secret'}})); sys.exit(1)"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError, r'provider refused \[REDACTED\]'):
                await _run([sys.executable, '-u', '-c', script], dict(os.environ), folder, '', events)
        result = next(item for item in outputs if item['type'] == 'model_output')
        self.assertEqual(result['usage'], {'output_tokens': 8})
        self.assertEqual(outputs[-1]['status'], 'error')

    def test_codex_blocks_non_robot_mcp_without_ending_session(self):
        outputs = []
        events = _SessionEvents('codex_cli', self.config(), outputs.append, ())
        events.consume({'type': 'item.started', 'item': {
            'id': 'blocked-1', 'type': 'mcp_tool_call', 'server': 'codex_apps',
            'tool': 'search.web_run', 'arguments': {'private': 'must-not-be-recorded'}}})
        events.consume({'type': 'item.completed', 'item': {
            'id': 'blocked-1', 'type': 'mcp_tool_call', 'server': 'codex_apps',
            'tool': 'search.web_run', 'status': 'completed',
            'result': {'content': [{'type': 'text', 'text': 'must-not-be-recorded'}]}}})
        events.consume({'type': 'turn.completed', 'usage': {'output_tokens': 12}})
        self.assertEqual(events.errors, [])
        self.assertTrue(events.completed)
        self.assertEqual(events.blocked_mcp_calls, 1)
        self.assertEqual([item['type'] for item in outputs], ['tool_result'])
        self.assertEqual(outputs[0]['name'], 'codex_apps/search.web_run')
        self.assertEqual(outputs[0]['status'], 'blocked')
        self.assertNotIn('must-not-be-recorded', json.dumps(outputs))
        self.assertEqual(events.output()['blocked_mcp_calls'], 1)

    def test_codex_robot_tool_must_be_declared(self):
        outputs = []
        events = _SessionEvents('codex_cli', self.config(), outputs.append, ())
        events.consume({'type': 'item.started', 'item': {
            'id': 'blocked-2', 'type': 'mcp_tool_call', 'server': 'robot',
            'tool': 'exec', 'arguments': {'input': 'must-not-be-recorded'}}})
        events.consume({'type': 'item.started', 'item': {
            'id': 'allowed-1', 'type': 'mcp_tool_call', 'server': 'robot',
            'tool': 'observe', 'arguments': {}}})
        self.assertEqual(events.blocked_mcp_calls, 1)
        self.assertEqual([item['type'] for item in outputs], ['tool_result', 'tool_call'])
        self.assertEqual(outputs[0]['name'], 'robot/exec')
        self.assertEqual(outputs[1]['name'], 'observe')

    def test_planner_prompt_omits_skill_guidance_when_tools_are_not_exposed(self):
        prompt = ('Before.\n\nUse the declared skill-path listing tool without arguments to discover\n'
                  'Markdown paths.\n\nA skill is guidance, not present scene state or evidence of physical success.\n\n'
                  'Begin from observations.')
        cleaned = planner_prompt(prompt, ROBOT_TOOLS)
        self.assertNotIn('skill-path listing tool', cleaned)
        self.assertIn('Begin from observations.', cleaned)
        self.assertEqual(planner_prompt(prompt, (*ROBOT_TOOLS, 'list_skills', 'read_skill')), prompt)

    async def test_cancel_stops_owned_process_and_keeps_returned_public_output(self):
        outputs = []
        ready = asyncio.Event()

        def receive(event):
            outputs.append(event)
            if event['type'] == 'text':
                ready.set()

        events = _SessionEvents('codex_cli', self.config(), receive, ())
        script = "import json,time; print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'started'}}),flush=True); time.sleep(60)"
        with tempfile.TemporaryDirectory() as folder:
            task = asyncio.create_task(_run([sys.executable, '-u', '-c', script], dict(os.environ), folder, '', events))
            await asyncio.wait_for(ready.wait(), 5)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 8)
        self.assertEqual(outputs[-1]['status'], 'stopped')
        self.assertEqual(outputs[-2]['content'], 'started')
        self.assertIsNone(outputs[-2]['usage'])

    async def test_config_separates_auth_from_mcp_and_disables_host_tools(self):
        captured = []

        async def fake_run(arguments, environment, folder, request, events):
            captured.append((arguments, environment, request))
            return {'status': 'completed'}

        with patch('server.autonomy_cli._run', side_effect=fake_run), patch('server.agent.codex_executable', return_value='codex'), \
                patch('server.claude_code_harness.claude_code_executable', return_value='claude'):
            await run_codex_session(self.config(), 'Task', 'http://127.0.0.1:8193/mcp', 'mcp-secret', lambda _: None)
            config = AgentConfig(provider='anthropic', harness='claude_code', model='claude-sonnet-4-6',
                                 reasoning=None, api_key='model-secret', timeout_s=180)
            await run_claude_session(config, 'Task', 'http://127.0.0.1:8193/mcp', 'mcp-secret', lambda _: None)
        for arguments, environment, request in captured:
            self.assertNotIn('model-secret', ' '.join(arguments) + request)
            self.assertNotIn('mcp-secret', ' '.join(arguments) + request)
            self.assertEqual(environment['EMBODIWORKS_MCP_KEY'], 'mcp-secret')
            self.assertNotIn('--max-turns', arguments)
        codex_args, codex_env, _ = captured[0]
        self.assertIn('agents.enabled=false', codex_args)
        self.assertIn('features.code_mode={enabled=true,excluded_tool_namespaces=["functions","clock"]}', codex_args)
        self.assertEqual(codex_env['EMBODIWORKS_CODEX_MODEL_KEY'], 'model-secret')
        self.assertTrue(any(f'tool_timeout_sec={self.config().autonomy_timeout_s}' in argument for argument in codex_args))
        claude_args, claude_env, _ = captured[1]
        self.assertEqual(claude_args[claude_args.index('--tools') + 1], '')
        self.assertEqual(claude_env['API_TIMEOUT_MS'], '180000')
        self.assertEqual(claude_env['ANTHROPIC_API_KEY'], 'model-secret')

    async def test_system_prompt_reaches_both_cli_adapters(self):
        captured = []

        async def fake_run(arguments, environment, folder, request, events):
            captured.append((arguments, request))
            return {'status': 'completed'}

        with patch('server.autonomy_cli._run', side_effect=fake_run), \
                patch('server.agent.codex_executable', return_value='codex'), \
                patch('server.claude_code_harness.claude_code_executable', return_value='claude'):
            await run_codex_session(
                self.config(), 'Task', 'http://127.0.0.1:8193/mcp', 'mcp-secret',
                lambda _: None, system_prompt='OFFICIAL SYSTEM')
            await run_claude_session(
                AgentConfig(provider='anthropic', harness='claude_code', model='claude-sonnet-4-6',
                            reasoning=None, api_key='model-secret'),
                'Task', 'http://127.0.0.1:8193/mcp', 'mcp-secret',
                lambda _: None, system_prompt='OFFICIAL SYSTEM')
        codex_args, codex_request = captured[0]
        self.assertEqual(codex_request, 'Task')
        self.assertTrue(any(arg.startswith('model_instructions_file=') for arg in codex_args))
        claude_args, _ = captured[1]
        self.assertEqual(claude_args[claude_args.index('--system-prompt') + 1], 'OFFICIAL SYSTEM')


@unittest.skipUnless(os.getenv('EMBODIWORKS_AUTONOMY_CLI_TESTS') == '1', 'opt-in real native CLI loopback test')
class NativeAutonomousCliTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.calls = []
        self.events = []
        self.authorizations = []
        self.failure = False
        buffer = io.BytesIO()
        Image.new('RGB', (32, 32), 'white').save(buffer, format='JPEG')
        self.image = base64.b64encode(buffer.getvalue()).decode()
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def send_json(self, value, status=200):
                data = json.dumps(value).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.send_json({}, 405)

            def do_DELETE(self):
                self.send_json({})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))))
                if self.path == '/mcp':
                    fixture.authorizations.append(self.headers.get('Authorization'))
                    if self.headers.get('Authorization') != 'Bearer fixture-mcp':
                        return self.send_json({'error': 'unauthorized'}, 401)
                    method, params = body.get('method'), body.get('params') or {}
                    if method == 'initialize':
                        result = {'protocolVersion': '2025-03-26', 'capabilities': {'tools': {}},
                                  'serverInfo': {'name': 'robot', 'version': '1'}}
                    elif method == 'tools/list':
                        result = {'tools': [{'name': name, 'description': 'Robot task tool ' + name,
                            'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False},
                            'annotations': {'readOnlyHint': name == 'observe', 'destructiveHint': False, 'openWorldHint': False}}
                            for name in ROBOT_TOOLS]}
                    elif method == 'tools/call':
                        fixture.calls.append(params['name'])
                        result = {'content': [{'type': 'text', 'text': json.dumps({'step': len(fixture.calls),
                            'feedback': 'physical feedback returned', 'success': params['name'] == 'finish'})}], 'isError': False}
                        if params['name'] == 'observe':
                            result['content'] += [{'type': 'image', 'mimeType': 'image/jpeg', 'data': fixture.image}] * 3
                    elif 'id' not in body:
                        return self.send_json({}, 202)
                    else:
                        return self.send_json({'jsonrpc': '2.0', 'id': body.get('id'),
                                               'error': {'code': -32601, 'message': 'unknown method'}})
                    return self.send_json({'jsonrpc': '2.0', 'id': body['id'], 'result': result})
                if 'count_tokens' in self.path:
                    return self.send_json({'input_tokens': 1})
                fixture.requests.append({'path': self.path, 'body': body,
                    'model_key': self.headers.get('x-api-key') or self.headers.get('Authorization')})
                n = len(fixture.requests)
                if fixture.failure:
                    return self.send_json({'type': 'error', 'error': {'type': 'not_found_error', 'code': 'model_not_found',
                                                                   'message': 'fixture model unavailable'}}, 404)
                premature = getattr(fixture, 'premature_turn', False)
                turn_ended = premature and n == 2
                step = n - 1 if premature and n > 2 else n
                name = ('observe', 'execute_action', 'verify_task', 'finish')[min(step - 1, 3)]
                tools_done = step >= 5 or turn_ended
                if 'messages' in self.path:
                    block = ({'type': 'text', 'text': 'Task completed with environment feedback.'} if tools_done else
                             {'type': 'tool_use', 'id': f't{n}', 'name': 'mcp__robot__' + name, 'input': {}})
                    events = [
                        ('message_start', {'message': {'id': f'msg{n}', 'type': 'message', 'role': 'assistant',
                            'model': body['model'], 'content': [], 'stop_reason': None, 'stop_sequence': None,
                            'usage': {'input_tokens': 10, 'output_tokens': 0, 'cache_read_input_tokens': 0, 'cache_creation_input_tokens': 0}}}),
                        ('content_block_start', {'index': 0, 'content_block': {**block, **({'text': ''} if tools_done else {'input': {}})}}),
                        ('content_block_delta', {'index': 0, 'delta': {'type': 'text_delta', 'text': block['text']} if tools_done else
                                                {'type': 'input_json_delta', 'partial_json': '{}'}}),
                        ('content_block_stop', {'index': 0}),
                        ('message_delta', {'delta': {'stop_reason': 'end_turn' if tools_done else 'tool_use', 'stop_sequence': None},
                                           'usage': {'output_tokens': 7}}),
                        ('message_stop', {})]
                else:
                    item = ({'id': f'msg{n}', 'type': 'message', 'status': 'completed', 'role': 'assistant',
                             'content': [{'type': 'output_text', 'text': 'Task completed with feedback.', 'annotations': []}]}
                            if tools_done else {'id': f'fc{n}', 'type': 'custom_tool_call', 'call_id': f'c{n}',
                             'name': 'exec', 'namespace': 'functions', 'status': 'completed',
                             'input': f'const r = await tools.mcp__robot__{name}({{}}); for (const c of r.content) {{'
                                      'if(c.type==="image") image(c); else if(c.type==="text") text(c.text); }'})
                    response = {'id': f'resp{n}', 'object': 'response', 'status': 'completed', 'model': body['model'],
                                'output': [item], 'usage': {'input_tokens': 10, 'output_tokens': 7, 'total_tokens': 17,
                                                          'input_tokens_details': {'cached_tokens': 0}},
                                'error': None, 'incomplete_details': None}
                    events = [('response.created', {'response': {**response, 'status': 'in_progress', 'output': []}}),
                              ('response.output_item.added', {'output_index': 0, 'item': {**item, 'status': 'in_progress'}}),
                              ('response.output_item.done', {'output_index': 0, 'item': item}),
                              ('response.completed', {'response': response})]
                data = ''.join(f'event: {kind}\ndata: {json.dumps({"type": kind, **value})}\n\n' for kind, value in events).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def run_session(self, kind):
        config = AgentConfig(provider='openai' if kind == 'codex' else 'anthropic',
            harness='codex_cli' if kind == 'codex' else 'claude_code',
            model='gpt-6-astra' if kind == 'codex' else 'claude-sonnet-4-6', reasoning=None,
            api_key='fixture-model', base_url=self.base + ('/v1' if kind == 'codex' else ''), timeout_s=30, max_output_tokens=2048)
        fn = run_codex_session if kind == 'codex' else run_claude_session
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'CODEX_HOME': folder}):
            return asyncio.run(asyncio.wait_for(fn(config, 'Observe, execute_action, verify_task, then finish the robot task.',
                                                   self.base + '/mcp', 'fixture-mcp', self.events.append), 45))

    def verify_session(self, kind):
        result = self.run_session(kind)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(self.calls, ['observe', 'execute_action', 'verify_task', 'finish'])
        self.assertEqual(len(self.requests), 5)
        self.assertTrue(all(key == 'Bearer fixture-mcp' for key in self.authorizations))
        self.assertTrue(all(r['model_key'] in ('fixture-model', 'Bearer fixture-model') for r in self.requests))
        second = json.dumps(self.requests[1]['body'])
        self.assertEqual(second.count(self.image), 3, 'MCP three-camera observation must reach the next model request')
        self.assertIn('physical feedback returned', json.dumps(self.requests[2]['body']))
        self.assertEqual((result['usage']['input_tokens'], result['usage']['output_tokens']), (50, 35))
        self.assertEqual(len([e for e in self.events if e['type'] == 'model_output']), 1)
        self.assertEqual(len([e for e in self.events if e['type'] == 'tool_call']), 4)
        self.assertNotIn(self.image, json.dumps(self.events))
        self.assertEqual(self.events[-1]['status'], 'completed')

    def test_real_codex_continues_after_camera_and_action_feedback(self):
        self.verify_session('codex')
        encoded = json.dumps(self.requests[0]['body'])
        for host_tool in ('apply_patch', 'read_mcp_resource', 'spawn_agent', 'clock__curr_time'):
            self.assertNotIn(host_tool, encoded)
        # Code Mode's generic docs mention exec_command, but no actual shell
        # declaration, file tool, or collaboration namespace is registered.
        self.assertNotIn('"name": "exec_command"', encoded)
        self.assertNotIn('"name": "collaboration"', encoded)

    def test_real_claude_continues_after_camera_and_action_feedback(self):
        self.verify_session('claude')
        self.assertEqual({tool['name'] for tool in self.requests[0]['body']['tools']},
                         {'mcp__robot__' + name for name in ROBOT_TOOLS})

    def test_real_codex_provider_failure_does_not_claim_success(self):
        self.failure = True
        with self.assertRaisesRegex(RuntimeError, 'fixture model unavailable'):
            self.run_session('codex')
        self.assertFalse(self.calls)
        self.assertEqual(self.events[-1]['status'], 'error')


if __name__ == '__main__':
    unittest.main()
