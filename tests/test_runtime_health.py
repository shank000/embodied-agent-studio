"""Evidence state transitions, invalidation and lightweight catalog behavior."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from server import omnigibson, runtime_health as health, simulators


class RuntimeEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {'EMBODI_RUNTIME_HEALTH_DIR': str(self.root / 'health')})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.python = self.root / 'venv/bin/python'
        self.python.parent.mkdir(parents=True)
        self.python.write_text('test interpreter metadata, never executed')
        self.info = {'python': str(self.python), 'installed': True, 'dependencies_ready': True,
                     'version': 'fixture', 'kind': 'native'}

    def test_ready_is_unverified_then_failure_then_explicit_success(self):
        with patch.object(simulators, 'runtime_info', return_value=self.info):
            def entry():
                return next(x for x in simulators.catalog()['backends'] if x['id'] == 'genesis')
            self.assertEqual(entry()['status'], 'unverified')
            health.record('genesis', 'failed', error='native startup SIGSEGV', info=self.info)
            failed = entry()
            self.assertEqual(failed['status'], 'runtime_failed')
            self.assertTrue(failed['loadable'], 'failure must permit an explicit retry')
            self.assertIn('SIGSEGV', failed['error'])
            health.record('genesis', 'succeeded', info=self.info)
            recovered = entry()
            self.assertEqual(recovered['status'], 'available')
            self.assertIsNone(recovered['error'])
            self.assertEqual(recovered['runtime_validation']['scope'], 'startup_state_and_frame')

    def test_missing_dependencies_still_block_retry(self):
        health.record('genesis', 'failed', error='crash', info=self.info)
        with patch.object(simulators, 'runtime_info', return_value={**self.info, 'dependencies_ready': False}):
            entry = next(x for x in simulators.catalog()['backends'] if x['id'] == 'genesis')
        self.assertTrue(entry['installed'])
        self.assertEqual(entry['status'], 'not_ready')
        self.assertFalse(entry['loadable'])

    def test_package_change_invalidates_success_and_failure(self):
        metadata = self.root / 'venv/lib/python3.12/site-packages/sdk-1.dist-info/METADATA'
        metadata.parent.mkdir(parents=True)
        metadata.write_text('version 1')
        for outcome in ('succeeded', 'failed'):
            health.record('genesis', outcome, info=self.info)
            metadata.write_text(metadata.read_text() + ' upgraded')
            value = health.read('genesis', self.info)
            self.assertEqual(value['outcome'], 'unverified')
            self.assertTrue(value['stale'])
            self.assertEqual(value['previous_outcome'], outcome)

    def test_same_path_source_revision_and_profile_invalidate_evidence(self):
        source = self.root / 'sdk'
        (source / '.git/refs/heads').mkdir(parents=True)
        (source / '.git/HEAD').write_text('ref: refs/heads/main\n')
        ref = source / '.git/refs/heads/main'
        ref.write_text('a' * 40)
        info = {**self.info, 'source_root': str(source), 'profile': 'official-5.1'}
        health.record('genesis', 'succeeded', info=info)
        ref.write_text('b' * 40)
        self.assertTrue(health.read('genesis', info)['stale'])
        health.record('genesis', 'succeeded', info=info)
        self.assertTrue(health.read('genesis', {**info, 'profile': 'experimental-6.2'})['stale'])

    def test_mujoco_adapter_change_invalidates_evidence(self):
        (self.root / 'server').mkdir()
        adapter = self.root / 'server/simulation.py'
        adapter.write_text('old')
        with patch.object(health, 'ROOT', self.root):
            health.record('mujoco', 'succeeded', info=self.info)
            adapter.write_text('new implementation')
            self.assertTrue(health.read('mujoco', self.info)['stale'])

    def test_corrupt_record_does_not_break_catalog_or_claim_success(self):
        health.directory().mkdir()
        (health.directory() / 'genesis.json').write_text('{partial')
        self.assertEqual(health.read('genesis', self.info)['outcome'], 'unverified')

    def test_shared_isaac_adapter_and_render_profile_invalidate_actual_consumers(self):
        folder = self.root / 'server/backends'
        folder.mkdir(parents=True)
        adapter, profile = folder / 'isaac_backend.py', folder / 'rtx_rendering.py'
        adapter.write_text('old adapter'); profile.write_text('old renderer')
        with patch.object(health, 'ROOT', self.root):
            health.record('isaacsim', 'succeeded', info=self.info)
            adapter.write_text('updated shared adapter')
            self.assertTrue(health.read('isaacsim', self.info)['stale'])
            for engine in ('robodojo', 'omnigibson', 'isaacsim'):
                health.record(engine, 'succeeded', info=self.info)
            profile.write_text('updated shared render profile')
            for engine in ('robodojo', 'omnigibson', 'isaacsim'):
                self.assertTrue(health.read(engine, self.info)['stale'])

    def test_runtime_mapping_and_shared_transport_invalidate_without_sdk_imports(self):
        folder = self.root / 'server/backends'
        folder.mkdir(parents=True)
        modules = {engine:simulators.RUNTIMES[engine][2] for engine in
                   ('isaacsim','robocasa365','ai2thor','alfworld_thor')}
        with patch.object(health, 'ROOT', self.root), \
             patch('subprocess.Popen', side_effect=AssertionError('fingerprint must not launch SDK')):
            for engine, module in modules.items():
                adapter=folder/(module+'.py');adapter.write_text('old '+engine)
                health.record(engine,'succeeded',info=self.info)
                adapter.write_text('new '+engine)
                self.assertTrue(health.read(engine,self.info)['stale'],engine)
            shared=folder/'process_backend.py';shared.write_text('old transport')
            for engine in modules:health.record(engine,'succeeded',info=self.info)
            shared.write_text('new lifecycle transport')
            for engine in modules:self.assertTrue(health.read(engine,self.info)['stale'],engine)
            for relative in ('server/native_environment.py','server/resource_admission.py','tools/workspaces/resource_runner.py'):
                shared=self.root/relative;shared.parent.mkdir(parents=True,exist_ok=True);shared.write_text('previous')
                for engine in modules:health.record(engine,'succeeded',info=self.info)
                shared.write_text('changed native launch contract')
                for engine in modules:self.assertTrue(health.read(engine,self.info)['stale'],engine)
            inherited=folder/'alfworld_backend.py';inherited.write_text('old inherited backend')
            for engine in ('ai2thor','alfworld_thor'):health.record(engine,'succeeded',info=self.info)
            inherited.write_text('updated inherited backend')
            for engine in ('ai2thor','alfworld_thor'):self.assertTrue(health.read(engine,self.info)['stale'],engine)

    def test_catalog_never_launches_sdk_and_reads_mujoco_evidence_once(self):
        with patch.object(simulators, 'runtime_info', return_value=self.info), \
             patch.object(health, 'read', wraps=health.read) as read, \
             patch('subprocess.Popen', side_effect=AssertionError('GET must not launch a runtime')):
            simulators.catalog()
        self.assertEqual(sum(call.args[0] == 'mujoco' for call in read.call_args_list), 1)

    def test_launch_refreshes_dependencies_when_saved_probe_is_missing(self):
        config = {'schema_version': omnigibson.SCHEMA, 'kind': 'native',
                  'python': str(self.python), 'source_root': str(self.root), 'data_path': str(self.root)}
        stale = {**self.info, **config, 'dependencies_ready': False}
        with patch.object(simulators, 'runtime_info', return_value=stale), \
             patch('server.omnigibson.runtime_config', return_value=config), \
             patch('server.omnigibson.probe_runtime', return_value={}) as probe, \
             patch('server.omnigibson.readiness', return_value={'ready': True, 'checks': []}):
            command = simulators.runtime_command('omnigibson')
        probe.assert_called_once_with(config)
        self.assertEqual(command[0], str(self.python))


if __name__ == '__main__':
    unittest.main()
