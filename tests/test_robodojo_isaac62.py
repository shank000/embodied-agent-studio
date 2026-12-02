"""6.2 API argument contracts, no simulator or replacement physics."""
import unittest
import hashlib
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from server.backends.robodojo_isaac62 import particle_material_compat, repair_bottle_rigid_body, repair_socket_rigid_body, rigid_object_physics_compat, validate_socket_asset, validate_task_compatibility

try:
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics
except ImportError:
    Usd = None


class ParticleMaterialCompatibilityTests(unittest.TestCase):
    def test_known_clutter_migrates_before_native_mass_and_material_setup(self):
        for category in ('pokeball', 'pen'):
            with self.subTest(category=category):
                root = object()
                instance = SimpleNamespace(category_name=category, stage=Mock(),
                    usd_prim_path='/Object', usd_path='/official/asset.usdz')
                instance.stage.GetPrimAtPath.return_value = root
                events = []
                with patch('server.backends.robodojo_isaac62.repair_known_clutter_collision',
                           side_effect=lambda *a: events.append(('migrate', a))):
                    native = Mock(side_effect=lambda obj: events.append(('native', obj)))
                    rigid_object_physics_compat(native)(instance)
                self.assertEqual(events, [('migrate', (root, instance.usd_path)), ('native', instance)])

    def test_clutter_validation_error_does_not_continue_with_invalid_native_physics(self):
        instance = SimpleNamespace(category_name='pen', stage=Mock(), usd_prim_path='/Object', usd_path='asset')
        native = Mock()
        error = ValueError('Original collider changed')
        with patch('server.backends.robodojo_isaac62.repair_known_clutter_collision', side_effect=error):
            with self.assertRaises(ValueError) as raised:
                rigid_object_physics_compat(native)(instance)
        self.assertIs(raised.exception, error)
        native.assert_not_called()

    def test_cloth_block_identifies_nonzero_materials_without_blocking_original_profile(self):
        for task in ('fold_clothes', 'fold_clothes_random'):
            with self.subTest(task=task), self.assertRaises(ValueError) as raised:
                validate_task_compatibility(task, 'isaacsim62-research')
            for text in (task, 'adhesion=0.1', 'gravity_scale=2', 'XPBD FEM', 'benchmark_equivalent=false'):
                self.assertIn(text, str(raised.exception))
            validate_task_compatibility(task, 'official-5.1')
        validate_task_compatibility('pour_liquid', 'isaacsim62-research')
    def test_other_rigid_categories_preserve_original_errors(self):
        for category in ('socket_unknown', 'wine_bottle_unknown', 'water_bottle'):
            with self.subTest(category=category):
                error = RuntimeError('native asset schema failed')
                native = Mock(side_effect=error)
                instance = SimpleNamespace(category_name=category)
                with self.assertRaises(RuntimeError) as raised:
                    rigid_object_physics_compat(native)(instance)
                self.assertIs(raised.exception, error)
                native.assert_called_once_with(instance)

    def test_unset_legacy_properties_preserve_native_material_parameters(self):
        stage = object()
        native = Mock(side_effect=lambda *, stage, path, viscosity, density: 'real-native-result')
        result = particle_material_compat(native)(stage=stage, path='/Water',
            viscosity=.0091, density=1000., drag=None, lift=None)
        self.assertEqual(result, 'real-native-result')
        native.assert_called_once_with(stage=stage, path='/Water', viscosity=.0091, density=1000.)

    def test_explicit_removed_parameters_fail_before_authoring_stage(self):
        for key in ('drag', 'lift'):
            for value in (0., .1):
                with self.subTest(key=key, value=value):
                    native = Mock()
                    with self.assertRaisesRegex(ValueError, key):
                        particle_material_compat(native)(stage=object(), path='/Water', **{key: value})
                    native.assert_not_called()

    def test_real_sdk_errors_are_not_swallowed(self):
        native = Mock(side_effect=RuntimeError('native material creation failed'))
        with self.assertRaisesRegex(RuntimeError, 'native material creation failed'):
            particle_material_compat(native)(stage=object(), path='/Water', drag=None)

    def test_unknown_parameter_reaches_native_signature_and_raises_type_error(self):
        calls = []

        def native(*, stage, path, viscosity):
            calls.append(path)

        with self.assertRaisesRegex(TypeError, 'unknown_fluid_parameter'):
            particle_material_compat(native)(stage=object(), path='/Water',
                viscosity=.0091, drag=None, lift=None, unknown_fluid_parameter=.7)
        self.assertEqual(calls, [])

    def test_native_type_error_identity_is_preserved(self):
        error = TypeError('native SDK rejected material input')
        native = Mock(side_effect=error)
        with self.assertRaises(TypeError) as raised:
            particle_material_compat(native)(stage=object(), path='/Water', drag=None)
        self.assertIs(raised.exception, error)


