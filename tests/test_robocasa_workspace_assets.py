"""Guest prepared-cache contracts; no simulation, downloads or large assets."""
import os
from contextlib import contextmanager
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from server.backends import robocasa_backend as backend


class WorkspaceAssetsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.app = self.root/'private/app'
        self.shared = self.root/'shared-runtime'
        self.cache = self.shared/'robocasa365'/backend.SOURCE_COMMIT[:12]
        self.app.mkdir(parents=True)
        self.shared.mkdir()
        (self.app/'.runtime').symlink_to(self.shared,target_is_directory=True)
        self.home = self.root/'private/home'
        self.home.mkdir()
        self.enterContext(patch.dict(os.environ,{'TIERACT_WORKSPACE':'1','HOME':str(self.home)}))
        os.environ.pop('EMBODI_ROBOCASA_CACHE',None)
        self.enterContext(patch.object(backend,'__file__',str(self.app/'server/backends/robocasa_backend.py')))
        self.enterContext(patch.object(backend.sys,'path',backend.sys.path.copy()))
        self.enterContext(patch.object(backend.importlib.util,'find_spec',
            side_effect=lambda name:SimpleNamespace(origin=str(self.root/'installed'/name/'__init__.py'))))
        self.copy = self.enterContext(patch.object(backend.shutil,'copytree',side_effect=AssertionError('guest must not copy shared SDK/assets')))

    def prepared(self):
        for name in ('robocasa','robosuite'):
            folder=self.cache/name
            folder.mkdir(parents=True)
            (folder/'.embodiworks-source-copied').write_text('official source',encoding='utf-8')
        for name in ('textures','fixtures/cabinets','fixtures/sinks'):
            (self.cache/'robocasa/models/assets'/name).mkdir(parents=True)

    def test_guest_uses_readonly_prepared_cache_not_incomplete_home_copy(self):
        self.prepared()
        stale=self.home/'.cache/embodiworks/robocasa365'/backend.SOURCE_COMMIT[:12]/'robocasa'
        stale.mkdir(parents=True)
        (stale/'.embodiworks-source-copied').write_text('incomplete first attempt',encoding='utf-8')
        before={str(p.relative_to(self.shared)):p.stat().st_mtime_ns for p in self.shared.rglob('*')}
        folder=backend.configure_runtime()
        self.assertEqual(folder.resolve(),self.cache)
        self.assertEqual(Path(backend.sys.path[0]).resolve(),self.cache)
        self.assertEqual(before,{str(p.relative_to(self.shared)):p.stat().st_mtime_ns for p in self.shared.rglob('*')})
        self.assertEqual((stale/'.embodiworks-source-copied').read_text(),'incomplete first attempt')
        self.assertEqual(Path(os.environ['NUMBA_CACHE_DIR']),self.home/'.cache/embodiworks/robocasa365/numba')
        self.assertTrue(Path(os.environ['NUMBA_CACHE_DIR']).is_dir())
        self.copy.assert_not_called()

    def test_missing_mount_fails_without_copy_download_or_fake_ready(self):
        with self.assertRaisesRegex(ValueError,'只读缓存未准备'):
            backend.configure_runtime()
        self.assertFalse(self.cache.exists())
        self.assertEqual(list(self.home.iterdir()),[])
        self.copy.assert_not_called()

    def test_missing_assets_report_real_path_without_changing_shared_cache(self):
        self.prepared()
        (self.cache/'robocasa/models/assets/fixtures/sinks').rmdir()
        with self.assertRaisesRegex(ValueError,'fixtures/sinks'):
            backend.configure_runtime()
        self.copy.assert_not_called()

    def test_explicit_cache_override_and_host_default_remain_unchanged(self):
        with patch.dict(os.environ,{'EMBODI_ROBOCASA_CACHE':str(self.root/'explicit')}):
            self.assertEqual(backend.runtime_cache(),self.root/'explicit'/backend.SOURCE_COMMIT[:12])
        with patch.dict(os.environ,{'TIERACT_WORKSPACE':'0'}):
            self.assertEqual(backend.runtime_cache(),self.home/'.cache/embodiworks/robocasa365'/backend.SOURCE_COMMIT[:12])

    def test_native_reset_enters_xml_scope_and_unwinds_on_failure(self):
        active = []

        @contextmanager
        def scope():
            active.append(True)
            try:
                yield
            finally:
                active.pop()

        def reset():
            self.assertEqual(active, [True])
            raise RuntimeError('native reset failed')

        sim = backend.RoboCasaSimulation.__new__(backend.RoboCasaSimulation)
        sim.seed = 42
        sim.env = SimpleNamespace(reset=reset)
        with patch.object(backend, 'workspace_object_xml', scope):
            with self.assertRaisesRegex(RuntimeError, 'native reset failed'):
                sim._initialize_native()
        self.assertEqual(active, [])


if __name__=='__main__':unittest.main()
