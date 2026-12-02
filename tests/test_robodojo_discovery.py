"""CPU discovery contracts: no replacement modules, Kit or GPU startup."""
import builtins
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from server.backends import robodojo_native


class ResearchIsaacLabDiscoveryTests(unittest.TestCase):
    source = Path('/configured/vendor/robodojo')
    expected = Path('/configured/vendor/robodojo-isaaclab62/source/isaaclab/isaaclab/__init__.py')

    def check(self, origin, *, present=True, discoverable=True):
        # Mock discovery results, never install or import a replacement SDK.
        spec = SimpleNamespace(origin=origin) if discoverable else None
        with patch('importlib.util.find_spec', return_value=spec) as discover, \
             patch.object(Path, 'is_file', return_value=present):
            robodojo_native._validate_research_isaaclab(self.source)
        discover.assert_called_once_with('isaaclab')

    def test_pinned_fork_discovery_does_not_change_import_path_or_load_sdk(self):
        path_before = list(sys.path)
        modules_before = set(sys.modules)
        self.check(str(self.expected))
        self.assertEqual(sys.path, path_before)
        self.assertFalse({'isaaclab', 'isaaclab.app', 'isaacsim', 'omni.kit.app'} &
                         (set(sys.modules) - modules_before))

    def test_missing_mount_identifies_exact_path_and_preserves_missing_module_type(self):
        with self.assertRaises(ModuleNotFoundError) as caught:
            self.check(None, present=False, discoverable=False)
        self.assertEqual(caught.exception.name, 'isaaclab')
        for text in (str(self.expected), sys.executable, '只读挂载',
                     'third_party/IsaacLab', 'benchmark_equivalent=false'):
            self.assertIn(text, str(caught.exception))

    def test_present_source_without_editable_discovery_is_not_added_to_sys_path(self):
        path_before = list(sys.path)
        with self.assertRaisesRegex(ModuleNotFoundError, 'editable'):
            self.check(None, discoverable=False)
        self.assertEqual(sys.path, path_before)

    def test_original_51_fork_and_other_sdk_are_rejected_even_if_importable(self):
        for origin in (
            str(self.source / 'third_party/IsaacLab/source/isaaclab/isaaclab/__init__.py'),
            '/other-runtime/site-packages/isaaclab/__init__.py', None,
        ):
            with self.subTest(origin=origin), self.assertRaisesRegex(ImportError, '不匹配'):
                self.check(origin)

    def test_missing_expected_mount_is_not_hidden_by_another_installed_lab(self):
        with self.assertRaisesRegex(ModuleNotFoundError, '只读挂载'):
            self.check('/other-runtime/isaaclab/__init__.py', present=False)

    def test_private_app_cwd_does_not_rebase_configured_sdk_location(self):
        with patch('pathlib.Path.cwd', return_value=Path('/workspace/private/app')):
            self.check(str(self.expected))

    def test_discovery_errors_propagate_without_fallback(self):
        error = PermissionError('read-only SDK is not readable')
        with patch('importlib.util.find_spec', side_effect=error), \
             self.assertRaises(PermissionError) as caught:
            robodojo_native._validate_research_isaaclab(self.source)
        self.assertIs(caught.exception, error)

    def test_research_failure_precedes_launcher_and_official_profile_keeps_original_import(self):
        original_import = builtins.__import__
        stopped = ImportError('stop before importing real Kit launcher')
        discovery_error = ModuleNotFoundError('missing research mount', name='isaaclab')
        for profile in ('isaacsim62-research', 'official-5.1'):
            imports = []

            def observe_import(name, *args, **kwargs):
                if name == 'isaaclab.app':
                    imports.append(name)
                    raise stopped
                return original_import(name, *args, **kwargs)

            with self.subTest(profile=profile), \
                 patch('server.robodojo.runtime_config', return_value={
                     'source_root': str(self.source), 'profile': profile}), \
                 patch('server.backends.robodojo_native.os.chdir'), \
                 patch.object(sys, 'path', list(sys.path)), \
                 patch.object(robodojo_native, '_validate_research_isaaclab',
                              side_effect=discovery_error) as check, \
                 patch.object(robodojo_native.NativeSession, 'close'), \
                 patch('server.backends.native_lifecycle.defer_startup_cleanup', return_value=False), \
                 patch('traceback.print_exception'), \
                 patch('builtins.__import__', side_effect=observe_import), \
                 self.assertRaises(ImportError) as caught:
                robodojo_native.NativeSession('stack_bowls', 0)
            if profile == 'isaacsim62-research':
                self.assertIs(caught.exception, discovery_error)
                check.assert_called_once_with(self.source)
                self.assertEqual(imports, [])
            else:
                self.assertIs(caught.exception, stopped)
                check.assert_not_called()
                self.assertEqual(imports, ['isaaclab.app'])


if __name__ == '__main__':
    unittest.main()
