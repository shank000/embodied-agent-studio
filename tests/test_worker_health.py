"""A failed fake simulator must not mark the user's installed runtime failed."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class WorkerHealthIsolationTests(unittest.TestCase):
    def test_fault_fixtures_preserve_existing_runtime_evidence(self):
        with tempfile.TemporaryDirectory(prefix='embodiworks-health-regression-') as folder:
            health = Path(folder)
            sentinel = b'{"existing-user-evidence": true}\n'
            (health / 'genesis.json').write_bytes(sentinel)
            result = subprocess.run([
                sys.executable, '-m', 'unittest',
                'tests.test_backend_process.BackendProcessTests.test_worker_detects_an_idle_child_exit_without_another_user_command',
                'tests.test_simulator_selection.WorkerSelectionTests.test_missing_engine_does_not_close_or_replace_current_simulation',
            ], cwd=Path(__file__).resolve().parents[1],
                env={**os.environ, 'EMBODI_RUNTIME_HEALTH_DIR': folder, 'PYTHONIOENCODING': 'utf-8',
                     'OPENBLAS_NUM_THREADS': '1'},
                capture_output=True, text=True, encoding='utf-8', timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual((health / 'genesis.json').read_bytes(), sentinel)
            self.assertEqual(sorted(p.name for p in health.iterdir()), ['genesis.json'])
