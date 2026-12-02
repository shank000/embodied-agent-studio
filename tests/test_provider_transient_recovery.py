"""Transient rejection recovery, including real HTTP CONNECT trace events."""
import asyncio
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from server.agent import AgentConfig
from server.provider_gateway import ProviderGateway, _response_retry_delay
from tests.test_provider_gateway import Recorder


def reply(status=200, body=None, headers=None):
    if body is None:
        body = {'id': 'response-fixture', 'model': 'fixture', 'output': [],
                'usage': {'input_tokens': 11, 'output_tokens': 7, 'total_tokens': 18}}
    return httpx.Response(status, headers={'content-type': 'application/json', **(headers or {})},
                          stream=httpx.ByteStream(json.dumps(body).encode()))


class TransientRecoveryTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def gateway(self, handler=None, *, proxy=None, chat=False):
        config = AgentConfig(harness='uni_robot_agent', harness_mode='autonomous', provider='openai',
            model='planner-fixture', router={'enabled': True, 'seed': 9, 'targets': [{
                'id': 'fixture-target', 'weight': 1, 'provider': 'compatible' if chat else 'openai', 'model': 'fixture',
                'base_url': 'https://model.invalid/v1', 'api_key': 'fixture-secret'}]})
        log = Recorder()
        gateway = ProviderGateway(config, log=log)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler) if handler else None,
                                    proxy=proxy, trust_env=False) as upstream:
            gateway._client = upstream
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gateway._app),
                                        base_url='http://127.0.0.1') as client:
                async def request():
                    return await client.post('/r/responses/v1/responses',
                        headers={'Authorization': 'Bearer ' + gateway.token},
                        json={'model': 'planner-fixture', 'input': 'fixture'})
                yield request, log, gateway

    async def test_high_demand_500_recovers_same_route_and_records_both_http_attempts(self):
        sent = []
        async def handler(request):
            sent.append((request.url, request.content, request.headers['authorization']))
            if len(sent) == 1:
                return reply(500, {'error': {'message': 'We’re currently experiencing high demand, which may cause temporary errors.'}})
            return reply()
        with patch('server.provider_gateway._response_retry_delay', return_value=0):
            async with self.gateway(handler) as (request, log, _):
                response = await request()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(sent[0], sent[1])
        self.assertEqual([r['status'] for r in log.ends], ['error', 'complete'])
        self.assertEqual(log.ends[1]['parent_call_id'], log.ends[0]['call_id'])
        self.assertIsNone(log.ends[0]['usage'])
        self.assertEqual(log.ends[1]['output_tokens'], 7)
        self.assertEqual([r['probability_router']['index'] for r in log.ends], [1, 1])
        self.assertNotEqual(log.ends[0]['call_id'], log.ends[1]['call_id'])

    async def test_transient_retries_are_bounded_and_preserve_final_error(self):
        sent = []
        async def handler(request):
            sent.append(request)
            return reply(503, {'error': {'message': 'Service temporarily unavailable'}})
        with patch('server.provider_gateway._response_retry_delay', return_value=0):
            async with self.gateway(handler) as (request, log, _):
                response = await request()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(len(sent), 3)
        self.assertEqual(len(log.ends), 3)
        self.assertTrue(all(r['status'] == 'error' for r in log.ends))

    async def test_busy_chat_completion_recovers_before_responses_conversion(self):
        sent = []
        async def handler(request):
            sent.append(request)
            if len(sent) == 1:
                return reply(500, {'error': {'message': 'High demand may cause temporary errors.'}})
            return reply(200, {'id': 'chat-fixture', 'object': 'chat.completion', 'model': 'fixture',
                'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': 'Recovered'}}],
                'usage': {'prompt_tokens': 11, 'completion_tokens': 7, 'total_tokens': 18}})
        with patch('server.provider_gateway._response_retry_delay', return_value=0):
            async with self.gateway(handler, chat=True) as (request, log, _):
                response = await request()
        self.assertEqual(response.status_code, 200)
        self.assertIn('Recovered', response.text)
        self.assertEqual([request.url.path for request in sent], ['/v1/chat/completions'] * 2)
        self.assertEqual(log.ends[-1]['output_tokens'], 7)

    async def test_auth_generic_errors_partial_generation_and_reported_usage_are_not_retried(self):
        for status, body in (
            (401, {'error': {'message': 'invalid key'}}),
            (500, {'error': {'message': 'internal error'}}),
            (429, {'error': {'code': 'insufficient_quota'}}),
            (503, {'error': 'busy', 'output': [{'text': 'partial answer'}]}),
            (503, {'error': 'busy', 'usage': {'output_tokens': 12}}),
        ):
            sent = []
            async def handler(request):
                sent.append(request)
                return reply(status, body)
            with self.subTest(status=status, body=body):
                async with self.gateway(handler) as (request, log, _):
                    response = await request()
                self.assertEqual(response.status_code, status)
                self.assertEqual(len(sent), 1)
                if body.get('usage'):
                    self.assertEqual(log.ends[0]['output_tokens'], 12)

    async def test_retry_after_over_original_budget_returns_without_waiting(self):
        sent = []
        async def handler(request):
            sent.append(request)
            return reply(429, {'error': {'message': 'rate limited'}}, {'retry-after': '9999'})
        async with self.gateway(handler) as (request, log, _):
            response = await asyncio.wait_for(request(), 2)
        self.assertEqual(len(sent), 1)
        self.assertEqual(response.headers['retry-after'], '9999')

    async def test_proxy_connect_retry_does_not_replay_origin_request_or_expose_credentials(self):
        for origin_started in (False, True):
            sent = []
            async def handler(request):
                sent.append(request)
                if len(sent) == 1:
                    trace = request.extensions['trace']
                    connect = SimpleNamespace(method=b'CONNECT')
                    await trace('http11.send_request_headers.started', {'request': connect})
                    await trace('http11.send_request_body.started', {'request': connect})
                    await trace('http11.receive_response_headers.complete', {'return_value': (b'HTTP/1.1', 502, b'Bad Gateway', [])})
                    if origin_started:
                        await trace('http11.send_request_headers.started', {'request': SimpleNamespace(method=b'POST')})
                    raise httpx.ProxyError('private proxy password must not leak', request=request)
                return reply()
            with self.subTest(origin_started=origin_started), patch('server.provider_gateway._connect_retry_delay', return_value=0):
                async with self.gateway(handler) as (request, log, _):
                    response = await request()
                self.assertEqual(len(sent), 1 if origin_started else 2)
                self.assertEqual(response.status_code, 502 if origin_started else 200)
                self.assertNotIn('private proxy password', json.dumps(log.ends))

    async def test_real_httpcore_connect_rejections_retry_502_but_never_407(self):
        class Proxy(BaseHTTPRequestHandler):
            status = 502
            requests = 0
            def do_CONNECT(self):
                type(self).requests += 1
                self.send_response(type(self).status)
                self.send_header('Content-Length', '0')
                self.end_headers()
            def log_message(self, *_): pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Proxy)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for status, expected in ((502, 3), (407, 1)):
                Proxy.status, Proxy.requests = status, 0
                with patch('server.provider_gateway._connect_retry_delay', return_value=0):
                    async with self.gateway(proxy=f'http://127.0.0.1:{server.server_port}') as (request, log, _):
                        response = await request()
                self.assertEqual(response.status_code, 502)
                self.assertEqual(Proxy.requests, expected)
                self.assertEqual(log.ends[0]['connection_attempts'], expected)
        finally:
            await asyncio.to_thread(server.shutdown)
            server.server_close()
            thread.join(2)

    async def test_error_body_read_failure_is_not_retried_and_stream_is_closed(self):
        class Broken(httpx.AsyncByteStream):
            closed = False
            async def __aiter__(self):
                yield b'{"error":'
                raise httpx.ReadError('fixture interrupted body')
            async def aclose(self): self.closed = True
        body = Broken()
        sent = []
        async def handler(request):
            sent.append(request)
            return httpx.Response(503, stream=body)
        async with self.gateway(handler) as (request, log, _):
            response = await request()
        self.assertEqual(len(sent), 1)
        self.assertTrue(body.closed)
        self.assertEqual(response.status_code, 502)
        self.assertEqual(log.ends[0]['error_type'], 'ReadError')
        self.assertEqual(log.ends[0]['delivery'], 'upstream_responded')

    async def test_oversize_error_response_is_bounded_and_not_retried(self):
        sent = []
        async def handler(request):
            sent.append(request)
            return httpx.Response(503, stream=httpx.ByteStream(b'x' * 4096))
        with patch('server.provider_gateway.MAX_ERROR_BODY_BYTES', 1024):
            async with self.gateway(handler) as (request, log, _):
                response = await request()
        self.assertEqual(len(sent), 1)
        self.assertEqual(response.status_code, 502)
        self.assertEqual(log.ends[0]['error_type'], 'error_response_too_large')

    async def test_cancel_during_backoff_never_sends_another_request(self):
        sent = []
        waiting = asyncio.Event()
        async def handler(request):
            sent.append(request)
            return reply(503, {'error': {'message': 'busy'}})
        async def wait(delay):
            waiting.set()
            await asyncio.Event().wait()
        async with self.gateway(handler) as (request, log, gateway):
            with patch('server.provider_gateway.asyncio.sleep', side_effect=wait):
                task = asyncio.create_task(request())
                await asyncio.wait_for(waiting.wait(), 2)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError): await task
            self.assertEqual(len(sent), 1)
            self.assertEqual(len(log.ends), 1)
            self.assertEqual(gateway._active_outcomes, {})

    def test_retry_after_invalid_nonfinite_value_cannot_force_immediate_retry(self):
        self.assertEqual(_response_retry_delay(reply(429, {}, {'retry-after': 'inf'}), 1), float('inf'))


if __name__ == '__main__': unittest.main()
