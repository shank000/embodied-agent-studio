"""Non-mutating model and harness connection probe fixtures."""
import asyncio
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
import unittest

from server.agent import AgentConfig
from server.connection_probe import probe_agent_connection


class ProbeFixture(BaseHTTPRequestHandler):
    def log_message(self, *_): pass

    def _reply(self, status=200, body=None):
        encoded = json.dumps(body or {}).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_OPTIONS(self):
        self.server.requests.append((self.command, self.path, dict(self.headers), b''))
        self._reply(204)

    def do_GET(self):
        self.server.requests.append((self.command, self.path, dict(self.headers), b''))
        self._reply(200, {'ok': True})

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get('Content-Length', '0')))
        self.server.requests.append((self.command, self.path, dict(self.headers), raw))
        authorization = self.headers.get('Authorization', '')
        if 'bad' in authorization:
            return self._reply(401, {'error': {'message': 'invalid key'}})
        if self.path.endswith('/chat/completions'):
            return self._reply(200, {'choices': [{'message': {'content': 'OK'}}]})
        if self.path.endswith('/responses'):
            return self._reply(200, {'status': 'completed', 'output': [{'type':'message','role':'assistant',
                'content':[{'type':'output_text','text':'OK'}]}]})
        if self.path.endswith('/messages'):
            return self._reply(200, {'content': [{'type': 'text', 'text': 'OK'}]})
        self._reply(404, {'error': {'message': 'not found'}})


class ConnectionProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), ProbeFixture)
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown(); cls.server.server_close(); cls.thread.join(2)

    def setUp(self):
        self.server.requests = []

    def probe(self, **values):
        return asyncio.run(probe_agent_connection(AgentConfig(**values)))

    def test_compatible_chat_completion_verifies_key_and_endpoint_without_exposing_key(self):
        result = self.probe(harness='workbench', provider='compatible', model='qwen-fixture',
                            base_url=self.base + '/v1', api_key='secret-key')
        self.assertTrue(result['ok'])
        self.assertEqual(result['checks'][0]['status'], 'ok')
        request = self.server.requests[-1]
        self.assertEqual((request[0], request[1]), ('POST', '/v1/chat/completions'))
        self.assertEqual(request[2]['Authorization'], 'Bearer secret-key')
        self.assertNotIn('secret-key', json.dumps(result))

    def test_openai_responses_and_anthropic_messages_use_their_native_endpoints(self):
        openai = self.probe(harness='workbench', provider='openai', model='gpt-fixture',
                            base_url=self.base + '/v1', api_key='openai-key')
        self.assertTrue(openai['ok'])
        self.assertEqual(self.server.requests[-1][1], '/v1/responses')
        anthropic = self.probe(harness='workbench', provider='anthropic', model='claude-fixture',
                               base_url=self.base, api_key='claude-key')
        self.assertTrue(anthropic['ok'])
        request = self.server.requests[-1]
        self.assertEqual(request[1], '/v1/messages')
        self.assertEqual(request[2]['x-api-key'], 'claude-key')
        self.assertIn('anthropic-version', request[2])

    def test_bad_key_is_reported_and_redacted(self):
        result = self.probe(harness='workbench', provider='compatible', model='qwen-fixture',
                            base_url=self.base + '/v1', api_key='bad-secret')
        self.assertFalse(result['ok'])
        self.assertEqual(result['checks'][0]['status'], 'error')
        self.assertIn('鉴权失败', result['checks'][0]['message'])
        self.assertNotIn('bad-secret', json.dumps(result))

    def test_local_http_harness_owns_credentials_without_standalone_model_probe(self):
        result = self.probe(harness='http', provider='compatible', model='remote-service',
                            base_url='https://internal.example/v1', harness_url=self.base+'/agent',
                            api_key='', forward_model_key=False)
        self.assertEqual(result['checks'][0]['status'], 'skipped')
        self.assertFalse(result['checks'][0]['inference_verified'])
        self.assertEqual([(r[0],r[1]) for r in self.server.requests], [('OPTIONS','/agent')])

    def test_router_checks_each_positive_target_and_reports_failures(self):
        result = self.probe(harness='workbench', provider='compatible', model='placeholder',
                            base_url=self.base + '/v1', api_key='',
                            router={'enabled': True, 'targets': [
                                {'id': 'qwen', 'weight': 80, 'provider': 'compatible', 'model': 'qwen-fixture',
                                 'base_url': self.base + '/v1', 'api_key': 'good-key'},
                                {'id': 'astra', 'weight': 20, 'provider': 'openai', 'model': 'gpt-fixture',
                                 'base_url': self.base + '/v1', 'api_key': 'bad-key'},
                                {'id': 'off', 'weight': 0, 'provider': 'compatible', 'model': 'off-fixture',
                                 'base_url': self.base + '/v1', 'api_key': 'ignored-key'}]})
        self.assertFalse(result['ok'])
        self.assertEqual([check['label'] for check in result['checks']], ['qwen', 'astra'])
        self.assertEqual([check['status'] for check in result['checks']], ['ok', 'error'])

    def test_http_harness_is_read_only_and_local_scope_is_skipped_for_guest_runs(self):
        result = self.probe(harness='http', provider='custom', model='',
                            base_url='http://localhost/agent', api_key='',
                            harness_url='http://127.0.0.1:%d/agent' % self.server.server_port,
                            harness_api_key='harness-secret')
        self.assertFalse(result['ok'])
        checks = {check['kind']: check for check in result['checks']}
        self.assertEqual(checks['model']['status'], 'skipped')
        self.assertEqual(checks['harness']['status'], 'warning')
        self.assertEqual(self.server.requests[-1][0], 'OPTIONS')
        self.assertNotIn('harness-secret', json.dumps(result))
        scoped = asyncio.run(probe_agent_connection(
            AgentConfig(harness='workbench', provider='compatible', model='local-fixture',
                        base_url='https://127.0.0.1/v1', api_key='key'), host_scope=True))
        self.assertEqual(scoped['checks'][0]['status'], 'warning')


if __name__ == '__main__':
    unittest.main()
