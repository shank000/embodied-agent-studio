"""Actual gateway/manager with two loopback HTTP servers and a controlled root RPC.
No Docker, native backend, robot, GPU, or production socket is contacted.
"""
import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

import httpx

from server.access_gateway import AccessSettings
from server.workspace_auth import GUEST_COOKIE
from server.workspace_gateway import create_app
from server.workspace_runtime import WorkspaceManager, RuntimeUnavailable
from tests.test_workspace_gateway import FakeMonitor


class OwnedRuntime:
    def __init__(self):
        self.url = None
        self.calls = []
        self.running = True
        self.owner = None
        self.failure = None
        self.urls = []
        self.inspect_entered = asyncio.Event()
        self.inspect_release = asyncio.Event(); self.inspect_release.set()
        self.stop_entered = asyncio.Event()
        self.stop_release = asyncio.Event(); self.stop_release.set()

    async def call(self, op, wid=None):
        self.calls.append((op, wid))
        if op == 'probe': return {'available': True}
        if op == 'inspect':
            self.inspect_entered.set()
            await self.inspect_release.wait()
            if self.failure: raise self.failure
            return {'id': self.owner or wid, 'running': self.running,
                    'backend_url': self.urls.pop(0) if self.urls else self.url}
        if op == 'stop':
            self.stop_entered.set(); await self.stop_release.wait()
            self.running = False
            return {'id': wid, 'running': False}
        raise AssertionError('Recovery must not create or mutate containers: '+op)


class EndpointRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.requests = []
        self.drop_post = False
        self.native_operation = None
        self.switch_after_state = False
        self.now = [0.]
        self.runtime = OwnedRuntime()
        self.servers = []
        self.old = await self.http_server('OTHER-WORKSPACE')
        self.new = await self.http_server('OWNED-WORKSPACE')
        self.runtime.url = self.new
        self.manager = WorkspaceManager(self.runtime, clock=lambda: self.now[0])
        self.settings = AccessSettings('maint', 'fixture-password', 'https://tieract.test',
            datetime.now(timezone.utc)+timedelta(hours=1), 'fixture-key')
        self.app = create_app(self.settings, directory=Path(self.tmp.name),
                              manager=self.manager, monitor=FakeMonitor())
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),
            base_url=self.settings.origin, headers={'Origin':self.settings.origin})
        response = await self.client.post('/login/guest')
        self.assertEqual(response.status_code, 200)
        self.wid = self.app.state.identities.guest(self.client.cookies.get(GUEST_COOKIE)).workspace_id
        self.entry = self.manager.entry(self.wid)
        self.entry.update(url=self.old, status='ready', last_state={'old':True})

    async def asyncTearDown(self):
        self.runtime.inspect_release.set(); self.runtime.stop_release.set()
        await self.client.aclose()
        await self.manager.close()
        for server in self.servers: server.close()
        for server in self.servers: await server.wait_closed()

    async def http_server(self, marker, *, port=0):
        async def handler(reader, writer):
            try:
                raw = await reader.readuntil(b'\r\n\r\n')
                lines = raw.decode().split('\r\n')
                method, path, _ = lines[0].split()
                headers = dict(line.split(':',1) for line in lines[1:] if ':' in line)
                length = next((int(v) for k,v in headers.items() if k.lower()=='content-length'),0)
                content = await reader.readexactly(length) if length else b''
                self.requests.append((marker,method,path,content))
                if self.drop_post and method=='POST': return
                if self.switch_after_state and path=='/api/state': self.runtime.url=self.new
                result = {'ready':True,'paused':True,'backend':{'engine_id':'mujoco'},
                          'session_id':marker,'owner':marker,'ok':True}
                if self.native_operation is not None: result['load_operation']=self.native_operation
                payload = json.dumps(result).encode()
                writer.write(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: '+str(len(payload)).encode()+b'\r\n\r\n'+payload)
                await writer.drain()
            except (ConnectionError, asyncio.IncompleteReadError): pass
            finally:
                writer.close(); await writer.wait_closed()
        server=await asyncio.start_server(handler,'127.0.0.1',port)
        self.servers.append(server)
        return 'http://127.0.0.1:'+str(server.sockets[0].getsockname()[1])

    async def test_lost_load_is_not_confirmed_by_recreated_endpoint_same_engine(self):
        self.runtime.url=self.old; self.drop_post=True
        response=await self.client.post('/api/simulators/select',json={'engine_id':'mujoco'},headers={'Idempotency-Key':'load-endpoint-change'})
        self.assertEqual(response.status_code,504)
        self.runtime.url=self.new
        response=await self.client.get('/api/state')
        self.assertEqual(response.status_code,200)
        operation=response.json()['load_operation']
        self.assertEqual(operation['status'],'failed')
        self.assertIn('未能确认',operation['error'])
        self.assertEqual(sum(r[1]=='POST' for r in self.requests),1)

    async def test_same_port_recreation_does_not_confirm_lost_load(self):
        self.runtime.url=self.old; self.drop_post=True
        response=await self.client.post('/api/simulators/select',json={'engine_id':'mujoco'},
            headers={'Idempotency-Key':'same-port-recreate'})
        self.assertEqual(response.status_code,504)
        old_port=int(self.old.rsplit(':',1)[1])
        self.servers[0].close(); await self.servers[0].wait_closed()
        replacement=await self.http_server('NEW-INSTANCE-SAME-PORT',port=old_port)
        self.assertEqual(replacement,self.old)
        state=(await self.client.get('/api/state')).json()
        self.assertEqual(state['session_id'],'NEW-INSTANCE-SAME-PORT')
        self.assertEqual(state['load_operation']['status'],'failed')
        self.assertIn('未能确认',state['load_operation']['error'])
        self.assertEqual(sum(r[1]=='POST' for r in self.requests),1)
        # An uncertain old result releases the lock; a fresh successful response remains success.
        self.drop_post=False
        response=await self.client.post('/api/simulators/select',json={'engine_id':'mujoco'},
            headers={'Idempotency-Key':'same-port-next-load'})
        self.assertEqual(response.status_code,200)
        self.assertEqual(self.app.state.operations[self.wid]['tracker'].snapshot()['status'],'succeeded')
        self.assertEqual(sum(r[1]=='POST' for r in self.requests),2)

    async def test_matching_native_receipt_confirms_load_after_proxy_change(self):
        self.runtime.url=self.old; self.drop_post=True
        response=await self.client.post('/api/simulators/select',json={'engine_id':'mujoco'},headers={'Idempotency-Key':'load-receipt-change'})
        self.assertEqual(response.status_code,504)
        self.runtime.url=self.new
        self.native_operation={'id':'load-receipt-change','status':'succeeded','started_at':0}
        response=await self.client.get('/api/state')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['load_operation']['status'],'succeeded')
        self.assertEqual(sum(r[1]=='POST' for r in self.requests),1)

    def inspections(self):
        return sum(op=='inspect' for op,_ in self.runtime.calls)

    async def test_reused_old_port_returning_200_never_receives_guest_read(self):
        response=await self.client.get('/api/state')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['owner'],'OWNED-WORKSPACE')
        self.assertEqual([row[:3] for row in self.requests],[
            ('OWNED-WORKSPACE', 'GET', '/api/state'),
            ('OWNED-WORKSPACE', 'GET', '/api/state'),
        ])
        self.assertEqual(self.entry['url'],self.new)
        self.assertEqual(self.entry['last_state']['owner'], 'OWNED-WORKSPACE')
        # One inspection on each side of the readiness request, then a fresh one.
        await self.client.get('/api/runs')
        self.assertEqual(self.inspections(),3)

    async def test_closed_stale_port_recovers_without_browser_login_or_create(self):
        self.servers[0].close(); await self.servers[0].wait_closed()
        response=await self.client.get('/api/state')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['owner'],'OWNED-WORKSPACE')
        self.assertEqual(self.inspections(),2)
        self.assertNotIn('create',[op for op,_ in self.runtime.calls])

    async def test_state_connect_failure_reinspects_and_recovers_once(self):
        self.servers[0].close(); await self.servers[0].wait_closed()
        self.runtime.urls=[self.old,self.new]
        response=await self.client.get('/api/state')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(self.inspections(),3)
        self.assertEqual([row[:3] for row in self.requests],[
            ('OWNED-WORKSPACE', 'GET', '/api/state'),
            ('OWNED-WORKSPACE', 'GET', '/api/state'),
        ])
        self.entry['url'] = self.old
        self.runtime.urls=[self.old,self.old,self.new]
        response=await self.client.get('/api/state')
        self.assertEqual(response.status_code,502)
        self.assertEqual(self.inspections(),5)
        self.assertEqual(self.runtime.urls,[self.new])

    async def test_posts_target_current_owned_port_and_never_replay_after_loss(self):
        self.drop_post=True
        for path,body in (('/api/command',{'action':'step'}),
                          ('/api/agent/start',{}),('/api/simulators/cancel-wait',{'request_id':'owned-job'})):
            before=len(self.requests)
            response=await self.client.post(path,json=body)
            self.assertEqual(response.status_code,502,path)
            sent = [row[:3] for row in self.requests[before:]]
            expected = [('OWNED-WORKSPACE', 'POST', path)]
            if path == '/api/command':
                expected.insert(0, ('OWNED-WORKSPACE', 'GET', '/api/state'))
            self.assertEqual(sent, expected, path)
        self.assertEqual(self.inspections(),4)

    async def test_load_rechecks_after_before_state_and_posts_once(self):
        self.runtime.url=self.old; self.switch_after_state=True; self.drop_post=True
        response=await self.client.post('/api/simulators/select',json={'engine_id':'mujoco'},
                                        headers={'Idempotency-Key':'load-owned-001'})
        self.assertEqual(response.status_code,504,response.text)
        self.assertEqual([row[:3] for row in self.requests],[
            ('OTHER-WORKSPACE', 'GET', '/api/state'),
            ('OWNED-WORKSPACE', 'GET', '/api/state'),
            ('OWNED-WORKSPACE', 'POST', '/api/simulators/select'),
        ])
        # The controlled RPC initially owned the first port, then moved it.
        # A before snapshot from a different endpoint must not reconcile success.
        tracker=self.app.state.operations[self.wid]['tracker']
        self.assertIsNone(tracker._before)
        self.assertEqual(tracker.snapshot()['status'],'running')
        repeated=await self.client.post('/api/simulators/select',json={'engine_id':'mujoco'},
                                        headers={'Idempotency-Key':'load-owned-001'})
        self.assertEqual(repeated.status_code,504)
        self.assertEqual(sum(row[1]=='POST' for row in self.requests),1)

    async def test_inspection_failure_mismatch_and_invalid_url_fail_closed(self):
        for mode in ('rpc-failed','wrong-owner','bad-url','not-running'):
            with self.subTest(mode=mode):
                self.runtime.failure=RuntimeUnavailable('root inspection unavailable') if mode=='rpc-failed' else None
                self.runtime.owner='b'*32 if mode=='wrong-owner' else None
                self.runtime.url='http://public.invalid:80' if mode=='bad-url' else self.new
                self.runtime.running=mode!='not-running'
                response=await self.client.post('/api/command',json={'action':'step'})
                self.assertEqual(response.status_code,503,response.text)
                self.assertIs(response.json()['executed'],False)
                self.assertEqual(self.requests,[])
        self.assertEqual(self.entry['status'],'failed')
        self.assertIsNone(self.entry['url'])

    async def test_transient_inspect_failure_next_request_recovers_without_restart(self):
        self.runtime.failure=RuntimeUnavailable('temporary root RPC loss')
        response=await self.client.get('/api/state')
        self.assertEqual(response.status_code,503)
        self.runtime.failure=None
        response=await self.client.get('/api/state')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(self.inspections(),3)

    async def test_inflight_singleflight_and_cancelled_waiter_do_not_cancel_peer(self):
        self.runtime.inspect_release.clear()
        first=asyncio.create_task(self.manager.endpoint(self.wid))
        await self.runtime.inspect_entered.wait()
        peers=[asyncio.create_task(self.manager.endpoint(self.wid)) for _ in range(8)]
        await asyncio.sleep(0)
        first.cancel()
        with self.assertRaises(asyncio.CancelledError): await first
        self.assertEqual(self.inspections(),1)
        self.runtime.inspect_release.set()
        self.assertEqual(await asyncio.gather(*peers),[self.new]*8)
        await self.manager.endpoint(self.wid)
        self.assertEqual(self.inspections(),3)
        self.assertEqual([row[:3] for row in self.requests],[
            ('OWNED-WORKSPACE', 'GET', '/api/state'),
        ])

    async def test_cancelled_http_waiter_releases_presence_and_shared_check_survives(self):
        self.runtime.inspect_release.clear()
        request=asyncio.create_task(self.client.get('/api/state'))
        await self.runtime.inspect_entered.wait()
        peer=asyncio.create_task(self.manager.endpoint(self.wid))
        await asyncio.sleep(0)
        request.cancel()
        with self.assertRaises(asyncio.CancelledError): await request
        self.assertEqual(self.app.state.presence.connections[self.wid],0)
        self.runtime.inspect_release.set()
        self.assertEqual(await peer,self.new)
        self.assertEqual(self.inspections(),2)
        self.assertEqual([row[:3] for row in self.requests],[
            ('OWNED-WORKSPACE', 'GET', '/api/state'),
        ])

    async def test_stop_serializes_inspection_and_cannot_resurrect_old_endpoint(self):
        self.entry['url']=self.new
        self.now[0]=1801
        self.runtime.stop_release.clear()
        maintenance=asyncio.create_task(self.manager.maintain_once())
        await asyncio.wait_for(self.runtime.stop_entered.wait(),1)
        self.assertEqual(self.entry['status'],'stopping')
        with self.assertRaises(RuntimeUnavailable):
            await asyncio.wait_for(self.manager.endpoint(self.wid), 0.25)
        self.runtime.stop_release.set(); await maintenance
        self.assertEqual(self.entry['status'],'idle'); self.assertIsNone(self.entry['url'])
        self.assertEqual(self.inspections(),1)
        # Explicit resume adopts the current owned running endpoint without pause/create.
        self.runtime.running=True; self.runtime.url=self.old
        resumed=self.manager.start(self.wid)
        await resumed['task']
        self.assertEqual(resumed['url'],self.old); self.assertEqual(resumed['status'],'ready')
        self.assertFalse(any(row[1]=='POST' for row in self.requests))
        self.assertNotIn('create',[op for op,_ in self.runtime.calls])

    async def test_inspection_then_new_activity_prevents_idle_stop(self):
        self.now[0]=1801; self.runtime.inspect_release.clear()
        maintenance=asyncio.create_task(self.manager.maintain_once())
        await self.runtime.inspect_entered.wait()
        self.manager.touch(self.wid)
        pending=asyncio.create_task(self.manager.endpoint(self.wid))
        self.runtime.inspect_release.set()
        await maintenance
        self.assertEqual(await pending,self.new)
        self.assertEqual(self.entry['status'],'ready')
        self.assertNotIn('stop',[op for op,_ in self.runtime.calls])


if __name__=='__main__': unittest.main()
