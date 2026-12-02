import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('tieract_runtime', Path(__file__).resolve().parents[1] / 'tools/workspaces/runtime_service.py')
module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)


class RuntimeBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        def run(args, **kwargs):
            self.calls.append(args)
            return SimpleNamespace(returncode=0, stdout='', stderr='')
        self.runtime = module.Runtime({'app_image': 'sha256:'+'a'*64, 'proxy_image': 'sha256:'+'b'*64,
            'max_workspaces': 2, 'data_root': '/var/lib/tieract-workspaces', 'app_root': '/opt/app',
            'memory_bytes': 48*1024**3, 'reserve_bytes':16*1024**3, 'cpus': 4, 'pids':512,
            'gateway_gid':1002, 'origin':'https://tieract.test', 'gpu':True,
            'readonly_mounts':[['/opt/reviewed-release','/opt/app']]}, run=run)

    def test_request_cannot_supply_docker_options_mounts_commands_or_ids(self):
        for request in ({'op':'create','workspace_id':'../legacy'}, {'op':'exec','workspace_id':'a'*32},
                        {'op':'create','workspace_id':'a'*32,'command':['sh']},
                        {'op':'create','workspace_id':'a'*32,'mounts':['/']},
                        {'op':'create','workspace_id':'--privileged'}, {'op':'prune'}):
            with self.assertRaises(ValueError): self.runtime.handle(request)
        self.assertEqual(self.calls, [])

    def test_docker29_missing_container_is_absence_but_other_errors_are_not(self):
        name='tieract-ws-'+'a'*32
        for message in ('Error: No such object: '+name,'error: no such object: '+name,'Error response from daemon: No such container: '+name):
            self.runtime.run=lambda *args,**kwargs:SimpleNamespace(returncode=1,stdout='',stderr=message)
            self.assertIsNone(self.runtime.inspect_one(name,'a'*32))
        for message in ('permission denied','error: no such object: another-container','Cannot connect to the Docker daemon'):
            self.runtime.run=lambda *args,**kwargs:SimpleNamespace(returncode=1,stdout='',stderr=message)
            with self.assertRaises(RuntimeError):self.runtime.inspect_one(name,'a'*32)

    def test_fixed_app_has_no_network_host_credentials_or_shared_data(self):
        proxy, app = self.runtime.create_args('a'*32)
        self.assertEqual(app[app.index('--network')+1], 'none')
        self.assertEqual(proxy[proxy.index('--network')+1], 'tieract-workspaces')
        self.assertEqual(proxy[proxy.index('--pids-limit')+1], '256')
        self.assertEqual(proxy[proxy.index('--restart')+1], 'on-failure:5')
        self.assertIn('65532:65532', app)
        self.assertIn('no-new-privileges:true', app)
        self.assertIn('--read-only', app)
        self.assertIn('ALL', app)
        for forbidden in ('docker.sock','--privileged','--network=host','/root/.codex','/home/tieract/.codex'):
            self.assertNotIn(forbidden, ' '.join(app + proxy))
        env = [app[i+1] for i,x in enumerate(app) if x == '--env']
        self.assertIn('HOME=/workspace/private/home', env)
        self.assertIn('CODEX_HOME=/workspace/private/home/.codex', env)
        self.assertIn('PYTHONPYCACHEPREFIX=/workspace/private/home/.cache/python/pycache', env)
        self.assertNotIn('PYTHONDONTWRITEBYTECODE=1', env)
        self.assertFalse(any('KEY=' in value or 'TOKEN=' in value or 'PASSWORD=' in value for value in env))
        self.assertEqual(app[-1], 'sha256:'+'a'*64)

    def test_distinct_workspace_mounts_and_only_own_container_stop(self):
        _, a = self.runtime.create_args('a'*32); _, b = self.runtime.create_args('b'*32)
        self.assertIn('tieract-data-'+'a'*32, ' '.join(a))
        self.assertNotIn('tieract-data-'+'a'*32, ' '.join(b))
        self.runtime.inspect_one = lambda name, wid: (_ for _ in ()).throw(PermissionError('ownership mismatch'))
        with self.assertRaises(PermissionError): self.runtime.stop('a'*32)
        self.assertEqual(self.calls, [])

    def test_create_distinguishes_live_adoption_proxy_repair_and_new_backend(self):
        wid='a'*32
        running={'running':True,'backend_url':'http://127.0.0.1:19001'}
        self.runtime.inspect=lambda _:running
        self.assertIs(self.runtime.create(wid)['backend_created'],False)
        self.assertEqual(self.calls,[])

        snapshots=iter([{'running':False,'status':'running'},running])
        self.runtime.inspect=lambda _:next(snapshots)
        self.runtime.inspect_one=lambda name,_:({'State':{'Running':True}} if name.startswith('tieract-ws-') else None)
        self.assertIs(self.runtime.create(wid)['backend_created'],False)
        self.assertEqual(len(self.calls),1)
        self.assertIn('tieract-egress-'+wid,self.calls[0])
        self.assertNotIn('tieract-ws-'+wid,self.calls[0])

        self.calls.clear()
        snapshots=iter([{'running':False,'status':'not_started'},running])
        self.runtime.inspect=lambda _:next(snapshots)
        self.runtime.inspect_one=lambda *args:None
        self.runtime.volume=lambda _:None
        with patch.object(module.Path,'read_text',return_value='MemTotal: 134217728 kB\nMemAvailable: 125829120 kB\n'):
            self.assertIs(self.runtime.create(wid)['backend_created'],True)
        self.assertEqual(sum('run' in args for args in self.calls),2)


if __name__ == '__main__': unittest.main()
