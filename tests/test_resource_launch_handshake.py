"""Real pipes/exec and HTTP cancellation, with CPU markers instead of an SDK."""
import asyncio
from collections import OrderedDict
import importlib
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from server.backends.process_backend import ProcessBackend
from server.loading import LoadingState, _current
from server.resource_admission import ResourceAdmissionError, ResourceWaitCancelled
from tests.worker_health import isolate_worker_health as setUpModule


@unittest.skipUnless(sys.platform == 'linux', 'isolated Linux runner protocol')
class LaunchHandshakeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='tieract-launch-')
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.marker = self.folder / 'SDK-EXECUTED'
        self.calls = self.folder / 'grant-calls'
        self.wrapper = self.folder / 'wrapper.py'
        self.sdk = self.folder / 'marker.py'
        self.children = []
        self.addCleanup(self.cleanup_children)
        self.wrapper.write_text("""from tools.workspaces import resource_runner as r
from pathlib import Path
import os
def grant(*args,**kwargs):
 with Path(os.environ['TEST_GRANTS']).open('a') as stream:stream.write('grant\\n')
 return {'status':'granted','resource':'heavy'}
r.request=grant
if os.environ.get('TEST_ACK_TIMEOUT'):
 original=r.wait_for_parent_ack
 r.wait_for_parent_ack=lambda value,**kwargs:original(value,timeout=float(os.environ['TEST_ACK_TIMEOUT']))
raise SystemExit(r.main())
""", encoding='utf-8')
        self.sdk.write_text("""import json,os,sys
from pathlib import Path
Path(sys.argv[1]).write_text(str(os.getpid()))
state={'ready':True,'paused':True,'time':0,'generation':1}
print(json.dumps({'id':0,'ok':True,'state':state}),flush=True)
for line in sys.stdin:
 request=json.loads(line)
 state['time']+=1
 print(json.dumps({'id':request['id'],'ok':True,'state':state,'result':None}),flush=True)
 if request['op']=='close':break
""", encoding='utf-8')
        self.command = [sys.executable, '-u', str(self.wrapper), '--kind', 'native', '--engine', 'omnigibson',
                        '--protocol', '--parent-ack', '--', sys.executable, '-u', str(self.sdk), str(self.marker)]
        env = {'EMBODI_DATA_ROOT':str(self.folder), 'TEST_GRANTS':str(self.calls),
               'PYTHONPATH':str(Path(__file__).resolve().parents[1]), 'PYTHONDONTWRITEBYTECODE':'1'}
        self.environment = patch.dict(os.environ, env)
        self.environment.start(); self.addCleanup(self.environment.stop)

    def cleanup_children(self):
        for child in self.children:
            if child.poll() is None: child.kill()
            child.wait(timeout=3)
            for stream in (child.stdin, child.stdout, child.stderr):
                if stream and not stream.closed: stream.close()

    def spawn(self, command=None, **kwargs):
        child = subprocess.Popen(command or self.command, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)
        self.children.append(child)
        return child

    def packet(self, child, timeout=3):
        deadline = time.monotonic()+timeout
        raw = bytearray()
        while time.monotonic() < deadline:
            if not select.select([child.stdout.fileno()], [], [], max(0,deadline-time.monotonic()))[0]: break
            byte = os.read(child.stdout.fileno(), 1)
            if byte == b'\n': return json.loads(raw)
            self.assertTrue(byte, 'unexpected child EOF')
            raw.extend(byte)
        self.fail('timed out reading owned marker child')

    def grant(self, child):
        for _ in range(3):
            packet = self.packet(child)
            if packet['resource_admission']['status'] == 'granted': return packet['resource_admission']
        self.fail('grant not received')

    def cancel_http(self, tracker, request_id):
        application = importlib.import_module('server.app')
        async def request():
            with patch.object(application, 'worker', SimpleNamespace(loading=tracker)):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=application.app),
                                             base_url='http://localhost') as client:
                    return await client.post('/api/simulators/cancel-wait', json={'request_id':request_id},
                                             headers={'Origin':'http://localhost'})
        return asyncio.run(request())

    def start_backend(self, tracker, **patches):
        outcomes = []
        real_popen = subprocess.Popen
        def spawn(*args, **kwargs):
            child = real_popen(*args, **kwargs); self.children.append(child); return child
        def construct():
            token = tracker.bind()
            try: outcomes.append(ProcessBackend(engine_id='omnigibson', startup_timeout_s=4))
            except BaseException as exc: outcomes.append(exc)
            finally: _current.reset(token)
        from contextlib import ExitStack
        stack = ExitStack(); self.addCleanup(stack.close)
        stack.enter_context(patch('server.backends.process_backend.runtime_command', return_value=['original']))
        stack.enter_context(patch('server.backends.process_backend.guarded_command', return_value=self.command))
        stack.enter_context(patch('server.backends.process_backend.subprocess.Popen', side_effect=spawn))
        for name, value in patches.items(): stack.enter_context(patch.object(ProcessBackend, name, value))
        thread = threading.Thread(target=construct)
        thread.start()
        def cleanup():
            for child in self.children:
                if child.poll() is None: child.kill()
            thread.join(5)
            for value in outcomes:
                if isinstance(value, ProcessBackend): value.close()
        self.addCleanup(cleanup)
        return thread, outcomes

    def test_grant_alone_cannot_exec_and_ack_leaves_following_rpc_intact(self):
        child = self.spawn()
        grant = self.grant(child)
        self.assertTrue(grant['ack_required'])
        self.assertFalse(self.marker.exists())
        self.assertIsNone(child.poll())
        # One write includes both ACK and first SDK command. A buffered readline
        # in the wrapper would incorrectly consume the latter before exec.
        child.stdin.write((json.dumps({'resource_launch_ack':grant['launch_id']})+'\n'+
                           json.dumps({'id':1,'op':'step'})+'\n').encode()); child.stdin.flush()
        self.assertEqual(self.packet(child)['id'], 0)
        self.assertEqual(self.packet(child)['id'], 1)
        self.assertEqual(self.marker.read_text(), str(child.pid))
        self.assertEqual(self.calls.read_text().splitlines(), ['grant'])

    def test_eof_wrong_ack_and_timeout_never_exec_or_retry(self):
        for mode in ('eof','wrong','timeout'):
            with self.subTest(mode=mode):
                self.calls.unlink(missing_ok=True)
                child = self.spawn(env={**os.environ, 'TEST_ACK_TIMEOUT':'.2' if mode=='timeout' else '3'})
                self.grant(child)
                if mode == 'eof': child.stdin.close()
                if mode == 'wrong':
                    child.stdin.write(b'{"resource_launch_ack":"wrong"}\n'); child.stdin.flush()
                child.wait(timeout=3)
                self.assertEqual(child.returncode,75)
                self.assertFalse(self.marker.exists())
                self.assertEqual(self.calls.read_text().splitlines(), ['grant'])

    def test_cancel_wins_with_grant_queued_before_parent_consumption(self):
        tracker=LoadingState();tracker.begin('backend_select',{'engine_id':'omnigibson'},'cancel-first')
        emitted=threading.Event();release=threading.Event()
        self.addCleanup(release.set)
        def reader(backend):
            try:
                for line in backend.process.stdout:
                    value=json.loads(line)
                    if value.get('resource_admission',{}).get('status')=='granted':
                        emitted.set();release.wait(5)
                    backend._responses.put(('line',line))
            finally:backend._responses.put(('eof',None))
        thread,outcomes=self.start_backend(tracker,_read_stdout=reader)
        self.assertTrue(emitted.wait(3))
        deadline=time.monotonic()+2
        while not tracker.snapshot().get('resource_wait') and time.monotonic()<deadline:time.sleep(.005)
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.cancel_http(tracker,'cancel-first').status_code,200)
        release.set();thread.join(4)
        self.assertFalse(thread.is_alive())
        self.assertIsInstance(outcomes[0],ResourceAdmissionError)
        self.assertFalse(self.marker.exists())
        self.assertIsNotNone(self.children[0].poll())
        tracker.finish(str(outcomes[0]))
        self.assertTrue(tracker.snapshot()['cancelled'])
        self.assertEqual(self.calls.read_text().splitlines(),['grant'])

    def test_launch_wins_before_ack_delivery_cancel_is_409(self):
        tracker=LoadingState();tracker.begin('backend_select',{'engine_id':'omnigibson'},'launch-first')
        enqueued=threading.Event();release=threading.Event()
        self.addCleanup(release.set)
        writer=ProcessBackend._write_stdin
        def delayed_writer(backend):
            packet=backend._writes.get(timeout=5)
            backend._writes.put(packet)
            enqueued.set();release.wait(5)
            writer(backend)
        thread,outcomes=self.start_backend(tracker,_write_stdin=delayed_writer)
        self.assertTrue(enqueued.wait(3))
        self.assertFalse(self.marker.exists())
        self.assertTrue(tracker.snapshot()['resource_launch_committed'])
        self.assertNotIn('resource_wait',tracker.snapshot())
        self.assertEqual(self.cancel_http(tracker,'launch-first').status_code,409)
        release.set();thread.join(4)
        self.assertFalse(thread.is_alive())
        self.assertIsInstance(outcomes[0],ProcessBackend)
        self.assertEqual(self.marker.read_text(),str(outcomes[0].process.pid))
        self.assertTrue(outcomes[0].state()['ready'])
        self.assertEqual(self.calls.read_text().splitlines(),['grant'])

    def test_protocol_version_mismatch_fails_before_grant(self):
        command=[arg for arg in self.command if arg!='--parent-ack']
        child=self.spawn(command)
        child.wait(timeout=3)
        self.assertNotEqual(child.returncode,0)
        self.assertFalse(self.calls.exists())
        self.assertFalse(self.marker.exists())

    def test_new_parent_rejects_old_guard_before_creating_process(self):
        legacy=[arg for arg in self.command if arg!='--parent-ack']
        with patch('server.backends.process_backend.runtime_command',return_value=['original']), \
             patch('server.backends.process_backend.guarded_command',return_value=legacy), \
             patch('server.backends.process_backend.subprocess.Popen') as spawn:
            with self.assertRaisesRegex(ResourceAdmissionError,'候选进程未启动'):
                ProcessBackend(engine_id='omnigibson')
        spawn.assert_not_called()