@unittest.skipIf(Usd is None, 'Run USD schema tests in the isolated RoboDojo runtime')
class BottleRigidBodyMigrationTests(unittest.TestCase):
    def setUp(self):
        self.stage = Usd.Stage.CreateInMemory()
        self.root = UsdGeom.Xform.Define(self.stage, '/Bottle').GetPrim()
        UsdPhysics.RigidBodyAPI.Apply(self.root)
        UsdPhysics.MassAPI.Apply(self.root).CreateMassAttr(.5)
        self.child = UsdGeom.Xform.Define(self.stage, '/Bottle/Aligned').GetPrim()
        UsdGeom.Xformable(self.child).AddTranslateOp().Set(Gf.Vec3d(.1, .2, .3))
        UsdPhysics.RigidBodyAPI.Apply(self.child)
        self.collider = UsdGeom.Cube.Define(self.stage, '/Bottle/Aligned/Shape').GetPrim()
        UsdPhysics.CollisionAPI.Apply(self.collider)

    def test_preserves_shape_transform_mass_and_collision(self):
        transform = UsdGeom.Xformable(self.collider).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
        shape_before = self.collider.GetAttribute('size').Get()
        self.assertEqual(repair_bottle_rigid_body(self.root), ['/Bottle/Aligned'])
        self.assertFalse(self.child.HasAPI(UsdPhysics.RigidBodyAPI))
        self.assertTrue(self.root.HasAPI(UsdPhysics.RigidBodyAPI))
        self.assertTrue(self.collider.HasAPI(UsdPhysics.CollisionAPI))
        self.assertEqual(UsdPhysics.MassAPI(self.root).GetMassAttr().Get(), .5)
        self.assertEqual(self.collider.GetAttribute('size').Get(), shape_before)
        self.assertEqual(UsdGeom.Xformable(self.collider).ComputeLocalToWorldTransform(Usd.TimeCode.Default()), transform)
        self.assertEqual(repair_bottle_rigid_body(self.root), [])

    def assert_rejected_without_edit(self, pattern):
        before = self.stage.GetRootLayer().ExportToString()
        with self.assertRaisesRegex(ValueError, pattern):
            repair_bottle_rigid_body(self.root)
        self.assertEqual(self.stage.GetRootLayer().ExportToString(), before)

    def test_independent_transform_is_not_flattened(self):
        UsdGeom.Xformable(self.child).SetResetXformStack(True)
        self.assert_rejected_without_edit('independent transform')

    def test_joint_is_not_flattened(self):
        UsdPhysics.FixedJoint.Define(self.stage, '/Bottle/Joint')
        self.assert_rejected_without_edit('joints or articulations')

    def test_articulation_is_not_flattened(self):
        UsdPhysics.ArticulationRootAPI.Apply(self.root)
        self.assert_rejected_without_edit('joints or articulations')

    def test_multiple_nested_bodies_are_not_flattened(self):
        UsdPhysics.RigidBodyAPI.Apply(UsdGeom.Xform.Define(self.stage, '/Bottle/Other').GetPrim())
        self.assert_rejected_without_edit('multiple nested bodies')

    def test_kinematic_body_is_not_changed(self):
        UsdPhysics.RigidBodyAPI(self.child).CreateKinematicEnabledAttr(True)
        self.assert_rejected_without_edit('dynamic enabled')

    def test_explicit_child_mass_is_not_discarded(self):
        UsdPhysics.MassAPI.Apply(self.child).CreateMassAttr(.2)
        self.assert_rejected_without_edit('authored physics property')

    def test_authored_velocity_is_not_discarded(self):
        UsdPhysics.RigidBodyAPI(self.child).CreateVelocityAttr(Gf.Vec3f(1, 0, 0))
        self.assert_rejected_without_edit('authored physics property')

    def test_additional_physics_schema_is_not_discarded(self):
        UsdPhysics.MassAPI.Apply(self.child)
        self.assert_rejected_without_edit('additional physics schema')

    def test_empty_kit_body_settings_schema_has_no_authored_physics_override(self):
        self.child.AddAppliedSchema('PhysxRigidBodyAPI')
        self.assertEqual(repair_bottle_rigid_body(self.root), ['/Bottle/Aligned'])

    def test_explicit_physx_body_setting_is_not_discarded(self):
        self.child.AddAppliedSchema('PhysxRigidBodyAPI')
        self.child.CreateAttribute('physxRigidBody:solverPositionIterationCount', Sdf.ValueTypeNames.Int).Set(16)
        self.assert_rejected_without_edit('authored physics property')

    def test_shipped_bottle_reference_is_only_edited_in_composed_stage(self):
        asset = Path(__file__).resolve().parents[1] / 'vendor/robodojo/Assets/Object/RoboDojo/Rigid/wuliangye/00000/object.usdz'
        if not asset.exists(): self.skipTest('Official bottle asset not installed')
        original_hash = hashlib.sha256(asset.read_bytes()).hexdigest()
        stage = Usd.Stage.CreateInMemory()
        root = stage.DefinePrim('/Bottle', 'Xform')
        root.GetReferences().AddReference(str(asset))
        UsdPhysics.RigidBodyAPI.Apply(root)
        UsdPhysics.MassAPI.Apply(root).CreateMassAttr(.15)
        colliders = [p for p in stage.Traverse() if p.HasAPI(UsdPhysics.CollisionAPI)]
        self.assertTrue(colliders)
        transforms = {str(p.GetPath()): UsdGeom.Xformable(p).ComputeLocalToWorldTransform(Usd.TimeCode.Default()) for p in colliders}
        result = repair_bottle_rigid_body(root)
        self.assertEqual(result, ['/Bottle/World/Aligned/mesh'])
        self.assertEqual(hashlib.sha256(asset.read_bytes()).hexdigest(), original_hash)
        original = Usd.Stage.Open(str(asset))
        self.assertTrue(original.GetPrimAtPath('/root/World/Aligned/mesh').HasAPI(UsdPhysics.RigidBodyAPI))
        for p in colliders:
            self.assertTrue(p.HasAPI(UsdPhysics.CollisionAPI))
            self.assertEqual(UsdGeom.Xformable(p).ComputeLocalToWorldTransform(Usd.TimeCode.Default()), transforms[str(p.GetPath())])

    def test_three_shipped_wine_bottles_preserve_properties_and_materials(self):
        folder = Path(__file__).resolve().parents[1] / 'vendor/robodojo/Assets/Object/RoboDojo/Rigid/wine_bottle'
        if not folder.exists(): self.skipTest('Official wine bottle assets not installed')
        for number in range(3):
            with self.subTest(asset=number):
                asset = folder / f'{number:05d}' / 'object.usdz'
                original_hash = hashlib.sha256(asset.read_bytes()).hexdigest()
                stage = Usd.Stage.CreateInMemory()
                root = stage.DefinePrim('/Bottle', 'Xform')
                root.GetReferences().AddReference(str(asset))
                UsdPhysics.RigidBodyAPI.Apply(root)
                UsdPhysics.MassAPI.Apply(root).CreateMassAttr(.15)
                prims = list(stage.Traverse())
                schemas = {str(p.GetPath()): list(p.GetAppliedSchemas()) for p in prims}
                attributes = {str(a.GetPath()): a.Get() for p in prims for a in p.GetAuthoredAttributes()}
                relationships = {str(r.GetPath()): tuple(r.GetTargets()) for p in prims
                                 for r in p.GetAuthoredProperties() if isinstance(r, Usd.Relationship)}
                self.assertTrue(any('material:binding' in key for key in relationships))
                colliders = [p for p in prims if p.HasAPI(UsdPhysics.CollisionAPI)]
                self.assertTrue(colliders)
                transforms = {str(p.GetPath()): UsdGeom.Xformable(p).ComputeLocalToWorldTransform(Usd.TimeCode.Default()) for p in colliders}
                native = Mock(return_value='native_physics_setup')
                instance = SimpleNamespace(category_name='wine_bottle', stage=stage, usd_prim_path='/Bottle')
                self.assertEqual(rigid_object_physics_compat(native)(instance), 'native_physics_setup')
                native.assert_called_once_with(instance)
                self.assertEqual([str(p.GetPath()) for p in prims if p.HasAPI(UsdPhysics.RigidBodyAPI)], ['/Bottle'])
                self.assertEqual(attributes, {str(a.GetPath()): a.Get() for p in prims for a in p.GetAuthoredAttributes()})
                self.assertEqual(relationships, {str(r.GetPath()): tuple(r.GetTargets()) for p in prims
                                                for r in p.GetAuthoredProperties() if isinstance(r, Usd.Relationship)})
                self.assertAlmostEqual(UsdPhysics.MassAPI(root).GetMassAttr().Get(), .15)
                for p in prims:
                    expected = schemas[str(p.GetPath())]
                    if str(p.GetPath()) == '/Bottle/World/Aligned/mesh':
                        expected = [s for s in expected if s != 'PhysicsRigidBodyAPI']
                    self.assertEqual(list(p.GetAppliedSchemas()), expected)
                for p in colliders:
                    self.assertTrue(p.HasAPI(UsdPhysics.CollisionAPI))
                    self.assertEqual(UsdGeom.Xformable(p).ComputeLocalToWorldTransform(Usd.TimeCode.Default()), transforms[str(p.GetPath())])
                self.assertEqual(hashlib.sha256(asset.read_bytes()).hexdigest(), original_hash)
                original = Usd.Stage.Open(str(asset))
                self.assertTrue(original.GetPrimAtPath('/root/World/Aligned/mesh').HasAPI(UsdPhysics.RigidBodyAPI))


