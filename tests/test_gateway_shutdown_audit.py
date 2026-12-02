import asyncio
import unittest
import time
import httpx
from server.agent import AgentConfig
from server.provider_gateway import ProviderGateway
from tests.test_provider_gateway import Recorder

class Log(Recorder):
    def __init__(self): super().__init__(); self.events=[]
    def write(self, name, data): self.events.append((name,data))

class Body(httpx.AsyncByteStream):
    def __init__(self, entered, fail=False, convert=False, stubborn=False):
        self.entered=entered; self.fail=fail; self.convert=convert; self.closed=False; self.stubborn=stubborn; self.swallowed=False
    async def __aiter__(self):
        self.entered.set()
        if self.fail: raise httpx.ReadError('fixture read failure')
        try: await asyncio.Event().wait()
        except asyncio.CancelledError:
            if self.stubborn:
                self.swallowed=True
                await asyncio.Event().wait()
            if self.convert: raise httpx.ReadError('fixture close-induced read failure')
            raise
        yield b''
    async def aclose(self): self.closed=True

class ShutdownTests(unittest.IsolatedAsyncioTestCase):
    async def run_case(self, reason='episode_limit', fail=False, convert=False, stream=False, stubborn=False):
        config=AgentConfig(harness='uni_robot_agent',harness_mode='autonomous',provider='openai',model='fixture',router={'enabled':True,'targets':[{'id':'qwen','weight':1,'provider':'openai' if stream else 'compatible','model':'qwen-fixture','base_url':'http://127.0.0.1:1/v1','api_key':'fixture'}]})
        log=Log();g=ProviderGateway(config,log=log);entered=asyncio.Event();body=Body(entered,fail,convert,stubborn);count=0
        def upstream(request):
            nonlocal count
            count+=1
            return httpx.Response(200,headers={'content-type':'text/event-stream' if stream else 'application/json'},stream=body)
        g._drain_timeout_s=.05;g._close_timeout_s=.05
        g._client=httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=g._app),base_url='http://127.0.0.1') as client:
            task=asyncio.create_task(client.post('/r/responses/v1/responses',headers={'Authorization':'Bearer '+g.token},json={'model':'fixture','input':'test','stream':stream}))
            await asyncio.wait_for(entered.wait(),2)
            if fail: await task
            started=time.monotonic()
            await asyncio.wait_for(asyncio.gather(g.close(reason),g.close(reason)),2)
            await g.close(reason)
            self.assertLess(time.monotonic()-started,1)
            if stubborn:self.assertTrue(body.swallowed)
            await asyncio.gather(task,return_exceptions=True)
        self.assertEqual(count,1);self.assertEqual(len(log.ends),1)
        d=log.ends[0];self.assertEqual(d['http_status'],200);self.assertFalse(d['response_complete']);self.assertFalse(d['response_returned'])
        self.assertEqual(d['status'],'error' if fail else 'cancelled')
        if not fail:self.assertEqual(d['cancellation_reason'],reason)
        if convert:self.assertEqual(d['raw_error_type'],'ReadError')
        if fail:self.assertNotIn('cancellation_reason',d)
        self.assertFalse(g._active_handlers);self.assertFalse(g._active_outcomes);self.assertTrue(g._client.is_closed)
        phases=[d['phase'] for n,d in log.events];self.assertEqual(phases.count('begin'),1)
        if stubborn:
            self.assertIn('drain_timeout',phases);self.assertIn('handlers_drained_after_force',phases)
        else:self.assertLess(phases.index('handlers_drained'),phases.index('client_close_begin'))
    async def test_episode_cancel(self):await self.run_case()
    async def test_user_cancel(self):await self.run_case('user_cancel')
    async def test_shutdown_readerror(self):await self.run_case(convert=True)
    async def test_prior_failure_preserved(self):await self.run_case(fail=True)
    async def test_stream_cancel(self):await self.run_case(stream=True)

    async def test_swallowed_first_cancel_bounded(self):await self.run_case(stubborn=True)
    async def test_real_loopback_swallowed_cancel(self):
        entered=asyncio.Event(); release=asyncio.Event(); swallowed=asyncio.Event(); requests=[]
        async def serve(reader,writer):
            try:
                head=await reader.readuntil(b'\r\n\r\n');requests.append(head.split(b'\r\n')[0])
                writer.write(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 1000\r\n\r\n');await writer.drain();await release.wait()
            finally:writer.close();await writer.wait_closed()
        server=await asyncio.start_server(serve,'127.0.0.1',0);port=server.sockets[0].getsockname()[1]
        class Swallow(httpx.AsyncByteStream):
            def __init__(self,inner):self.inner=inner
            async def __aiter__(self):
                entered.set()
                try:
                    async for chunk in self.inner:yield chunk
                except asyncio.CancelledError:
                    swallowed.set()
                    await asyncio.Event().wait()
            async def aclose(self):await self.inner.aclose()
        async def hook(response):response.stream=Swallow(response.stream)
        config=AgentConfig(harness='uni_robot_agent',harness_mode='autonomous',provider='openai',model='fixture',router={'enabled':True,'targets':[{'id':'qwen','weight':1,'provider':'compatible','model':'qwen-fixture','base_url':f'http://127.0.0.1:{port}/v1','api_key':'fixture','price':{'input':1,'output':2,'source':'fixture'}}]})
        log=Log();g=ProviderGateway(config,log=log);g._drain_timeout_s=.05;g._close_timeout_s=.1
        g._client=httpx.AsyncClient(trust_env=False,event_hooks={'response':[hook]})
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=g._app),base_url='http://127.0.0.1') as client:
                task=asyncio.create_task(client.post('/r/responses/v1/responses',headers={'Authorization':'Bearer '+g.token},json={'model':'fixture','input':'test'}))
                await asyncio.wait_for(entered.wait(),2);started=time.monotonic()
                await asyncio.wait_for(asyncio.gather(g.close('episode_limit'),g.close('episode_limit')),1)
                await asyncio.gather(task,return_exceptions=True)
                self.assertLess(time.monotonic()-started,1);self.assertTrue(swallowed.is_set());self.assertEqual(len(requests),1)
                self.assertEqual(log.ends[0]['status'],'cancelled');self.assertEqual(log.ends[0]['cancellation_reason'],'episode_limit');self.assertEqual(log.ends[0]['http_status'],200)
                self.assertFalse(g._shutdown_pending);self.assertFalse(g._active_handlers)
                self.assertIn('drain_timeout',[d['phase'] for n,d in log.events])
        finally:
            release.set();server.close();await server.wait_closed();await g.close()

    async def test_retained_task_callback_after_log_closed(self):
        class ClosedLog(Log):
            def write(self, name, data): raise ValueError('fixture-private-detail')
        config=AgentConfig(harness='uni_robot_agent',harness_mode='autonomous',provider='openai',model='fixture',router={'enabled':True,'targets':[{'id':'qwen','weight':1,'provider':'openai','model':'fixture','base_url':'http://127.0.0.1:1','api_key':'fixture'}]})
        g=ProviderGateway(config,log=ClosedLog());loop=asyncio.get_running_loop();errors=[];previous=loop.get_exception_handler()
        loop.set_exception_handler(lambda loop, context:errors.append(context))
        try:
            gate=asyncio.Event()
            async def late():
                await gate.wait()
                raise ValueError('fixture-private-detail')
            task=asyncio.create_task(late());g._retain_shutdown_task(task)
            await g.close('episode_limit')
            gate.set();await asyncio.sleep(0);await asyncio.sleep(0)
            self.assertFalse(g._shutdown_pending);self.assertFalse(errors)
            self.assertGreater(g._shutdown_log_failures,0)
            self.assertIn('pending_task_exited',[e['phase'] for e in g._shutdown_events])
            self.assertNotIn('fixture-private-detail',str(g._shutdown_events))
            for _ in range(40):g._shutdown_event('fixture')
            self.assertEqual(len(g._shutdown_events),32)
        finally:loop.set_exception_handler(previous)
    async def test_episode_limit_propagates_through_native_adapter(self):
        from contextlib import asynccontextmanager
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch
        import threading
        from server.autonomy import run_autonomous
        entered=asyncio.Event();release=asyncio.Event();requests=[];seen=[]
        async def serve(reader,writer):
            try:
                await reader.readuntil(b'\r\n\r\n');requests.append(1)
                writer.write(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 1000\r\n\r\n');await writer.drain();entered.set();await release.wait()
            finally:writer.close();await writer.wait_closed()
        server=await asyncio.start_server(serve,'127.0.0.1',0);port=server.sockets[0].getsockname()[1]
        config=AgentConfig(harness='uni_robot_agent',harness_mode='autonomous',provider='openai',model='fixture',router={'enabled':True,'targets':[{'id':'qwen','weight':1,'provider':'compatible','model':'qwen-fixture','base_url':f'http://127.0.0.1:{port}/v1','api_key':'fixture','price':{'input':1,'output':2,'source':'fixture'}}]})
        self.assertEqual(config.autonomy_timeout_s,900)
        log=Log();log.secrets=[];g=ProviderGateway(config,log=log);g._drain_timeout_s=.1;g._close_timeout_s=.1
        snapshot={'ready':True,'generation':1}
        worker=SimpleNamespace(lock=threading.Lock(),snapshot=snapshot,execute=AsyncMock(return_value={}))
        owner=SimpleNamespace(worker=worker,state={'task':'fixture','status':'thinking'})
        class Session:
            tool_time_s=0
            def __init__(self,*a):self.finished=asyncio.Event()
            async def close(self):self.finished.set()
        @asynccontextmanager
        async def endpoint(session):yield ('http://127.0.0.1:1/mcp','fixture')
        async def inner(client_config,*args):
            try:
                async with httpx.AsyncClient(trust_env=False) as client:
                    await client.post(client_config.base_url+'/responses',headers={'Authorization':'Bearer '+client_config.api_key.get_secret_value()},json={'model':'fixture','input':'test'})
            except asyncio.CancelledError as exc:
                seen.append(exc.args)
                raise
        original_wait=asyncio.wait
        async def short_wait(tasks,**kwargs):
            if kwargs.get('timeout')==900:
                await asyncio.wait_for(entered.wait(),2)
                kwargs['timeout']=.03
            return await original_wait(tasks,**kwargs)
        try:
            with patch('server.autonomy.RobotToolSession',Session),patch('server.autonomy.robot_endpoint',endpoint),patch('server.autonomy.SessionTelemetry',MagicMock()),patch('server.autonomy.quote_for_call',AsyncMock(return_value={})),patch('server.autonomy.environment_stop',return_value=None),patch('server.autonomy_native.runtime_python',return_value='fixture'),patch('server.autonomy_native._run_native_session',inner),patch('server.provider_gateway.ProviderGateway',return_value=g),patch('asyncio.wait',short_wait):
                await asyncio.wait_for(run_autonomous(owner,config,log,snapshot),3)
            self.assertEqual(config.autonomy_timeout_s,900);self.assertEqual(owner.state['status'],'limit')
            self.assertEqual(seen,[('episode_limit',)]);self.assertEqual(len(requests),1)
            self.assertEqual(len(log.ends),1);self.assertEqual(log.ends[0]['cancellation_reason'],'episode_limit');self.assertEqual(log.ends[0]['status'],'cancelled')
            names=[n for n,d in log.events];self.assertLess(names.index('session_cancel_requested'),names.index('gateway_shutdown'))
            self.assertEqual(next(d['reason'] for n,d in log.events if n=='session_cancel_requested'),'episode_limit')
        finally:
            release.set();server.close();await server.wait_closed();await g.close()
