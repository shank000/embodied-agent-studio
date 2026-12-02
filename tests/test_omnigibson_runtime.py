"""Readiness and launch contracts; no SDK or licensed assets are loaded."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from server import omnigibson, simulators
from tools import omnigibson_setup


class OmniGibsonRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='og-runtime-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.python = self.root/'environment'/'python.exe'
        self.python.parent.mkdir()
        self.python.write_bytes(b'fixture only, never executed')
        self.source, self.data = self.root/'BEHAVIOR-1K', self.root/'data'
        (self.source/'OmniGibson/omnigibson').mkdir(parents=True)
        (self.source/'bddl3').mkdir()
        for folder, version in [('behavior-1k-assets', '3.9.0'), ('omnigibson-robot-assets', '3.8.2')]:
            path = self.data/folder
            path.mkdir(parents=True)
            (path/'VERSION').write_text(version)
        (self.data/'omnigibson.key').write_bytes(b'test fixture; not a real key')
        scene = self.data/'2026-challenge-task-instances/scenes/house_double_floor_lower/json'
        scene.mkdir(parents=True)
        (scene/'house_double_floor_lower_task_picking_up_trash_0_0_template.json').write_text('{}')
        self.config = {'schema_version': omnigibson.SCHEMA, 'kind': 'native', 'python': str(self.python),
                       'source_root': str(self.source), 'data_path': str(self.data)}
        self.probe = {'signature': omnigibson._signature(self.config), 'packages_ready': True,
                      'revision': omnigibson.REVISION, 'gpu': {'name': 'NVIDIA RTX test', 'memory_mib': 24576}}

    def readiness(self, config=None, memory=64, platform='linux'):
        # This complete native-runtime fixture represents a supported Linux
        # host, regardless of the operating system running the contract tests.
        with patch.object(omnigibson.sys, 'platform', platform), \
             patch.object(omnigibson, 'total_memory_gib', return_value=memory):
            return omnigibson.readiness(config or {**self.config, 'probe': self.probe})

    def test_readiness_never_launches_sdk_and_distinguishes_unverified_native_run(self):
        with patch.object(subprocess, 'Popen', side_effect=AssertionError('No subprocess for catalog')):
            result = self.readiness()
        self.assertTrue(result['ready'])
        self.assertEqual(result['native_validation'], 'not_recorded')
        self.assertIn('仍待验收', result['message'])

    def test_readiness_reports_selected_runtime_file_with_environment_override(self):
        default = self.root/'runtime.json'
        default.write_text(json.dumps(self.config))
        # Use cwd for the relative-path case, including Windows with a temp
        # directory on a different drive. No SDK or subprocess is started.
        with tempfile.TemporaryDirectory(prefix='og-selected-', dir=Path.cwd()) as folder, \
             patch.object(omnigibson, 'RUNTIME_FILE', default), \
             patch.object(subprocess, 'Popen', side_effect=AssertionError('No SDK probe')):
            selected = Path(folder)/'research-runtime.json'
            selected.write_text(json.dumps(self.config))
            for value in (str(selected), os.path.relpath(selected), None):
                with self.subTest(path=value), patch.dict(os.environ):
                    if value is None:
                        os.environ.pop('EMBODI_OMNIGIBSON_RUNTIME', None)
                    else:
                        os.environ['EMBODI_OMNIGIBSON_RUNTIME'] = value
                    self.assertEqual(omnigibson.runtime_config(), self.config)
                    entry = next(x for x in omnigibson.readiness()['checks'] if x['id'] == 'configuration')
                    self.assertEqual(entry['status'], 'passed')
                    self.assertEqual(entry['detail'], str(Path(value) if value else default))

    def test_missing_override_does_not_fall_back_to_existing_default(self):
        default, missing = self.root/'runtime.json', self.root/'missing-research.json'
        default.write_text(json.dumps(self.config))
        with patch.object(omnigibson, 'RUNTIME_FILE', default), \
             patch.dict(os.environ, {'EMBODI_OMNIGIBSON_RUNTIME': str(missing)}), \
             patch.object(subprocess, 'Popen', side_effect=AssertionError('No SDK probe')):
            self.assertIsNone(omnigibson.runtime_config())
            entry = next(x for x in omnigibson.readiness()['checks'] if x['id'] == 'configuration')
            self.assertEqual(entry['status'], 'missing')
            self.assertIn(str(missing), entry['detail'])
            self.assertNotIn(str(default), entry['detail'])

    def test_macos_remains_unavailable_even_with_complete_runtime_fixture(self):
        with patch.object(subprocess, 'Popen', side_effect=AssertionError('No subprocess for catalog')):
            result = self.readiness(platform='darwin')
        self.assertFalse(result['ready'])
        missing = [item for item in result['checks'] if item['status'] != 'passed']
        self.assertEqual(missing, [{'id': 'os', 'label': 'Windows / Linux', 'status': 'missing', 'detail': 'darwin'}])
        self.assertEqual(result['native_validation'], 'not_recorded')
        self.assertIn('不会改用其他引擎', result['message'])

    def test_low_resources_remain_unavailable_with_specific_reasons(self):
        self.probe['gpu']['memory_mib'] = 8192
        result = self.readiness(memory=15.8)
        self.assertFalse(result['ready'])
        missing = {item['id']: item['detail'] for item in result['checks'] if item['status'] != 'passed'}
        self.assertIn('15.8', missing['ram'])
        self.assertIn('8192', missing['gpu'])

    def test_changed_interpreter_invalidates_stored_dependency_probe(self):
        self.python.write_bytes(b'changed')
        result = self.readiness()
        self.assertFalse(result['ready'])
        self.assertEqual(next(x for x in result['checks'] if x['id'] == 'dependencies')['status'], 'missing')

    def test_cached_probe_reuses_matching_result_without_starting_an_interpreter(self):
        config = self.config | {'probe': self.probe}
        with patch.object(omnigibson, 'probe_runtime', side_effect=AssertionError('cached probe must not run')):
            self.assertEqual(omnigibson.probe_runtime_cached(config), self.probe)

    def test_cached_probe_refreshes_missing_stale_or_incomplete_results(self):
        changed = {**self.probe, 'signature': {**self.probe['signature'], 'mtime_ns': -1}}
        incomplete = {**self.probe, 'packages_ready': False}
        fresh = {**self.probe, 'signature': omnigibson._signature(self.config)}
        cases = (self.config, self.config | {'probe': changed}, self.config | {'probe': incomplete})
        for config in cases:
            with self.subTest(config=config), \
                 patch.object(omnigibson, 'probe_runtime', return_value=fresh) as probe:
                self.assertEqual(omnigibson.probe_runtime_cached(config), fresh)
            probe.assert_called_once_with(config)

    def test_cached_research_probe_requires_successful_cpu_jit_evidence(self):
        saved = {**self.probe, 'revision': omnigibson.COMPAT_REVISION}
        config = self.config | {'profile': omnigibson.COMPAT_PROFILE, 'probe': saved}
        fresh = {**saved, 'cpp_compiler': {'ready': True, 'compiler': 'g++', 'torch': '2.11.0+cu130',
                                          'scope': 'cpu_inductor_compile_and_execute'}}
        with patch.object(omnigibson.sys, 'platform', 'linux'), \
             patch.object(omnigibson, 'probe_runtime', return_value=fresh) as probe:
            self.assertEqual(omnigibson.probe_runtime_cached(config), fresh)
        probe.assert_called_once_with(config)
        with patch.object(omnigibson.sys, 'platform', 'linux'), \
             patch.object(omnigibson, 'probe_runtime', side_effect=AssertionError('complete probe must be reused')):
            self.assertEqual(omnigibson.probe_runtime_cached(config | {'probe': fresh}), fresh)

    def test_missing_asset_version_does_not_claim_readiness(self):
        (self.data/'behavior-1k-assets/VERSION').unlink()
        self.assertFalse(self.readiness()['ready'])

    def test_unknown_config_and_shell_interpreters_are_rejected(self):
        for config in [[], self.config|{'command': 'powershell'}, self.config|{'python': str(self.root/'cmd.exe')},
                       self.config|{'python': 'relative/python'}, self.config|{'kind': 'wsl'}, self.config|{'probe': []}]:
            with self.subTest(config=config), self.assertRaises(ValueError):
                omnigibson.validate_config(config)

    def test_probe_checks_pinned_source_and_package_origin_without_importing_sdk(self):
        packages = {'python': [3, 11], 'omnigibson': '3.9.3', 'isaacsim': '5.1.0.0', 'bddl': str(self.source/'bddl3/bddl/__init__.py'),
                    'sdk_origin': str(self.source/'OmniGibson/omnigibson/__init__.py'), 'pillow': '11.0.0', 'torch': '2.7.0+cu128'}
        responses = [subprocess.CompletedProcess([], 0, json.dumps(packages), ''),
                     subprocess.CompletedProcess([], 0, omnigibson.REVISION+'\n', ''),
                     subprocess.CompletedProcess([], 0, 'NVIDIA RTX fixture, 24576\n', '')]
        with patch.object(subprocess, 'run', side_effect=responses) as run, patch.dict('os.environ', {'OMNIGIBSON_GPU_ID': '0'}):
            probe = omnigibson.probe_runtime(self.config)
        self.assertTrue(probe['packages_ready'])
        self.assertEqual(probe['gpu']['memory_mib'], 24576)
        self.assertEqual(run.call_args_list[0].args[0][:3], [str(self.python), '-I', '-c'])
        self.assertNotIn('import omnigibson', run.call_args_list[0].args[0][3])
        self.assertFalse(any(call.kwargs.get('shell') for call in run.call_args_list))

    def test_wrong_dependency_or_source_revision_fails_before_registration(self):
        packages = {'python': [3, 12], 'omnigibson': '3.9.3', 'isaacsim': '6.0.1.0'}
        with patch.object(subprocess, 'run', side_effect=[subprocess.CompletedProcess([], 0, json.dumps(packages), ''),
                                                        subprocess.CompletedProcess([], 0, 'other\n', '')]):
            with self.assertRaisesRegex(ValueError, '版本不匹配'):
                omnigibson.probe_runtime(self.config)

    def test_gb10_unavailable_nvml_memory_uses_selected_cuda_device(self):
        gpu = {'name': 'NVIDIA GB10', 'memory_mib': 124608,
               'unified_memory': True, 'source': 'cuda_driver'}
        responses = [subprocess.CompletedProcess([], 0, 'NVIDIA RTX fixture, 24576\nNVIDIA GB10, [N/A]\n', ''),
                     subprocess.CompletedProcess([], 0, json.dumps(gpu), '')]
        with patch.object(subprocess, 'run', side_effect=responses) as run, \
             patch.dict('os.environ', {'OMNIGIBSON_GPU_ID': '1'}):
            actual = omnigibson._probe_gpu(str(self.python), {})
        self.assertEqual(actual, gpu)
        self.assertEqual(run.call_args_list[-1].args[0][-1], '1')
        self.probe['gpu'] = actual
        result = self.readiness()
        self.assertTrue(result['ready'])
        self.assertIn('统一内存', next(x['detail'] for x in result['checks'] if x['id'] == 'gpu'))

    def test_gpu_inventory_failure_does_not_claim_capacity(self):
        with patch.object(subprocess, 'run', side_effect=OSError('driver unavailable')), \
             patch.dict('os.environ', {'OMNIGIBSON_GPU_ID': '0'}):
            self.assertEqual(omnigibson._probe_gpu(str(self.python), {}), {})
        with patch.object(subprocess, 'run') as run, patch.dict('os.environ', {'OMNIGIBSON_GPU_ID': '-1'}):
            self.assertEqual(omnigibson._probe_gpu(str(self.python), {}), {})
            run.assert_not_called()

    def test_register_preserves_existing_unknown_configuration(self):
        marker = self.root/'runtime.json'
        original = b'{"future-schema": true}'
        marker.write_bytes(original)
        with patch.object(omnigibson, 'RUNTIME_FILE', marker), patch.object(omnigibson, 'probe_runtime', return_value=self.probe):
            with self.assertRaisesRegex(ValueError, '未知字段'):
                omnigibson.configure(self.config, replace=True)
        self.assertEqual(marker.read_bytes(), original)

    def test_registered_paths_are_preserved_and_read_only_check_does_not_write(self):
        marker = self.root/'config/runtime.json'
        with patch.object(omnigibson, 'RUNTIME_FILE', marker), patch.object(omnigibson, 'probe_runtime', return_value=self.probe), \
             patch.object(omnigibson.sys, 'platform', 'linux'), \
             patch.object(omnigibson, 'total_memory_gib', return_value=64):
            self.assertTrue(omnigibson.configure(self.config)['ready'])
            before = marker.read_bytes()
            with patch.object(omnigibson_setup, 'probe_runtime', return_value=self.probe), patch('builtins.print'):
                self.assertEqual(omnigibson_setup.main(['--check']), 0)
            self.assertEqual(marker.read_bytes(), before)

    def test_launch_reuses_matching_probe_and_uses_exact_configured_interpreter(self):
        config = self.config | {'probe': self.probe}
        info = config | {'installed': True, 'readiness': {'ready': True, 'checks': []}}
        with patch.object(simulators, 'runtime_info', return_value=info), \
             patch.object(omnigibson, 'runtime_config', return_value=config), \
             patch.object(omnigibson, 'probe_runtime', side_effect=AssertionError('cached probe must not run')) as probe, \
             patch.object(omnigibson, 'readiness', return_value={'ready': True, 'checks': []}):
            command = simulators.runtime_command('omnigibson', generation_base=9)
        probe.assert_not_called()
        self.assertEqual(command[0], str(self.python))
        self.assertEqual(command[-4:], ['--engine', 'omnigibson', '--generation-base', '9'])

    def test_guest_namespace_missing_compiler_invalidates_host_probe_without_launching(self):
        config = self.config | {'profile': omnigibson.COMPAT_PROFILE}
        probe = self.probe | {'revision': omnigibson.COMPAT_REVISION}
        with patch.object(omnigibson.shutil, 'which', return_value=None), \
             patch.object(subprocess, 'Popen', side_effect=AssertionError('Catalog must not compile')):
            status = self.readiness(config | {'probe': probe})
        self.assertFalse(status['ready'])
        missing = next(x for x in status['checks'] if x['id'] == 'cpp_compiler')
        self.assertEqual(missing['status'], 'missing')
        self.assertIn('宿主机已有 g++ 不能代替容器依赖', missing['detail'])
        self.assertEqual(status['native_validation'], 'not_recorded')
        with patch.object(omnigibson.shutil, 'which', return_value='/usr/bin/g++'), \
             patch.object(subprocess, 'Popen', side_effect=AssertionError('Catalog must not compile')):
            recovered = self.readiness(config | {'probe': probe})
        self.assertTrue(recovered['ready'])
        self.assertEqual(recovered['native_validation'], 'not_recorded')

    def test_cpp_probe_preserves_real_failures_and_never_retries(self):
        cases = [subprocess.CompletedProcess([], 1, '', 'InvalidCxxCompiler: g++ missing'),
                 subprocess.CompletedProcess([], 1, '', 'fatal error: omp.h: No such file'),
                 subprocess.CompletedProcess([], 1, '', 'fatal error: Python.h: No such file or directory'),
                 subprocess.CompletedProcess([], 1, '', 'error while loading shared libraries: libstdc++.so.6'),
                 subprocess.TimeoutExpired('compiler', 25), OSError('Permission denied')]
        for result in cases:
            with self.subTest(result=result):
                kwargs = {'side_effect':result} if isinstance(result, Exception) else {'return_value':result}
                with patch.object(omnigibson, '_run_cpp_probe', **kwargs) as run:
                    with self.assertRaises(ValueError) as raised:
                        omnigibson._probe_cpp(str(self.python), {'timeout':25})
                run.assert_called_once()
                self.assertEqual(run.call_args.args[0][:3], [str(self.python), '-I', '-c'])
                self.assertIn(str(result) if isinstance(result, Exception) else result.stderr, str(raised.exception))

    def test_cpp_probe_requires_explicit_valid_result(self):
        for value in ['not-json', '[]', '{}', '{"ready":false,"compiler":"g++"}',
                      '{"ready":true,"compiler":"g++","scope":"compile_link_execute_only"}']:
            with self.subTest(value=value), patch.object(omnigibson, '_run_cpp_probe', return_value=subprocess.CompletedProcess([], 0, value, '')):
                with self.assertRaisesRegex(ValueError, '有效结果'):
                    omnigibson._probe_cpp(str(self.python), {})

    def test_research_startup_checks_cpp_in_the_selected_python_before_gpu_inventory(self):
        config = self.config | {'profile':omnigibson.COMPAT_PROFILE}
        packages = {'python':[3,12], 'omnigibson':'3.9.3', 'isaacsim':'6.2.0', 'torch':'2.11.0+cu130',
                    'bddl':str(self.source/'bddl3/bddl/__init__.py'), 'pillow':'11',
                    'sdk_origin':str(self.source/'OmniGibson/omnigibson/__init__.py')}
        compiler = {'ready':True, 'compiler':'g++', 'architecture':'aarch64', 'torch':'2.11.0+cu130', 'scope':'cpu_inductor_compile_and_execute'}
        responses = [subprocess.CompletedProcess([],0,json.dumps(packages),''),
                     subprocess.CompletedProcess([],0,omnigibson.COMPAT_REVISION+'\n',''),
                     subprocess.CompletedProcess([],0,'NVIDIA GB10 fixture, 49152\n','')]
        def compile_probe(command, options):
            self.assertEqual(run.call_count, 2, 'JIT follows metadata/revision, before GPU inventory')
            self.assertEqual(command, [str(self.python), '-I', '-c', omnigibson._CPP_PROBE])
            self.assertEqual(options['timeout'], 60)
            self.assertNotIn('shell', options)
            return subprocess.CompletedProcess(command, 0, json.dumps(compiler), '')
        with patch.object(omnigibson.sys, 'platform', 'linux'), \
             patch.object(subprocess,'run',side_effect=responses) as run, \
             patch.object(omnigibson, '_run_cpp_probe', side_effect=compile_probe) as jit, \
             patch.dict(os.environ, {'OMNIGIBSON_GPU_ID':'0','TIERACT_WORKSPACE':'0'}):
            result = omnigibson.probe_runtime(config)
        self.assertEqual(result['cpp_compiler'],compiler)
        jit.assert_called_once()
        self.assertEqual(run.call_args_list[0].kwargs['timeout'],25, 'metadata queries keep the original deadline')
        self.assertEqual(run.call_args_list[2].args[0][0],'nvidia-smi')

    @unittest.skipUnless(sys.platform == 'linux', 'Linux research JIT process-group cleanup')
    def test_timed_out_probe_reaps_its_parent_and_stops_compiler_descendant(self):
        command = [sys.executable, '-I', '-c',
                   'import os,subprocess,sys,time; '
                   'child=subprocess.Popen([sys.executable,"-I","-c","import time;time.sleep(60)"]); '
                   'print(os.getpid(),child.pid,flush=True); time.sleep(60)']
        with self.assertRaises(subprocess.TimeoutExpired) as raised:
            omnigibson._run_cpp_probe(command, {'capture_output':True, 'text':True, 'timeout':2})
        parent, child = map(int, raised.exception.output.split())
        self.assertFalse(Path(f'/proc/{parent}').exists(), 'Probe parent must be reaped')
        # A reparented zombie can await init briefly but cannot keep compiling or
        # hold inherited output pipes. Never signal any process outside this probe.
        status = Path(f'/proc/{child}/stat')
        if status.exists():
            try:
                state = status.read_text().rsplit(')', 1)[1].split()[0]
            except (FileNotFoundError, ProcessLookupError):
                state = 'gone'
            self.assertIn(state, ('Z', 'gone'))


if __name__ == '__main__':
    unittest.main()
