"""Resource protocol and kernel-identity contracts; no Docker or GPU workloads."""
import asyncio
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, call, patch

from tools.workspaces.resource_ledger import GIB, NativeLedger, ResourcePolicyError, require_budget, unused_commitment
from tools.workspaces.runtime_service import Runtime, classify_process
from server.loading import LoadingState, _current
from server.resource_admission import guarded_command, pending_resources
from tools.workspaces import resource_runner


def proc(pid, parent=1, started=None, engine=None, auxiliary=False):
    return {'pid':pid,'ppid':parent,'sid':1,'start':pid if started is None else started,
            'engine':engine,'auxiliary':auxiliary}


class ResourceLedgerTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'ledger.json';self.now=100.
        self.ledger=NativeLedger(self.path,clock=lambda:self.now)
        self.apps={'a'*32:{'limit':4*GIB,'used':GIB,'container_id':'app-a',
                            'processes':{10:proc(10),11:proc(11,10)}}}
        self.updates=[]

    def acquire(self,pid=10,*,available=120*GIB,request=None,set_cpu_limit=None):
        def update(wid,amount):
            self.updates.append((wid,amount));self.apps[wid]['limit']=amount
        return self.ledger.acquire(pid,request or {'kind':'native','engine':'omnigibson'},
                    self.apps,list(self.apps.values()),available,update,total=128*GIB,
                    set_cpu_limit=set_cpu_limit)

    def test_only_verified_anon_can_reduce_available_commitment(self):
        self.assertEqual(unused_commitment([{'limit':48*GIB,'used':40*GIB,'stat':{'anon':40*GIB,'file':0,'kernel':0}}]),8*GIB)
        require_budget([{'limit':48*GIB,'used':40*GIB,'stat':{'anon':40*GIB,'file':0,'kernel':0}}],80*GIB,44*GIB,16*GIB,total=128*GIB)
        with self.assertRaises(ResourcePolicyError):
            require_budget([{'limit':48*GIB,'used':None}],80*GIB,44*GIB,16*GIB,total=128*GIB)
        with self.assertRaises(ResourcePolicyError):unused_commitment([{'used':GIB}])

    def test_hard_limit_headroom_does_not_permanently_consume_physical_budget(self):
        containers=[{'limit':48*GIB,'used':15*GIB,'stat':{'anon':15*GIB,'file':0,'kernel':0}},
                    *({'limit':4*GIB,'used':GIB,'stat':{'anon':GIB,'file':0,'kernel':0}} for _ in range(2)),
                    *({'limit':GIB//4,'used':0} for _ in range(20))]
        self.assertEqual(sum(row['limit'] for row in containers),61*GIB)
        require_budget(containers,88*GIB,48*GIB,16*GIB,total=122*GIB)
        with self.assertRaisesRegex(ResourcePolicyError,'预算不足'):
            require_budget(containers,60*GIB,48*GIB,16*GIB,total=122*GIB)
        with self.assertRaisesRegex(ResourcePolicyError,'总量'):
            require_budget(containers,100*GIB,48*GIB,16*GIB,total=108*GIB)

    def test_twelve_light_fit_but_twelve_plus_two_heavy_do_not(self):
        light=[{'limit':4*GIB,'used':GIB,'stat':{'anon':GIB,'file':0,'kernel':0}} for _ in range(12)]
        proxies=[{'limit':GIB//4,'used':0} for _ in range(12)]
        require_budget(light+proxies,109*GIB,44*GIB,16*GIB,total=128*GIB)
        with self.assertRaises(ResourcePolicyError):require_budget(light+proxies,109*GIB,88*GIB,16*GIB,total=128*GIB)

    def test_candidate_overlap_is_two_workers_and_96_gib_not_one_workspace(self):
        cpu_limits=[]
        self.assertEqual(self.acquire(set_cpu_limit=lambda wid,n:cpu_limits.append((wid,n)))['status'],'granted')
        self.assertEqual(self.acquire(11,set_cpu_limit=lambda wid,n:cpu_limits.append((wid,n)))['status'],'granted')
        self.assertEqual([n for _,n in self.updates],[48*GIB,96*GIB])
        self.assertEqual(cpu_limits,[('a'*32,8),('a'*32,16)])
        self.apps['a'*32]['processes'][12]=proc(12,10)
        result=self.acquire(12,set_cpu_limit=lambda wid,n:cpu_limits.append((wid,n)))
        self.assertEqual(result['status'],'waiting');self.assertIn('额度已满',result['reason'])
        self.assertEqual(self.ledger.snapshot()['granted'],2)
        self.assertEqual(len(cpu_limits),2)

    def test_live_capacity_with_idle_workspace_headroom_grants_second_heavy(self):
        extras=[{'limit':4*GIB,'used':GIB,'stat':{'anon':GIB,'file':0,'kernel':0}} for _ in range(2)]
        extras += [{'limit':GIB//4,'used':0} for _ in range(20)]
        first=self.ledger.acquire(10,{'kind':'native','engine':'robodojo'},self.apps,
            list(self.apps.values())+extras,88*GIB,lambda wid,n:self.apps[wid].update(limit=n),total=122*GIB)
        self.assertEqual(first['status'],'granted')
        containers=list(self.apps.values())+extras
        self.assertEqual(sum(row['limit'] for row in containers),61*GIB)
        second=self.ledger.acquire(11,{'kind':'native','engine':'robodojo'},self.apps,
            containers,88*GIB,lambda wid,n:self.apps[wid].update(limit=n),total=122*GIB)
        self.assertEqual(second['status'],'granted')
        self.assertEqual(self.apps['a'*32]['limit'],96*GIB)

    def test_raised_cgroup_without_increase_still_needs_heavy_headroom(self):
        self.apps['a'*32]['limit']=96*GIB
        waiting=self.acquire(available=60*GIB)
        self.assertEqual(waiting['status'],'waiting')
        self.assertIn('预算不足',waiting['reason'])
        granted=self.acquire(available=80*GIB)
        self.assertEqual(granted['status'],'granted')
        self.assertEqual(self.updates,[])

    def test_waiting_failure_does_not_lose_prior_worker(self):
        self.acquire();self.apps['a'*32]['processes'][12]=proc(12)
        result=self.acquire(12,available=60*GIB)
        self.assertEqual(result['status'],'waiting')
        self.assertIn('内存',result['reason'])
        del self.apps['a'*32]['processes'][12]
        self.ledger.reconcile(self.apps)
        self.assertEqual(self.ledger.snapshot()['granted'],1)
        self.assertEqual(self.ledger.snapshot()['waiting'],0)

    def test_restart_does_not_expire_live_lease_or_release_surviving_child(self):
        self.acquire();self.ledger=NativeLedger(self.path)
        self.ledger.reconcile(self.apps) # observes child 11 while its parent lives
        del self.apps['a'*32]['processes'][10]
        self.apps['a'*32]['processes'][11]['ppid']=1
        self.ledger.reconcile(self.apps)
        self.assertEqual(self.ledger.snapshot()['granted'],1)
        self.apps['a'*32]['processes'].clear();self.ledger.reconcile(self.apps)
        self.assertEqual(self.ledger.snapshot()['granted'],0)

    def test_new_unobserved_orphan_retains_quota_after_parent_exit(self):
        self.acquire()
        self.apps['a'*32]['processes']={18:proc(18)}
        self.ledger.reconcile(self.apps)
        self.assertEqual(self.ledger.snapshot()['granted'],1)

    def test_known_auxiliary_processes_never_hold_a_heavy_lease(self):
        app=self.apps['a'*32]
        app['processes'][12]=proc(12,10,auxiliary=True)
        self.acquire()
        entry=self.ledger.entries['10:10']
        self.assertNotIn('12:12',entry['members'])
        # Legacy ledgers may already contain a helper adopted after its parent
        # exited. Reconciliation must drop it instead of reserving a heavy slot.
        entry['members'].append('12:12')
        del app['processes'][10]
        del app['processes'][11]
        app['processes'][12]['ppid']=1
        self.ledger.reconcile(self.apps)
        self.assertEqual(self.ledger.snapshot()['granted'],0)

    def test_auxiliary_classification_is_exact_and_keeps_runtime_heavy(self):
        for command in (['/usr/bin/ffmpeg','-i','pipe:0'],
                        ['/opt/isaac/omni.telemetry.transmitter','--telemetry/mode='],
                        ['/usr/bin/socat','TCP4-LISTEN:3128,bind=127.0.0.1,reuseaddr,fork',
                         'UNIX-CONNECT:/workspace/private/egress/proxy.sock']):
            with self.subTest(command=command): self.assertEqual(classify_process(command),(True,None))
        self.assertEqual(classify_process([sys.executable,'/app/server/backends/runtime.py','--engine','robodojo']),
                         (False,'robodojo'))
        self.assertEqual(classify_process(['/usr/bin/python3','-c','pass']),(False,None))
        self.assertEqual(classify_process(['/usr/bin/socat','TCP4-LISTEN:9999','UNIX-CONNECT:/tmp/other']),
                         (False,None))

    def test_adopting_existing_worker_records_children_before_parent_exits(self):
        app=self.apps['a'*32];app['processes'][10]['engine']='robodojo'
        self.ledger.reconcile(self.apps)
        self.assertEqual(self.ledger.snapshot()['granted'],1)
        del app['processes'][10];app['processes'][11]['ppid']=1
        self.ledger=NativeLedger(self.path)
        self.ledger.reconcile(self.apps)
        self.assertEqual(self.ledger.snapshot()['granted'],1)
        app['processes'].clear();self.ledger.reconcile(self.apps)
        self.assertEqual(self.ledger.snapshot()['granted'],0)

    def test_kernel_start_time_and_container_identity_defeat_reused_pid(self):
        self.acquire()
        app=self.apps['a'*32];app['container_id']='replacement';app['processes']={10:proc(10,started=999)}
        self.ledger.reconcile(self.apps)
        self.assertEqual(self.ledger.snapshot()['granted'],0)
        self.acquire();self.assertIn('10:999',self.ledger.entries)

    def test_unknown_process_accounting_does_not_release_or_admit(self):
        self.acquire()
        self.apps['b'*32]={'limit':4*GIB,'used':0,'container_id':'b','processes':None}
        result=self.acquire(11)
        self.assertEqual(result['status'],'waiting');self.assertIn('无法核实',result['reason'])
        self.apps['a'*32]['processes']=None;self.ledger.reconcile(self.apps)
        self.assertEqual(self.ledger.snapshot()['granted'],1)

    def test_authority_is_peer_process_not_a_client_workspace_or_pid(self):
        for extra in ({'workspace_id':'a'*32},{'pid':10},{'docker_args':['--privileged']}):
            with self.assertRaises(ValueError):self.acquire(request={'kind':'native','engine':'omnigibson',**extra})
        with self.assertRaises(PermissionError):self.acquire(999)
        with self.assertRaises(ValueError):self.acquire(request={'kind':'native','engine':'invented'})
        self.assertEqual(self.updates,[])

    def test_child_code_inherits_code_lease_but_native_candidate_needs_second(self):
        code={'kind':'code','engine':'code'}
        self.acquire(request=code)
        self.assertTrue(self.acquire(11,request=code)['inherited'])
        self.apps['a'*32]['processes'][12]=proc(12,11)
        self.assertEqual(self.acquire(12)['status'],'granted')
        self.assertEqual(self.ledger.snapshot()['granted'],2)

    def test_budget_wait_is_fifo_and_retry_does_not_duplicate_lease(self):
        first=self.acquire(available=20*GIB)
        self.now+=5;second=self.acquire(11)
        self.assertEqual(first['status'],'waiting');self.assertEqual(second['position'],2)
        self.assertEqual(self.acquire()['status'],'granted')
        self.assertEqual(self.acquire()['status'],'granted')
        self.assertEqual(len(self.updates),1)

    def test_corrupt_ledger_is_preserved_not_reset_to_empty(self):
        self.path.write_text('{broken',encoding='utf-8')
        with self.assertRaises(ValueError):NativeLedger(self.path)
        self.assertEqual(self.path.read_text(),'{broken')

    def test_retired_parent_does_not_retain_separately_registered_candidate(self):
        self.acquire();self.acquire(11)
        del self.apps['a'*32]['processes'][10]
        self.apps['a'*32]['processes'][11]['ppid']=1
        self.ledger.reconcile(self.apps)
        self.assertEqual(self.ledger.snapshot()['granted'],1)
        self.assertIn('11:11',self.ledger.entries)


class RuntimePolicyTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.cfg={'app_image':'sha256:'+'a'*64,'proxy_image':'sha256:'+'b'*64,
            'max_workspaces':12,'resource_policy_version':1,'data_root':tmp.name,
            'app_root':'/opt/app','memory_bytes':4*GIB,'heavy_memory_bytes':48*GIB,
            'max_native_workers':2,'reserve_bytes':16*GIB,'cpus':4,'pids':512,'gpu':True,
            'gateway_gid':1002,'origin':'https://tieract.test','readonly_mounts':[]}
        self.runtime=Runtime(self.cfg)

    def test_capacity_cannot_be_raised_without_fixed_admission_policy(self):
        for update in ({'resource_policy_version':None},{'max_workspaces':16},
                       {'heavy_memory_bytes':4*GIB},{'memory_bytes':48*GIB}):
            with self.assertRaises(ValueError):Runtime({**self.cfg,**update})

    def test_narrow_socket_mount_does_not_expose_docker_or_management(self):
        _,args=self.runtime.create_args('a'*32)
        mounts=[args[i+1] for i,x in enumerate(args) if x=='--mount']
        self.assertIn('type=bind,src=/run/tieract-workspaces/admission,dst=/run/tieract-admission,readonly',mounts)
        self.assertNotIn('runtime.sock',' '.join(args));self.assertNotIn('docker.sock',' '.join(args))
        self.assertEqual(args[args.index('--memory')+1],str(4*GIB))
        self.assertIn('TIERACT_RESOURCE_ADMISSION=1',args)

    def test_foreign_uid_cannot_use_narrow_endpoint(self):
        with self.assertRaises(PermissionError):self.runtime.admit_native(123,1002,{'kind':'native','engine':'isaacsim'})

    def test_only_fixed_owned_docker_update_is_sent_and_actual_limits_are_verified(self):
        wid='a'*32
        apps={wid:{'container_id':'known-container','limit':4*GIB,'used':GIB,'processes':{10:proc(10)}}}
        self.runtime.inventory=Mock(return_value=(apps,list(apps.values())))
        self.runtime.host_memory=lambda:(128*GIB,120*GIB)
        self.runtime.memory_limit=Mock(return_value=48*GIB)
        row={'Id':'known-container','State':{'Running':True},
             'HostConfig':{'Memory':4*GIB,'MemorySwap':4*GIB,'NanoCpus':4_000_000_000}}
        cpu_checked={**row,'HostConfig':{'Memory':4*GIB,'MemorySwap':4*GIB,'NanoCpus':8_000_000_000}}
        checked={**row,'HostConfig':{'Memory':48*GIB,'MemorySwap':48*GIB,'NanoCpus':8_000_000_000}}
        self.runtime.inspect_one=Mock(side_effect=[row,cpu_checked,cpu_checked,checked])
        self.runtime.docker=Mock()
        result=self.runtime.admit_native(10,65532,{'kind':'native','engine':'robodojo'})
        self.assertEqual(result['status'],'granted')
        self.assertEqual(result['cpu_limit'],self.runtime.heavy_cpus)
        self.assertEqual(self.runtime.docker.call_args_list,[
            call('update','--cpus',str(self.runtime.heavy_cpus),'tieract-ws-'+wid),
            call('update','--memory',str(48*GIB),'--memory-swap',str(48*GIB),'tieract-ws-'+wid)])
        self.runtime.ledger.entries.clear()
        self.runtime.inspect_one=Mock(side_effect=[
            row,cpu_checked,cpu_checked,
            {**checked,'HostConfig':{'Memory':48*GIB,'MemorySwap':96*GIB,'NanoCpus':8_000_000_000}}])
        waiting=self.runtime.admit_native(10,65532,{'kind':'native','engine':'robodojo'})
        self.assertEqual(waiting['status'],'waiting');self.assertIn('未确认实际',waiting['reason'])
        self.assertEqual(self.runtime.ledger.snapshot()['granted'],0)


@unittest.skipUnless(sys.platform=='linux','Unix kernel identity protocol')
class AdmissionProcessTests(unittest.TestCase):
    def setUp(self):
        # Linux AF_UNIX paths are limited to 107 bytes. The audit runner's
        # deliberately long isolated TMPDIR is valid for files, not sockets.
        tmp=tempfile.TemporaryDirectory(prefix='tieract-uds-',dir='/tmp');self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)

    def test_actual_uds_peer_identity_and_exec_preserve_pid(self):
        path=self.folder/'native.sock'
        server=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);server.bind(str(path));server.listen(1)
        seen=[]; errors=[]
        def serve():
            try:
                for status in ('waiting','granted'):
                    connection,_=server.accept()
                    with connection:
                        seen.append(struct.unpack('3i',connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[0])
                        with connection.makefile('rb') as stream:request=json.loads(stream.readline())
                        self.assertEqual(request,{'kind':'native','engine':'omnigibson'})
                        connection.sendall(json.dumps({'ok':True,'result':{'status':status,'reason':'test queue'}}).encode()+b'\n')
            except BaseException as exc:errors.append(exc)
            finally:server.close()
        thread=threading.Thread(target=serve,daemon=True);thread.start()
        code="from tools.workspaces import resource_runner as r;import os,sys;r.SOCKET=sys.argv[1];r.wait_for_admission('native','omnigibson',sleep=lambda _:None);os.execvpe(sys.executable,[sys.executable,'-c','import os;print(os.getpid())'],os.environ)"
        process=subprocess.Popen([sys.executable,'-c',code,str(path)],env={**os.environ,'EMBODI_DATA_ROOT':str(self.folder)},
                                 stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:out,err=process.communicate(timeout=10)
        finally:
            if process.poll() is None:process.kill();process.wait()
        thread.join(2)
        self.assertEqual(errors,[]);self.assertEqual(process.returncode,0,err)
        self.assertEqual(seen,[process.pid,process.pid]);self.assertEqual(int(out),process.pid)
        self.assertEqual(list((self.folder/'.runtime/resource-wait').glob('*.json')),[])

    def test_wait_timeout_never_executes_command_and_status_is_cleaned(self):
        now=[0.]
        def sleep(_):now[0]+=2
        with patch.dict(os.environ,{'EMBODI_DATA_ROOT':str(self.folder)}):
            with self.assertRaises(TimeoutError):
                resource_runner.wait_for_admission('native','isaacsim',timeout=3,clock=lambda:now[0],sleep=sleep,
                    call=lambda *_:{'status':'waiting','reason':'budget'})
        self.assertEqual(list((self.folder/'.runtime/resource-wait').glob('*.json')),[])

    def test_guest_missing_policy_fails_closed_while_host_and_light_unchanged(self):
        command=[sys.executable,'-c','pass']
        with patch.dict(os.environ,{'TIERACT_WORKSPACE':'0'}):self.assertEqual(guarded_command(command),command)
        with patch.dict(os.environ,{'TIERACT_WORKSPACE':'1','TIERACT_RESOURCE_ADMISSION':''}):
            with self.assertRaisesRegex(ValueError,'尚未接入'):guarded_command(command)
            self.assertEqual(guarded_command(command,engine='genesis',kind='native'),command)
        with patch.dict(os.environ,{'TIERACT_WORKSPACE':'1','TIERACT_RESOURCE_ADMISSION':'1'}):
            wrapped=guarded_command(command,engine='isaac',kind='native',protocol=True)
            self.assertEqual(wrapped[-3:],command);self.assertIn('--protocol',wrapped)

    def test_status_ignores_dead_or_reused_pid(self):
        folder=self.folder/'.runtime/resource-wait';folder.mkdir(parents=True)
        (folder/'stale.json').write_text(json.dumps({'_pid':os.getpid(),'_process_start':0,'status':'waiting'}))
        with patch.dict(os.environ,{'TIERACT_WORKSPACE':'1','EMBODI_DATA_ROOT':str(self.folder)}):
            self.assertEqual(pending_resources(),[])


class LoadingResourceTests(unittest.TestCase):
    def test_cancel_wait_requires_same_operation_and_stops_before_execution(self):
        from server.backends.process_backend import ProcessBackend
        from server.resource_admission import ResourceAdmissionError
        with tempfile.TemporaryDirectory() as folder:
            script=Path(folder)/'waiting.py'; marker=Path(folder)/'sdk-started'
            script.write_text("import json,time,pathlib,sys\nprint(json.dumps({'resource_admission':{'status':'waiting'}}),flush=True)\ntime.sleep(5)\npathlib.Path(sys.argv[1]).touch()\n",encoding='utf-8')
            tracker=LoadingState();tracker.begin('backend_select',{'engine_id':'omnigibson'},'cancel-me')
            failures=[];children=[]
            real_popen=subprocess.Popen
            def spawn(*args,**kwargs):
                child=real_popen(*args,**kwargs);children.append(child);return child
            def run():
                token=tracker.bind()
                try:ProcessBackend(engine_id='omnigibson',startup_timeout_s=10)
                except BaseException as exc:failures.append(exc)
                finally:_current.reset(token)
            with patch('server.backends.process_backend.runtime_command',return_value=['unused']), \
                 patch('server.backends.process_backend.guarded_command',return_value=[sys.executable,str(script),str(marker),'--parent-ack']), \
                 patch('server.backends.process_backend.subprocess.Popen',side_effect=spawn):
                thread=threading.Thread(target=run);thread.start()
                deadline=time.monotonic()+2
                while not tracker.snapshot().get('resource_wait') and time.monotonic()<deadline:time.sleep(.01)
                with self.assertRaises(ValueError):tracker.cancel_resource('other-operation')
                tracker.cancel_resource('cancel-me');thread.join(2)
                if thread.is_alive():
                    for child in children:child.kill()
                    thread.join(2)
            self.assertFalse(thread.is_alive());self.assertEqual(len(failures),1)
            self.assertIsInstance(failures[0],ResourceAdmissionError)
            self.assertFalse(marker.exists());self.assertIsNotNone(children[0].poll())
            tracker.resource_admission({'status':'granted'})
            with self.assertRaises(ValueError):tracker.cancel_resource('cancel-me')

    def test_idle_reaper_cannot_hibernate_a_waiting_native_or_code_operation(self):
        from server.workspace_runtime import WorkspaceManager
        base={'ready':True,'paused':True,'backend_switching':False}
        self.assertTrue(WorkspaceManager.safe_to_idle(base))
        self.assertFalse(WorkspaceManager.safe_to_idle({**base,'resource_wait':{'status':'waiting'}}))
        self.assertFalse(WorkspaceManager.safe_to_idle({**base,'resource_requests':[{'status':'waiting'}]}))

    def test_waiting_is_separate_clock_and_finished_state_retains_real_load_time(self):
        now=[10.];tracker=LoadingState(clock=lambda:now[0])
        tracker.begin('backend_select',{'engine_id':'omnigibson'},'operation1')
        now[0]=12.;tracker.resource_admission({'status':'waiting','reason':'budget'})
        now[0]=112.;snapshot=tracker.snapshot()
        self.assertEqual(snapshot['elapsed_s'],2.);self.assertEqual(snapshot['resource_wait']['request_id'],'operation1')
        tracker.resource_admission({'status':'granted'});now[0]=119.;tracker.finish('original native cause')
        now[0]=500.;snapshot=tracker.snapshot()
        self.assertEqual(snapshot['elapsed_s'],9.);self.assertEqual(snapshot['resource_wait_s'],100.)
        self.assertEqual(snapshot['error'],'original native cause');self.assertNotIn('resource_wait',snapshot)

    def test_process_initialization_wait_exceeds_sdk_budget_without_replaying(self):
        from server.backends.process_backend import ProcessBackend, BackendProcessError
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        script=Path(tmp.name)/'protocol.py'
        script.write_text("""import json,time,sys
print(json.dumps({'resource_admission':{'status':'waiting','reason':'budget'}}),flush=True)
time.sleep(.3)
print(json.dumps({'resource_admission':{'status':'granted','ack_required':True,'launch_id':'a'*32}}),flush=True)
assert json.loads(sys.stdin.readline())=={'resource_launch_ack':'a'*32}
state={'ready':True,'paused':True}
print(json.dumps({'id':0,'ok':True,'state':state}),flush=True)
for line in sys.stdin:
 time.sleep(10)
""",encoding='utf-8')
        tracker=LoadingState();tracker.begin('backend_select',{'engine_id':'omnigibson'});token=tracker.bind()
        self.addCleanup(_current.reset,token)
        with patch('server.backends.process_backend.runtime_command',return_value=['unused']), \
             patch('server.backends.process_backend.guarded_command',return_value=[sys.executable,str(script),'--parent-ack']):
            backend=ProcessBackend(engine_id='omnigibson',startup_timeout_s=.1,command_timeout_s=.05)
        self.addCleanup(backend.close)
        self.assertGreater(tracker.waiting_seconds(),.25)
        self.assertTrue(backend.state()['ready'])
        with self.assertRaisesRegex(BackendProcessError,'物理命令不会自动重试'):backend.step()
        self.assertIsNotNone(backend.process.poll())


class LoadingDeadlineTests(unittest.IsolatedAsyncioTestCase):
    async def test_queue_suspends_only_loading_budget_and_disconnect_keeps_transaction(self):
        from server.loading import wait_for_loading
        tracker=LoadingState();tracker.begin('backend_select')
        tracker.resource_admission({'status':'waiting'})
        future=asyncio.get_running_loop().create_future()
        waiting=asyncio.create_task(wait_for_loading(future,tracker,.08))
        await asyncio.sleep(.15)
        self.assertFalse(waiting.done())
        tracker.resource_admission({'status':'granted'})
        future.set_result('committed')
        self.assertEqual(await waiting,'committed')
        future=asyncio.get_running_loop().create_future()
        task=asyncio.create_task(wait_for_loading(future,LoadingState(),.05))
        with self.assertRaises(TimeoutError):await task
        self.assertFalse(future.cancelled())
        # Client cancellation must not cancel the owner transaction either.
        task=asyncio.create_task(wait_for_loading(future,LoadingState(),1))
        await asyncio.sleep(.01);task.cancel()
        with self.assertRaises(asyncio.CancelledError):await task
        self.assertFalse(future.cancelled())
        future.set_result('rolled back')


if __name__=='__main__':unittest.main()
