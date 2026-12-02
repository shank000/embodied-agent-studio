"""Future release generation must retain editable SDK layout, not Git/private files."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]


class SDKMountTests(unittest.TestCase):
    def test_prepared_release_maps_four_packages_config_apps_and_version_without_git(self):
        source=Path(os.environ.get('TIERACT_TEST_RELEASE_SOURCE',ROOT/'tools/workspaces/prepare_release.py'))
        spec=importlib.util.spec_from_file_location('sdk_release_test',source)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)/'app';root.mkdir();output=Path(temp)/'staging'
            (root/'deployment').mkdir()
            for name in ('robodojo62-runtime.json','omnigibson62-runtime.json'):
                (root/'deployment'/name).write_text('{}',encoding='utf-8')
            sdk=root/'vendor/robodojo-isaaclab62'
            needed=[]
            for name in ('isaaclab','isaaclab_assets','isaaclab_tasks','isaaclab_contrib'):
                needed.extend([sdk/'source'/name/name/'__init__.py',sdk/'source'/name/'config/extension.toml'])
            needed.extend([sdk/'apps/isaaclab.python.headless.kit',sdk/'VERSION'])
            for f in needed:f.parent.mkdir(parents=True,exist_ok=True);f.write_text('fixture',encoding='utf-8')
            for name in ('.git','logs','outputs'):
                (sdk/name).mkdir();(sdk/name/'private').write_text('not for guest',encoding='utf-8')
            def git(args,**kwargs):
                self.assertEqual(args[0],'git')
                return SimpleNamespace(returncode=0,stdout='a'*40 if kwargs.get('text') else b'')
            with patch.object(module,'ROOT',root),patch.object(module.subprocess,'run',side_effect=git):
                module.prepare(output)
            mounts=json.loads((output/'config.template.json').read_text())['readonly_mounts']
            sdk_mounts=[(Path(a),Path(b)) for a,b in mounts if Path(a).is_relative_to(sdk)]
            for item in needed:
                self.assertTrue(any(item==a or item.is_relative_to(a) for a,b in sdk_mounts),str(item))
            for a,b in sdk_mounts:
                self.assertEqual(a,b)
                self.assertFalse({'.git','logs','outputs'} & set(a.relative_to(sdk).parts))
            self.assertFalse((output/'release/vendor/robodojo-isaaclab62/.git').exists())


if __name__=='__main__':unittest.main()
