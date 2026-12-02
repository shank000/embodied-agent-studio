"""Loader contract checks; fake RPC workers never import Isaac or start a GPU."""
import os
from pathlib import Path
import platform
import sys
import tempfile
import unittest
from unittest.mock import patch

from server import native_environment as native
from server.backends.process_backend import ProcessBackend, ROOT
from tests.test_backend_process import FAKE_RUNTIME


class NativeEnvironmentTests(unittest.TestCase):
    def test_all_isaac_arm_launches_preserve_their_environment_without_mutating_it(self):
        base = {'LD_PRELOAD':'/custom/one.so', 'TORCHINDUCTOR_CACHE_DIR':'/private/cache', 'SDK_SETTING':'retain'}
        with patch.object(native.sys,'platform','linux'), patch.object(native.platform,'machine',return_value='aarch64'), \
             patch.object(native.Path,'is_file',return_value=True):
            for engine in native.ISAAC_ENGINES:
                env = native.native_environment(engine, base)
                self.assertEqual(env['LD_PRELOAD'],native.ARM_LIBGOMP+':/custom/one.so')
                self.assertEqual(env['TORCHINDUCTOR_CACHE_DIR'],'/private/cache')
                self.assertEqual(env['SDK_SETTING'],'retain')
                self.assertEqual(native.native_environment(engine,env),env)
        self.assertEqual(base['LD_PRELOAD'],'/custom/one.so')

    def test_non_arm_non_linux_and_other_engines_do_not_change_loader_settings(self):
        for system,machine,engine in [('win32','ARM64','isaacsim'),('linux','x86_64','omnigibson'),
                                     ('darwin','arm64','isaacsim'),('linux','aarch64','genesis'),
                                     ('linux','aarch64','isaac')]:
            with self.subTest(system=system,machine=machine,engine=engine), \
                 patch.object(native.sys,'platform',system),patch.object(native.platform,'machine',return_value=machine), \
                 patch.object(native.Path,'is_file',side_effect=AssertionError('No unrelated SDK probe')):
                self.assertEqual(native.native_environment(engine,{'LD_PRELOAD':'keep'}),{'LD_PRELOAD':'keep'})

    def test_literal_lib_path_is_required_even_if_usr_lib_alias_was_present(self):
        with patch.object(native.sys,'platform','linux'),patch.object(native.platform,'machine',return_value='aarch64'), \
             patch.object(native.Path,'is_file',return_value=True):
            actual=native.native_environment('omnigibson',{'LD_PRELOAD':'/usr/lib/aarch64-linux-gnu/libgomp.so.1'})
        self.assertEqual(actual['LD_PRELOAD'].split(':')[0],native.ARM_LIBGOMP)

    def test_missing_container_library_fails_explicitly_without_disabling_sdk_check(self):
        with patch.object(native.sys,'platform','linux'),patch.object(native.platform,'machine',return_value='aarch64'), \
             patch.object(native.Path,'is_file',return_value=False):
            with self.assertRaisesRegex(ValueError,'libgomp1'):
                native.native_environment('omnigibson',{})

    @unittest.skipUnless(sys.platform=='linux' and platform.machine().lower() in ('aarch64','arm64')
                         and Path(native.ARM_LIBGOMP).is_file(), 'Real Linux ARM loader required')
    def test_actual_rpc_child_has_libgomp_mapped_before_native_import_for_each_isaac_engine(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'fake.py'
            code=FAKE_RUNTIME.replace('__PROJECT_ROOT__',repr(str(ROOT)))
            code=code.replace("return {'model': self.model_id", "return {'preload':os.environ.get('LD_PRELOAD'), 'mapped':'libgomp' in open('/proc/self/maps').read(), 'model': self.model_id")
            path.write_text(code,encoding='utf-8')
            for engine in native.ISAAC_ENGINES:
                with self.subTest(engine=engine),patch.dict(os.environ,{'LD_PRELOAD':''}), \
                     patch('server.backends.process_backend.runtime_command',return_value=[sys.executable,'-u',str(path),'--engine','genesis']):
                    backend=ProcessBackend(engine)
                    try:
                        self.assertTrue(backend.state()['mapped'])
                        self.assertEqual(backend.state()['preload'],native.ARM_LIBGOMP)
                        self.assertEqual(os.environ['LD_PRELOAD'],'')
                    finally:backend.close()
                    self.assertIsNotNone(backend.process.poll())


    def test_alfworld_guest_child_uses_private_executable_temp_without_mutating_parent(self):
        import subprocess
        with tempfile.TemporaryDirectory() as folder:
            base = {**os.environ, 'TIERACT_WORKSPACE':'1', 'HOME':folder, 'TMPDIR':'/tmp'}
            environment = native.native_environment('alfworld', base)
            result = subprocess.run([sys.executable, '-c', 'import tempfile; print(tempfile.gettempdir())'],
                                    env=environment, capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout.strip(), str(Path(folder)/'.cache/embodiworks/alfworld/tmp'))
            self.assertEqual(base['TMPDIR'], '/tmp')
            self.assertTrue(Path(result.stdout.strip()).is_dir())

    def test_temp_override_does_not_affect_host_or_other_engines(self):
        base = {'TMPDIR':'/chosen/temp', 'HOME':'/not-created-by-this-test'}
        self.assertEqual(native.native_environment('alfworld', base), base)
        other = {**base, 'TIERACT_WORKSPACE':'1'}
        self.assertEqual(native.native_environment('genesis', other), other)


if __name__=='__main__':unittest.main()
