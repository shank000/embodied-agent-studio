"""Offline-only gateway failure contracts; no model provider calls."""
import asyncio
import json
from pathlib import Path
import socket
import tempfile
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import patch
import httpx
from server.agent import AgentConfig
from server.provider_gateway import ProviderGateway, MAX_CONNECT_ATTEMPTS
from server.runlog import RunLog
from tests.test_provider_gateway import Recorder

class ReadThenDisconnect(BaseHTTPRequestHandler):
    requests = []
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get('content-length', 0)))
        self.requests.append(json.loads(body))
        self.connection.shutdown(socket.SHUT_RDWR)
        self.connection.close()
        self.close_connection = True
    def log_message(self, *_): pass

class TransportSafetyTests(unittest.IsolatedAsyncioTestCase):
    def config(self, port=1):
        return AgentConfig(harness='uni_robot_agent', harness_mode='autonomous',
            provider='openai', model='fixture', base_url=f'http://127.0.0.1:{port}/v1',
            router={'enabled': True, 'seed': 9, 'targets': [
                {'id': name, 'weight': weight, 'provider': 'compatible', 'model': name+'-fixture',
                 'base_url': f'http://127.0.0.1:{port}/v1', 'api_key': 'fake-key-never-real'}
                for name, weight in [('qwen',80),('deepseek',20)]]})
    async def request(self, handler=None, config=None, recorder=None):
        log = recorder or Recorder()
        config = config or self.config()
        async with ProviderGateway(config, log=log) as gateway:
            if handler:
                await gateway._client.aclose()
                gateway._client = httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False)
            c = gateway.client_config(config)
            async with httpx.AsyncClient(trust_env=False, timeout=30) as client:
                response = await client.post(c.base_url+'/responses',
                    headers={'Authorization':'Bearer '+gateway.token},
                    json={'model':'fixture','input':'local fixture'})
        return response, log

    async def test_real_upstream_reads_whole_post_then_disconnects_once(self):
        ReadThenDisconnect.requests = []
        server = ThreadingHTTPServer(('127.0.0.1',0),ReadThenDisconnect)
        thread = Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            response, log = await self.request(config=self.config(server.server_port))
        finally:
            server.shutdown();server.server_close();thread.join(3)
        self.assertEqual(len(ReadThenDisconnect.requests),1)
        self.assertEqual(ReadThenDisconnect.requests[0]['model'],'qwen-fixture')
        self.assertEqual(response.status_code,502)
        record=log.ends[0]
        self.assertEqual(record['connection_attempts'],1)
        self.assertEqual(record['delivery'],'unknown')
        self.assertEqual(record['exception_type'],'RemoteProtocolError')
        self.assertEqual(record['failure_phase'],'response_headers')
        self.assertIsNone(record['http_status'])
        self.assertFalse(record['response_complete'])
        self.assertIsNone(record['cost']['amount_usd'])
        self.assertEqual(record['probability_router']['probabilities'],{'qwen':.8,'deepseek':.2})
        self.assertEqual(record['probability_router']['index'],1)

    async def test_only_presend_classes_are_bounded_retries(self):
        for kind in (httpx.ConnectError,httpx.ConnectTimeout):
            with self.subTest(kind=kind.__name__):
                calls=[]
                async def fail(request):
                    calls.append(request)
                    await request.extensions['trace']('connection.connect_tcp.started', {})
                    await request.extensions['trace']('connection.connect_tcp.failed', {})
                    raise kind('never logged fake-key https://secret.invalid/?token=fake',request=request)
                with patch('server.provider_gateway._connect_retry_delay',return_value=0):
                    response,log=await self.request(fail)
                self.assertEqual(len(calls),MAX_CONNECT_ATTEMPTS)
                self.assertEqual(MAX_CONNECT_ATTEMPTS,3)
                self.assertEqual(response.status_code,504 if kind is httpx.ConnectTimeout else 502)
                self.assertEqual(log.ends[0]['delivery'],'unknown')
                self.assertIsNone(log.ends[0]['cost']['amount_usd'])
                self.assertEqual(log.ends[0]['probability_router']['index'],1)
                self.assertEqual(len({r.content for r in calls}),1)

    async def test_ambiguous_errors_do_not_replay_or_leak(self):
        custom = type('canary_custom_exception', (httpx.RemoteProtocolError,), {})
        for kind in (custom,httpx.RemoteProtocolError,httpx.ProxyError,httpx.WriteError,
                     httpx.WriteTimeout,httpx.ReadError,httpx.ReadTimeout):
            with self.subTest(kind=kind.__name__):
                calls=[]
                async def fail(request):
                    calls.append(request)
                    try: raise ConnectionResetError('cause fake-key https://secret.invalid/?secret=canary')
                    except ConnectionResetError as cause:
                        raise kind('outer fake-key authorization: bearer canary',request=request) from cause
                response,log=await self.request(fail)
                self.assertEqual(len(calls),1)
                self.assertEqual(log.ends[0]['delivery'],'unknown')
                self.assertEqual(log.ends[0]['exception_cause_types'],['ConnectionResetError'])
                encoded=json.dumps(log.ends)+response.text
                for secret in ('fake-key','secret.invalid','canary','authorization:'):
                    self.assertNotIn(secret,encoded)
                self.assertNotIn('error_detail',log.ends[0])

    async def test_connect_timeout_after_trace_write_never_replayed(self):
        calls=[]
        async def fail(request):
            calls.append(request)
            await request.extensions['trace']('http11.send_request_headers.started',{'request':'sensitive ignored'})
            raise httpx.ConnectTimeout('unexpected custom transport phase',request=request)
        _,log=await self.request(fail)
        self.assertEqual(len(calls),1)
        self.assertEqual(log.ends[0]['failure_phase'],'request_headers')
        self.assertEqual(log.ends[0]['delivery'],'unknown')

    async def test_interrupted_body_is_not_replayed_and_cost_unknown(self):
        class BrokenBody(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'{"id":"partial"'
                raise httpx.RemoteProtocolError('secret truncated body')
        calls=[]
        async def handler(request):
            calls.append(request)
            return httpx.Response(200,headers={'content-type':'application/json'},stream=BrokenBody())
        response,log=await self.request(handler)
        self.assertEqual(len(calls),1)
        self.assertEqual(response.status_code,502)
        self.assertEqual(log.ends[0]['http_status'],200)
        self.assertEqual(log.ends[0]['delivery'],'upstream_responded')
        self.assertEqual(log.ends[0]['failure_phase'],'response_body')
        self.assertFalse(log.ends[0]['response_complete'])
        self.assertIsNone(log.ends[0]['cost']['amount_usd'])
        self.assertNotIn('secret truncated',json.dumps(log.ends)+response.text)

    async def test_gateway_wall_time_aggregates_into_runlog(self):
        async def fail(request):
            await asyncio.sleep(.01)
            raise httpx.RemoteProtocolError('fixture')
        with tempfile.TemporaryDirectory() as directory:
            log=RunLog('agent',{'task':'fixture'},directory=Path(directory))
            response,_=await self.request(fail,recorder=log)
            records=[json.loads(line) for line in log.path.read_text().splitlines()]
            record=next(x['data'] for x in records if x['event']=='inference')
            duration=record['provider_elapsed_s']
            self.assertGreater(duration,0)
            self.assertEqual(record['inference_s'],duration)
            self.assertEqual(record['timing_basis'],'provider_request_wall_time')
            timing=log.timing_snapshot()['timing']
            self.assertAlmostEqual(timing['inference_elapsed_s'],duration)
            self.assertEqual(timing['inference_unknown_calls'],0)
            self.assertEqual(timing['active_calls'],0)

class RunLogDurationTests(unittest.TestCase):
    def test_invalid_durations_remain_unknown_and_do_not_poison_sum(self):
        with tempfile.TemporaryDirectory() as directory:
            log=RunLog('agent',{'task':'fixture'},directory=Path(directory))
            for i,duration in enumerate((1.5,None,True,-1,float('nan'),float('inf'),0.)):
                log.begin_inference({'call_id':str(i)},time.monotonic())
                log.end_inference({'call_id':str(i),'inference_s':duration})
            timing=log.timing_snapshot()['timing']
            self.assertEqual(timing['inference_elapsed_s'],1.5)
            self.assertEqual(timing['inference_unknown_calls'],5)
            self.assertEqual(timing['inference_calls'],7)
            self.assertEqual(timing['active_calls'],0)
