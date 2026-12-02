"""Real subprocess checks for the full-/tmp regression and episode cleanup."""
import asyncio
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from server.agent import AgentConfig
from server.autonomy_native import runtime_session
from server.autonomy_cli import run_codex_session, run_claude_session
from server.native_environment import native_environment, ISAAC_ENGINES
from server.runtime_temporary import runtime_temporary_directory


WORKER = '''
import json, os, pathlib, sys, tempfile, time
json.loads(sys.stdin.readline())
episode = pathlib.Path(tempfile.mkdtemp(prefix="tieract-uni-episode-"))
(episode / "observation.png").write_bytes(b"image" * 1000)
print(json.dumps({"type": "ready", "scratch": str(episode), "pid": os.getpid()}), flush=True)
time.sleep(60)
'''


class RuntimeTemporaryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.storage = tempfile.TemporaryDirectory()
        self.addCleanup(self.storage.cleanup)
        self.root = Path(self.storage.name)
        self.env_patch = patch.dict(os.environ, {'EMBODI_DATA_ROOT': str(self.root)})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.children = []
        self.real_spawn = asyncio.create_subprocess_exec

    def config(self, **values):
        return AgentConfig(provider='openai', harness='uni_robot_agent', model='fixture',
                           api_key='fixture-key', reasoning=None, harness_mode='autonomous', **values)

    async def spawn_worker(self, *args, **kwargs):
        process = await self.real_spawn(sys.executable, '-u', '-c', WORKER, **kwargs)
        self.children.append(process)
        return process

    def assert_clean(self):
        self.assertEqual(list((self.root / '.runtime/temporary').iterdir()), [])
        for process in self.children:
            self.assertIsNotNone(process.returncode)

    async def test_parent_cleans_real_worker_snapshots_after_forced_stop(self):
        with patch('server.autonomy_native.runtime_python', return_value=sys.executable), \
             patch('server.autonomy_native.asyncio.create_subprocess_exec', side_effect=self.spawn_worker):
            async with runtime_session(self.config(), 'fixture', 'http://127.0.0.1:8099/mcp',
                                       'fixture-token', lambda _: None) as (metadata, _):
                scratch = Path(metadata['scratch'])
                self.assertTrue(scratch.is_relative_to(self.root))
                self.assertTrue((scratch / 'observation.png').is_file())
        self.assertFalse(scratch.exists())
        self.assert_clean()

    async def test_cancellation_and_body_error_both_stop_then_clean(self):
        for failure in ('cancel', 'error'):
            ready = asyncio.Event()

            async def episode():
                async with runtime_session(self.config(), 'fixture', 'http://127.0.0.1:8099/mcp',
                                           'fixture-token', lambda _: None):
                    ready.set()
                    if failure == 'error':
                        raise RuntimeError('fixture provider failure')
                    await asyncio.Event().wait()

            with self.subTest(failure=failure), \
                 patch('server.autonomy_native.runtime_python', return_value=sys.executable), \
                 patch('server.autonomy_native.asyncio.create_subprocess_exec', side_effect=self.spawn_worker):
                task = asyncio.create_task(episode())
                await asyncio.wait_for(ready.wait(), 5)
                if failure == 'cancel':
                    task.cancel()
                with self.assertRaises(asyncio.CancelledError if failure == 'cancel' else RuntimeError):
                    await asyncio.wait_for(task, 5)
            self.assert_clean()

    async def test_failed_start_leaves_no_parent_directory(self):
        with patch('server.autonomy_native.runtime_python', return_value=sys.executable), \
             patch('server.autonomy_native.asyncio.create_subprocess_exec', side_effect=OSError('fixture spawn failure')):
            with self.assertRaises(OSError):
                async with runtime_session(self.config(), 'fixture', 'http://127.0.0.1:8099/mcp',
                                           'fixture-token', lambda _: None):
                    self.fail('failed worker must not become ready')
        self.assert_clean()

    async def test_startup_crash_cleans_files_created_before_ready(self):
        async def crash(*args, **kwargs):
            script = WORKER.split('print(json.dumps')[0] + '\nsys.exit(3)\n'
            process = await self.real_spawn(sys.executable, '-u', '-c', script, **kwargs)
            self.children.append(process)
            return process

        with patch('server.autonomy_native.runtime_python', return_value=sys.executable), \
             patch('server.autonomy_native.asyncio.create_subprocess_exec', side_effect=crash):
            with self.assertRaisesRegex(RuntimeError, '运行时退出'):
                async with runtime_session(self.config(), 'fixture', 'http://127.0.0.1:8099/mcp',
                                           'fixture-token', lambda _: None):
                    self.fail('failed worker must not become ready')
        self.assert_clean()

    async def test_cli_scratch_uses_data_volume_and_cleans_on_failure(self):
        folders = []

        async def fake_run(arguments, environment, folder, request, events):
            path = Path(folder)
            self.assertTrue(path.is_relative_to(self.root))
            for variable in ('TMPDIR', 'TMP', 'TEMP'):
                self.assertEqual(environment[variable], folder)
            (path / 'cli-state').write_text('fixture')
            folders.append(path)
            raise RuntimeError('fixture provider failure')

        with patch('server.autonomy_cli._run', side_effect=fake_run), \
             patch.dict(os.environ, {'EMBODIWORKS_HARNESS_PYTHON': sys.executable}), \
             patch('server.agent.codex_executable', return_value='fixture-codex'), \
             patch('server.claude_code_harness.claude_code_executable', return_value='fixture-claude'):
            for adapter, config in (
                (run_codex_session, self.config()),
                (run_claude_session, AgentConfig(provider='anthropic', harness='claude_code',
                    model='fixture', api_key='fixture-key', reasoning=None)),
            ):
                with self.assertRaisesRegex(RuntimeError, 'fixture provider failure'):
                    await adapter(config, 'fixture', 'http://127.0.0.1:8099/mcp',
                                  'fixture-token', lambda _: None)
        self.assertEqual(len(folders), 2)
        self.assertTrue(all(not path.exists() for path in folders))
        self.assert_clean()

    def test_managed_directory_does_not_consult_unusable_system_temp(self):
        with patch('tempfile.gettempdir', side_effect=FileNotFoundError('No usable temporary directory')):
            with runtime_temporary_directory('fixture-') as folder:
                self.assertTrue(Path(folder).is_relative_to(self.root))
        self.assert_clean()

    def test_isaac_child_uses_private_disk_even_if_tmpfs_is_unusable(self):
        import subprocess
        base = {**os.environ, 'TIERACT_WORKSPACE': '1', 'HOME': str(self.root), 'TMPDIR': '/nonexistent-tmpfs'}
        for engine in ISAAC_ENGINES:
            with self.subTest(engine=engine):
                environment = native_environment(engine, base)
                result = subprocess.run([sys.executable, '-c',
                    'import tempfile; p=tempfile.TemporaryFile(); p.write(b"fixture"); print(tempfile.gettempdir())'],
                    env=environment, capture_output=True, text=True, check=True)
                self.assertEqual(result.stdout.strip(), str(self.root / '.cache/embodiworks' / engine / 'tmp'))
        self.assertEqual(base['TMPDIR'], '/nonexistent-tmpfs')


if __name__ == '__main__':
    unittest.main()
