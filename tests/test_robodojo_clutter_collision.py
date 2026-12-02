"""Real USD guards for native 5.1 convex inputs in the 6.2 research profile."""
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

from server.backends.robodojo_isaac62 import repair_known_clutter_collision

try:
    from pxr import Gf, PhysxSchema, Usd, UsdGeom, UsdPhysics
except ImportError:
    PhysxSchema = None

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipIf(PhysxSchema is None, 'Requires Kit-selected native USD/PhysxSchema; do not preload usd-core before Kit')
class ClutterCollisionTests(unittest.TestCase):
    def asset(self, name='pokeball', index=4):
        path = ROOT / f'vendor/robodojo/Assets/Object/RoboDojo/Clutter/{name}/{index:05d}/object.usdz'
        if not path.is_file():
            self.skipTest('Requires the installed official RoboDojo asset')
        return path

    def stage(self, name='pokeball', index=4):
        path = self.asset(name, index)
        stage = Usd.Stage.CreateInMemory()
        root = UsdGeom.Xform.Define(stage, '/Object').GetPrim()
        root.GetReferences().AddReference(str(path))
        UsdPhysics.RigidBodyAPI.Apply(root)
        UsdPhysics.MassAPI.Apply(root).CreateMassAttr(.12)
        return stage, root, path

    def rejection(self, alter, pattern):
        stage, root, path = self.stage()
        alter(stage, root)
        before = stage.GetRootLayer().ExportToString()
        with self.assertRaisesRegex(ValueError, pattern):
            repair_known_clutter_collision(root, path)
        self.assertEqual(stage.GetRootLayer().ExportToString(), before)

    def test_official_assets_preserve_original_mesh_transforms_materials_and_mass(self):
        for name, index in [('pokeball', 4), ('pen', 1)]:
            with self.subTest(asset=name):
                stage, root, path = self.stage(name, index)
                before_bytes = hashlib.sha256(path.read_bytes()).hexdigest()
                before = {}
                for prim in Usd.PrimRange(root):
                    before[str(prim.GetPath())] = {
                        'attrs': {a.GetName(): str(a.Get()) for a in prim.GetAuthoredAttributes()},
                        'rels': {r.GetName(): str(r.GetTargets()) for r in prim.GetRelationships()},
                        'world': str(UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default()))
                                 if prim.IsA(UsdGeom.Xformable) else None}
                info = repair_known_clutter_collision(root, path)
                self.assertEqual(info['hulls'], 64)
                self.assertFalse(info['benchmark_equivalent'])
                self.assertFalse(root.GetChild('collision').HasAPI(UsdPhysics.CollisionAPI))
                active = [p for p in Usd.PrimRange(root) if p.HasAPI(UsdPhysics.CollisionAPI)]
                self.assertEqual(len(active), 64)
                self.assertTrue(all(UsdPhysics.CollisionAPI(p).GetCollisionEnabledAttr().Get() for p in active))
                for prim_path, values in before.items():
                    prim = stage.GetPrimAtPath(prim_path)
                    for key, value in values['attrs'].items():
                        self.assertEqual(str(prim.GetAttribute(key).Get()), value, (prim_path, key))
                    for key, value in values['rels'].items():
                        self.assertEqual(str(prim.GetRelationship(key).GetTargets()), value)
                    if values['world']:
                        self.assertEqual(str(UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default())), values['world'])
                self.assertAlmostEqual(UsdPhysics.MassAPI(root).GetMassAttr().Get(), .12)
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before_bytes)
                unchanged = stage.GetRootLayer().ExportToString()
                self.assertEqual(repair_known_clutter_collision(root, path), info)
                self.assertEqual(stage.GetRootLayer().ExportToString(), unchanged)

    def test_unknown_asset_is_not_migrated(self):
        stage, root, _ = self.stage()
        before = stage.GetRootLayer().ExportToString()
        self.assertIsNone(repair_known_clutter_collision(root, '/another/asset.usdz'))
        self.assertEqual(stage.GetRootLayer().ExportToString(), before)

    def test_existing_migration_reports_provenance_even_after_registry_reset(self):
        stage, root, path = self.stage()
        info = repair_known_clutter_collision(root, path)
        with patch('server.backends.robodojo_isaac62._CLUTTER_MIGRATIONS', {}):
            self.assertEqual(repair_known_clutter_collision(root, path), info)

    def test_existing_marker_cannot_hide_a_replacement_collider(self):
        stage, root, path = self.stage()
        repair_known_clutter_collision(root, path)
        stage.RemovePrim('/Object/collision/Baseline51Hull_000')
        UsdPhysics.CollisionAPI.Apply(UsdGeom.Cube.Define(stage, '/Object/Replacement').GetPrim())
        with self.assertRaisesRegex(ValueError, '迁移不完整'):
            repair_known_clutter_collision(root, path)

    def test_changed_asset_bytes_rejected(self):
        stage, root, path = self.stage()
        original = Path.read_bytes
        before = stage.GetRootLayer().ExportToString()
        with patch.object(Path, 'read_bytes', lambda p: b'changed' if p == path else original(p)):
            with self.assertRaisesRegex(ValueError, '原资产版本不符'):
                repair_known_clutter_collision(root, path)
        self.assertEqual(stage.GetRootLayer().ExportToString(), before)

    def test_changed_runtime_collision_mesh_rejected(self):
        def alter(stage, root):
            mesh = UsdGeom.Mesh(root.GetChild('collision'))
            points = np.array(mesh.GetPointsAttr().Get()); points[0, 0] += .001
            mesh.GetPointsAttr().Set(points.tolist())
        self.rejection(alter, '碰撞网格存在额外修改')

    def test_extra_collision_body_mass_is_not_discarded(self):
        self.rejection(lambda s, r: UsdPhysics.MassAPI.Apply(r.GetChild('collision')).CreateMassAttr(.2), '额外物理 schema')

    def test_explicit_contact_properties_are_not_discarded(self):
        self.rejection(lambda s, r: PhysxSchema.PhysxCollisionAPI.Apply(r.GetChild('collision')).CreateContactOffsetAttr(.02), '额外物理 schema')

    def test_modified_decomposition_cannot_reuse_baseline(self):
        self.rejection(lambda s, r: r.GetChild('collision').GetAttribute('physxConvexDecompositionCollision:minThickness').Set(.1), 'minThickness')

    def test_extra_collider_is_not_removed(self):
        self.rejection(lambda s, r: UsdPhysics.CollisionAPI.Apply(UsdGeom.Cube.Define(s, '/Object/Extra').GetPrim()), '额外碰撞体')

    def test_occupied_destination_is_not_overwritten(self):
        self.rejection(lambda s, r: UsdGeom.Xform.Define(s, '/Object/collision/Baseline51Hull_000'), '已有内容')

    def test_disabled_original_collider_is_not_activated(self):
        self.rejection(lambda s, r: UsdPhysics.CollisionAPI(r.GetChild('collision')).CreateCollisionEnabledAttr(False), '启用状态')


if __name__ == '__main__':
    unittest.main()
