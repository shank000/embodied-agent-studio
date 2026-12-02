"""Ingress contract tests with explicit fake upstreams; not native acceptance."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
import base64
from unittest.mock import patch

import httpx

from server.access_gateway import AccessSettings
from server.workspace_auth import COOKIE, GUEST_COOKIE, DEVICE_COOKIE, Identity
from server.workspace_gateway import create_app
from server.workspace_runtime import WorkspaceManager, RuntimeUnavailable, RuntimeCapacity, RuntimeStorageFull
from server.maintenance import Presence


class FakeManager:
    idle_s=1800
    def __init__(self): self.entries={}
    def touch(self,wid):
        self.entries.setdefault(wid,{'url':f'http://127.0.0.1:{19000+len(self.entries)}','status':'ready','error':None})
    def start(self,wid): self.touch(wid); return self.entries[wid]
    retry=start
    async def endpoint(self,wid): return self.entries[wid]['url']
    def public_state(self,wid): return {'status':'ready'}
    def snapshot(self): return {'workspaces':list(self.entries)}
    def run(self): pass
    async def close(self): pass


class FakeMonitor:
    def snapshot(self): return {'sampled_at':123,'cpu':{'percent':12},'services':{'backend':{'pid':987}}}
    def start(self): pass
    async def close(self): pass


class WorkspaceIngressTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.settings=AccessSettings('maint','not-a-real-password','https://tieract.test',datetime.now(timezone.utc)+timedelta(hours=1),'fixture-signing-key-only')
        self.manager=FakeManager(); self.requests=[]; self.histories={}; self.gate=None
        self.native_state=None; self.drop_load_response=False; self.load_status=200
        async def upstream(req):
            self.requests.append(req)
            port=req.url.port
            if req.url.path=='/api/state': return httpx.Response(200,headers={'x-tieract-request-id':req.headers.get('x-tieract-request-id',''),'x-tieract-backend-ms':'2.5'},json=self.native_state or {'ready':True,'paused':True,'backend':{'engine_id':'mujoco'},'session_id':str(port)})
            if req.url.path=='/api/stream':
                owner=self
                class Stream(httpx.AsyncByteStream):
                    async def __aiter__(self):
                        yield b'authorized-frame'
                        owner.app.state.identities.clock=lambda:owner.settings.expires_at.timestamp()+1
                        yield b'after-expiry-must-not-leak'
                return httpx.Response(200,stream=Stream())
            if req.method=='POST' and req.url.path=='/api/simulators/select':
                if self.gate: await self.gate.wait()
                if self.drop_load_response: raise httpx.ReadError('fixture lost response',request=req)
                return httpx.Response(self.load_status,json={'ok':self.load_status==200,'session_id':str(port)})
            if req.method=='POST' and req.url.path=='/api/simulators/cancel-wait':
                return httpx.Response(200,json={'request_id':json.loads(req.content)['request_id'],'cancel_requested':True})
            if req.url.path=='/api/runs': return httpx.Response(200,json={'runs':self.histories.get(port,[])})
            if req.url.path.startswith('/api/runs/'):
                return httpx.Response(200 if 'private-a' in self.histories.get(port,[]) else 404,json={'detail':'absent'})
            return httpx.Response(200,content=b'fixture static')
        self.app=create_app(self.settings,directory=Path(self.tmp.name),manager=self.manager,transport=httpx.MockTransport(upstream),monitor=FakeMonitor())
        self.clients=[]
        self.a=self.client(); self.b=self.client()
    def client(self):
        client=httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url=self.settings.origin,headers={'Origin':self.settings.origin})
        self.clients.append(client); return client
    async def asyncTearDown(self):
        for client in self.clients: await client.aclose()
    async def guest(self,client):
        response=await client.post('/login/guest')
        self.assertEqual(response.status_code,200,response.text)
        self.assertIn('HttpOnly',response.headers.get('set-cookie',''))
        return self.app.state.identities.guest(client.cookies.get(GUEST_COOKIE))

    async def test_state_timing_id_survives_authenticated_gateway_without_identity_headers(self):
        await self.guest(self.a)
        rid='a'*32
        response=await self.a.get('/api/state',headers={'X-TierAct-Request-Id':rid})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.headers['x-tieract-request-id'],rid)
        self.assertGreaterEqual(float(response.headers['x-tieract-gateway-ms']),0)
        self.assertEqual(response.headers['x-tieract-backend-ms'],'2.5')
        self.assertEqual(self.requests[-1].headers['x-tieract-request-id'],rid)
        self.assertNotIn('cookie',self.requests[-1].headers)
        self.assertNotIn('authorization',self.requests[-1].headers)
        response=await self.a.get('/api/state',headers={'X-TierAct-Request-Id':'untrusted identity'})
        self.assertRegex(response.headers['x-tieract-request-id'],r'^[0-9a-f]{32}$')
        self.assertEqual(response.headers['x-tieract-request-id'],self.requests[-1].headers['x-tieract-request-id'])

    async def test_preview_capability_is_forwarded_only_when_backend_declares_it(self):
        await self.guest(self.a)
        base = {'ready': True, 'paused': True, 'backend': {'engine_id': 'mujoco'}}
        self.native_state = {**base, 'source_policy_identity': 'newest-source-pin'}
        response = await self.a.get('/api/state')
        self.assertNotIn('preview_delivery', response.json(), 'gateway must not invent capability for old pinned workers')
        capability = {'version': 1, 'fps': True, 'max_kbps': True}
        self.native_state = {**base, 'preview_delivery': capability}
        response = await self.a.get('/api/state')
        self.assertEqual(response.json()['preview_delivery'], capability)

    async def test_public_references_use_host_canonical_snapshot_without_guest_upstream(self):
        await self.guest(self.a)
        before=len(self.requests)
        response=await self.a.get('/api/lab/references')
        self.assertEqual(response.status_code,200)
        data=response.json()
        self.assertEqual(data['schema_version'],'tieract-public-references-v1')
        paper=next(group for group in data['groups'] if group.get('version')=='arXiv:2611.01560 / Table 1')
        self.assertEqual(paper['rows'][-2]['Avg. SR / Score'],'25.00 / 31.39')
        self.assertEqual(len(self.requests),before,'static host reference data must not wake or query a guest workspace')

    async def test_two_sessions_private_upstreams_restore_rename_and_file_denial(self):
        a=await self.guest(self.a); b=await self.guest(self.b)
        self.assertNotEqual(a.workspace_id,b.workspace_id)
        await self.a.get('/api/state'); await self.b.get('/api/state')
        pa=int(self.manager.entries[a.workspace_id]['url'].rsplit(':',1)[1])
        pb=int(self.manager.entries[b.workspace_id]['url'].rsplit(':',1)[1])
        self.assertNotEqual(pa,pb); self.histories[pa]=['private-a']
        self.assertEqual((await self.b.get('/api/runs')).json(),{'runs':[]})
        self.assertEqual((await self.b.get('/api/runs/private-a/artifact/frame.jpg')).status_code,404)
        self.assertEqual((await self.a.get('/api/runs/private-a/artifact/frame.jpg')).status_code,200)
        token=self.a.cookies.get(GUEST_COOKIE)
        response=await self.a.post('/login/guest')
        self.assertTrue(response.json()['restored']); self.assertEqual(token,self.a.cookies.get(GUEST_COOKIE))
        await self.a.post('/api/session/name',json={'name':'独立实验 A'})
        self.assertEqual((await self.a.get('/api/session')).json()['name'],'独立实验 A')
        self.assertNotEqual((await self.b.get('/api/session')).json()['name'],'独立实验 A')
        for req in self.requests:
            self.assertNotIn('cookie',req.headers); self.assertNotIn('authorization',req.headers)

    async def test_forged_selectors_origin_and_static_path_bypasses_are_rejected(self):
        await self.guest(self.a)
        for header in ('X-Workspace-ID','X-Tieract-Role','X-Backend-URL','X-Role'):
            self.assertEqual((await self.a.get('/api/state',headers={header:'legacy'})).status_code,400)
        self.assertEqual((await self.a.get('/api/state?workspace_id=legacy')).status_code,400)
        self.assertEqual((await self.a.post('/api/command',json={'action':'step'},headers={'Origin':'https://evil.invalid'})).status_code,403)
        self.assertEqual((await self.a.post('/api/session/name',json={'name':'x','workspace_id':'legacy'})).status_code,400)
        for path in ('//api/state','/assets/%2e%2e/api/state','/assets/%252e%252e/api/state','/anything/api/state'):
            response=await self.a.get(path)
            self.assertIn(response.status_code,(400,404),path)
        for path in ('/models/panda-cef539fdba.webp','/sw.js'):
            self.assertEqual((await self.a.get(path)).status_code,200,path)
        self.assertFalse(any(req.url.port==8080 and req.url.path.startswith('/api') for req in self.requests))

    async def test_admin_guard_existing_session_expiry_and_logout(self):
        self.assertIn((await self.a.get('/maintenance')).status_code,(303,401))
        await self.guest(self.a)
        self.assertEqual((await self.a.get('/api/maintenance')).status_code,403)
        self.assertEqual((await self.a.get('/maintenance')).status_code,403)
        admin=self.client()
        response=await admin.post('/login/session',json={'username':'maint','password':'not-a-real-password'})
        self.assertEqual(response.status_code,200)
        self.assertEqual((await admin.get('/api/maintenance')).json()['services']['backend']['pid'],987)
        await admin.get('/api/state'); self.assertEqual(self.requests[-1].url.port,8000)
        await self.a.post('/login/logout')
        self.assertEqual((await self.a.get('/api/runs')).status_code,401)
        self.assertIsNotNone(self.a.cookies.get(DEVICE_COOKIE))
        self.assertTrue((await self.a.get('/login/state')).json()['restorable'])
        await self.guest(self.a)
        self.app.state.identities.clock=lambda:self.settings.expires_at.timestamp()+1
        self.assertEqual((await self.a.get('/api/state')).status_code,401)

    async def test_logout_restores_same_history_and_device_is_not_api_auth(self):
        who=await self.guest(self.a); await self.a.get('/api/state')
        port=int(self.manager.entries[who.workspace_id]['url'].rsplit(':',1)[1]);self.histories[port]=['private-a']
        old_session=self.a.cookies.get(GUEST_COOKIE)
        await self.a.post('/login/logout')
        self.assertIsNone(self.app.state.identities.guest(old_session))
        self.assertEqual((await self.a.get('/api/runs')).status_code,401)
        restored=await self.a.post('/login/guest')
        self.assertTrue(restored.json()['restored']); self.assertEqual(self.app.state.identities.guest(self.a.cookies.get(GUEST_COOKIE)).workspace_id,who.workspace_id)
        self.assertEqual((await self.a.get('/api/runs')).json()['runs'],['private-a'])

    async def test_form_and_basic_auth_share_one_failure_limit(self):
        for _ in range(5):
            self.assertEqual((await self.a.post('/login/session',json={'username':'wrong','password':'wrong'})).status_code,401)
        auth='Basic '+base64.b64encode(b'wrong:wrong').decode()
        for _ in range(5): self.assertEqual((await self.a.get('/api/state',headers={'Authorization':auth})).status_code,401)
        self.assertEqual((await self.a.post('/login/session',json={'username':'maint','password':'not-a-real-password'})).status_code,429)

    async def test_one_load_post_during_disconnect_duplicate_and_refresh(self):
        await self.guest(self.a); self.gate=asyncio.Event()
        headers={'Idempotency-Key':'request-native-001'}
        first=asyncio.create_task(self.a.post('/api/simulators/select',json={'engine_id':'mujoco'},headers=headers))
        for _ in range(50):
            if any(r.method=='POST' for r in self.requests): break
            await asyncio.sleep(.001)
        state=(await self.a.get('/api/state')).json()
        self.assertTrue(state['backend_switching']); self.assertEqual(state['load_operation']['status'],'running')
        self.assertNotIn('percent',state['load_operation'])
        second=asyncio.create_task(self.a.post('/api/simulators/select',json={'engine_id':'mujoco'},headers=headers))
        changed=await self.a.post('/api/simulators/select',json={'engine_id':'genesis'},headers=headers)
        self.assertEqual(changed.status_code,409)
        other=await self.a.post('/api/simulators/select',json={'engine_id':'mujoco'},headers={'Idempotency-Key':'request-other-002'})
        self.assertEqual(other.status_code,409)
        self.gate.set(); await first; await second
        self.assertEqual(sum(r.method=='POST' for r in self.requests),1)
        self.assertEqual((await self.a.get('/api/state')).json()['load_operation']['status'],'succeeded')

    async def test_basic_failures_rate_limit_and_never_grant_guest_admin(self):
        await self.guest(self.a)
        auth='Basic '+base64.b64encode(b'wrong:wrong').decode()
        for _ in range(10): self.assertEqual((await self.a.get('/api/maintenance',headers={'Authorization':auth})).status_code,403)
        self.assertEqual((await self.a.get('/api/maintenance',headers={'Authorization':auth})).status_code,429)

    async def test_wait_cancel_uses_same_private_upstream_while_select_remains_inflight(self):
        who=await self.guest(self.a)
        self.gate=asyncio.Event()
        task=asyncio.create_task(self.a.post('/api/simulators/select',json={'engine_id':'omnigibson'},
                                           headers={'Idempotency-Key':'native-cancel-001'}))
        try:
            for _ in range(100):
                if any(r.url.path=='/api/simulators/select' for r in self.requests): break
                await asyncio.sleep(.001)
            self.assertFalse(task.done())
            self.native_state={'ready':True,'paused':True,'backend':{'engine_id':'mujoco'},
                               'backend_switching':False,'load_operation':None,
                               'resource_wait':{'status':'waiting','request_id':'native-cancel-001'}}
            state=(await self.a.get('/api/state')).json()
            self.assertIsNone(state['load_operation']);self.assertFalse(state['backend_switching'])
            self.assertEqual(state['resource_wait']['request_id'],'native-cancel-001')
            denied=await self.a.post('/api/simulators/cancel-wait',json={'request_id':'native-cancel-001'},
                                     headers={'Origin':'https://invalid.test'})
            self.assertEqual(denied.status_code,403)
            accepted=await asyncio.wait_for(self.a.post('/api/simulators/cancel-wait',
                                              json={'request_id':'native-cancel-001'}),2)
            self.assertEqual(accepted.status_code,200)
            self.assertTrue(accepted.json()['cancel_requested'])
            self.assertFalse(task.done())
            requests=[r for r in self.requests if r.url.path=='/api/simulators/cancel-wait']
            self.assertEqual(len(requests),1)
            self.assertEqual(str(requests[0].url).split('/api/')[0],self.manager.entries[who.workspace_id]['url'])
            self.assertEqual(sum(r.url.path=='/api/simulators/select' for r in self.requests),1)
        finally:
            self.gate.set();await task

    async def test_resource_wait_is_not_replaced_by_gateway_fake_loading(self):
        await self.guest(self.a); self.gate=asyncio.Event()
        request_id='resource-wait-001'
        first=asyncio.create_task(self.a.post('/api/simulators/select',json={'engine_id':'omnigibson'},
                                 headers={'Idempotency-Key':request_id}))
        try:
            for _ in range(50):
                if any(r.method=='POST' for r in self.requests):break
                await asyncio.sleep(.001)
            self.native_state={'ready':True,'paused':True,'backend':{'engine_id':'mujoco'},
                'backend_switching':False,'load_operation':None,
                'resource_wait':{'status':'waiting','request_id':request_id,'reason':'内存承诺预算不足'}}
            state=(await self.a.get('/api/state')).json()
            self.assertFalse(state['backend_switching']);self.assertIsNone(state['load_operation'])
            self.assertEqual(state['resource_wait']['reason'],'内存承诺预算不足')
            other=await self.a.post('/api/simulators/select',json={'engine_id':'isaacsim'},
                                   headers={'Idempotency-Key':'resource-wait-002'})
            self.assertEqual(other.status_code,409)
            self.assertEqual(sum(r.method=='POST' for r in self.requests),1)
        finally:
            self.gate.set();await first

    async def test_native_terminal_state_recovers_lost_response_and_allows_next_load(self):
        who=await self.guest(self.a); self.drop_load_response=True
        for terminal in ('succeeded','failed'):
            request_id='lost-response-'+terminal
            response=await self.a.post('/api/simulators/select',json={'engine_id':'mujoco'},headers={'Idempotency-Key':request_id})
            self.assertEqual(response.status_code,504)
            operation=self.app.state.operations[who.workspace_id]['tracker'].snapshot()
            self.native_state={'ready':True,'paused':True,'backend_switching':False,
                'backend':{'engine_id':'mujoco'},'session_id':'same-or-new-session',
                'load_operation':{**operation,'status':terminal,'error':'native failure' if terminal=='failed' else None}}
            state=(await self.a.get('/api/state')).json()
            self.assertEqual(state['load_operation']['status'],terminal)
            self.assertEqual(self.app.state.operations[who.workspace_id]['tracker'].snapshot()['status'],terminal)
        self.drop_load_response=False
        response=await self.a.post('/api/simulators/select',json={'engine_id':'mujoco'},headers={'Idempotency-Key':'next-load-0001'})
        self.assertEqual(response.status_code,200)
        self.assertEqual(sum(r.method=='POST' for r in self.requests),3)

    async def test_http_deadline_does_not_invent_native_failure(self):
        who=await self.guest(self.a);self.load_status=504
        response=await self.a.post('/api/simulators/select',json={'engine_id':'mujoco'},headers={'Idempotency-Key':'deadline-0001'})
        self.assertEqual(response.status_code,504)
        self.assertEqual(self.app.state.operations[who.workspace_id]['tracker'].snapshot()['status'],'running')
        response=await self.a.post('/api/simulators/select',json={'engine_id':'mujoco'},headers={'Idempotency-Key':'deadline-0002'})
        self.assertEqual(response.status_code,409)
        self.assertEqual(sum(r.method=='POST' for r in self.requests),1)

    async def test_an_open_stream_stops_delivering_bytes_after_identity_expiry(self):
        await self.guest(self.a)
        response=await self.a.get('/api/stream')
        self.assertEqual(response.content,b'authorized-frame')
        self.assertEqual(sum(self.app.state.presence.connections.values()),0)

    async def raw_stream_fixture(self, chunks, content_type, before_chunk=None):
        records = {'requests': [], 'reads': 0, 'closed': 0}
        class RawStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                for index, chunk in enumerate(chunks):
                    if before_chunk:
                        await before_chunk(index)
                    records['reads'] += 1
                    yield chunk
            async def aclose(self):
                records['closed'] += 1
        async def upstream(request):
            records['requests'].append(request)
            return httpx.Response(200, headers={'Content-Type': content_type,
                'X-Accel-Buffering': 'no'}, stream=RawStream())
        self.app = create_app(self.settings, directory=Path(self.tmp.name), manager=self.manager,
            transport=httpx.MockTransport(upstream), monitor=FakeMonitor())
        client = self.client()
        who = await self.guest(client)
        return client, who, records

    async def direct_stream_response(self, client, who, query=b''):
        from fastapi import Request
        async def receive():
            return {'type': 'http.request', 'body': b'', 'more_body': False}
        scope = {'type': 'http', 'method': 'GET', 'scheme': 'https',
            'path': '/api/stream', 'raw_path': b'/api/stream', 'query_string': query,
            'headers': [(b'host', b'tieract.test'),
                (b'cookie', f'{GUEST_COOKIE}={client.cookies.get(GUEST_COOKIE)}'.encode())]}
        request = Request(scope, receive=receive)
        request.state.identity = who
        endpoint = next(route.endpoint for route in self.app.routes
                        if getattr(route, 'path', None) == '/{path:path}')
        return await endpoint('api/stream', request)

    async def test_public_stream_preserves_all_frames_and_query_parameters(self):
        prefix = b'--frame\r\nContent-Type: image/jpeg\r\n\r\n'
        wire = b''.join(prefix + f'JPEG-{index:02d}'.encode() + b'\r\n'
                        for index in range(30)) + prefix
        client, who, records = await self.raw_stream_fixture(
            [wire], 'multipart/x-mixed-replace; boundary=frame')
        queries = ['', '?fps=30&session=normal', '?fps=3&max_kbps=512',
                   '?fps=1&max_kbps=128', '?fps=NaN&max_kbps=bad',
                   '?fps=30&session=a%2Bb&tag=a&tag=b']
        for query in queries:
            with self.subTest(query=query):
                response = await client.get('/api/stream' + query)
                self.assertEqual(response.content, wire, 'gateway must not drop or reframe backend frames')
                self.assertEqual(response.content.count(b'JPEG-'), 30)
                self.assertEqual(records['requests'][-1].url.query, query.lstrip('?').encode())
                self.assertEqual(response.headers['content-type'], 'multipart/x-mixed-replace; boundary=frame')
                self.assertEqual(response.headers['x-accel-buffering'], 'no')
                self.assertNotIn('cookie', records['requests'][-1].headers)
                self.assertEqual(sum(self.app.state.presence.connections.values()), 0)
        self.assertEqual(records['closed'], len(queries))
        self.assertEqual(len(records['requests']), len(queries), 'stream requests are not retried')

    async def test_unknown_boundaries_headers_binary_payload_and_tail_pass_unchanged(self):
        boundary = b'custom_boundary_42'
        wire = (b'preamble\r\n--' + boundary + b'\r\nContent-Type: image/jpeg\r\n'
                b'Content-Length: 7\r\nX-Frame: 1\r\n\r\n\xff\xd8jpeg\xd9\r\n--' + boundary + b'--\r\ntail')
        chunks = [wire[index:index+7] for index in range(0, len(wire), 7)]
        content_type = 'multipart/x-mixed-replace; boundary="custom_boundary_42"'
        client, who, records = await self.raw_stream_fixture(chunks, content_type)
        response = await client.get('/api/stream?fps=30')
        self.assertEqual(response.content, wire)
        self.assertEqual(response.headers['content-type'], content_type)
        self.assertEqual(records['reads'], len(chunks))
        self.assertEqual(records['closed'], 1)

    async def test_paused_first_frame_and_next_headers_are_forwarded_immediately(self):
        prefix = b'--frame\r\nContent-Type: image/jpeg\r\n\r\n'
        image = b'unchanged-paused-jpeg'
        client, who, records = await self.raw_stream_fixture(
            [prefix, image+b'\r\n'+prefix], 'multipart/x-mixed-replace; boundary=frame')
        response = await self.direct_stream_response(client, who, b'fps=1&max_kbps=128')
        iterator = response.body_iterator
        try:
            self.assertEqual(await anext(iterator), prefix)
            self.assertEqual(records['reads'], 1, 'headers need no next frame to flush')
            self.assertEqual(await anext(iterator), image+b'\r\n'+prefix)
            self.assertEqual(records['reads'], 2)
            with self.assertRaises(StopAsyncIteration):
                await anext(iterator)
        finally:
            await iterator.aclose()
        self.assertEqual(records['closed'], 1)
        self.assertEqual(sum(self.app.state.presence.connections.values()), 0)

    async def test_slow_consumer_reads_no_extra_frames_and_close_releases_upstream(self):
        client, who, records = await self.raw_stream_fixture(
            [b'first', b'second', b'third'], 'multipart/x-mixed-replace; boundary=unknown')
        response = await self.direct_stream_response(client, who)
        iterator = response.body_iterator
        try:
            self.assertEqual(await anext(iterator), b'first')
            for _ in range(20):
                await asyncio.sleep(0)
            self.assertEqual(records['reads'], 1, 'no background drain or growing queue')
            self.assertEqual(sum(self.app.state.presence.connections.values()), 1)
        finally:
            await iterator.aclose()
        self.assertEqual(records['closed'], 1)
        self.assertEqual(sum(self.app.state.presence.connections.values()), 0)

    async def test_cancel_pending_upstream_read_closes_stream_and_presence(self):
        entered = asyncio.Event()
        async def pause(index):
            if index == 1:
                entered.set()
                await asyncio.Event().wait()
        client, who, records = await self.raw_stream_fixture(
            [b'first', b'never'], 'multipart/x-mixed-replace; boundary=frame', pause)
        response = await self.direct_stream_response(client, who)
        iterator = response.body_iterator
        self.assertEqual(await anext(iterator), b'first')
        pending = asyncio.create_task(anext(iterator))
        await asyncio.wait_for(entered.wait(), 1)
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        await iterator.aclose()
        self.assertEqual(records['reads'], 1)
        self.assertEqual(records['closed'], 1)
        self.assertEqual(sum(self.app.state.presence.connections.values()), 0)

    async def test_backend_paces_slow_profile_once_and_gateway_preserves_every_chunk(self):
        from threading import Lock
        from types import SimpleNamespace
        from server.video_delivery import stream_frames
        now = [0.]
        async def sleep(seconds):
            now[0] += seconds
        class Connection:
            async def is_disconnected(self): return False
        worker = SimpleNamespace(lock=Lock(), frame=1, jpeg=b'x'*58000, failure=None)
        backend = stream_frames(Connection(), worker, fps=3, max_kbps=512,
                                clock=lambda: now[0], sleep=sleep)
        chunks = [await anext(backend)]
        try:
            for frame in range(1, 5):
                worker.frame = frame
                chunks.append(await anext(backend))
        finally:
            await backend.aclose()
        self.assertAlmostEqual(now[0], 3*len(chunks[1])*8/512000)
        client, who, records = await self.raw_stream_fixture(
            chunks, 'multipart/x-mixed-replace; boundary=frame')
        response = await client.get('/api/stream?fps=3&max_kbps=512')
        self.assertEqual(response.content, b''.join(chunks))
        self.assertEqual(response.content.count(b'x'*58000), 4)
        self.assertEqual(records['reads'], len(chunks))
        self.assertEqual(records['requests'][0].url.query, b'fps=3&max_kbps=512')

    async def test_multipart_identity_expiry_still_stops_bytes_and_closes_upstream(self):
        async def expire(index):
            if index == 1:
                self.app.state.identities.clock = lambda: self.settings.expires_at.timestamp()+1
        client, who, records = await self.raw_stream_fixture(
            [b'authorized-frame', b'private-after-expiry'],
            'multipart/x-mixed-replace; boundary=unknown', expire)
        response = await client.get('/api/stream?fps=30')
        self.assertEqual(response.content, b'authorized-frame')
        self.assertEqual(records['closed'], 1)
        self.assertEqual(sum(self.app.state.presence.connections.values()), 0)

    async def test_idle_stop_blocks_new_http_tasks_and_retry_without_forwarding_or_replay(self):
        stop_entered=asyncio.Event();stop_release=asyncio.Event();calls=[];forwarded=[];now=[0.]
        class Runtime:
            async def call(self,op,wid=None):
                calls.append(op)
                if op=='probe':return {'available':True}
                if op=='inspect':return {'id':wid,'running':True,'backend_url':'http://127.0.0.1:19001'}
                if op=='stop':
                    stop_entered.set();await stop_release.wait()
                    return {'running':False}
                raise AssertionError('No concurrent boot may occur while stop awaits')
        async def upstream(req):
            forwarded.append(req)
            return httpx.Response(200,json={'ready':True,'paused':True})
        manager=WorkspaceManager(Runtime(),clock=lambda:now[0])
        await manager.client.aclose()
        manager.client=httpx.AsyncClient(transport=httpx.MockTransport(upstream),trust_env=False)
        self.addAsyncCleanup(manager.close)
        self.app=create_app(self.settings,directory=Path(self.tmp.name),manager=manager,
            transport=httpx.MockTransport(upstream),monitor=FakeMonitor())
        client=self.client();who=await self.guest(client)
        entry=manager.entry(who.workspace_id);entry.update(url='http://127.0.0.1:19001',status='ready')
        now[0]=1801
        maintenance=asyncio.create_task(manager.maintain_once())
        try:
            await asyncio.wait_for(stop_entered.wait(),1)
            self.assertEqual(entry['status'],'stopping');self.assertIsNone(entry['url'])
            state=(await client.get('/api/state')).json()
            self.assertFalse(state['ready']);self.assertTrue(state['backend_switching'])
            self.assertEqual(state['workspace']['status'],'stopping')
            for path,body in (('/api/command',{'action':'step'}),('/api/agent/start',{}),
                              ('/api/simulators/select',{'engine_id':'mujoco'}),
                              ('/api/harnesspai/start',{}),
                              ('/api/session/retry',{})):
                response=await client.post(path,json=body)
                self.assertEqual(response.status_code,503,path)
                self.assertFalse(response.json()['executed'])
                self.assertIn('本次请求未执行',response.json()['detail'])
            self.assertEqual(calls,['probe','inspect','stop']);self.assertIsNone(entry['task'])
            self.assertEqual(len(forwarded),1);self.assertEqual(forwarded[0].method,'GET')
            self.assertEqual(self.app.state.operations,{})
        finally:
            stop_release.set();await maintenance
        self.assertEqual(entry['status'],'idle')
        await asyncio.sleep(0)
        self.assertEqual(calls,['probe','inspect','stop']);self.assertEqual(len(forwarded),1)

    async def test_capacity_queue_is_not_loading_and_rejected_actions_are_not_replayed(self):
        capacity_seen=asyncio.Event();slot_available=asyncio.Event()
        backend_entered=asyncio.Event();backend_ready=asyncio.Event()
        now=[100.];calls=[];upstream_calls=[];real_sleep=asyncio.sleep
        class Runtime:
            running=False
            async def call(self,op,wid=None):
                calls.append(op)
                if op=='inspect':return {'id':wid,'running':self.running,'backend_url':'http://127.0.0.1:19001' if self.running else None}
                if op=='create':
                    if calls.count('create')==1:
                        capacity_seen.set()
                        raise RuntimeCapacity('工作区运行容量已满，等待空闲资源。')
                    self.running=True
                    return {'id':wid,'running':True,'backend_created':True,'backend_url':'http://127.0.0.1:19001'}
                raise AssertionError('No stop or extra operation authorized')
        async def sleep(delay):
            if delay==5:await slot_available.wait()
            else:await real_sleep(delay)
        async def upstream(req):
            upstream_calls.append((req.method,req.url.path))
            if req.method=='GET':
                backend_entered.set();await backend_ready.wait()
            return httpx.Response(200,json={'ready':True,'paused':True,'backend':{'engine_id':'mujoco'}})
        manager=WorkspaceManager(Runtime(),clock=lambda:now[0]);self.addAsyncCleanup(manager.close)
        await manager.client.aclose()
        manager.client=httpx.AsyncClient(transport=httpx.MockTransport(upstream),trust_env=False)
        self.app=create_app(self.settings,directory=Path(self.tmp.name),manager=manager,
            transport=httpx.MockTransport(upstream),monitor=FakeMonitor())
        client=self.client();who=await self.guest(client)
        with patch('server.workspace_runtime.asyncio.sleep',side_effect=sleep):
            await client.get('/api/state')
            await asyncio.wait_for(capacity_seen.wait(),1)
            now[0]=160.
            for _ in range(2):
                state=(await client.get('/api/state')).json()
                self.assertFalse(state['ready']);self.assertFalse(state['backend_switching'])
                self.assertIsNone(state['load_operation'])
                self.assertEqual(state['workspace']['queue']['elapsed_s'],60.)
                self.assertIn('容量已满',state['workspace']['queue']['reason'])
            self.assertIsNone(manager.snapshot()['workspaces'][0]['load_operation'])
            self.assertEqual(manager.snapshot()['workspaces'][0]['queue']['position'],1)
            for path,body in (('/api/command',{'action':'step'}),
                              ('/api/simulators/select',{'engine_id':'omnigibson'})):
                response=await client.post(path,json=body)
                self.assertEqual(response.status_code,503)
                self.assertIs(response.json()['executed'],False)
            self.assertEqual(calls.count('create'),1);self.assertEqual(upstream_calls,[])
            self.assertEqual(self.app.state.operations,{})
            slot_available.set();await asyncio.wait_for(backend_entered.wait(),1)
            state=(await client.get('/api/state')).json()
            self.assertTrue(state['backend_switching']);self.assertIsNone(state['workspace']['queue'])
            self.assertEqual(state['load_operation']['started_at'],160.)
            self.assertEqual(state['load_operation']['elapsed_s'],0.)
            self.assertEqual(state['load_operation']['stage'],'runtime')
            now[0]=166.;backend_ready.set()
            await asyncio.wait_for(manager.entry(who.workspace_id)['task'],1)
        value=manager.public_state(who.workspace_id)
        self.assertEqual(value['status'],'ready');self.assertEqual(value['load_operation']['elapsed_s'],6.)
        self.assertEqual([method for method,path in upstream_calls].count('POST'),1)
        self.assertEqual(upstream_calls[1],('POST','/api/command'))  # new-instance pause only
        self.assertEqual(self.app.state.operations,{})

    async def test_guest_product_paths_have_the_same_write_permissions(self):
        await self.guest(self.a)
        before=len(self.requests)
        cases=(
            ('/api/repair/validate',{'allow_local_code_execution':True}),
            ('/api/repair/apply',{}),
            ('/api/repair/resume',{}),
            ('/api/repair/config',{}),
            ('/api/repair/state',{}),
            ('/api/repair/sources',{}),
            ('/api/harnesspai',{}),
            ('/api/harnesspai/start',{'allow_local_code_execution':True}),
            ('/api/harnesspai/stop',{}),
            ('/api/harnesspai/promote',{'run_id':'fixture'}),
            ('/api/research/methods',{}),
            ('/api/research/promote',{'experiment_id':'e','candidate_id':'c','parent_id':'p'}),
            ('/api/research/methods/fixture/credentials',{'api_key':'secret'}),
            ('/api/agent/config',{}),
            ('/api/agent/model-capabilities',{}),
            ('/api/policy/config',{}),
            ('/api/research/rollback',{}),
            ('/api/lab/vla/config',{}),
            ('/api/lab/methods/capture',{}),
            ('/api/lab/methods/fixture/derive',{}),
            ('/api/lab/policies/fixture/adopt',{}),
        )
        for path,body in cases:
            response=await self.a.post(path,json=body)
            self.assertEqual(response.status_code,200,path)
        forwarded=self.requests[before:]
        self.assertEqual([request.url.path for request in forwarded],[path for path,_ in cases])
        self.assertTrue(all(request.method=='POST' for request in forwarded))

    async def test_guest_connection_probe_uses_own_workspace_and_retains_empty_key(self):
        await self.guest(self.a)
        before=len(self.requests)
        response=await self.a.post('/api/agent/test-connection',json={
            'harness':'workbench','provider':'compatible','model':'local-fixture',
            'base_url':'https://127.0.0.1/v1','api_key':'fixture-key'})
        self.assertEqual(response.status_code,200)
        self.assertEqual(len(self.requests),before+1)
        first=self.requests[-1]
        self.assertEqual(first.url.path,'/api/agent/test-connection')
        self.assertEqual(json.loads(first.content)['api_key'],'fixture-key')
        await self.guest(self.b)
        response=await self.b.post('/api/agent/test-connection',json={'api_key':''})
        self.assertEqual(response.status_code,200)
        self.assertEqual(json.loads(self.requests[-1].content),{'api_key':''})
        self.assertNotEqual(self.requests[-1].url.port,first.url.port)
        self.assertTrue(all(req.url.path=='/api/agent/test-connection' for req in self.requests[before:]))

    async def test_connection_probe_limit_and_size_apply_before_forwarding(self):
        await self.guest(self.a)
        response=await self.a.post('/api/agent/test-connection',content=b'x'*(128*1024+1))
        self.assertEqual(response.status_code,413)
        self.assertEqual(len(self.requests),0)
        for _ in range(11):
            self.assertEqual((await self.a.post('/api/agent/test-connection',json={})).status_code,200)
        self.assertEqual((await self.a.post('/api/agent/test-connection',json={})).status_code,429)
        self.assertEqual(len(self.requests),11)

    async def test_previous_native_state_cannot_confirm_lost_load_and_old_id_is_cached(self):
        who=await self.guest(self.a)
        for request_id in ('completed-0001','completed-0002','completed-0001'):
            response=await self.a.post('/api/simulators/select',json={'engine_id':'mujoco'},headers={'Idempotency-Key':request_id})
            self.assertEqual(response.status_code,200)
        self.assertEqual(sum(r.method=='POST' for r in self.requests),2)
        self.drop_load_response=True
        await self.a.post('/api/simulators/select',json={'engine_id':'mujoco'},headers={'Idempotency-Key':'pending-0003'})
        operation=self.app.state.operations[who.workspace_id]['tracker'].snapshot()
        self.native_state={'ready':True,'paused':True,'backend_switching':False,
            'backend':{'engine_id':'mujoco'},'session_id':'19000',
            'load_operation':{**operation,'id':'completed-0002','started_at':operation['started_at']-10,'status':'succeeded'}}
        state=(await self.a.get('/api/state')).json()
        self.assertEqual(state['load_operation']['status'],'running')
        response=await self.a.post('/api/simulators/select',json={'engine_id':'mujoco'},headers={'Idempotency-Key':'forbidden-0004'})
        self.assertEqual(response.status_code,409)


class WorkspaceLifetimeTests(unittest.TestCase):
    def test_presence_counts_identities_tabs_connections_and_expires(self):
        now=[100.]; presence=Presence(lambda:now[0]); who=Identity('guest','a'*32,'A')
        presence.touch(who,'tab-00001','workspace'); presence.touch(who,'tab-00002','logs')
        presence.connections[who.workspace_id]=3
        value=presence.snapshot(); self.assertEqual((value['visitors'],value['tabs'],value['connections']),(1,2,3))
        now[0]=191
        value=presence.snapshot(); self.assertEqual((value['visitors'],value['tabs'],value['connections']),(0,0,3))

    def test_idle_reclamation_covers_all_controllers_and_recording(self):
        safe={'ready':True,'paused':True}
        self.assertTrue(WorkspaceManager.safe_to_idle(safe))
        for name in ('agent','policy','comparison','research','experiment','benchmark','behavior_benchmark','harnesspai','repair'):
            self.assertFalse(WorkspaceManager.safe_to_idle({**safe,name:{'active':True}}),name)
        for name in ('backend_switching','recording'):
            self.assertFalse(WorkspaceManager.safe_to_idle({**safe,name:True}))
        self.assertFalse(WorkspaceManager.safe_to_idle({**safe,'task':{'status':'settling'}}))
        self.assertFalse(WorkspaceManager.safe_to_idle({'ready':True,'paused':False}))


class WorkspaceQueueExpiryTests(unittest.IsolatedAsyncioTestCase):
    async def test_expired_queued_identity_never_allocates_an_instance(self):
        calls=[]
        class Runtime:
            async def call(self,op,wid=None):
                calls.append(op)
                if op=='inspect':return {'running':False}
                raise AssertionError('Expired workspace must never allocate a container')
        manager=WorkspaceManager(Runtime(),eligible=lambda wid:False)
        try:
            entry=manager.start('a'*32);await entry['task']
            self.assertEqual(calls,['inspect'])
            self.assertEqual(entry['status'],'failed')
            self.assertIn('访问已失效',entry['error'])
            self.assertEqual(manager.queue,[])
        finally:await manager.close()



class WorkspaceStorageFullTests(unittest.IsolatedAsyncioTestCase):
    async def test_storage_full_is_terminal_and_leaves_the_queue(self):
        calls=[]
        class Runtime:
            async def call(self,op,wid=None):
                calls.append(op)
                if op=='inspect':return {'running':False}
                if op=='create':
                    raise RuntimeStorageFull('工作区存储容量已满，已有记录保留。')
                raise AssertionError(op)
        manager=WorkspaceManager(Runtime(),clock=lambda:100.)
        try:
            entry=manager.start('a'*32)
            await entry['task']
            self.assertEqual(entry['status'],'failed')
            self.assertEqual(entry['error'],'工作区存储容量已满，已有记录保留。')
            self.assertIsNone(entry['url'])
            self.assertIsNone(entry['queued_at'])
            self.assertEqual(manager.queue,[])
            state=manager.public_state('a'*32)
            self.assertEqual(state['status'],'failed')
            self.assertIsNone(state['queue'])
            self.assertEqual(calls,['inspect','create'])
        finally:
            await manager.close()



class WorkspaceStoppedCopyTests(unittest.TestCase):
    def test_stopped_instance_uses_locked_workspace_copy(self):
        with self.assertRaises(RuntimeUnavailable) as ctx:
            WorkspaceManager.owned_url('a'*32,{'id':'a'*32,'running':False,'status':'exited','exit_code':143,'oom_killed':False})
        self.assertEqual(str(ctx.exception),'实例已停止，需显式重试。')
        self.assertNotIn('143',str(ctx.exception))
        self.assertNotIn('exited',str(ctx.exception))
        self.assertNotIn('工作区实例未运行',str(ctx.exception))

class WorkspaceIdleStartTests(unittest.IsolatedAsyncioTestCase):
    async def make_manager(self, *, existing=False, created=True, pause_error=False, active=False,
                           create_exit=None, create_created=False, stop_error=None):
        self.calls=[];self.requests=[];self.now=[100.]
        self.pause_entered=asyncio.Event();self.pause_release=asyncio.Event()
        self.pause_release.set();self.paused=False
        owner=self
        class Runtime:
            async def call(self,op,wid=None):
                owner.calls.append(op)
                if op=='probe':return {'available':True}
                if op=='stop':
                    if stop_error:raise RuntimeUnavailable(stop_error)
                    return {'running':False}
                result={'id':wid,'running':True,'backend_url':'http://127.0.0.1:19001'}
                if op=='inspect':return result if existing or create_exit is None and 'create' in owner.calls else {'id':wid,'running':False}
                if op=='create':return {**result,**({'backend_created':created} if created is not None else {}),
                    **({'running':False,'status':'created','exit_code':0} if create_created else {}),
                    **({'running':False,'status':'exited','exit_code':create_exit,'oom_killed':create_exit==137} if create_exit is not None else {})}
                raise AssertionError(op)
        async def upstream(request):
            self.requests.append(request)
            if request.method=='POST':
                self.pause_entered.set();await self.pause_release.wait()
                if pause_error:raise httpx.ReadError('pause acknowledgement lost',request=request)
                self.assertEqual(json.loads(request.content),{'action':'pause','value':True})
                self.paused=True
                return httpx.Response(200,json={'ok':True})
            return httpx.Response(200,json={'ready':True,'paused':self.paused,'agent':{'active':active}})
        manager=WorkspaceManager(Runtime(),clock=lambda:self.now[0])
        await manager.client.aclose()
        manager.client=httpx.AsyncClient(transport=httpx.MockTransport(upstream),trust_env=False)
        self.addAsyncCleanup(manager.close)
        return manager

    async def test_new_backend_is_paused_before_ready_and_default_idle_can_reclaim(self):
        manager=await self.make_manager();self.pause_release.clear()
        entry=manager.start('a'*32)
        await asyncio.wait_for(self.pause_entered.wait(),1)
        self.assertIsNone(entry['url']);self.assertEqual(entry['status'],'starting')
        self.pause_release.set();await entry['task']
        self.assertEqual(entry['status'],'ready');self.assertTrue(entry['last_state']['paused'])
        self.now[0]+=manager.idle_s+1
        await manager.maintain_once()
        self.assertEqual(entry['status'],'idle')
        self.assertEqual(self.calls.count('stop'),1)
        self.assertEqual(sum(req.method=='POST' for req in self.requests),1)

    async def test_adopt_live_backend_or_repair_proxy_does_not_pause_running_work(self):
        for existing in (True,False):
            with self.subTest(existing=existing):
                manager=await self.make_manager(existing=existing,created=False,active=True)
                entry=manager.start('a'*32);await entry['task']
                self.assertEqual(entry['status'],'ready');self.assertFalse(entry['last_state']['paused'])
                self.assertFalse(any(req.method=='POST' for req in self.requests))
                self.now[0]+=manager.idle_s+1;await manager.maintain_once()
                self.assertNotIn('stop',self.calls)
                await manager.close()

    async def test_gateway_repairs_exited_proxy_without_restarting_live_app(self):
        calls=[]
        class Runtime:
            async def call(self,op,wid=None):
                calls.append(op)
                if op=='inspect':
                    return {'id':wid,'running':False,'app_running':True,'proxy_running':False}
                if op=='create':
                    return {'id':wid,'running':True,'app_running':True,'proxy_running':True,
                            'backend_created':False,'backend_url':'http://127.0.0.1:19001'}
                raise AssertionError(op)
        manager=WorkspaceManager(Runtime())
        entry=manager.entry('a'*32)
        entry.update(status='ready',url='http://127.0.0.1:19000')
        try:
            self.assertEqual(await manager.endpoint('a'*32),'http://127.0.0.1:19001')
            self.assertEqual(calls,['inspect','create'])
            self.assertEqual(entry['status'],'ready')
        finally:
            await manager.close()

    async def test_gateway_does_not_recreate_stopped_app_without_explicit_retry(self):
        calls=[]
        class Runtime:
            async def call(self,op,wid=None):
                calls.append(op)
                if op=='inspect':
                    return {'id':wid,'running':False,'app_running':False,'proxy_running':True}
                raise AssertionError(op)
        manager=WorkspaceManager(Runtime())
        entry=manager.entry('a'*32)
        entry.update(status='ready',url='http://127.0.0.1:19000')
        try:
            with self.assertRaisesRegex(RuntimeUnavailable,'实例已停止'):
                await manager.endpoint('a'*32)
            self.assertEqual(calls,['inspect'])
        finally:
            await manager.close()

    async def test_unacknowledged_initial_pause_is_not_repeated_or_marked_ready(self):
        manager=await self.make_manager(pause_error=True)
        entry=manager.start('a'*32);await entry['task']
        self.assertEqual(entry['status'],'failed');self.assertIsNone(entry['url'])
        self.assertIn('pause acknowledgement lost',entry['error'])
        self.assertEqual(sum(req.method=='POST' for req in self.requests),1)

    async def test_missing_creation_evidence_or_active_new_task_never_gets_paused(self):
        for kwargs,message in (({'created':None},'后端创建状态'),({'active':True},'活动任务')):
            with self.subTest(kwargs=kwargs):
                manager=await self.make_manager(**kwargs)
                entry=manager.start('a'*32);await entry['task']
                self.assertEqual(entry['status'],'failed');self.assertIsNone(entry['url'])
                self.assertIn(message,entry['error'])
                self.assertFalse(any(req.method=='POST' for req in self.requests))
                await manager.close()

    async def test_touch_while_idle_state_get_waits_prevents_stopping_even_same_clock(self):
        manager=await self.make_manager(existing=True)
        entry=manager.start('a'*32);await entry['task']
        waiting=asyncio.Event();release=asyncio.Event()
        async def delayed_state(request):
            waiting.set();await release.wait()
            return httpx.Response(200,json={'ready':True,'paused':True})
        await manager.client.aclose()
        manager.client=httpx.AsyncClient(transport=httpx.MockTransport(delayed_state),trust_env=False)
        manager.idle_s=0
        maintenance=asyncio.create_task(manager.maintain_once())
        await asyncio.wait_for(waiting.wait(),1)
        # Keep the clock fixed to cover a request within one clock tick. Version
        # changes must invalidate the old idle decision independently of time.
        manager.touch('a'*32)
        release.set();await maintenance
        self.assertEqual(entry['status'],'ready');self.assertNotIn('stop',self.calls)
        await manager.maintain_once()
        self.assertEqual(self.calls.count('stop'),1)

    async def test_create_exited_reports_exit_and_oom_once_until_explicit_retry(self):
        for code in (1,137):
            with self.subTest(exit_code=code):
                manager=await self.make_manager(create_exit=code)
                entry=manager.start('a'*32);await asyncio.wait_for(entry['task'],1)
                self.assertEqual(entry['status'],'failed');self.assertIsNone(entry['url'])
                self.assertIn(f'exit={code}',entry['error']);self.assertIn(f'OOM={code==137}',entry['error'])
                manager.start('a'*32);await asyncio.sleep(0)
                self.assertEqual(self.calls.count('create'),1);self.assertEqual(self.requests,[])
                manager.retry('a'*32);await asyncio.wait_for(entry['task'],1)
                self.assertEqual(self.calls.count('create'),2);self.assertEqual(entry['status'],'failed')
                await manager.close()

    async def test_created_transition_waits_for_running_instead_of_failing(self):
        manager=await self.make_manager(create_created=True)
        entry=manager.start('a'*32);await asyncio.wait_for(entry['task'],2)
        self.assertEqual(entry['status'],'ready')
        self.assertEqual(entry['url'],'http://127.0.0.1:19001')
        self.assertEqual(self.calls.count('create'),1)

    async def test_stop_failure_keeps_cause_and_routing_closed_until_explicit_retry(self):
        reason='native stop failed: '+('x'*400)+' original cause'
        manager=await self.make_manager(existing=True,stop_error=reason);self.paused=True
        entry=manager.start('a'*32);await entry['task'];self.now[0]+=1801
        await manager.maintain_once()
        self.assertEqual(entry['status'],'failed');self.assertIsNone(entry['url'])
        self.assertIn(reason,entry['error'])
        count=len(self.calls);manager.start('a'*32);await asyncio.sleep(0)
        self.assertEqual(len(self.calls),count)
        manager.retry('a'*32);await entry['task']
        self.assertEqual(entry['status'],'ready');self.assertEqual(self.calls.count('stop'),1)


if __name__=='__main__': unittest.main()
