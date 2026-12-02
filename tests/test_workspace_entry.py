"""Container cache setup without Docker, credentials, or a real workspace."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools.workspaces.app_entry import configure_native_cache


class WorkspaceEntryTests(unittest.TestCase):
    def test_backend_child_inherits_private_cache_without_changing_global_tmp(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'TMPDIR':'/tmp'}):
            home = Path(folder)/'home'
            configure_native_cache(home)
            child = subprocess.run([sys.executable, '-I', '-c',
                'import json,os; print(json.dumps({k:os.environ[k] for k in '
                '("TORCHINDUCTOR_CACHE_DIR","TORCH_EXTENSIONS_DIR","PYTHONPYCACHEPREFIX","TMPDIR")}))'],
                check=True, capture_output=True, text=True, timeout=5)
            env = json.loads(child.stdout)
            self.assertEqual(env.pop('TMPDIR'), '/tmp')
            self.assertEqual(len(set(env.values())), 3)
            for path in env.values():
                self.assertTrue(Path(path).is_dir())
                self.assertTrue(Path(path).is_relative_to(home/'.cache'))

    def test_bytecode_cache_is_private_and_survives_explicit_no_write_environment(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'PYTHONDONTWRITEBYTECODE':'1'}):
            home=Path(folder)/'home'
            configure_native_cache(home)
            self.assertNotIn('PYTHONDONTWRITEBYTECODE',os.environ)
            self.assertTrue(Path(os.environ['PYTHONPYCACHEPREFIX']).is_relative_to(home/'.cache'))

    def test_rebuilding_same_guest_preserves_cache_and_other_guest_is_distinct(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ):
            homes = [Path(folder)/name for name in ('a', 'b')]
            configure_native_cache(homes[0])
            original = Path(os.environ['TORCHINDUCTOR_CACHE_DIR'])
            artifact = original/'existing-artifact'; artifact.write_bytes(b'preserve cached artifact')
            configure_native_cache(homes[0])
            self.assertEqual(Path(os.environ['TORCHINDUCTOR_CACHE_DIR']), original)
            self.assertEqual(artifact.read_bytes(), b'preserve cached artifact')
            configure_native_cache(homes[1])
            self.assertNotEqual(Path(os.environ['TORCHINDUCTOR_CACHE_DIR']), original)
            self.assertFalse((Path(os.environ['TORCHINDUCTOR_CACHE_DIR'])/artifact.name).exists())


if __name__ == '__main__': unittest.main()
