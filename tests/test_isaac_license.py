"""Existing consent propagation and prompt-free failure; never start Kit."""
import ast
import importlib.util
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from server.backends.isaac_backend import IsaacSimulation, require_kit_license

ROOT=Path(__file__).resolve().parents[1]


class KitConsentTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.sdk=Path(temp.name)/'sdk';(self.sdk/'kit').mkdir(parents=True)
        self.spec=SimpleNamespace(origin=str(self.sdk/'__init__.py'))
        self.enterContext(patch.dict(os.environ,{'OMNI_KIT_ACCEPT_EULA':'NO'}))

    def test_missing_or_declined_consent_fails_without_prompt_or_writing_acceptance(self):
        for value in ('NO','','true',' YES '):
            with self.subTest(value=value),patch.dict(os.environ,{'OMNI_KIT_ACCEPT_EULA':value}), \
                 patch('builtins.input',side_effect=AssertionError('RPC must not prompt')):
                before=dict(os.environ)
                with self.assertRaisesRegex(ValueError,'未收到.*许可配置'):
                    require_kit_license(self.spec)
                self.assertEqual(before,dict(os.environ))
                self.assertFalse((self.sdk/'kit/EULA_ACCEPTED').exists())

    def test_existing_explicit_environment_values_are_recognized_not_rewritten(self):
        for value in ('YES','yes','Y','1'):
            with self.subTest(value=value),patch.dict(os.environ,{'OMNI_KIT_ACCEPT_EULA':value}):
                before=dict(os.environ);require_kit_license(self.spec)
                self.assertEqual(before,dict(os.environ))
                self.assertEqual(list((self.sdk/'kit').iterdir()),[])

    def test_installed_sdk_marker_is_preserved_and_other_sdk_does_not_inherit_it(self):
        marker=self.sdk/'kit/EULA_ACCEPTED';marker.write_text('yes\n',encoding='utf-8')
        before=marker.read_bytes();require_kit_license(self.spec)
        self.assertEqual(marker.read_bytes(),before)
        with self.assertRaisesRegex(ValueError,'许可配置'):
            require_kit_license(SimpleNamespace(origin=str(self.sdk.parent/'other-sdk/__init__.py')))

    def test_sim_constructor_rejects_before_importing_torch_or_kit(self):
        class KitSimulation(IsaacSimulation):ENGINE_ID='isaacsim'
        with patch('server.backends.isaac_backend.importlib.util.find_spec',return_value=self.spec), \
             patch('builtins.input',side_effect=AssertionError('must not prompt')):
            with self.assertRaisesRegex(ValueError,'许可配置'):
                KitSimulation(render=False)

    @unittest.skipUnless((ROOT/'.venv-isaacsim/lib/python3.12/site-packages/isaacsim/kit/kit_app.py').is_file(), 'installed Kit source required')
    def test_actual_installed_sdk_check_returns_without_prompt_for_explicit_consent(self):
        source=ROOT/'.venv-isaacsim/lib/python3.12/site-packages/isaacsim/kit/kit_app.py'
        function=next(n for n in ast.parse(source.read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='check_eula')
        namespace={'os':os,'__file__':str(source)}
        exec(compile(ast.Module(body=[function],type_ignores=[]),str(source),'exec'),namespace)
        with patch.dict(os.environ,{'OMNI_KIT_ACCEPT_EULA':'YES'}), \
             patch('builtins.input',side_effect=AssertionError('must not prompt')), \
             patch('builtins.open',side_effect=AssertionError('must not write marker')):
            namespace['check_eula']()


class LauncherConsentTests(unittest.TestCase):
    def setUp(self):
        source=Path(os.environ.get('TIERACT_TEST_LICENSE_RUNTIME_SOURCE',ROOT/'tools/workspaces/runtime_service.py'))
        spec=importlib.util.spec_from_file_location('license_runtime_test',source)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        self.config={'app_image':'sha256:'+'a'*64,'proxy_image':'sha256:'+'b'*64,
                     'max_workspaces':2,'data_root':'/var/lib/tieract-workspaces','app_root':'/opt/app',
                     'memory_bytes':48*1024**3,'reserve_bytes':16*1024**3,'cpus':4,'pids':512,
                     'gateway_gid':1002,'origin':'https://example.test','gpu':True,'readonly_mounts':[]}
        self.runtime=module.Runtime(self.config,run=lambda *a,**k:(_ for _ in ()).throw(AssertionError('no Docker calls')))

    def environment(self):
        _,args=self.runtime.create_args('a'*32)
        return dict(args[i+1].split('=',1) for i,x in enumerate(args) if x=='--env')

    def test_default_does_not_accept_or_copy_host_consent_explicit_config_is_forwarded(self):
        with patch.dict(os.environ,{'OMNI_KIT_ACCEPT_EULA':'YES'}):
            self.assertNotIn('OMNI_KIT_ACCEPT_EULA',self.environment())
        for value in ('YES','NO'):
            self.config['runtime_environment']={'OMNI_KIT_ACCEPT_EULA':value}
            self.assertEqual(self.environment()['OMNI_KIT_ACCEPT_EULA'],value)

    def test_unreviewed_values_variables_and_request_config_remain_rejected(self):
        for values in ({'OMNI_KIT_ACCEPT_EULA':'maybe'},{'OMNI_KIT_ACCEPT_EULA':True},{'LD_PRELOAD':'/bad.so'}):
            self.config['runtime_environment']=values
            with self.assertRaises(ValueError):self.environment()
        with self.assertRaises(ValueError):
            self.runtime.handle({'op':'create','workspace_id':'a'*32,'runtime_environment':{'OMNI_KIT_ACCEPT_EULA':'YES'}})


if __name__=='__main__':unittest.main()