@unittest.skipIf(Usd is None, 'Run USD schema tests in the isolated RoboDojo runtime')
class SocketAssetPreflightTests(unittest.TestCase):
    def test_real_socket_preserves_all_geometry_materials_transforms_and_authored_values(self):
        asset=Path(__file__).resolve().parents[1]/'vendor/robodojo/Assets/Object/RoboDojo/Rigid/socket/00000/object.usdz'
        if not asset.exists():self.skipTest('Official socket asset not installed')
        before=hashlib.sha256(asset.read_bytes()).hexdigest()
        validate_socket_asset(asset)
        stage=Usd.Stage.CreateInMemory()
        root=stage.DefinePrim('/Socket');root.GetReferences().AddReference(str(asset))
        UsdPhysics.RigidBodyAPI.Apply(root)
        UsdPhysics.MassAPI.Apply(root).CreateMassAttr(.05)
        prims=list(Usd.PrimRange(root))
        attrs={str(a.GetPath()):a.Get() for p in prims for a in p.GetAuthoredAttributes()}
        relationships={str(r.GetPath()):tuple(r.GetTargets()) for p in prims
                       for r in p.GetAuthoredProperties() if isinstance(r,Usd.Relationship)}
        schemas={str(p.GetPath()):list(p.GetAppliedSchemas()) for p in prims}
        colliders=[p for p in prims if p.HasAPI(UsdPhysics.CollisionAPI)]
        self.assertEqual(len(colliders),3)
        matrices={str(p.GetPath()):UsdGeom.Xformable(p).ComputeLocalToWorldTransform(Usd.TimeCode.Default()) for p in colliders}
        native=Mock(return_value='native_physics_setup')
        obj=SimpleNamespace(category_name='socket',stage=stage,usd_prim_path='/Socket')
        self.assertEqual(rigid_object_physics_compat(native)(obj),'native_physics_setup')
        native.assert_called_once_with(obj)
        self.assertEqual([str(p.GetPath()) for p in prims if p.HasAPI(UsdPhysics.RigidBodyAPI)],['/Socket'])
        self.assertFalse(any(p.HasAPI(UsdPhysics.ArticulationRootAPI) for p in prims))
        self.assertEqual(attrs,{str(a.GetPath()):a.Get() for p in prims for a in p.GetAuthoredAttributes()})
        self.assertEqual(relationships,{str(r.GetPath()):tuple(r.GetTargets()) for p in prims
                         for r in p.GetAuthoredProperties() if isinstance(r,Usd.Relationship)})
        for p in prims:
            expected=schemas[str(p.GetPath())]
            if p.GetName() in ('E_body_3','E_button_6'):
                expected=[s for s in expected if s not in ('PhysicsRigidBodyAPI','PhysicsArticulationRootAPI')]
            self.assertEqual(list(p.GetAppliedSchemas()),expected)
        for p in colliders:
            self.assertTrue(p.HasAPI(UsdPhysics.CollisionAPI))
            self.assertEqual(UsdGeom.Xformable(p).ComputeLocalToWorldTransform(Usd.TimeCode.Default()),matrices[str(p.GetPath())])
        self.assertAlmostEqual(UsdPhysics.MassAPI(root).GetMassAttr().Get(),.05)
        self.assertEqual(repair_socket_rigid_body(root),[])
        self.assertEqual(hashlib.sha256(asset.read_bytes()).hexdigest(),before)

    def make_socket(self):
        stage=Usd.Stage.CreateInMemory();root=UsdGeom.Xform.Define(stage,'/Socket').GetPrim()
        UsdPhysics.RigidBodyAPI.Apply(root)
        for name in ('E_body_3','E_button_6'):
            body=UsdGeom.Xform.Define(stage,'/Socket/'+name).GetPrim()
            UsdPhysics.RigidBodyAPI.Apply(body)
            UsdPhysics.CollisionAPI.Apply(UsdGeom.Cube.Define(stage,str(body.GetPath())+'/Shape').GetPrim())
        UsdPhysics.ArticulationRootAPI.Apply(stage.GetPrimAtPath('/Socket/E_body_3'))
        return stage,root

    def test_explicit_physics_unknown_structure_and_dofs_reject_atomically(self):
        def mass(s):UsdPhysics.MassAPI.Apply(s.GetPrimAtPath('/Socket/E_button_6')).CreateMassAttr(.1)
        def velocity(s):UsdPhysics.RigidBodyAPI(s.GetPrimAtPath('/Socket/E_body_3')).CreateVelocityAttr(Gf.Vec3f(.1,0,0))
        def joint(s):UsdPhysics.FixedJoint.Define(s,'/Socket/Joint')
        def independent(s):UsdGeom.Xformable(s.GetPrimAtPath('/Socket/E_button_6')).SetResetXformStack(True)
        def kinematic(s):UsdPhysics.RigidBodyAPI(s.GetPrimAtPath('/Socket/E_button_6')).CreateKinematicEnabledAttr(True)
        def owner(s):UsdPhysics.RigidBodyAPI(s.GetPrimAtPath('/Socket/E_button_6')).CreateSimulationOwnerRel().SetTargets(['/OtherScene'])
        def extra(s):UsdPhysics.RigidBodyAPI.Apply(UsdGeom.Xform.Define(s,'/Socket/Extra').GetPrim())
        def articulation_parameter(s):s.GetPrimAtPath('/Socket/E_body_3').CreateAttribute('physxArticulation:solverPositionIterationCount',Sdf.ValueTypeNames.Int).Set(12)
        for change in (mass,velocity,joint,independent,kinematic,owner,extra,articulation_parameter):
            with self.subTest(case=change.__name__):
                stage,root=self.make_socket();change(stage);before=stage.GetRootLayer().ExportToString()
                with self.assertRaises(ValueError):repair_socket_rigid_body(root)
                self.assertEqual(stage.GetRootLayer().ExportToString(),before)

    def test_corrected_asset_can_be_retried_at_the_same_path(self):
        with tempfile.TemporaryDirectory() as folder:
            asset=Path(folder)/'socket.usda'
            stage=Usd.Stage.CreateNew(str(asset));root=UsdGeom.Xform.Define(stage,'/Socket').GetPrim()
            stage.SetDefaultPrim(root)
            for name in ('Body','Button'):
                UsdPhysics.RigidBodyAPI.Apply(UsdGeom.Xform.Define(stage,'/Socket/'+name).GetPrim())
            stage.GetRootLayer().Save()
            with self.assertRaisesRegex(ValueError,'多刚体'):validate_socket_asset(asset)
            stage.GetPrimAtPath('/Socket/Button').RemoveAPI(UsdPhysics.RigidBodyAPI)
            stage.GetPrimAtPath('/Socket/Body').RemoveAPI(UsdPhysics.RigidBodyAPI)
            UsdPhysics.RigidBodyAPI.Apply(root)
            stage.GetRootLayer().Save()
            validate_socket_asset(asset)


if __name__ == '__main__': unittest.main()
