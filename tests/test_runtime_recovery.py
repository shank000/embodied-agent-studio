"""Real subprocess regressions for startup-only recovery and EOF/reaping races."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from server.backends.process_backend import ProcessBackend, BackendProcessError
from server.loading import LoadingState, _current


CHILD = r'''
import json, os, sys, time
from pathlib import Path
root=Path(sys.argv[1]); mode=sys.argv[2]
with (root/'launches').open('a') as f: f.write(str(os.getpid())+'\n')
attempt=len((root/'launches').read_text().splitlines())
if '--parent-ack' in sys.argv:
    launch_id=f'{os.getpid():032x}'
    print(json.dumps({'resource_admission':{'status':'granted','ack_required':True,'launch_id':launch_id}}),flush=True)
    assert json.loads(sys.stdin.readline()) == {'resource_launch_ack':launch_id}
def crash():
    os.write(2, b'[Fatal] librtx.scenedb.plugin.so FIRST_FATAL_FRAME\n'+b'x'*20000+b'\nFINAL_FATAL_FRAME\n')
    os.close(1)  # EOF arrives before exit status: do not kill the crash reporter.
    time.sleep(.12)
    os._exit(139)
if mode=='always' or mode=='once' and attempt==1: crash()
if mode=='other': os._exit(17)
if mode=='hung': os.close(1); time.sleep(15)
state={'ready':True,'paused':True,'time':0,'generation':1,'backend':{'engine_id':'robodojo'}}
print(json.dumps({'id':0,'ok':True,'state':state}),flush=True)
for line in sys.stdin:
    req=json.loads(line)
    if mode=='action' and req['op']=='step':
        (root/'actions').write_text('1');crash()
    print(json.dumps({'id':req['id'],'ok':True,'state':state,'result':None}),flush=True)
    if req['op']=='close':break
'''


class StartupRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.folder=Path(temp.name);self.child=self.folder/'child.py'
        self.child.write_text(CHILD,encoding='utf-8')
        env=patch.dict(os.environ,{'EMBODI_DATA_ROOT':str(self.folder),'TIERACT_WORKSPACE':'0'})
        env.start();self.addCleanup(env.stop)

    def backend(self, mode, *, guarded=False):
        command=[sys.executable,'-u',str(self.child),str(self.folder),mode]
        wrapper=[*command,'--parent-ack'] if guarded else command
        with patch('server.backends.process_backend.runtime_command',return_value=command),\
             patch('server.backends.process_backend.guarded_command',return_value=wrapper):
            backend=ProcessBackend('robodojo',startup_timeout_s=5,command_timeout_s=.5)
        self.addCleanup(backend.close)
        return backend

    def count(self):return len((self.folder/'launches').read_text().splitlines())

    def test_startup_rtx_retry_uses_new_process_and_retains_full_first_failure(self):
        backend=self.backend('once');self.assertEqual(self.count(),2)
        recovery=backend.state()['startup_recovery'];self.assertEqual(recovery['count'],1)
        self.assertEqual(recovery['failures'][0]['exit_code'],139)
        evidence=json.loads((self.folder/recovery['failures'][0]['diagnostic_file']).read_text())
        self.assertIn('FIRST_FATAL_FRAME',evidence['stderr']);self.assertIn('FINAL_FATAL_FRAME',evidence['stderr'])
        self.assertNotIn('退出码 None',evidence['message'])
        self.assertTrue(backend.state()['ready']);self.assertFalse((self.folder/'actions').exists())

    def test_repeated_crash_stops_after_one_retry(self):
        with self.assertRaises(BackendProcessError) as error:self.backend('always')
        self.assertEqual(self.count(),2);self.assertEqual(error.exception.exit_code,139)
        self.assertIn('退出码 139',str(error.exception))

    def test_non_renderer_failure_is_not_retried(self):
        with self.assertRaises(BackendProcessError) as error:self.backend('other')
        self.assertEqual(self.count(),1);self.assertEqual(error.exception.exit_code,17)

    def test_crash_after_a_physical_command_is_never_retried(self):
        backend=self.backend('action')
        with self.assertRaises(BackendProcessError):backend.step()
        self.assertEqual(self.count(),1);self.assertEqual((self.folder/'actions').read_text(),'1')

    def test_eof_without_exit_is_bounded_and_does_not_report_none(self):
        began=time.monotonic()
        with self.assertRaises(BackendProcessError) as error:self.backend('hung')
        self.assertLess(time.monotonic()-began,4);self.assertEqual(self.count(),1)
        self.assertNotIn('退出码 None',str(error.exception));self.assertIsNotNone(error.exception.exit_code)

    def test_recovery_reacquires_admission_with_same_loading_identity(self):
        tracker=LoadingState();tracker.begin('load',{'engine_id':'robodojo'},'same-request')
        token=tracker.bind()
        try:backend=self.backend('once',guarded=True)
        finally:_current.reset(token)
        value=tracker.snapshot()
        self.assertEqual(self.count(),2);self.assertTrue(backend.state()['ready'])
        self.assertEqual(value['id'],'same-request');self.assertEqual(value['startup_retry_count'],1)
        self.assertTrue(value['resource_launch_committed']);self.assertNotIn('resource_wait',value)

    def test_accepted_cancel_blocks_recovery_launch(self):
        with patch('server.backends.process_backend.prepare_startup_retry',return_value=False):
            with self.assertRaises(BackendProcessError):self.backend('once')
        self.assertEqual(self.count(),1)


if __name__=='__main__':unittest.main()
