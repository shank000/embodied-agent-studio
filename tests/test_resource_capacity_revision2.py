"""CPU-only capacity regressions: real UDS/peer PIDs, no Docker or GPU calls."""
import concurrent.futures
import io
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
from unittest.mock import Mock, patch

from tools.workspaces.resource_ledger import GIB, NativeLedger, ResourcePolicyError, resident_credit, require_budget
from tools.workspaces.runtime_service import AdmissionServer, NativeHandler, Runtime
from tools.workspaces import resource_runner
from tests.test_resource_admission import proc

REQUEST={'kind':'native','engine':'isaac'}


def config(folder):
    return {'app_image':'sha256:'+'a'*64,'proxy_image':'sha256:'+'b'*64,
            'max_workspaces':12,'resource_policy_version':1,'data_root':str(folder),
            'memory_bytes':4*GIB,'heavy_memory_bytes':48*GIB,'max_native_workers':2,'reserve_bytes':16*GIB}


def kernel_proc(pid):
    try:
        stat=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()
        return None if stat[0]=='Z' else proc(pid,int(stat[1]),int(stat[19]))
    except FileNotFoundError: return None


class SamplingTests(unittest.TestCase):
    def test_pagecache_counterexample_and_invalid_stat_get_no_credit(self):
        cached={'limit':48*GIB,'used':36*GIB,'stat':{'anon':0,'file':36*GIB,'kernel':0}}
        rows=[cached]+[{'limit':4*GIB} for _ in range(11)]+[{'limit':GIB//4} for _ in range(12)]
        with self.assertRaisesRegex(ResourcePolicyError,'总量'):
            require_budget(rows,120*GIB,44*GIB,16*GIB,total=128*GIB)
        for stats in (None,{}, {'anon':GIB}, {'anon':-1,'file':0,'kernel':0},
                      {'anon':37*GIB,'file':0,'kernel':0}, {'anon':GIB,'file':36*GIB,'kernel':0},
                      {'anon':True,'file':0,'kernel':0}):
            with self.subTest(stats=stats): self.assertEqual(resident_credit({**cached,'stat':stats}),0)
        self.assertEqual(resident_credit({**cached,'stat':{'anon':GIB,'file':32*GIB,'kernel':3*GIB,
                              'slab_reclaimable':2*GIB,'active_file':33*GIB}}),GIB)

    def test_real_file_sampler_flows_through_inventory_and_host_meminfo(self):
        with tempfile.TemporaryDirectory() as folder:
            group=Path(folder);runtime=Runtime(config(folder),run=Mock(side_effect=AssertionError('No container calls')))
            (group/'memory.max').write_text(str(48*GIB))
            (group/'memory.current').write_text(str(36*GIB))
            (group/'memory.stat').write_text(f'anon {GIB}\nfile {34*GIB}\nkernel {GIB}\nslab_reclaimable {GIB}\n')
            wid='a'*32
            row={'Id':'owned','State':{'Running':True},'Config':{'Labels':{'org.tieract.managed':'workspace-v1','org.tieract.workspace':wid}},
                 'HostConfig':{'Memory':48*GIB,'MemorySwap':48*GIB}}
            runtime.docker=Mock(side_effect=['tieract-ws-'+wid,json.dumps([row])])
            with patch.object(Runtime,'cgroup',return_value=group):
                apps,containers=runtime.inventory()
                self.assertEqual(containers[0]['limit'],48*GIB)
                self.assertEqual(apps[wid]['stat']['anon'],GIB)
                self.assertEqual(resident_credit(containers[0]),GIB)
                (group/'memory.stat').write_text('anon broken\n')
                sample=runtime.memory_sample(row)
                self.assertIsNone(sample['stat']);self.assertEqual(resident_credit(sample),0)
                (group/'memory.max').write_text('max')
                with self.assertRaises(ResourcePolicyError):runtime.memory_sample(row)
            with patch.object(Path,'read_text',return_value='MemTotal: 134217728 kB\nMemAvailable: 125829120 kB\n'):
                self.assertEqual(runtime.host_memory(),(128*GIB,120*GIB))
            with patch.object(Path,'read_text',return_value='MemAvailable: 125829120 kB\n'):
                with self.assertRaises(ResourcePolicyError):runtime.host_memory()

    def test_runtime_total_gate_blocks_update_and_does_not_downsize(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=Runtime(config(folder),run=Mock(side_effect=AssertionError('No container calls')))
            apps={f'{i:032x}':{'workspace':f'{i:032x}','container_id':str(i),'limit':(48 if i==0 else 4)*GIB,
                  'used':36*GIB if i==0 else 0,'stat':{'anon':0,'file':36*GIB if i==0 else 0,'kernel':0},
                  'processes':{10+i:proc(10+i,engine='isaac' if i==0 else None)}} for i in range(12)}
            containers=list(apps.values())+[{'limit':GIB//4,'used':0} for _ in range(12)]
            runtime.inventory=Mock(return_value=(apps,containers));runtime.host_memory=lambda:(128*GIB,120*GIB)
            runtime.docker=Mock(side_effect=AssertionError('Must not update'))
            result=runtime.admit_native(11,65532,REQUEST)
            self.assertEqual(result['status'],'waiting');self.assertIn('总量',result['reason'])
            self.assertEqual(runtime.ledger.snapshot()['granted'],1)
            apps['0'*32]['processes'].clear();runtime.ledger.reconcile(apps)
            self.assertEqual(runtime.ledger.snapshot()['granted'],0)
            self.assertEqual(apps['0'*32]['limit'],48*GIB)
            status=runtime.native_status()
            self.assertEqual(status['actual_limit_commitment_bytes'],95*GIB)
            self.assertEqual(status['available_for_new_commitment_bytes'],33*GIB)
            runtime.docker.assert_not_called()


class LeaseTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.ledger=NativeLedger(Path(temp.name)/'ledger.json')
        self.app={'container_id':'one','limit':4*GIB,'used':0,'processes':{10:proc(10),11:proc(11,10)}}
        self.apps={'a'*32:self.app}

    def acquire(self,pid,available=120*GIB,**kw):
        return self.ledger.acquire(pid,REQUEST,self.apps,[self.app],available,
                  lambda wid,n:self.app.update(limit=n),total=128*GIB,**kw)

    def test_reused_pid_heavy_root_is_separate_from_surviving_old_child(self):
        self.acquire(10)
        self.app['processes'][10]=proc(10,started=999,engine='isaac')
        self.app['processes'][11]['ppid']=1
        self.ledger.reconcile(self.apps)
        self.assertEqual(self.ledger.snapshot()['granted'],2)
        self.assertEqual(self.ledger.entries['10:10']['members'],['11:11'])
        self.assertIn('10:999',self.ledger.entries)
        with self.assertRaises(PermissionError):self.acquire(10,peer_start=10)

    def test_dead_waiter_removed_even_with_child_and_waiting_queue_bounded(self):
        self.assertEqual(self.acquire(10,available=20*GIB)['status'],'waiting')
        del self.app['processes'][10]
        self.ledger.reconcile(self.apps)
        self.assertEqual(self.ledger.snapshot()['waiting'],0)
        self.app['processes']={p:proc(p) for p in range(100,133)}
        for pid in range(100,132):self.acquire(pid,available=20*GIB)
        self.assertEqual(self.acquire(132,available=20*GIB)['code'],'queue_full')
        self.assertEqual(len(self.ledger.entries),32)


@unittest.skipUnless(sys.platform=='linux','SO_PEERCRED tests')
class SocketTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(dir='/tmp',prefix='capacity2-');self.addCleanup(temp.cleanup)
        self.folder=Path(temp.name);self.path=str(self.folder/'socket')
        self.children=[];self.addCleanup(self.cleanup_children)

    def cleanup_children(self):
        for p in self.children:
            if p.poll() is None:p.kill()
            p.wait(timeout=3)
            for stream in (p.stdout,p.stderr):
                if stream:stream.close()

    def serve(self,runtime):
        server=AdmissionServer(self.path,runtime)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        def stop():server.shutdown();server.server_close();thread.join(3)
        self.addCleanup(stop)
        return server

    def spawn(self,code,*args):
        p=subprocess.Popen([sys.executable,'-c',code,*args],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,
                           env={**os.environ,'EMBODI_DATA_ROOT':str(self.folder),'PYTHONDONTWRITEBYTECODE':'1'})
        self.children.append(p);return p

    def test_twelve_real_peers_barrier_delayed_inventory_all_protocol_results(self):
        barrier=threading.Barrier(12);seen={};guard=threading.Lock();active=[0];peak=[0]
        class AuditedRuntime(Runtime):
            def admit_native(inner,pid,uid,request,**kw):
                self.assertEqual(uid,os.getuid())
                with guard:
                    seen[pid]=kernel_proc(pid);active[0]+=1;peak[0]=max(peak[0],active[0])
                try:
                    barrier.wait(8)
                    # Only the isolated-container UID mapping is a fixture. The
                    # socket, handlers, lock, inventory delay and ledger are real.
                    return super().admit_native(pid,65532,request,**kw)
                finally:
                    with guard:active[0]-=1
        runtime=AuditedRuntime(config(self.folder),run=Mock(side_effect=AssertionError('No Docker')))
        def inventory(**_):
            time.sleep(.5)
            apps={f'{i:032x}':{'workspace':f'{i:032x}','container_id':str(i),'limit':4*GIB,'used':0,
                                'processes':{pid:p}} for i,(pid,p) in enumerate(seen.items())}
            return apps,list(apps.values())+[{'limit':GIB//4,'used':0} for _ in range(12)]
        runtime.inventory=inventory;runtime.host_memory=lambda:(128*GIB,120*GIB)
        # Verify the fixed update through fake inspected state, no container CLI.
        states={};cpus={}
        def inspect(name,wid):
            n=states.get(wid,4*GIB)
            return {'Id':str(int(wid,16)),'State':{'Running':True},
                    'HostConfig':{'Memory':n,'MemorySwap':n,'NanoCpus':cpus.get(wid,4)*1_000_000_000}}
        def docker(*args):
            wid=args[-1].removeprefix('tieract-ws-')
            if args[1]=='--cpus': cpus[wid]=int(args[2])
            else: states[wid]=int(args[2])
        runtime.inspect_one=inspect;runtime.docker=docker
        runtime.memory_limit=lambda row:row['HostConfig']['Memory']
        self.serve(runtime)
        code="from tools.workspaces import resource_runner as r;import sys,json;r.SOCKET=sys.argv[1];print(json.dumps(r.request('native','isaac')),flush=True)"
        children=[self.spawn(code,self.path) for _ in range(12)]
        results=[]
        for p in children:
            out,err=p.communicate(timeout=12);self.assertEqual(p.returncode,0,err);results.append(json.loads(out))
        self.assertEqual(peak[0],12);self.assertEqual(len(seen),12)
        self.assertEqual(sum(r['status']=='granted' for r in results),1)
        self.assertEqual(sum(r.get('code')=='scheduler_busy' for r in results),11)
        self.assertEqual(runtime.ledger.snapshot()['granted'],1)
        print('UDS12 evidence:',json.dumps({'unique_kernel_peers':len(seen),'peak_handlers':peak[0],
              'granted':1,'explicit_busy':11,'delayed_inventory_seconds':.5}),flush=True)

    def test_thirty_two_handlers_plus_excess_responds_without_extra_worker(self):
        entered=threading.Barrier(33);release=threading.Event();calls=[]
        class Slow:
            def admit_native(inner,pid,uid,request,**kw):
                calls.append(pid);entered.wait(8);release.wait(8)
                return {'status':'waiting','reason':'test'}
        self.serve(Slow())
        with patch.object(resource_runner,'SOCKET',self.path), concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:
            futures=[pool.submit(resource_runner.request,'native','isaac') for _ in range(32)]
            try:
                entered.wait(8)
                extra=resource_runner.request('native','isaac',timeout=3)
                self.assertEqual(extra['code'],'scheduler_busy');self.assertEqual(len(calls),32)
            finally:release.set()
            self.assertTrue(all(f.result(timeout=5)['status']=='waiting' for f in futures))
        print('UDS overload evidence: 32 active handlers + explicit busy; no 33rd worker',flush=True)

    def test_slow_request_heartbeats_and_late_grant_never_executes(self):
        class Slow:
            def admit_native(inner,*args,**kw):
                time.sleep(2.4);return {'status':'granted'}
        self.serve(Slow());waits=[]
        with patch.object(resource_runner,'SOCKET',self.path):
            result=resource_runner.request('native','isaac',on_wait=lambda r:waits.append(time.monotonic()))
        self.assertEqual(result['status'],'granted');self.assertGreaterEqual(len(waits),2)
        now=[0.]
        def late(*_):now[0]=2.;return {'status':'granted'}
        with patch.dict(os.environ,{'EMBODI_DATA_ROOT':str(self.folder)}):
            with self.assertRaises(TimeoutError):
                resource_runner.wait_for_admission('native','isaac',call=late,timeout=1,clock=lambda:now[0])
        self.assertFalse(list(self.folder.glob('.runtime/resource-wait/*')))

    def test_real_uds_deadline_prevents_command_after_delayed_grant(self):
        finished=threading.Event()
        class Slow:
            def admit_native(inner,*args,**kw):
                time.sleep(.35);finished.set();return {'status':'granted'}
        self.serve(Slow());marker=self.folder/'late-sdk'
        code="from tools.workspaces import resource_runner as r;import sys,pathlib;r.SOCKET=sys.argv[1];r.wait_for_admission('native','isaac',timeout=.1);pathlib.Path(sys.argv[2]).touch()"
        child=self.spawn(code,self.path,str(marker));out,err=child.communicate(timeout=3)
        self.assertNotEqual(child.returncode,0);self.assertIn('TimeoutError',err)
        self.assertTrue(finished.wait(2));self.assertFalse(marker.exists())
        self.assertFalse(list(self.folder.glob('.runtime/resource-wait/*')))

    def test_eof_is_terminal_and_pending_first_write_failure_never_audits(self):
        handler=object.__new__(NativeHandler)
        handler.request=Mock();handler.request.getsockopt.return_value=struct.pack('3i',os.getpid(),os.getuid(),0)
        handler.rfile=io.BytesIO(json.dumps(REQUEST).encode()+b'\n')
        handler.wfile=Mock();handler.wfile.write.side_effect=BrokenPipeError()
        handler.server=Mock();handler.handle();handler.server.runtime.admit_native.assert_not_called()
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as server:
            server.bind(self.path);server.listen(2);calls=[]
            def closed():
                c,_=server.accept();calls.append(1)
                with c:c.recv(1024)
            t=threading.Thread(target=closed);t.start()
            with patch.object(resource_runner,'SOCKET',self.path),patch.dict(os.environ,{'EMBODI_DATA_ROOT':str(self.folder)}):
                with self.assertRaisesRegex(RuntimeError,'提前关闭'):
                    resource_runner.wait_for_admission('native','isaac')
            t.join(2);self.assertEqual(calls,[1])

    def test_cancelled_runner_removes_dead_waiter_but_retains_live_old_worker(self):
        old=self.spawn('import time;time.sleep(30)')
        runtime=Runtime(config(self.folder),run=Mock(side_effect=AssertionError('No Docker')))
        app={'workspace':'a'*32,'container_id':'one','limit':48*GIB,'used':0,'processes':{old.pid:kernel_proc(old.pid)}}
        apps={'a'*32:app}
        runtime.ledger.acquire(old.pid,REQUEST,apps,[app],120*GIB,Mock(side_effect=AssertionError()),total=128*GIB)
        tracked=[old.pid]
        def inventory(**_):
            app['processes']={pid:p for pid in tracked if (p:=kernel_proc(pid)) is not None}
            return apps,[app]
        runtime.inventory=inventory;runtime.host_memory=lambda:(128*GIB,60*GIB)
        class Adapter:
            def admit_native(inner,pid,uid,request,**kw):
                if pid not in tracked:tracked.append(pid)
                return runtime.admit_native(pid,65532,request,**kw)
        self.serve(Adapter());marker=self.folder/'SDK-MUST-NOT-RUN'
        code="from tools.workspaces import resource_runner as r;import sys;r.SOCKET=sys.argv[1];sys.argv=['runner','--kind','native','--engine','isaac','--',sys.executable,'-c','from pathlib import Path;Path('+repr(sys.argv[2])+').touch()'];raise SystemExit(r.main())"
        child=self.spawn(code,self.path,str(marker))
        deadline=time.monotonic()+5
        while runtime.ledger.snapshot()['waiting']<1 and time.monotonic()<deadline:time.sleep(.01)
        self.assertEqual(runtime.ledger.snapshot()['waiting'],1)
        child.terminate();child.communicate(timeout=3)
        with runtime.lock: runtime.ledger.reconcile(inventory()[0])
        self.assertEqual(runtime.ledger.snapshot()['granted'],1)
        self.assertEqual(runtime.ledger.snapshot()['waiting'],0)
        self.assertIsNone(old.poll());self.assertFalse(marker.exists())
        self.assertEqual(app['limit'],48*GIB)
        self.assertFalse(list(self.folder.glob('.runtime/resource-wait/*.json')))

    def test_disconnect_after_pending_does_not_release_live_grant(self):
        runtime=Runtime(config(self.folder),run=Mock(side_effect=AssertionError('No Docker')))
        audit=threading.Event();release=threading.Event();tracked=[]
        app={'workspace':'a'*32,'container_id':'one','limit':48*GIB,'used':0,'processes':{}}
        def inventory(**_):
            audit.set();release.wait(5)
            app['processes']={pid:p for pid in tracked if (p:=kernel_proc(pid)) is not None}
            return {'a'*32:app},[app]
        runtime.inventory=inventory;runtime.host_memory=lambda:(128*GIB,120*GIB)
        cpu={'value':4}
        def inspect(name,wid):
            app={'workspace':wid,'container_id':'one','limit':48*GIB,'used':0,'processes':{pid:kernel_proc(pid) for pid in tracked}}
            apps,_=inventory(processes=True);runtime_apps=apps;app=runtime_apps['a'*32]
            return {'Id':'one','State':{'Running':True},
                    'HostConfig':{'Memory':48*GIB,'MemorySwap':48*GIB,'NanoCpus':cpu['value']*1_000_000_000}}
        def docker(*args):
            if args[1]=='--cpus': cpu['value']=int(args[2])
        runtime.inspect_one=inspect;runtime.docker=docker
        class Adapter:
            def admit_native(inner,pid,uid,request,**kw):
                tracked.append(pid);return runtime.admit_native(pid,65532,request,**kw)
        self.serve(Adapter())
        code="import socket,json,time,sys;s=socket.socket(socket.AF_UNIX);s.connect(sys.argv[1]);s.sendall(b'{\"kind\":\"native\",\"engine\":\"isaac\"}\\n');s.recv(4096);s.close();print('disconnected',flush=True);time.sleep(30)"
        child=self.spawn(code,self.path);self.assertEqual(child.stdout.readline().strip(),'disconnected')
        self.assertTrue(audit.wait(3));release.set()
        deadline=time.monotonic()+3
        while runtime.ledger.snapshot()['granted']<1 and time.monotonic()<deadline:time.sleep(.01)
        self.assertEqual(runtime.ledger.snapshot()['granted'],1)
        runtime.ledger=NativeLedger(runtime.ledger.path)
        with runtime.lock: runtime.ledger.reconcile(inventory()[0])
        self.assertEqual(runtime.ledger.snapshot()['granted'],1)
        child.terminate();child.communicate(timeout=3)
        runtime.ledger.reconcile(inventory()[0]);self.assertEqual(runtime.ledger.snapshot()['granted'],0)


if __name__=='__main__':unittest.main()
