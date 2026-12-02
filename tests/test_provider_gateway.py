"""Loopback routing for the official uni-robot-agent planner."""
import asyncio
import base64
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import threading
import time
import unittest
from unittest.mock import patch

import httpx
from PIL import Image

from server.agent import AgentConfig
from server.autonomy_cli import ROBOT_TOOLS
from server.autonomy_native import run_native_session
from server.provider_gateway import (
    ProviderGateway,
    validate_provider_gateway,
    with_loopback_no_proxy,
)
from server.model_router import RouterTarget, router_summary
from server.provider_chat_codec import (
    chat_target_options,
    chat_vendor,
    decode_response,
    encode_request,
    lossless_image_url,
    native_search_tool,
    parse_response,
    prepare_chat_images,
    response_failure,
    restore_response,
)


class Recorder:
    id = 'run-fixture'
    current_round = 3

    def __init__(self):
        self.starts = []
        self.ends = []

    def begin_inference(self, record, started):
        self.starts.append(dict(record))

    def end_inference(self, record):
        self.ends.append(dict(record))


class Upstream(BaseHTTPRequestHandler):
    requests = []
    uploads = []
    deletes = []

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get('content-length', 0)))
        if self.path == '/files':
            type(self).uploads.append({'path': self.path, 'headers': dict(self.headers), 'body': raw})
            payload = json.dumps({'id': 'file-fixture-1', 'object': 'file',
                                  'expires_at': int(time.time()) + 86400}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        body = json.loads(raw or b'{}')
        type(self).requests.append({'path': self.path, 'headers': dict(self.headers), 'body': body})
        if self.path.endswith('/messages'):
            payload = json.dumps({'id': 'msg-fixture', 'type': 'message', 'model': 'claude-fixture',
                                  'content': [], 'usage': {'input_tokens': 5, 'output_tokens': 3}}).encode()
        elif self.path.endswith('/chat/completions'):
            payload = json.dumps({
                'id': 'chatcmpl-fixture', 'object': 'chat.completion', 'model': 'qwen-fixture',
                'choices': [{'index': 0, 'finish_reason': 'tool_calls', 'message': {
                    'role': 'assistant', 'content': 'fixture answer',
                    'tool_calls': [{'id': 'call_1', 'type': 'function', 'function': {
                        'name': 'sim__move', 'arguments': '{"x":1}'}}],
                }}],
                'usage': {'prompt_tokens': 13, 'completion_tokens': 6, 'total_tokens': 19,
                          'prompt_tokens_details': {'cached_tokens': 2},
                          'completion_tokens_details': {'reasoning_tokens': 1}},
            }).encode()
        else:
            payload = json.dumps({'id': 'resp-fixture', 'model': 'qwen-fixture', 'output': [],
                                  'usage': {'input_tokens': 11, 'output_tokens': 7, 'total_tokens': 18}}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_DELETE(self):
        type(self).deletes.append(self.path)
        payload = json.dumps({'id': self.path.rsplit('/', 1)[-1], 'deleted': True}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_):
        pass


class ProviderGatewayTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), Upstream)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(5)

    def config(self):
        return AgentConfig(harness='uni_robot_agent', harness_mode='autonomous', provider='openai',
            model='planner-fixture', base_url='https://api.openai.com/v1', router={
                'enabled': True, 'seed': 9, 'targets': [{
                    'id': 'qwen', 'weight': 1, 'provider': 'openai', 'model': 'qwen-fixture',
                    'base_url': f'http://127.0.0.1:{self.server.server_port}/v1',
                    'api_key': 'target-secret', 'max_output_tokens': 4096}]})

    def messages_config(self):
        return AgentConfig(harness='uni_robot_agent', harness_mode='autonomous', provider='anthropic',
            model='planner-fixture', base_url='https://api.anthropic.com', router={
                'enabled': True, 'seed': 9, 'targets': [{
                    'id': 'claude', 'weight': 1, 'provider': 'anthropic', 'model': 'claude-fixture',
                    'base_url': f'http://127.0.0.1:{self.server.server_port}',
                    'api_key': 'claude-secret', 'max_output_tokens': 2048}]})

    def chat_config(self):
        return AgentConfig(harness='uni_robot_agent', harness_mode='autonomous', provider='openai',
            model='planner-fixture', base_url='https://api.openai.com/v1', router={
                'enabled': True, 'seed': 9, 'targets': [{
                    'id': 'qwen', 'weight': 1, 'provider': 'compatible', 'model': 'qwen-fixture',
                    'base_url': f'http://127.0.0.1:{self.server.server_port}/v1',
                    'api_key': 'target-secret', 'max_output_tokens': 4096}]})

    def vendor_config(self, model):
        return AgentConfig(harness='uni_robot_agent', harness_mode='autonomous', provider='openai',
            model='planner-fixture', base_url='https://api.openai.com/v1', router={
                'enabled': True, 'seed': 9, 'targets': [{
                    'id': model.split('-', 1)[0], 'weight': 1, 'provider': 'compatible', 'model': model,
                    'base_url': f'http://127.0.0.1:{self.server.server_port}/v1',
                    'api_key': 'vendor-secret', 'max_output_tokens': 4096}]})

    def direct_chat_config(self):
        return AgentConfig(
            harness='uni_robot_agent',
            harness_mode='autonomous',
            provider='compatible',
            model='deepseek-flash',
            base_url=f'http://127.0.0.1:{self.server.server_port}',
            api_key='direct-secret-fixture',
            reasoning='medium',
            deepseek_thinking='disabled',
            max_output_tokens=24576,
            timeout_s=37,
        )

    def mixed_config(self):
        return AgentConfig(harness='uni_robot_agent', harness_mode='autonomous', provider='openai',
            model='planner-fixture', base_url='https://api.openai.com/v1', router={
                'enabled': True, 'seed': 9, 'targets': [{
                    'id': 'gpt', 'weight': 1, 'provider': 'openai', 'model': 'gpt-fixture',
                    'base_url': f'http://127.0.0.1:{self.server.server_port}/v1', 'api_key': 'gpt-secret'},
                    {'id': 'qwen', 'weight': 1, 'provider': 'compatible', 'model': 'qwen-fixture',
                     'base_url': f'http://127.0.0.1:{self.server.server_port}/v1', 'api_key': 'qwen-secret'},
                    {'id': 'kimi', 'weight': 1, 'provider': 'compatible', 'model': 'kimi-k2.6',
                     'base_url': f'http://127.0.0.1:{self.server.server_port}/v1', 'api_key': 'kimi-secret'},
                    {'id': 'deepseek', 'weight': 1, 'provider': 'compatible', 'model': 'deepseek-chat',
                     'base_url': f'http://127.0.0.1:{self.server.server_port}/v1', 'api_key': 'deepseek-secret'}]})

    async def test_conversion_failure_has_safe_reason_and_never_contacts_provider(self):
        Upstream.requests.clear()
        log=Recorder(); diagnostics=[]
        log.write=lambda event,data:diagnostics.append((event,data))
        config=self.direct_chat_config()
        async with ProviderGateway(config,log=log) as gateway:
            client_config=gateway.client_config(config)
            async with httpx.AsyncClient(trust_env=False) as client:
                response=await client.post(client_config.base_url+'/responses',
                    headers={'Authorization':'Bearer '+client_config.api_key.get_secret_value()},
                    json={'model':'fixture','input':[{'type':'custom_tool_call_output',
                        'call_id':'secret-call-id','output':'private fixture content'}]})
        self.assertEqual(response.status_code,400)
        self.assertEqual(response.json()['error']['code'],'orphan_tool_result')
        self.assertEqual(Upstream.requests,[])
        self.assertEqual(log.starts,[])
        self.assertEqual(diagnostics[0][0],'request_conversion_error')
        self.assertFalse(diagnostics[0][1]['sent_to_provider'])
        self.assertNotIn('secret-call-id',str(diagnostics)+response.text)
        self.assertNotIn('private fixture content',str(diagnostics)+response.text)

    async def test_routes_each_http_attempt_and_records_request_usage(self):
        Upstream.requests.clear()
        log = Recorder()
        async with ProviderGateway(self.config(), log=log) as gateway:
            client_config = gateway.client_config(self.config())
            self.assertEqual(client_config.base_url, f'http://127.0.0.1:{gateway._port}/r/responses/v1')
            self.assertFalse(client_config.router.enabled)
            async with httpx.AsyncClient() as client:
                response = await client.post(client_config.base_url + '/responses',
                    headers={'Authorization': 'Bearer ' + gateway.token},
                    json={'model': 'planner-fixture', 'input': 'fixture'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['model'], 'qwen-fixture')
        self.assertEqual(Upstream.requests[0]['path'], '/v1/responses')
        self.assertEqual(Upstream.requests[0]['body']['model'], 'qwen-fixture')
        self.assertEqual(Upstream.requests[0]['body']['max_output_tokens'], 4096)
        self.assertEqual(Upstream.requests[0]['headers']['Authorization'], 'Bearer target-secret')
        self.assertEqual(len(log.starts), 1)
        self.assertEqual(len(log.ends), 1)
        self.assertEqual(log.ends[0]['request_kind'], 'generation')
        self.assertEqual(log.ends[0]['input_tokens'], 11)
        self.assertEqual(log.ends[0]['output_tokens'], 7)
        self.assertEqual(log.ends[0]['inference_s'], log.ends[0]['provider_elapsed_s'])
        self.assertGreaterEqual(log.ends[0]['inference_s'], 0)
        self.assertEqual(log.ends[0]['probability_router']['target_id'], 'qwen')
        summary = router_summary([{**log.ends[0], 'request_kind': 'generation'},
                                  {**log.ends[0], 'call_id': 'aux', 'request_kind': 'auxiliary_token_count'}])
        self.assertEqual((summary['calls'], summary['auxiliary_calls']), (1, 1))

    async def test_unconfigured_router_target_uses_official_catalog_quote_fallback(self):
        Upstream.requests.clear()
        log = Recorder()
        official = {'status': 'ready', 'provider': 'qwen', 'model': 'qwen3.8-flash', 'billing_kind': 'api',
                    'currency': 'USD', 'basis': 'current_price_estimate',
                    'source_url': 'https://www.alibabacloud.com/help/en/model-studio/qwen3-8-flash',
                    'input_per_million': .113, 'output_per_million': .382, 'cached_input_per_million': .014}
        with patch('server.provider_gateway.estimate_quote', return_value=official) as estimate:
            async with ProviderGateway(self.chat_config(), log=log) as gateway:
                client_config = gateway.client_config(self.chat_config())
                async with httpx.AsyncClient() as client:
                    response = await client.post(client_config.base_url + '/responses',
                        headers={'Authorization': 'Bearer ' + gateway.token},
                        json={'model': 'planner-fixture', 'input': 'fixture'})
        self.assertEqual(response.status_code, 200)
        estimate.assert_called_once()
        self.assertEqual(log.ends[0]['pricing'], official)
        self.assertEqual(log.ends[0]['cost']['status'], 'complete')
        self.assertAlmostEqual(log.ends[0]['cost']['amount_usd'], .000003563)

    async def test_connection_failures_retry_the_same_route_and_log_one_logical_call(self):
        log = Recorder()
        config = self.config()
        calls = []

        failures = [
            httpx.ConnectError('fixture connection refused', request=None),
            httpx.ConnectTimeout('fixture connect timeout', request=None),
        ]

        async def handler(request):
            calls.append(request)
            if len(calls) <= len(failures):
                error = failures[len(calls) - 1]
                error.request = request
                await request.extensions['trace']('connection.connect_tcp.started', {})
                await request.extensions['trace']('connection.connect_tcp.failed', {})
                raise error
            body = json.dumps({
                'id': 'resp-retry', 'model': 'qwen-fixture', 'output': [],
                'usage': {'input_tokens': 11, 'output_tokens': 7, 'total_tokens': 18}}).encode()
            return httpx.Response(200, headers={'content-type': 'application/json'},
                                  stream=httpx.ByteStream(body))

        with patch('server.provider_gateway._connect_retry_delay', return_value=0):
            async with ProviderGateway(config, log=log) as gateway:
                await gateway._client.aclose()
                gateway._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
                client_config = gateway.client_config(config)
                async with httpx.AsyncClient() as client:
                    response = await client.post(client_config.base_url + '/responses',
                        headers={'Authorization': 'Bearer ' + gateway.token},
                        json={'model': 'planner-fixture', 'input': 'fixture'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(log.starts), 1)
        self.assertEqual(len(log.ends), 1)
        self.assertEqual(log.ends[0]['probability_router']['target_id'], 'qwen')
        self.assertEqual(log.ends[0]['probability_router']['index'], 1)
        self.assertEqual(log.ends[0]['connection_attempts'], 3)
        self.assertEqual(log.ends[0]['connection_failures'],
                         ['ConnectError', 'ConnectTimeout'])
        self.assertEqual((log.ends[0]['input_tokens'], log.ends[0]['output_tokens']), (11, 7))

    async def test_disconnect_before_response_headers_stops_with_unknown_delivery(self):
        log = Recorder()
        config = self.config()
        calls = []

        async def handler(request):
            calls.append(request)
            raise httpx.RemoteProtocolError('Server disconnected without sending a response.', request=request)

        with patch('server.provider_gateway._connect_retry_delay', return_value=0):
            async with ProviderGateway(config, log=log) as gateway:
                await gateway._client.aclose()
                gateway._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
                client_config = gateway.client_config(config)
                async with httpx.AsyncClient() as client:
                    response = await client.post(client_config.base_url + '/responses',
                        headers={'Authorization': 'Bearer ' + gateway.token},
                        json={'model': 'planner-fixture', 'input': 'fixture'})

        self.assertEqual(response.status_code, 502)
        self.assertEqual(len(calls), 1)
        self.assertIn('未自动重试', response.json()['error']['message'])
        self.assertEqual(response.json()['error']['attempts'], 1)
        self.assertEqual(len(log.ends), 1)
        self.assertEqual(log.ends[0]['error_type'], 'RemoteProtocolError')
        self.assertEqual(log.ends[0]['delivery'], 'unknown')
        self.assertEqual(log.ends[0]['connection_attempts'], 1)
        self.assertNotIn('connection_failures', log.ends[0])
        self.assertEqual(log.ends[0]['dispatch_state'], 'failed')

    async def test_upstream_http_error_is_not_retried(self):
        log = Recorder()
        config = self.chat_config()
        calls = []

        async def handler(request):
            calls.append(request)
            body = json.dumps({'error': {'message': 'Incorrect API key provided',
                                         'type': 'authentication_error'}}).encode()
            return httpx.Response(401, headers={'content-type': 'application/json'},
                                  stream=httpx.ByteStream(body))

        async with ProviderGateway(config, log=log) as gateway:
            await gateway._client.aclose()
            gateway._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            client_config = gateway.client_config(config)
            async with httpx.AsyncClient() as client:
                response = await client.post(client_config.base_url + '/responses',
                    headers={'Authorization': 'Bearer ' + gateway.token},
                    json={'model': 'planner-fixture', 'input': 'fixture'})

        self.assertEqual(response.status_code, 401)
        self.assertEqual(len(calls), 1)
        self.assertEqual(log.ends[0]['connection_attempts'], 1)
        self.assertNotIn('connection_failures', log.ends[0])
        self.assertEqual(log.ends[0]['error_type'], 'upstream_http_401')

    async def test_connect_error_recovers_on_the_same_route(self):
        log = Recorder()
        config = self.config()
        calls = []

        async def handler(request):
            calls.append(request)
            if len(calls) == 1:
                await request.extensions['trace']('connection.connect_tcp.started', {})
                await request.extensions['trace']('connection.connect_tcp.failed', {})
                raise httpx.ConnectError('fixture connect failure', request=request)
            body = json.dumps({
                'id': 'resp-recovered', 'model': 'qwen-fixture', 'output': [],
                'usage': {'input_tokens': 3, 'output_tokens': 2, 'total_tokens': 5}}).encode()
            return httpx.Response(200, headers={'content-type': 'application/json'},
                                  stream=httpx.ByteStream(body))

        async with ProviderGateway(config, log=log) as gateway:
            await gateway._client.aclose()
            gateway._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            client_config = gateway.client_config(config)
            async with httpx.AsyncClient() as client:
                response = await client.post(client_config.base_url + '/responses',
                    headers={'Authorization': 'Bearer ' + gateway.token},
                    json={'model': 'planner-fixture', 'input': 'fixture'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(calls), 2)
        self.assertEqual(log.ends[0]['status'], 'complete')
        self.assertEqual(log.ends[0]['probability_router']['target_id'], 'qwen')
        self.assertEqual(log.ends[0]['connection_attempts'], 2)
        self.assertEqual(log.ends[0]['connection_failures'], ['ConnectError'])

    async def test_body_read_failure_after_response_headers_is_not_replayed(self):
        log = Recorder()
        config = self.chat_config()
        calls = []

        class BrokenBody(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'{"id":"partial"'
                raise httpx.ReadError('fixture body interrupted')

        async def handler(request):
            calls.append(request)
            return httpx.Response(200, headers={'content-type': 'application/json'}, stream=BrokenBody())

        async with ProviderGateway(config, log=log) as gateway:
            await gateway._client.aclose()
            gateway._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            client_config = gateway.client_config(config)
            async with httpx.AsyncClient() as client:
                response = await client.post(client_config.base_url + '/responses',
                    headers={'Authorization': 'Bearer ' + gateway.token},
                    json={'model': 'planner-fixture', 'input': 'fixture'})

        self.assertEqual(response.status_code, 502)
        self.assertEqual(len(calls), 1)
        self.assertIn('未自动重试', response.json()['error']['message'])
        self.assertEqual(log.ends[0]['error_type'], 'ReadError')
        self.assertEqual(log.ends[0]['connection_attempts'], 1)

    async def test_messages_path_uses_native_endpoint_and_target_key(self):
        Upstream.requests.clear()
        log = Recorder()
        config = self.messages_config()
        async with ProviderGateway(config, log=log) as gateway:
            client_config = gateway.client_config(config)
            self.assertEqual(client_config.provider, 'anthropic')
            self.assertEqual(client_config.base_url, f'http://127.0.0.1:{gateway._port}/r/messages')
            async with httpx.AsyncClient() as client:
                response = await client.post(client_config.base_url + '/v1/messages',
                    headers={'x-api-key': gateway.token}, json={'model': 'planner-fixture', 'max_tokens': 99})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Upstream.requests[0]['path'], '/v1/messages')
        self.assertEqual(Upstream.requests[0]['body']['model'], 'claude-fixture')
        self.assertEqual(Upstream.requests[0]['body']['max_tokens'], 2048)
        headers = {key.lower(): value for key, value in Upstream.requests[0]['headers'].items()}
        self.assertEqual(headers['x-api-key'], 'claude-secret')
        self.assertNotIn('authorization', headers)
        self.assertEqual(log.ends[0]['input_tokens'], 5)
        self.assertEqual(log.ends[0]['output_tokens'], 3)

    async def test_chat_target_converts_responses_stream_and_restores_tools(self):
        Upstream.requests.clear()
        log = Recorder()
        config = self.chat_config()
        async with ProviderGateway(config, log=log) as gateway:
            client_config = gateway.client_config(config)
            self.assertEqual(client_config.base_url, f'http://127.0.0.1:{gateway._port}/r/responses/v1')
            async with httpx.AsyncClient() as client:
                response = await client.post(client_config.base_url + '/responses',
                    headers={'Authorization': 'Bearer ' + gateway.token}, json={
                        'model': 'planner-fixture', 'instructions': 'fixture system', 'stream': True,
                        'input': [
                            {'type': 'message', 'role': 'user', 'content': [
                                {'type': 'input_text', 'text': 'move'}]},
                            {'type': 'function_call', 'call_id': 'call_0', 'name': 'move',
                             'namespace': 'sim', 'arguments': '{"x":0}'},
                            {'type': 'function_call_output', 'call_id': 'call_0', 'output': 'ok'},
                        ],
                        'tools': [{'type': 'namespace', 'name': 'sim', 'tools': [{
                            'type': 'function', 'name': 'move', 'description': 'Move',
                            'parameters': {'type': 'object', 'properties': {},
                                           'additionalProperties': False}}]}],
                    })
        self.assertEqual(response.status_code, 200)
        self.assertIn('text/event-stream', response.headers['content-type'])
        outgoing = Upstream.requests[0]
        self.assertEqual(outgoing['path'], '/v1/chat/completions')
        self.assertEqual(outgoing['headers']['Authorization'], 'Bearer target-secret')
        self.assertEqual(outgoing['body']['model'], 'qwen-fixture')
        self.assertEqual(outgoing['body']['max_completion_tokens'], 4096)
        self.assertNotIn('max_tokens', outgoing['body'])
        self.assertTrue(outgoing['body']['stream'])
        self.assertEqual(outgoing['body']['stream_options'], {'include_usage': True})
        self.assertEqual(outgoing['body']['tools'][0]['function']['name'], 'sim__move')
        events = [json.loads(line[5:]) for line in response.text.splitlines()
                  if line.startswith('data:') and line[5:].strip() != '[DONE]']
        completed = next(event for event in events if event['type'] == 'response.completed')['response']
        call = next(item for item in completed['output'] if item['type'] == 'function_call')
        self.assertEqual((call['name'], call['namespace'], call['arguments']), ('move', 'sim', '{"x":1}'))
        self.assertEqual(len(log.ends), 1)
        self.assertEqual(log.ends[0]['upstream_protocol'], 'chat_completions')
        self.assertEqual((log.ends[0]['input_tokens'], log.ends[0]['output_tokens']), (13, 6))

    async def test_router_disabled_chat_uses_one_fixed_converted_target_and_keeps_settings(self):
        log = Recorder()
        config = self.direct_chat_config()
        outgoing = []
        uploads = []
        deletes = []
        image = base64.b64encode(b'\x89PNG\r\n\x1a\nfixture-image').decode()

        async def handler(request):
            if request.method == 'DELETE':
                deletes.append(request.url.path)
                return httpx.Response(200, json={'id': 'file-direct', 'deleted': True})
            if request.url.path == '/files':
                uploads.append(request)
                return httpx.Response(200, json={
                    'id': 'file-direct',
                    'expires_at': int(time.time()) + 86400,
                })
            outgoing.append(request)
            body = json.dumps({
                'id': 'chatcmpl-direct',
                'model': 'deepseek-flash',
                'choices': [{
                    'index': 0,
                    'finish_reason': 'tool_calls',
                    'message': {
                        'role': 'assistant',
                        'reasoning_content': 'fixture public reasoning',
                        'content': '',
                        'tool_calls': [{
                            'id': 'call_direct',
                            'type': 'function',
                            'function': {'name': 'robot__move', 'arguments': '{"x":1}'},
                        }],
                    },
                }],
                'usage': {
                    'prompt_tokens': 17,
                    'completion_tokens': 5,
                    'total_tokens': 22,
                    'completion_tokens_details': {'reasoning_tokens': 2},
                },
            }).encode()
            return httpx.Response(200, headers={'content-type': 'application/json'}, content=body)

        self.assertEqual(validate_provider_gateway(config), 'responses')
        async with ProviderGateway(config, log=log) as gateway:
            self.assertIsNone(gateway.router)
            self.assertEqual(gateway.direct_target.model, 'deepseek-flash')
            self.assertEqual(gateway.direct_target.timeout_s, 37)
            self.assertEqual(gateway.direct_target.max_output_tokens, 24576)
            await gateway._client.aclose()
            gateway._client = httpx.AsyncClient(
                transport=httpx.MockTransport(handler), trust_env=False)
            client_config = gateway.client_config(config)
            self.assertFalse(client_config.router.enabled)
            self.assertEqual(client_config.provider, 'openai')
            self.assertEqual(client_config.api_key.get_secret_value(), gateway.token)
            async with httpx.AsyncClient(trust_env=False) as client:
                response = await client.post(
                    client_config.base_url + '/responses',
                    headers={'Authorization': 'Bearer ' + gateway.token},
                    json={
                        'model': 'deepseek-flash',
                        'instructions': 'fixture system',
                        'stream': True,
                        'input': [{
                            'type': 'message',
                            'role': 'user',
                            'content': [
                                {'type': 'input_text', 'text': 'inspect and move'},
                                {'type': 'input_image',
                                 'image_url': f'data:image/png;base64,{image}'},
                            ],
                        }],
                        'tools': [{
                            'type': 'namespace',
                            'name': 'robot',
                            'tools': [{
                                'type': 'function',
                                'name': 'move',
                                'parameters': {
                                    'type': 'object',
                                    'properties': {'x': {'type': 'integer'}},
                                    'additionalProperties': False,
                                },
                            }],
                        }],
                    },
                )

        self.assertEqual(response.status_code, 200)
        self.assertIn('text/event-stream', response.headers['content-type'])
        self.assertEqual(len(uploads), 1)
        self.assertEqual(uploads[0].headers['Authorization'], 'Bearer direct-secret-fixture')
        self.assertEqual(len(outgoing), 1)
        request = outgoing[0]
        body = json.loads(request.content)
        self.assertEqual(request.url.path, '/v1/chat/completions')
        self.assertEqual(request.headers['Authorization'], 'Bearer direct-secret-fixture')
        self.assertEqual(request.extensions['timeout'], {
            'connect': 10, 'read': 37, 'write': 37, 'pool': 37})
        self.assertEqual(body['model'], 'deepseek-flash')
        self.assertFalse(body['stream'])
        self.assertEqual(body['max_tokens'], 24576)
        self.assertNotIn('max_completion_tokens', body)
        self.assertEqual(body['thinking'], {'type': 'disabled'})
        self.assertNotIn('reasoning_effort', body)
        self.assertEqual(body['tools'][0]['function']['name'], 'robot__move')
        self.assertEqual(body['messages'][1]['content'][1],
                         {'type': 'file', 'file_id': 'file-direct'})
        events = [json.loads(line[5:]) for line in response.text.splitlines()
                  if line.startswith('data:') and line[5:].strip() != '[DONE]']
        completed = next(event for event in events if event['type'] == 'response.completed')['response']
        reasoning = next(item for item in completed['output'] if item['type'] == 'reasoning')
        call = next(item for item in completed['output'] if item['type'] == 'function_call')
        self.assertEqual(reasoning['summary'][0]['text'], 'fixture public reasoning')
        self.assertEqual((call['name'], call['namespace'], call['arguments']),
                         ('move', 'robot', '{"x":1}'))
        self.assertEqual((completed['usage']['input_tokens'],
                          completed['usage']['output_tokens']), (17, 5))
        self.assertEqual(len(log.ends), 1)
        self.assertNotIn('probability_router', log.starts[0])
        self.assertNotIn('probability_router', log.ends[0])
        self.assertEqual(log.ends[0]['upstream_protocol'], 'chat_completions')
        self.assertEqual((log.ends[0]['input_tokens'], log.ends[0]['output_tokens']), (17, 5))
        summary = router_summary(
            [{**log.ends[0], 'request_kind': 'generation'}],
            config.router.model_dump())
        self.assertFalse(summary['enabled'])
        self.assertEqual(summary['calls'], 0)
        self.assertEqual(deletes, ['/files/file-direct'])
        self.assertEqual(config.api_key.get_secret_value(), 'direct-secret-fixture')
        self.assertEqual(config.provider, 'compatible')
        self.assertFalse(config.router.enabled)

    async def test_qwen_streaming_upstream_is_aggregated_before_responses_conversion(self):
        log = Recorder()
        config = self.chat_config()
        outgoing = []
        chunks = [
            {'id': 'chatcmpl-sse', 'model': 'qwen-fixture', 'choices': [{
                'index': 0, 'delta': {'role': 'assistant', 'reasoning_content': 'inspect '}}]},
            {'id': 'chatcmpl-sse', 'model': 'qwen-fixture', 'choices': [{
                'index': 0, 'delta': {'reasoning_content': 'the scene'}}]},
            {'id': 'chatcmpl-sse', 'model': 'qwen-fixture', 'choices': [{
                'index': 0, 'delta': {'content': 'moving', 'tool_calls': [{
                    'index': 0, 'id': 'call_sse', 'type': 'function',
                    'function': {'name': 'sim__move', 'arguments': '{"x":'}}]}}]},
            {'id': 'chatcmpl-sse', 'model': 'qwen-fixture', 'choices': [{
                'index': 0, 'delta': {'tool_calls': [{
                    'index': 0, 'function': {'arguments': '1}'}}]}}]},
            {'id': 'chatcmpl-sse', 'model': 'qwen-fixture', 'choices': [], 'usage': {
                'prompt_tokens': 31, 'completion_tokens': 9, 'total_tokens': 40,
                'prompt_tokens_details': {'cached_tokens': 4},
                'completion_tokens_details': {'reasoning_tokens': 3}}},
        ]
        upstream_body = b''.join(
            f'data: {json.dumps(chunk, separators=(",", ":"))}\n\n'.encode()
            for chunk in chunks
        ) + b'data: [DONE]\n\n'

        async def handler(request):
            outgoing.append(json.loads(request.content))
            return httpx.Response(200, headers={'content-type': 'text/event-stream; charset=utf-8'},
                                  stream=httpx.ByteStream(upstream_body))

        async with ProviderGateway(config, log=log) as gateway:
            await gateway._client.aclose()
            gateway._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            client_config = gateway.client_config(config)
            async with httpx.AsyncClient() as client:
                response = await client.post(client_config.base_url + '/responses',
                    headers={'Authorization': 'Bearer ' + gateway.token}, json={
                        'model': 'planner-fixture', 'input': 'move',
                        'tools': [{'type': 'namespace', 'name': 'sim', 'tools': [{
                            'type': 'function', 'name': 'move',
                            'parameters': {'type': 'object', 'properties': {},
                                           'additionalProperties': False}}]}]})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(outgoing), 1)
        self.assertTrue(outgoing[0]['stream'])
        self.assertEqual(outgoing[0]['stream_options'], {'include_usage': True})
        result = response.json()
        self.assertEqual(result['model'], 'qwen-fixture')
        reasoning = next(item for item in result['output'] if item['type'] == 'reasoning')
        message = next(item for item in result['output'] if item['type'] == 'message')
        call = next(item for item in result['output'] if item['type'] == 'function_call')
        self.assertEqual(reasoning['summary'][0]['text'], 'inspect the scene')
        self.assertEqual(message['content'][0]['text'], 'moving')
        self.assertEqual((call['name'], call['namespace'], call['arguments']), ('move', 'sim', '{"x":1}'))
        self.assertEqual((result['usage']['input_tokens'], result['usage']['output_tokens'],
                          result['usage']['total_tokens']), (31, 9, 40))
        self.assertEqual(len(log.ends), 1)
        self.assertEqual((log.ends[0]['input_tokens'], log.ends[0]['output_tokens']), (31, 9))
        self.assertEqual(log.ends[0]['status'], 'complete')
        self.assertEqual(log.ends[0]['public_text'], 'moving')
        self.assertIsNone(log.ends[0]['reasoning']['text'])
        self.assertEqual(log.ends[0]['public_tool_calls'][0]['name'], 'move')
        self.assertEqual(log.ends[0]['output_capture']['status'], 'captured')

    async def test_mixed_responses_and_all_chat_targets_can_be_selected_in_one_gateway_session(self):
        Upstream.requests.clear()
        log = Recorder()
        config = self.mixed_config()
        async with ProviderGateway(config, log=log) as gateway:
            client_config = gateway.client_config(config)
            async with httpx.AsyncClient() as client:
                responses = [await client.post(client_config.base_url + '/responses',
                    headers={'Authorization': 'Bearer ' + gateway.token},
                    json={'model': 'planner-fixture', 'input': f'fixture {index}'})
                    for index in range(16)]
        self.assertTrue(all(response.status_code == 200 for response in responses))
        self.assertEqual({request['path'] for request in Upstream.requests},
                         {'/v1/responses', '/v1/chat/completions'})
        self.assertEqual({record['probability_router']['target_id'] for record in log.ends},
                         {'gpt', 'qwen', 'kimi', 'deepseek'})
        self.assertEqual({record['upstream_protocol'] for record in log.ends}, {'responses', 'chat_completions'})
        chat_models = {request['body']['model'] for request in Upstream.requests
                       if request['path'] == '/v1/chat/completions'}
        self.assertEqual(chat_models, {'qwen-fixture', 'kimi-k2.6', 'deepseek-chat'})
        chat_keys = {request['headers']['Authorization'] for request in Upstream.requests
                     if request['path'] == '/v1/chat/completions'}
        self.assertEqual(chat_keys, {'Bearer qwen-secret', 'Bearer kimi-secret', 'Bearer deepseek-secret'})
        chat_bodies = {request['body']['model']: request['body'] for request in Upstream.requests
                       if request['path'] == '/v1/chat/completions'}
        self.assertEqual(chat_bodies['qwen-fixture']['max_completion_tokens'], 16384)
        self.assertNotIn('max_tokens', chat_bodies['qwen-fixture'])
        self.assertEqual(chat_bodies['kimi-k2.6']['max_completion_tokens'], 16384)
        self.assertNotIn('reasoning_effort', chat_bodies['kimi-k2.6'])
        self.assertEqual(chat_bodies['deepseek-chat']['max_tokens'], 16384)
        self.assertEqual(chat_bodies['deepseek-chat']['thinking'], {'type': 'enabled'})
        self.assertNotIn('max_completion_tokens', chat_bodies['deepseek-chat'])

    def test_loopback_bypasses_ambient_proxies(self):
        environment = with_loopback_no_proxy({'HTTP_PROXY': 'http://proxy.example:8080', 'NO_PROXY': 'example.test'})
        self.assertIn('127.0.0.1', environment['NO_PROXY'])
        self.assertIn('localhost', environment['no_proxy'])
        self.assertEqual(environment['HTTP_PROXY'], 'http://proxy.example:8080')

    def test_chat_target_options_cover_qwen_kimi_and_deepseek(self):
        def target(base_url, *, model='fixture', thinking='enabled', reasoning='high'):
            return RouterTarget(id='target', weight=1, provider='compatible', model=model,
                base_url=base_url, api_key='secret', deepseek_thinking=thinking,
                reasoning=reasoning, max_output_tokens=2048)

        deepseek = chat_target_options({'stream': True, 'tools': [], 'tool_choice': 'auto'},
            target('https://api.deepseek.com/v1', model='deepseek-chat'))
        self.assertEqual((deepseek['thinking'], deepseek['reasoning_effort'], deepseek['max_tokens']),
                         ({'type': 'enabled'}, 'high', 2048))
        self.assertNotIn('max_completion_tokens', deepseek)
        self.assertFalse(deepseek['stream'])
        self.assertNotIn('tools', deepseek)
        disabled = chat_target_options({}, target('https://api.deepseek.com/v1',
                                                   model='deepseek-chat', thinking='disabled'))
        self.assertEqual(disabled['thinking'], {'type': 'disabled'})
        self.assertNotIn('reasoning_effort', disabled)
        none = chat_target_options({}, target('https://api.deepseek.com/v1',
                                               model='deepseek-chat', reasoning='none'))
        self.assertEqual(none['thinking'], {'type': 'disabled'})
        self.assertNotIn('reasoning_effort', none)
        qwen = chat_target_options({}, target('https://dashscope.aliyuncs.com/compatible-mode/v1',
                                              model='qwen3.8-flash'))
        self.assertEqual((qwen['enable_thinking'], qwen['reasoning_effort']), (True, 'high'))
        self.assertEqual((qwen['max_completion_tokens'], qwen.get('max_tokens')), (2048, None))
        qwen_default = chat_target_options({}, target('https://dashscope.aliyuncs.com/compatible-mode/v1',
                                                      model='qwen3.8-flash', reasoning=None))
        self.assertNotIn('enable_thinking', qwen_default)
        self.assertNotIn('reasoning_effort', qwen_default)
        qwen_none = chat_target_options({}, target('https://dashscope.aliyuncs.com/compatible-mode/v1',
                                                   model='qwen3.8-flash', reasoning='none'))
        self.assertEqual(qwen_none['enable_thinking'], False)
        self.assertNotIn('reasoning_effort', qwen_none)
        k3 = chat_target_options({}, target('https://api.moonshot.ai/v1',
                                            model='kimi-k3.1-pro', reasoning='xhigh'))
        self.assertEqual((k3['reasoning_effort'], k3['max_completion_tokens']), ('max', 2048))
        self.assertNotIn('thinking', k3)
        k2 = chat_target_options({}, target('https://api.moonshot.ai/v1',
                                            model='kimi-k2.6', reasoning='high'))
        self.assertNotIn('reasoning_effort', k2)
        self.assertNotIn('thinking', k2)
        k2_none = chat_target_options({}, target('https://api.moonshot.ai/v1',
                                                 model='kimi-k2.6', reasoning='none'))
        self.assertEqual(k2_none['thinking'], {'type': 'disabled'})
        k2_code = chat_target_options({}, target('https://api.moonshot.ai/v1',
                                                 model='kimi-k2.7-code', reasoning='none'))
        self.assertNotIn('thinking', k2_code)
        k2_search = chat_target_options({}, target('https://api.moonshot.ai/v1',
                                                   model='kimi-k2.6'), native_search=True)
        self.assertEqual(k2_search['thinking'], {'type': 'disabled'})
        self.assertEqual(chat_vendor(target('https://dashscope.aliyuncs.com/compatible-mode/v1',
                                            model='kimi-k2.6')), 'kimi')
        self.assertEqual(chat_vendor(target('https://dashscope.aliyuncs.com/compatible-mode/v1',
                                            model='deepseek-chat')), 'deepseek')

    def test_qwen_images_are_encoded_losslessly(self):
        output = io.BytesIO()
        Image.new('RGB', (3, 2), (12, 34, 56)).save(output, format='PNG')
        source = 'data:image/png;base64,' + base64.b64encode(output.getvalue()).decode()
        converted = lossless_image_url(source)
        self.assertTrue(converted.startswith('data:image/webp;base64,'))
        image = Image.open(io.BytesIO(base64.b64decode(converted.split(',', 1)[1])))
        self.assertEqual((image.size, image.convert('RGB').getpixel((0, 0))), ((3, 2), (12, 34, 56)))

        target = RouterTarget(id='qwen', weight=1, provider='compatible', model='qwen-fixture',
            base_url='https://dashscope.aliyuncs.com/compatible-mode/v1', api_key='secret')
        body = prepare_chat_images({'messages': [{'role': 'user', 'content': [
            {'type': 'image_url', 'image_url': {'url': source, 'detail': 'high'}}]}]}, target)
        self.assertTrue(body['messages'][0]['content'][0]['image_url']['url'].startswith('data:image/webp;base64,'))

    def test_kimi_uses_native_web_search_and_restores_the_responses_item(self):
        target = RouterTarget(id='kimi', weight=1, provider='compatible', model='kimi-k2.6',
            base_url='https://api.moonshot.cn/v1', api_key='secret')
        body, state = encode_request({
            'model': 'planner', 'stream': False, 'input': 'find the news',
            'tools': [{'type': 'web_search'}],
        }, native_search=native_search_tool(target))
        self.assertEqual(body['tools'], [{'type': 'builtin_function', 'function': {'name': '$web_search'}}])
        self.assertEqual(state['search_wire_name'], '$web_search')
        raw = json.dumps({'id': 'chatcmpl-search', 'choices': [{'message': {
            'content': '', 'tool_calls': [{'id': 'call_search', 'function': {
                'name': '$web_search', 'arguments': '{"query":"robotics"}'}}],
        }}]}).encode()
        decoded = json.loads(decode_response(raw, state))
        self.assertEqual(decoded['output'][0]['type'], 'web_search_call')
        self.assertEqual(decoded['output'][0]['action'], {'type': 'search', 'query': 'robotics'})

    def test_kimi_k3_uses_a_standard_function_tool_for_search(self):
        target = RouterTarget(id='kimi', weight=1, provider='compatible', model='kimi-k3.1-pro',
            base_url='https://api.moonshot.ai/v1', api_key='secret')
        self.assertIsNone(native_search_tool(target))
        body, state = encode_request({
            'model': 'planner', 'stream': False, 'input': 'find the news',
            'tools': [{'type': 'web_search'}],
        }, native_search=native_search_tool(target))
        self.assertEqual(body['tools'][0]['type'], 'function')
        self.assertEqual(body['tools'][0]['function']['name'], 'web_search')
        self.assertIsNone(state['search_wire_name'])

    def test_custom_tool_call_accepts_raw_provider_arguments(self):
        routes = {'functions__exec': {
            'name': 'exec', 'namespace': 'functions', 'type': 'custom',
            'tool': {'type': 'custom', 'name': 'exec'}}}
        for arguments in ('print(1)', '{"input":"print(1)"}'):
            decoded = restore_response({'output': [{
                'type': 'function_call', 'call_id': 'call_exec',
                'name': 'functions__exec', 'arguments': arguments,
            }]}, routes)
            self.assertEqual(decoded['output'][0]['type'], 'custom_tool_call')
            self.assertEqual(decoded['output'][0]['input'], 'print(1)')

    def test_chat_failure_events_and_missing_assistant_messages_are_rejected(self):
        failed = (b'data: {"type":"response.failed","response":{"status":"failed","error":'
                  b'{"code":"rate_limit","message":"quota exhausted"}}}\n\n')
        self.assertEqual(response_failure(failed),
                         {'code': 'rate_limit', 'message': 'quota exhausted'})
        with self.assertRaisesRegex(ValueError, '模型服务返回错误'):
            decode_response(failed, {})
        error = (b'data: {"type":"error","error":'
                 b'{"code":"bad_request","message":"invalid tool schema"}}\n\n')
        self.assertEqual(response_failure(error),
                         {'code': 'bad_request', 'message': 'invalid tool schema'})
        with self.assertRaisesRegex(ValueError, '模型服务返回错误'):
            decode_response(error, {})
        with self.assertRaisesRegex(ValueError, '缺少 assistant 消息'):
            parse_response(b'{"id":"chatcmpl-empty","choices":[{"index":0}]}')

    async def test_deepseek_uploads_each_image_once_and_uses_file_references(self):
        Upstream.requests.clear(); Upstream.uploads.clear(); Upstream.deletes.clear()
        output = io.BytesIO()
        Image.new('RGB', (2, 2), (8, 16, 32)).save(output, format='PNG')
        image_url = 'data:image/png;base64,' + base64.b64encode(output.getvalue()).decode()
        config = self.vendor_config('deepseek-fixture')
        request = {'model': 'planner-fixture', 'stream': True, 'input': [{
            'type': 'message', 'role': 'user', 'content': [
                {'type': 'input_text', 'text': 'inspect'},
                {'type': 'input_image', 'image_url': image_url},
            ],
        }]}
        async with ProviderGateway(config, log=Recorder()) as gateway:
            client_config = gateway.client_config(config)
            async with httpx.AsyncClient() as client:
                responses = [await client.post(client_config.base_url + '/responses',
                    headers={'Authorization': 'Bearer ' + gateway.token}, json=request)
                    for _ in range(2)]
        self.assertTrue(all(response.status_code == 200 for response in responses))
        self.assertEqual(len(Upstream.uploads), 1)
        self.assertIn(b'name="purpose"', Upstream.uploads[0]['body'])
        self.assertIn(b'user_data', Upstream.uploads[0]['body'])
        self.assertIn(b'expires_after[seconds]', Upstream.uploads[0]['body'])
        for request in Upstream.requests:
            parts = request['body']['messages'][0]['content']
            self.assertEqual(parts[1], {'type': 'file', 'file_id': 'file-fixture-1'})
        self.assertEqual(Upstream.deletes, ['/files/file-fixture-1'])

    async def test_native_session_starts_gateway_and_passes_only_loopback_via_runtime(self):
        captured = {}

        class FakeGateway:
            protocol = 'responses'

            def __init__(self, config, log=None):
                captured['gateway_config'] = config

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                return None

            def client_config(self, config):
                result = config.model_copy(deep=True)
                result.router.enabled = False
                result.provider = 'openai'
                result.base_url = 'http://127.0.0.1:12345/r/responses/v1'
                return result

        @asynccontextmanager
        async def runtime_session(config, prompt, url, token, on_event):
            captured['runtime_config'] = config
            runtime = asyncio.create_task(asyncio.sleep(30))
            try:
                yield {'version': 'fixture', 'implementation': 'fixture', 'tools': list(ROBOT_TOOLS),
                       'prompt': prompt, 'url': url}, runtime
            finally:
                runtime.cancel()
                await asyncio.gather(runtime, return_exceptions=True)

        async def codex(config, prompt, url, token, on_event, tool_names, system_prompt=None, on_turn_end=None):
            captured['adapter_config'] = config
            captured['continuation_guard'] = on_turn_end
            return {'status': 'completed'}

        events = []
        with patch('server.provider_gateway.ProviderGateway', FakeGateway), \
                patch('server.autonomy_native.runtime_python', return_value='fixture'), \
                patch('server.autonomy_native.runtime_session', runtime_session), \
                patch('server.autonomy_cli.run_codex_session', codex):
            result = await run_native_session(self.config(), 'fixture task', 'http://127.0.0.1:8000/mcp',
                                              'fixture-token', events.append)
        self.assertEqual(result, {'status': 'completed'})
        self.assertTrue(captured['gateway_config'].router.enabled)
        self.assertFalse(captured['runtime_config'].router.enabled)
        self.assertEqual(captured['runtime_config'].base_url, 'http://127.0.0.1:12345/r/responses/v1')
        self.assertEqual(captured['adapter_config'].provider, 'openai')
        self.assertTrue(callable(captured['continuation_guard']))
        self.assertEqual(events[0]['type'], 'router_gateway')

    async def test_native_session_bridges_every_uni_provider(self):
        started = []

        class FakeGateway:
            protocol = 'responses'

            def __init__(self, config, log=None):
                started.append(config)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                return None

            def client_config(self, config):
                result = config.model_copy(deep=True)
                result.provider = 'openai'
                result.api_key = config.api_key
                result.base_url = 'http://127.0.0.1:23456/r/responses/v1'
                return result

        delivered = []

        async def native(config, prompt, url, token, on_event):
            delivered.append(config)
            return {'status': 'fixture'}

        base = dict(
            harness='uni_robot_agent',
            harness_mode='autonomous',
            model='fixture-model',
            base_url='https://models.example/v1',
            api_key='fixture-key',
        )
        cases = [
            (AgentConfig(**base, provider='codex'), True),
            (AgentConfig(**base, provider='openai'), True),
            (AgentConfig(**{**base, 'base_url': 'https://api.anthropic.com'},
                         provider='anthropic'), True),
            (AgentConfig(**base, provider='compatible'), True),
        ]
        with patch('server.provider_gateway.ProviderGateway', FakeGateway), \
                patch('server.autonomy_native.runtime_python', return_value='fixture'), \
                patch('server.autonomy_native._run_native_session', native):
            for config, bridged in cases:
                with self.subTest(provider=config.provider):
                    before = len(started)
                    events = []
                    result = await run_native_session(
                        config, 'fixture task', 'http://127.0.0.1:8000/mcp',
                        'fixture-token', events.append)
                    self.assertEqual(result, {'status': 'fixture'})
                    self.assertEqual(len(started) - before, int(bridged))
                    if bridged:
                        self.assertEqual(started[-1].provider, config.provider)
                        self.assertFalse(started[-1].router.enabled)
                        self.assertEqual(delivered[-1].provider, 'openai')
                        self.assertEqual(delivered[-1].api_key.get_secret_value(), 'fixture-key')
                        self.assertFalse(delivered[-1].router.enabled)
                        self.assertEqual(events, [])
                    else:
                        self.assertEqual(delivered[-1].provider, config.provider)


if __name__ == '__main__':
    unittest.main()
