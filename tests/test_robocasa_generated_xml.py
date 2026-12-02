"""Opt-in installed SDK / CPU MJCF checks; no kitchen, renderer or downloads.

Run with EMBODI_TEST_ROBOCASA_XML=1 and the prepared RoboCasa Python runtime.
"""
import builtins
from copy import deepcopy
import errno
import hashlib
import io
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import numpy as np

from server.backends import robocasa_backend as backend
from server.backends.robocasa_workspace_xml import workspace_object_xml


class WorkspaceXMLContracts(unittest.TestCase):
    def test_host_is_noop_without_importing_sdk(self):
        real_import = builtins.__import__

        def guarded(name, *args, **kwargs):
            if name.split('.')[0] in ('robocasa', 'robosuite'):
                self.fail('host scope must not import SDK')
            return real_import(name, *args, **kwargs)

        with patch.dict(os.environ, {'TIERACT_WORKSPACE': '0'}):
            with patch('builtins.__import__', guarded), workspace_object_xml():
                pass


@unittest.skipUnless(os.getenv('EMBODI_TEST_ROBOCASA_XML') == '1',
                     'Opt-in installed SDK CPU object XML checks')
class InstalledWorkspaceXMLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home_temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.home_temp.cleanup)
        cls.home = Path(cls.home_temp.name)
        cls.enterClassContext(patch.dict(os.environ, {
            'TIERACT_WORKSPACE': '1', 'HOME': str(cls.home), 'MUJOCO_GL': 'glx'}))
        cls.cache = backend.configure_runtime()
        from robocasa.utils import env_utils
        from robocasa.models.objects import objects
        import mujoco
        from robosuite.utils import binding_utils
        cls.env_utils, cls.objects, cls.mujoco = env_utils, objects, mujoco
        cls.original = env_utils.MJCFObject
        cls.enterClassContext(patch.object(binding_utils, 'MjRenderContext',
            side_effect=AssertionError('CPU check must not create renderer')))
        cls.enterClassContext(patch.object(mujoco, 'Renderer',
            side_effect=AssertionError('CPU check must not create renderer')))
        cls.source = cls.cache/'robocasa/models/assets/objects/lightwheel/tupperware/Tupperware032/model.xml'
        if not cls.source.is_file():
            raise RuntimeError(f'Required installed asset missing: {cls.source}')

    def setUp(self):
        self.before = {p: (p.stat().st_mtime_ns, p.stat().st_size)
                       for p in self.source.parent.rglob('*')}
        self.source_hash = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.addCleanup(self.assert_shared_unchanged)

    def assert_shared_unchanged(self):
        self.assertEqual(self.before, {p: (p.stat().st_mtime_ns, p.stat().st_size)
                                      for p in self.source.parent.rglob('*')})
        self.assertEqual(self.source_hash, hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertIs(self.env_utils.MJCFObject, self.original)
        private = self.home/'.cache/embodiworks/robocasa365/generated-xml'
        self.assertEqual(list(private.glob('*')), [])

    def reference(self, source, **kwargs):
        """Run unmodified constructor; virtualize ONLY its generated sibling.

        Keep the original folder seen by the SDK's resolver, without writing
        the actual shared asset directory. This supplies the exact upstream
        model XML for comparison, not a reimplementation of its transforms.
        Normalize only the SDK's nonstandard UTF-8 declaration in this virtual
        file so Expat can read installed paths containing non-ASCII characters.
        """
        generated = {}
        real_parse = ET.parse

        class XMLBuffer(io.StringIO):
            def close(buffer):
                generated['xml'] = buffer.getvalue()
                super().close()

        def output(path, mode):
            self.assertEqual(mode, 'w')
            self.assertEqual(Path(path).parent, Path(source).parent)
            generated['path'] = path
            return XMLBuffer()

        def parse(path, *args, **kwargs):
            if path == generated.get('path'):
                xml = generated['xml'].replace("encoding='utf8'", "encoding='utf-8'", 1)
                return real_parse(io.StringIO(xml), *args, **kwargs)
            return real_parse(path, *args, **kwargs)

        with patch.object(self.objects, 'open', output, create=True), patch.object(ET, 'parse', parse):
            return self.original(name='probe', mjcf_path=str(source), **kwargs)

    def test_unadapted_sdk_reproduces_readonly_sibling_write(self):
        attempted = []

        def deny(path, mode):
            attempted.append(Path(path))
            raise OSError(errno.EROFS, 'Read-only file system', path)

        with patch.object(self.objects, 'open', deny, create=True):
            with self.assertRaises(OSError) as raised:
                self.original(name='probe', mjcf_path=str(self.source))
        self.assertEqual(raised.exception.errno, errno.EROFS)
        self.assertEqual(len(attempted), 1)
        self.assertEqual(attempted[0].parent, self.source.parent)

    def test_real_factory_xml_and_compiled_physics_match_upstream(self):
        kwargs = dict(scale=[.8, 1.1, .9], density=157, friction=(.7, .2, .05),
                      solimp=(.98, .99, .001), solref=(.002, 1), margin=.0001,
                      rgba=(.3, .4, .5, 1), priority=2)
        reference = self.reference(self.source, **kwargs)
        info = {'mjcf_path': str(self.source)}
        sample = lambda *a, **k: (dict(mjcf_path=str(self.source), **kwargs), info)
        with workspace_object_xml():
            actual, actual_info = self.env_utils.create_obj(
                SimpleNamespace(sample_object=sample), {'name': 'probe'})
        self.assertEqual(actual.get_xml(), reference.get_xml())
        self.assertIs(actual_info, info)
        self.assertEqual(actual.mjcf_path, str(self.source))
        self.assertEqual(actual.folder, str(self.source.parent))
        self.assertEqual(actual.file, str(self.source))
        self.assertNotIn('generated-xml', actual.get_xml())
        files = actual.asset.findall('./*[@file]')
        self.assertTrue(any(node.tag == 'texture' for node in files))
        self.assertTrue(any(node.tag == 'mesh' for node in files))
        self.assertTrue(all(Path(node.get('file')).is_file() for node in files))
        def compile_object(obj):
            # Kitchen / ManipulationTask merges get_obj() at worldbody level;
            # the object's source wrapper is not itself a standalone scene.
            root = ET.fromstring(obj.get_xml())
            worldbody = root.find('worldbody')
            worldbody.clear()
            worldbody.append(deepcopy(obj.get_obj()))
            return self.mujoco.MjModel.from_xml_string(ET.tostring(root, encoding='unicode'))

        a, b = compile_object(actual), compile_object(reference)
        self.assertGreater(a.nmesh, 0)
        self.assertGreater(a.ntex, 0)
        # Compiling the byte-identical XML must preserve mass/contact/geometry.
        for field in ('body_mass', 'body_inertia', 'geom_friction', 'geom_solref',
                      'geom_solimp', 'geom_pos', 'geom_size', 'mesh_vert', 'tex_data'):
            np.testing.assert_array_equal(getattr(a, field), getattr(b, field))

    def test_repeated_construction_keeps_fingerprint_and_original_metadata(self):
        fingerprints = []
        for _ in range(2):
            with workspace_object_xml():
                obj = self.env_utils.MJCFObject('probe', str(self.source))
            fingerprints.append(hashlib.sha256(obj.get_xml().encode()).hexdigest())
            self.assertEqual(obj.mjcf_path, str(self.source))
            self.assertNotIn('generated-xml', obj.get_xml())
            self.assert_shared_unchanged()
        self.assertEqual(fingerprints[0], fingerprints[1])

    def test_constructor_failure_cleans_both_xmls_and_restores_factory(self):
        from robosuite.models.objects import MujocoXMLObject

        def fail(instance, fname, **kwargs):
            folder = Path(fname).parent
            self.assertTrue(folder.is_relative_to(self.home))
            self.assertEqual(len(list(folder.glob('*.xml'))), 2)
            raise ValueError('SDK parse failure')

        with patch.object(MujocoXMLObject, '__init__', fail):
            with self.assertRaisesRegex(ValueError, 'SDK parse failure'):
                with workspace_object_xml():
                    self.env_utils.MJCFObject('probe', str(self.source))

    def test_absolute_parent_and_robosuite_paths_match_official_resolution(self):
        # Only XML is derived. Mesh/texture bytes stay in the installed cache.
        with tempfile.TemporaryDirectory(dir=self.home) as folder:
            source = Path(folder)/'object.xml'
            tree = ET.parse(self.source)
            for index, node in enumerate(tree.getroot().findall('./asset/*[@file]')):
                target = self.source.parent/node.get('file')
                node.set('file', '/unchanged-assets/'+target.name if index % 2 else os.path.relpath(target, folder))
            # An unused texture also exercises RoboCasa's upstream robosuite
            # installation-prefix fixup before resolving relative references.
            ET.SubElement(tree.getroot().find('asset'), 'texture',
                name='sdk_path_probe', type='2d', file='/old/robosuite/models/assets/textures/wood-tiles.png')
            tree.write(source)
            expected = self.reference(source)
            with workspace_object_xml():
                actual = self.env_utils.MJCFObject('probe', str(source))
            self.assertEqual(actual.get_xml(), expected.get_xml())


if __name__ == '__main__':
    unittest.main()
