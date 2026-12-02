"""Installed async trace contract and localhost-only proxy regression cases."""
import asyncio
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import logging
from pathlib import Path
import select
import socket
import ssl
import tempfile
from threading import Thread
import unittest
import httpx
import httpcore
from httpcore._trace import Trace
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from server.provider_gateway import ProviderGateway
from tests import test_gateway_transport_safety as fixtures
from tests.test_provider_gateway import Recorder

class LoopbackConnectProxy(BaseHTTPRequestHandler):
    targets = []
    origin_port = None
    def do_CONNECT(self):
        expected = '127.0.0.1:'+str(self.origin_port)
        if self.path != expected:
            self.send_error(403); return
        self.targets.append(self.path)
        self.close_connection = True
        with socket.create_connection(('127.0.0.1', self.origin_port), timeout=3) as upstream:
            self.connection.sendall(b'HTTP/1.1 200 Connection established\r\n\r\n')
            sockets = (self.connection, upstream)
            while True:
                readable, _, _ = select.select(sockets, [], [], 3)
                if not readable: return
                for source in readable:
                    data = source.recv(65536)
                    if not data: return
                    destination = upstream if source is self.connection else self.connection
                    destination.sendall(data)
    def log_message(self, *_): pass

def tls_contexts(folder):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost fixture')])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now-timedelta(minutes=1)).not_valid_after(now+timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]),False)
        .sign(key,hashes.SHA256()))
    certfile = Path(folder)/'localhost-cert.pem';keyfile = Path(folder)/'localhost-key.pem'
    certfile.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    keyfile.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    keyfile.chmod(0o600)
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);server.load_cert_chain(certfile,keyfile)
    client = ssl.create_default_context(cafile=str(certfile))
    return server,client

