"""Reject unsupported native Unity builds before setup or a simulation mutation."""
from contextlib import ExitStack
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from server import simulators
from server.backends import alfworld_thor_assets, thor_runtime
from server.backends.alfworld_thor_backend import ALFWorldThorSimulation
from server.backends.thor_backend import ThorSimulation


def arm_linux():
    stack = ExitStack()
    stack.enter_context(patch.object(thor_runtime.platform, 'system', return_value='Linux'))
    stack.enter_context(patch.object(thor_runtime.platform, 'machine', return_value='aarch64'))
    return stack


class ThorPlatformTests(unittest.TestCase):
    def test_pinned_linux_arm_build_reports_an_actionable_architecture_limit(self):
        for machine in ('aarch64', 'arm64', 'ARM64'):
            error = thor_runtime.native_platform_error(system='Linux', machine=machine)
            self.assertIn('x86_64', error)
            self.assertIn('安装 Python 包不能解决', error)
        for system, machine in [('Linux', 'x86_64'), ('Darwin', 'arm64'), ('Windows', 'AMD64')]:
            self.assertIsNone(thor_runtime.native_platform_error(system=system, machine=machine))

    def test_catalog_explains_arm_block_even_when_python_packages_exist(self):
        error = thor_runtime.native_platform_error(system='Linux', machine='aarch64')
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(simulators, 'ROOT', Path(directory)), \
                patch.object(simulators, 'native_platform_error', return_value=error):
            root = Path(directory)
            for engine, package in [('ai2thor', 'ai2thor'), ('alfworld_thor', 'alfworld'), ('alfworld', 'alfworld')]:
                env = root/f'.venv-{engine}'
                python = simulators.runtime_python(engine)
                python.parent.mkdir(parents=True)
                python.write_bytes(b'fixture executable')
                packages = 'Lib/site-packages' if simulators.sys.platform == 'win32' else 'lib/python3.11/site-packages'
                (env/packages/f'{package}-0.4.2.dist-info').mkdir(parents=True)
            entries = {entry['id']: entry for entry in simulators.catalog()['backends']}
            for engine in ('ai2thor', 'alfworld_thor'):
                entry = entries[engine]
                self.assertTrue(entry['installed'])
                self.assertFalse(entry['loadable'])
                self.assertFalse(entry['dependencies_ready'])
                self.assertEqual(entry['status'], 'unsupported')
                self.assertIn('x86_64', entry['error'])
            self.assertTrue(entries['alfworld']['loadable'])
            self.assertNotEqual(entries['alfworld']['status'], 'unsupported')

    def test_launch_rejects_architecture_before_missing_package_hint(self):
        with tempfile.TemporaryDirectory() as directory, arm_linux(), \
                patch.object(simulators, 'ROOT', Path(directory)):
            for engine in ('ai2thor', 'alfworld_thor'):
                with self.assertRaisesRegex(ValueError, 'x86_64'):
                    simulators.runtime_command(engine)

    def test_direct_thor_start_does_not_open_display_on_arm(self):
        simulation = object.__new__(ThorSimulation)
        simulation.controller = None
        simulation._start_display = Mock()
        with arm_linux(), self.assertRaisesRegex(RuntimeError, 'x86_64'):
            simulation.reset()
        simulation._start_display.assert_not_called()

    def test_direct_alfworld_start_and_asset_setup_do_not_import_sdk_on_arm(self):
        simulation = object.__new__(ALFWorldThorSimulation)
        with arm_linux(), patch('server.backends.alfworld_thor_backend.version') as version:
            with self.assertRaisesRegex(RuntimeError, 'x86_64'):
                simulation._create_controller()
            version.assert_not_called()
        with arm_linux(), patch.object(alfworld_thor_assets, 'urlopen') as download:
            with self.assertRaisesRegex(RuntimeError, 'x86_64'):
                alfworld_thor_assets.prepare_build()
            download.assert_not_called()

    def test_installer_leaves_existing_environment_untouched_on_arm(self):
        spec = importlib.util.spec_from_file_location('household_platform_setup',
            Path(__file__).resolve().parents[1]/'tools/setup-household.py')
        setup = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(setup)
        installer = object.__new__(setup.RuntimeInstaller)
        installer.prefix = []
        installer.run = Mock()
        installer.capture = Mock()
        with arm_linux():
            for engine in ('ai2thor', 'alfworld_thor'):
                with self.assertRaisesRegex(RuntimeError, 'x86_64'):
                    installer.install(engine)
        installer.run.assert_not_called()
        installer.capture.assert_not_called()