class CancellationResponseTests(unittest.IsolatedAsyncioTestCase):
    def worker(self, exception):
        application=importlib.import_module('server.app')
        worker=object.__new__(application.Worker)
        worker.failure=None
        worker.wake=threading.Event()
        worker.thread=SimpleNamespace(is_alive=lambda:True)
        worker.load_requests=OrderedDict()
        worker.loading=LoadingState()
        worker.engine_id='mujoco'
        worker.snapshot={}
        self.submissions=[]
        def put(item):
            command,future=item;self.submissions.append(command)
            future.set_exception(exception)
        worker.queue=SimpleNamespace(put=put)
        return worker

    async def test_original_cancelled_post_and_cached_replay_keep_identity(self):
        from fastapi import HTTPException
        try:
            raise ResourceWaitCancelled('已取消，SDK未执行。')
        except ResourceWaitCancelled as original:
            try: raise ValueError('当前仿真保持不变：已取消。') from original
            except ValueError as wrapped: error=wrapped
        worker=self.worker(error)
        command={'action':'backend_select','engine_id':'omnigibson','_load_request_id':'cancelled-operation'}
        with self.assertRaises(HTTPException) as first:await worker.execute(command)
        self.assertEqual(first.exception.status_code,400)
        self.assertEqual(first.exception.detail,{'message':str(error),'request_id':'cancelled-operation','cancelled':True})
        worker.loading.begin('backend_select',{'engine_id':'isaacsim'},'newer-operation')
        with self.assertRaises(HTTPException) as replay:await worker.execute(command)
        self.assertEqual(replay.exception.detail,first.exception.detail)
        self.assertEqual(len(self.submissions),1)

    async def test_native_failure_is_not_relabelled_by_other_cancelled_snapshot(self):
        from fastapi import HTTPException
        worker=self.worker(ValueError('real SDK failure'))
        command={'action':'backend_select','engine_id':'omnigibson','_load_request_id':'real-failure'}
        with self.assertRaises(HTTPException) as first:await worker.execute(command)
        worker.loading.begin('backend_select',{},'different-cancel')
        worker.loading.resource_admission({'status':'waiting'})
        worker.loading.cancel_resource('different-cancel');worker.loading.finish('cancelled')
        with self.assertRaises(HTTPException) as replay:await worker.execute(command)
        self.assertEqual(first.exception.detail,'real SDK failure')
        self.assertEqual(replay.exception.detail,'real SDK failure')


if __name__ == '__main__': unittest.main()