class TraceContractTests(unittest.IsolatedAsyncioTestCase):
    config = fixtures.TransportSafetyTests.config
    request = fixtures.TransportSafetyTests.request

    async def through_client(self, config, upstream, *, strip_trace=False, post_write_error=False):
        log,events = Recorder(),[]
        async with ProviderGateway(config,log=log) as gateway:
            await gateway._client.aclose();gateway._client=upstream
            original_send=upstream.send
            async def traced_send(request, **kwargs):
                original_trace=request.extensions['trace']
                if strip_trace:
                    request.extensions.pop('trace')
                    return await original_send(request,**kwargs)
                async def trace(event, info):
                    await asyncio.sleep(0)
                    events.append(event)
                    await original_trace(event,info)
                    if post_write_error and event == 'http11.send_request_body.complete':
                        await asyncio.sleep(.01)
                        raise httpx.ConnectError('fixture after write',request=request)
                request.extensions['trace']=trace
                return await original_send(request,**kwargs)
            upstream.send=traced_send
            client_config=gateway.client_config(config)
            async with httpx.AsyncClient(trust_env=False,timeout=30) as client:
                response=await client.post(client_config.base_url+'/responses',
                    headers={'Authorization':'Bearer '+gateway.token},
                    json={'model':'fixture','input':'localhost fixture'})
        return response,log,events

    async def test_installed_async_contract_awaits_callback(self):
        self.assertEqual(httpx.__version__,'0.28.1')
        self.assertEqual(httpcore.__version__,'1.0.9')
        events=[]
        async def trace(event,info):
            await asyncio.sleep(0)
            events.append(event)
        request=httpcore.Request('POST','http://127.0.0.1/',extensions={'trace':trace})
        async with Trace('send_request_headers',logging.getLogger('httpcore.http11'),request):
            self.assertEqual(events,['http11.send_request_headers.started'])
        self.assertEqual(events[-1],'http11.send_request_headers.complete')

    async def test_real_connect_proxy_then_origin_reads_post_and_disconnects_once(self):
        fixtures.ReadThenDisconnect.requests=[];LoopbackConnectProxy.targets=[]
        with tempfile.TemporaryDirectory() as folder:
            server_tls,client_tls=tls_contexts(folder)
            origin=ThreadingHTTPServer(('127.0.0.1',0),fixtures.ReadThenDisconnect)
            origin.socket=server_tls.wrap_socket(origin.socket,server_side=True)
            LoopbackConnectProxy.origin_port=origin.server_port
            proxy=ThreadingHTTPServer(('127.0.0.1',0),LoopbackConnectProxy)
            threads=[Thread(target=s.serve_forever,daemon=True) for s in (origin,proxy)]
            for thread in threads:thread.start()
            config=self.config(origin.server_port)
            for target in config.router.targets:target.base_url=f'https://127.0.0.1:{origin.server_port}/v1'
            client=httpx.AsyncClient(proxy=f'http://127.0.0.1:{proxy.server_port}',verify=client_tls,trust_env=False)
            try:response,log,events=await self.through_client(config,client)
            finally:
                for server in (origin,proxy):server.shutdown();server.server_close()
                for thread in threads:thread.join(3)
        self.assertEqual(response.status_code,502)
        self.assertEqual(len(LoopbackConnectProxy.targets),1)
        self.assertEqual(len(fixtures.ReadThenDisconnect.requests),1)
        self.assertGreaterEqual(events.count('http11.send_request_headers.started'),2)
        self.assertIn('proxy.start_tls.started',events)
        self.assertIn('http11.send_request_body.complete',events)
        record=log.ends[0]
        self.assertEqual(record['exception_type'],'RemoteProtocolError')
        self.assertEqual(record['failure_phase'],'response_headers')
        self.assertEqual(record['connection_attempts'],1)
        self.assertEqual(record['delivery'],'unknown')
        self.assertIsNone(record['cost']['amount_usd'])
        self.assertEqual(record['probability_router']['index'],1)
        self.assertEqual(record['probability_router']['sampling_unit'],'provider_request')
        self.assertEqual(record['probability_router']['probabilities'],{'qwen':.8,'deepseek':.2})

    async def test_real_post_write_connect_error_is_not_replayed(self):
        fixtures.ReadThenDisconnect.requests=[]
        server=ThreadingHTTPServer(('127.0.0.1',0),fixtures.ReadThenDisconnect)
        thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            response,log,events=await self.through_client(self.config(server.server_port),
                httpx.AsyncClient(trust_env=False),post_write_error=True)
        finally:server.shutdown();server.server_close();thread.join(3)
        self.assertEqual(len(fixtures.ReadThenDisconnect.requests),1)
        self.assertIn('http11.send_request_body.complete',events)
        self.assertEqual(response.status_code,502)
        self.assertEqual(log.ends[0]['exception_type'],'ConnectError')
        self.assertEqual(log.ends[0]['connection_attempts'],1)
        self.assertEqual(log.ends[0]['delivery'],'unknown')
        self.assertIsNone(log.ends[0]['cost']['amount_usd'])

    async def test_real_trace_stripped_connect_error_fails_closed(self):
        with socket.socket() as bound:
            bound.bind(('127.0.0.1',0))
            response,log,events=await self.through_client(self.config(bound.getsockname()[1]),
                httpx.AsyncClient(trust_env=False),strip_trace=True)
        self.assertEqual(response.status_code,502)
        self.assertEqual(events,[])
        self.assertEqual(log.ends[0]['exception_type'],'ConnectError')
        self.assertEqual(log.ends[0]['connection_attempts'],1)
        self.assertEqual(log.ends[0]['delivery'],'unknown')

    async def test_real_traced_presend_connect_error_retries_without_resampling(self):
        with socket.socket() as bound:
            bound.bind(('127.0.0.1',0))
            response,log,events=await self.through_client(self.config(bound.getsockname()[1]),
                httpx.AsyncClient(trust_env=False))
        self.assertEqual(response.status_code,502)
        self.assertEqual(events.count('connection.connect_tcp.started'),3)
        self.assertFalse(any('send_request_headers' in event for event in events))
        self.assertEqual(log.ends[0]['connection_attempts'],3)
        self.assertEqual(len(log.starts),1)
        self.assertEqual(log.ends[0]['probability_router']['index'],1)
        self.assertEqual(log.ends[0]['probability_router']['target_id'],'qwen')
        self.assertEqual(log.ends[0]['probability_router']['sampling_unit'],'provider_request')

    async def test_missing_or_unrecognized_trace_never_authorizes_retry(self):
        for kind in (httpx.ConnectError,httpx.ConnectTimeout,httpx.PoolTimeout):
            for event in (None,'future.connect_tcp.failed','connection.unknown_step.started','connection.connect_tcp.started','connection.connect_tcp.complete'):
                with self.subTest(kind=kind.__name__,event=event):
                    calls=[]
                    async def fail(request):
                        calls.append(request)
                        if event:await request.extensions['trace'](event,{})
                        raise kind('fixture no trustworthy trace',request=request)
                    response,log=await self.request(fail)
                    self.assertEqual(response.status_code,504 if issubclass(kind, httpx.TimeoutException) else 502)
                    self.assertEqual(len(calls),1)
                    self.assertEqual(log.ends[0]['delivery'],'unknown')
                    self.assertIsNone(log.ends[0]['cost']['amount_usd'])
