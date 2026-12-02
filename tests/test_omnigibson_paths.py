import ast
import hashlib
import os
from pathlib import Path
import shutil
from types import SimpleNamespace
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from server import omnigibson_paths as paths

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT/'vendor/behavior-isaac6/OmniGibson/omnigibson/simulator.py'


class WorkspaceExperienceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.private = self.folder/'private'
        self.home = self.private/'home'
        self.home.mkdir(parents=True)
        self.sdk = self.folder/'sdk'
        for name in ('apps', 'exts', 'extscache', 'extsDeprecated'):
            (self.sdk/name).mkdir(parents=True)
        (self.sdk/'VERSION').write_text('6.2.0-test', encoding='utf-8')
        self.enterContext(patch.dict(os.environ, {'TIERACT_WORKSPACE':'1','HOME':str(self.home)}))
        self.enterContext(patch.object(paths, 'PRIVATE_ROOT', self.private))
        self.locate = self.enterContext(patch.object(paths.importlib.util, 'find_spec',
            return_value=SimpleNamespace(origin=str(self.sdk/'__init__.py'))))

    def test_nonworkspace_leaves_environment_and_sdk_alone(self):
        os.environ['TIERACT_WORKSPACE'] = '0'
        before = dict(os.environ)
        self.assertIsNone(paths.prepare_workspace_paths())
        self.assertEqual(dict(os.environ), before)
        self.locate.assert_not_called()

    def test_private_apps_and_writable_data_keep_readonly_extension_layout(self):
        result = paths.prepare_workspace_paths()
        apps = Path(result['experience_path'])
        self.assertTrue(apps.is_relative_to(self.private))
        self.assertFalse(apps.is_symlink())
        self.assertEqual(list(apps.iterdir()), [])
        for name in ('exts', 'extscache', 'extsDeprecated', 'VERSION'):
            self.assertEqual((apps.parent/name).resolve(), (self.sdk/name).resolve())
        self.assertTrue((apps.parent/'extsUser').is_dir())
        self.assertFalse((apps.parent/'extsUser').is_symlink())
        self.assertEqual(os.environ['EXP_PATH'], str(apps))
        self.assertTrue(Path(os.environ['OMNIGIBSON_APPDATA_PATH']).is_relative_to(self.private))
        self.assertEqual(os.environ['OMNIGIBSON_APPDATA_PATH'], result['appdata_path'])

    def test_candidates_do_not_share_copy_targets_but_keep_workspace_cache(self):
        first = paths.prepare_workspace_paths()
        second = paths.prepare_workspace_paths()
        self.assertNotEqual(first['experience_path'], second['experience_path'])
        self.assertEqual(first['appdata_path'], second['appdata_path'])
        self.assertEqual(list((self.sdk/'apps').iterdir()), [])

    def test_two_workspace_homes_share_no_writable_paths(self):
        first = paths.prepare_workspace_paths()
        other = self.folder/'other-private'
        (other/'home').mkdir(parents=True)
        with patch.object(paths,'PRIVATE_ROOT',other), patch.dict(os.environ,{'HOME':str(other/'home')}):
            second = paths.prepare_workspace_paths()
        self.assertNotEqual(first['experience_path'], second['experience_path'])
        self.assertNotEqual(first['appdata_path'], second['appdata_path'])

    def test_home_or_cache_symlink_cannot_redirect_writes_to_shared_sdk(self):
        with patch.dict(os.environ,{'HOME':str(self.sdk)}):
            with self.assertRaisesRegex(RuntimeError,'私有数据卷'):
                paths.prepare_workspace_paths()
        (self.home/'.cache').symlink_to(self.sdk,target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError,'私有数据卷'):
            paths.prepare_workspace_paths()
        self.assertFalse((self.sdk/'tieract').exists())

    def test_missing_sdk_is_a_real_failure_not_a_substitute_experience(self):
        self.locate.return_value = None
        with self.assertRaisesRegex(RuntimeError,'未安装 Isaac Sim'):
            paths.prepare_workspace_paths()
        self.locate.return_value = SimpleNamespace(origin=str(self.sdk/'__init__.py'))
        shutil.rmtree(self.sdk/'extscache')
        with self.assertRaisesRegex(RuntimeError,'extscache'):
            paths.prepare_workspace_paths()
        self.assertFalse((self.home/'.cache').exists())

    @unittest.skipUnless(UPSTREAM.is_file(), 'installed upstream source required')
    def test_unchanged_upstream_copy_block_writes_real_kit_and_icon_only_to_private_apps(self):
        # Execute the actual pinned upstream copy statements, not a rewritten
        # imitation. SimulationApp / physics are deliberately not started here.
        result = paths.prepare_workspace_paths()
        tree = ast.parse(UPSTREAM.read_text(encoding='utf-8'))
        function = next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_launch_app')
        outer = next(n for n in function.body if isinstance(n,ast.Try))
        start = next(i for i,n in enumerate(outer.body) if isinstance(n,ast.Assign)
                     and any(isinstance(t,ast.Name) and t.id=='exp_path' for t in n.targets))
        stop = next(i for i in range(start,len(outer.body)) if isinstance(outer.body[i],ast.Try))
        block = ast.Module(body=outer.body[start:stop+1],type_ignores=[])
        before = {file:hashlib.sha256(file.read_bytes()).hexdigest() for file in (
            UPSTREAM, UPSTREAM.parent/'omnigibson_6_0.kit', UPSTREAM.parents[2]/'docs/assets/OmniGibson_logo.png')}
        namespace={'os':os,'Path':Path,'shutil':shutil,'__file__':str(UPSTREAM),'kit_file_name':'omnigibson_6_0.kit'}
        exec(compile(block,str(UPSTREAM),'exec'),namespace)
        apps=Path(result['experience_path'])
        for name,source in [('omnigibson_6_0.kit',UPSTREAM.parent/'omnigibson_6_0.kit'),
                            ('OmniGibson_logo.png',UPSTREAM.parents[2]/'docs/assets/OmniGibson_logo.png')]:
            self.assertEqual((apps/name).read_bytes(),source.read_bytes())
        self.assertEqual(list((self.sdk/'apps').iterdir()),[])
        for file,digest in before.items():self.assertEqual(hashlib.sha256(file.read_bytes()).hexdigest(),digest)
        folders=tomllib.loads((apps/'omnigibson_6_0.kit').read_text())['settings']['app']['exts']['folders']['++']
        for folder in folders:self.assertTrue(Path(folder.replace('${app}',str(apps))).is_dir(),folder)

    def test_native_session_configures_paths_before_importing_sdk(self):
        tree=ast.parse((ROOT/'server/backends/omnigibson_native.py').read_text())
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='NativeSession')
        init=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='__init__')
        call=next(i for i,n in enumerate(init.body) if isinstance(n,ast.Expr) and isinstance(n.value,ast.Call)
                  and isinstance(n.value.func,ast.Name) and n.value.func.id=='prepare_workspace_paths')
        sdk=next(i for i,n in enumerate(init.body) if isinstance(n,ast.Import) and any(a.name=='omnigibson' for a in n.names))
        self.assertLess(call,sdk)

    def test_path_contract_change_invalidates_omni_evidence_without_starting_sdk(self):
        from server import runtime_health as health
        source = self.folder/'project/server/omnigibson_paths.py'
        source.parent.mkdir(parents=True)
        source.write_text('previous paths', encoding='utf-8')
        info = {'python':str(self.folder/'venv/bin/python'),'profile':'isaacsim62-research'}
        with patch.object(health,'ROOT',source.parents[1]), \
             patch.dict(os.environ,{'EMBODI_RUNTIME_HEALTH_DIR':str(self.folder/'health')}), \
             patch('subprocess.Popen',side_effect=AssertionError('must not start SDK')):
            health.record('omnigibson','succeeded',info=info)
            source.write_text('updated private experience paths',encoding='utf-8')
            self.assertTrue(health.read('omnigibson',info)['stale'])


if __name__=='__main__':unittest.main()
