"""Guarded migrations for the explicitly selected RoboDojo 6.2 research profile.

Use native Kit/PhysX APIs with the pinned task assets and predicates. Runtime
body/collider representations are migrated only for verified asset structures;
6.2 cooking and physics remain distinct from the official 5.1 benchmark.
"""
import importlib
from functools import wraps
import sys
from types import ModuleType

import numpy as np


CLUTTER_BASELINE_SHA256 = 'd922dbdda975b7fb32eeede094bed8e0aa25a5f926c9932565d369e032c8bd6f'
_CLUTTER_MIGRATIONS = {}


def apply_api_migrations():
    tensors = importlib.import_module('omni.physics.tensors')
    api = importlib.import_module('omni.physics.tensors.api')
    impl = ModuleType('omni.physics.tensors.impl')
    impl.__path__ = []
    impl.api = api
    tensors.impl = impl
    sys.modules['omni.physics.tensors.impl'] = impl
    sys.modules['omni.physics.tensors.impl.api'] = api
    physx = importlib.import_module('omni.physx')
    if not hasattr(physx, 'acquire_physx_interface'):
        physx.acquire_physx_interface = physx.get_physx_interface
    scene_utils = importlib.import_module('isaacsim.replicator.behavior.utils.scene_utils')
    if not hasattr(scene_utils, 'create_mdl_material'):
        scene_utils.create_mdl_material = create_mdl_material
    particles = importlib.import_module('omni.physx.scripts.particleUtils')
    if not getattr(particles.add_pbd_particle_material, '_robodojo_62', False):
        particles.add_pbd_particle_material = particle_material_compat(particles.add_pbd_particle_material)
    # The verified bottle assets already declare a body below their roots. RigidObject
    # adds another at the root, leaving its controlled body without colliders.
    rigid = importlib.import_module('env.scene_manager.objects.rigid').RigidObject
    if not getattr(rigid._setup_physics, '_robodojo_62', False):
        rigid._setup_physics = rigid_object_physics_compat(rigid._setup_physics)
    layout = importlib.import_module('env.scene_manager.layout_manager').LayoutManager
    if not getattr(layout.check_layout_stability, '_embodi_stability_diagnostics', False):
        angle = importlib.import_module('utils.transformer').cal_quat_dis
        layout.check_layout_stability = observe_stability_check(layout.check_layout_stability, angle)


def rigid_object_physics_compat(native):
    @wraps(native)
    def setup_physics(self):
        # The three wine_bottle assets share the same verified single-child
        # schema. Keep the structural/property guards for both categories;
        # other assets still execute their original native path unchanged.
        if self.category_name in ('wuliangye', 'wine_bottle'):
            repair_bottle_rigid_body(self.stage.GetPrimAtPath(self.usd_prim_path))
        elif self.category_name == 'socket':
            repair_socket_rigid_body(self.stage.GetPrimAtPath(self.usd_prim_path))
        elif self.category_name in ('pokeball', 'pen'):
            repair_known_clutter_collision(self.stage.GetPrimAtPath(self.usd_prim_path), self.usd_path)
        return native(self)
    setup_physics._robodojo_62 = True
    return setup_physics


def clutter_collision_migrations():
    return [dict(value) for _, value in sorted(_CLUTTER_MIGRATIONS.items())]


def repair_known_clutter_collision(root, asset_path):
    """Use verified 5.1 cooked inputs for two version-sensitive clutter assets.

    The original 6.2 convex decomposition changes their contact support and
    COM, making the saved layouts roll. These are actual 5.1 convex polygons,
    not tuned geometry. 6.2 still cooks/solves them: this is research only.
    Original asset, visuals, transforms, mass/material settings and predicates
    are retained. Remove the old collider schemas (disabling alone still
    contributes to automatic mass properties), then author native hulls.
    """
    import hashlib
    import json
    from pathlib import Path
    from pxr import PhysxSchema, Usd, UsdGeom, UsdPhysics

    asset_path = Path(asset_path).resolve()
    suffixes = ('/Assets/Object/RoboDojo/Clutter/pokeball/00004/object.usdz',
                '/Assets/Object/RoboDojo/Clutter/pen/00001/object.usdz')
    suffix = next((s for s in suffixes if asset_path.as_posix().endswith(s)), None)
    if suffix is None:
        return None
    payload = Path(__file__).with_name('robodojo_clutter51.json').read_bytes()
    if hashlib.sha256(payload).hexdigest() != CLUTTER_BASELINE_SHA256:
        raise ValueError('RoboDojo 5.1 凸包基线文件校验失败，不能静默使用其他碰撞形状。')
    baseline = json.loads(payload)
    row = next(r for r in baseline['assets'] if r['asset_suffix'] == suffix)
    if hashlib.sha256(asset_path.read_bytes()).hexdigest() != row['asset_sha256']:
        raise ValueError(f'RoboDojo 凸包迁移原资产版本不符：{suffix}；需要重新核验原生碰撞。')
    if not root or not root.HasAPI(UsdPhysics.RigidBodyAPI):
        raise ValueError('杂物凸包迁移需要官方受控刚体根。')
    key = str(root.GetPath())
    paths = [str(root.GetPath()) + f'/collision/Baseline51Hull_{i:03d}'
             for i in range(len(row['convexes']))]
    info = {'profile': baseline['profile'], 'asset': suffix.lstrip('/'),
            'source_asset_sha256': row['asset_sha256'], 'hulls': len(paths),
            'cooking_and_solver': 'Isaac Sim6.2', 'benchmark_equivalent': False}
    marker = root.GetCustomDataByKey('embodiClutterCollisionProfile')
    if marker:
        if marker != baseline['profile']:
            raise ValueError('杂物已有不同碰撞迁移，不能覆盖。')
        active = [p for p in Usd.PrimRange(root) if p.HasAPI(UsdPhysics.CollisionAPI)]
        if {str(p.GetPath()) for p in active} != set(paths):
            raise ValueError('杂物凸包迁移不完整，不能继续初始化。')
        _CLUTTER_MIGRATIONS[key] = info
        return dict(info)
    colliders = [p for p in Usd.PrimRange(root) if p.HasAPI(UsdPhysics.CollisionAPI)]
    if len(colliders) != 1 or colliders[0] != root.GetChild('collision'):
        raise ValueError('杂物具有未验证的额外碰撞体，不能迁移。')
    original = colliders[0]
    mesh = UsdGeom.Mesh(original)
    if (not mesh or not UsdPhysics.CollisionAPI(original).GetCollisionEnabledAttr().Get()
            or UsdPhysics.MeshCollisionAPI(original).GetApproximationAttr().Get() != 'convexDecomposition'):
        raise ValueError('杂物原始碰撞类型或启用状态与核验基线不同。')
    arrays = [np.asarray(mesh.GetPointsAttr().Get(), dtype='<f4'),
              np.asarray(mesh.GetFaceVertexCountsAttr().Get(), dtype='<i4'),
              np.asarray(mesh.GetFaceVertexIndicesAttr().Get(), dtype='<i4')]
    if hashlib.sha256(b''.join(a.tobytes() for a in arrays)).hexdigest() != row['source_mesh_sha256']:
        raise ValueError('杂物碰撞网格存在额外修改，不能用原基线覆盖。')
    allowed_schemas = {'PhysicsCollisionAPI', 'PhysicsMeshCollisionAPI', 'PhysxConvexDecompositionCollisionAPI'}
    for schema in original.GetAppliedSchemas():
        if schema.startswith(('Physics', 'Physx')) and schema not in allowed_schemas:
            raise ValueError(f'杂物碰撞体有额外物理 schema {schema}，需要单独迁移。')
    allowed_attributes = {'physics:approximation', 'physics:collisionEnabled',
        'physxConvexDecompositionCollision:errorPercentage', 'physxConvexDecompositionCollision:hullVertexLimit',
        'physxConvexDecompositionCollision:maxConvexHulls', 'physxConvexDecompositionCollision:minThickness',
        'physxConvexDecompositionCollision:shrinkWrap'}
    expected_decomposition = {'errorPercentage': .02, 'hullVertexLimit': 16, 'maxConvexHulls': 64,
                              'minThickness': .02, 'shrinkWrap': True}
    for prop in original.GetAuthoredProperties():
        name = prop.GetName()
        if name.startswith(('physics:', 'physx')) and name not in allowed_attributes:
            raise ValueError(f'杂物碰撞体有显式物理参数 {name}，不能忽略。')
    for name, expected in expected_decomposition.items():
        attr = original.GetAttribute('physxConvexDecompositionCollision:' + name)
        if not attr or not np.isclose(float(attr.Get()), float(expected), rtol=1e-6, atol=1e-9):
            raise ValueError(f'杂物原凸分解参数 {name} 已改变，需要重新核验。')
    if any(root.GetStage().GetPrimAtPath(path) for path in paths):
        raise ValueError('杂物目标凸包路径已有内容，不能覆盖。')
    # All preconditions precede mutation. Keep authored source attributes and
    # material relationships; only its now-replaced collider tags are removed.
    for schema in (PhysxSchema.PhysxConvexDecompositionCollisionAPI, UsdPhysics.MeshCollisionAPI,
                   UsdPhysics.CollisionAPI):
        if not original.RemoveAPI(schema):
            raise RuntimeError('无法移除已替代的原凸分解 schema。')
    for path, hull in zip(paths, row['convexes']):
        native = UsdGeom.Mesh.Define(root.GetStage(), path)
        native.CreatePointsAttr(hull['vertices'])
        native.CreateFaceVertexCountsAttr(hull['face_counts'])
        native.CreateFaceVertexIndicesAttr(hull['indices'])
        native.CreateSubdivisionSchemeAttr('none')
        native.CreateVisibilityAttr('invisible')
        UsdPhysics.CollisionAPI.Apply(native.GetPrim()).CreateCollisionEnabledAttr(True)
        UsdPhysics.MeshCollisionAPI.Apply(native.GetPrim()).CreateApproximationAttr('convexHull')
        PhysxSchema.PhysxConvexHullCollisionAPI.Apply(native.GetPrim()).CreateMinThicknessAttr(0.)
    root.SetCustomDataByKey('embodiClutterCollisionProfile', baseline['profile'])
    _CLUTTER_MIGRATIONS[key] = info
    return dict(info)


def repair_bottle_rigid_body(root):
    """Unify the known single-body bottle under RigidObject's controlled root.

    Only a redundant, dynamic, otherwise unconfigured child body is accepted.
    Geometry, colliders, materials, transforms and the upstream configured mass
    stay intact. This edits the composed runtime stage, never the asset file.
    More complex body hierarchies require an explicit migration, not flattening.
    """
    from pxr import Usd, UsdGeom, UsdPhysics

    if not root or not root.HasAPI(UsdPhysics.RigidBodyAPI):
        raise ValueError('Bottle migration requires its controlled rigid-body root')
    prims = list(Usd.PrimRange(root))
    children = [p for p in prims[1:] if p.HasAPI(UsdPhysics.RigidBodyAPI)]
    if not children:
        return []
    if len(children) != 1:
        raise ValueError('Bottle has multiple nested bodies; explicit migration required')
    for prim in prims:
        if prim.IsA(UsdPhysics.Joint) or prim.HasAPI(UsdPhysics.ArticulationRootAPI):
            raise ValueError('Bottle migration cannot flatten joints or articulations')
        if prim != root and prim.IsA(UsdGeom.Xformable) and UsdGeom.Xformable(prim).GetResetXformStack():
            raise ValueError('Bottle migration cannot alter an independent transform stack')
    child = children[0]
    body = UsdPhysics.RigidBodyAPI(child)
    if not body.GetRigidBodyEnabledAttr().Get() or body.GetKinematicEnabledAttr().Get():
        raise ValueError('Bottle migration requires a dynamic enabled child body')
    # Unknown authored body/mass properties must not be silently discarded or
    # reinterpreted. The shipped bottle only authors the two flags above.
    for prop in child.GetAuthoredProperties():
        name = prop.GetName()
        if name.startswith(('physics:', 'physxRigidBody:')) and name not in (
                'physics:rigidBodyEnabled', 'physics:kinematicEnabled'):
            raise ValueError(f'Bottle child has authored physics property {name}; explicit migration required')
    for schema in child.GetAppliedSchemas():
        # Kit attaches an empty PhysxRigidBodyAPI while composing these assets.
        # Its authored parameters (if any) were rejected above; the empty API
        # does not declare an additional body or override solver properties.
        if schema.startswith(('Physics', 'Physx')) and schema not in ('PhysicsRigidBodyAPI', 'PhysxRigidBodyAPI'):
            raise ValueError(f'Bottle child has additional physics schema {schema}; explicit migration required')
    if not child.RemoveAPI(UsdPhysics.RigidBodyAPI):
        raise RuntimeError('Could not remove the redundant bottle child body')
    return [str(child.GetPath())]


def task_compatibility(task_id, profile):
    """Runtime compatibility only; this does not certify task success."""
    if profile == 'isaacsim62-research' and task_id in ('fold_clothes', 'fold_clothes_random'):
        reason = ('Isaac Sim 6.2 已移除 RoboDojo 布料任务依赖的 SingleClothPrim 粒子布料接口；'
                         '原生三角表面 XPBD FEM 可用，但原衣料非零 adhesion=0.1、'
                         'particle_adhesion_scale=0.2、gravity_scale=2 及弹簧材料到连续介质的映射尚未验证。'
                         f'{task_id} 因材料迁移阻塞，不能忽略这些参数或以原型测试计为任务通过。'
                         '保留原5.1任务及资产；研究迁移必须 benchmark_equivalent=false，不使用刚体或体积固体替代薄布。')

        return {'supported': False, 'compatibility_code': 'material_migration', 'reason': reason}
    return {'supported': True}


def validate_task_compatibility(task_id, profile):
    status = task_compatibility(task_id, profile)
    if not status['supported']:
        raise ValueError(status['reason'])

def validate_socket_asset(asset):
    """Read-only validation of the specific official rigid power-strip asset."""
    from pathlib import Path
    from pxr import Usd

    asset = Path(asset)
    if not asset.exists():
        return  # The native asset loader retains its missing-asset diagnostic.
    stage = Usd.Stage.Open(str(asset))
    if stage is None:
        raise ValueError(f'无法读取插座 USD：{asset}')
    _socket_body_plan(stage.GetDefaultPrim())


def _socket_body_plan(root):
    """Validate all bodies before editing any schema.

    RoboDojo's task YAML declares one Rigid socket, with a single root pose,
    mass and insertion landmarks; no button DOF or articulated controller.
    The shipped asset instead tags its housing and decorative button as two
    unconstrained bodies, with a zero-joint articulation on the housing.
    This exact structure can be represented by compound colliders on that
    task-controlled rigid body. Independent physics parameters or joints are
    not an equivalent representation and must be explicitly migrated.
    """
    from pxr import Usd, UsdGeom, UsdPhysics

    if not root:
        raise ValueError('插座迁移要求有效的 USD 根节点')
    prims = list(Usd.PrimRange(root))
    bodies = [p for p in prims[1:] if p.HasAPI(UsdPhysics.RigidBodyAPI)]
    if not bodies:
        if any(p.HasAPI(UsdPhysics.ArticulationRootAPI) or p.IsA(UsdPhysics.Joint) for p in prims):
            raise ValueError('插座存在关节或articulation，不能按单刚体处理')
        return []
    if len(bodies) != 2 or {p.GetName() for p in bodies} != {'E_body_3', 'E_button_6'}:
        raise ValueError('插座多刚体结构与官方 housing/button 结构不符，需要独立迁移')
    for prim in prims:
        if prim.IsA(UsdPhysics.Joint):
            raise ValueError('插座包含关节，不能合并其自由度')
        if prim != root and prim.IsA(UsdGeom.Xformable) and UsdGeom.Xformable(prim).GetResetXformStack():
            raise ValueError('插座含独立变换栈，不能合并刚体')
        if prim.HasAPI(UsdPhysics.ArticulationRootAPI) and prim.GetName() != 'E_body_3':
            raise ValueError('插座 articulation 不在已确认的 housing 节点')
    for body in bodies:
        if body.GetParent() != root:
            raise ValueError('插座子刚体必须直接属于受控根')
        api = UsdPhysics.RigidBodyAPI(body)
        if not api.GetRigidBodyEnabledAttr().Get() or api.GetKinematicEnabledAttr().Get():
            raise ValueError('插座子刚体要求启用且为动态，不能改写其运动学语义')
        for prop in body.GetAuthoredProperties():
            name = prop.GetName()
            if name.startswith(('physics:', 'physx')) and name not in (
                    'physics:rigidBodyEnabled', 'physics:kinematicEnabled', 'physics:simulationOwner'):
                raise ValueError(f'插座子刚体有显式物理属性 {name}，不能丢弃或重分配')
            if name == 'physics:simulationOwner' and prop.GetTargets():
                raise ValueError('插座子刚体指定了独立simulationOwner')
        for schema in body.GetAppliedSchemas():
            if schema.startswith(('Physics', 'Physx')) and schema not in (
                    'PhysicsRigidBodyAPI', 'PhysxRigidBodyAPI', 'PhysicsArticulationRootAPI', 'PhysxArticulationAPI'):
                raise ValueError(f'插座子刚体有额外物理schema {schema}')
        if not any(p.HasAPI(UsdPhysics.CollisionAPI) for p in Usd.PrimRange(body)):
            raise ValueError('插座子刚体缺少原生碰撞体')
    return bodies


def repair_socket_rigid_body(root):
    """Represent the official Rigid socket as one body with unchanged colliders.

    Only the validated schema tags are removed from the composed stage; no
    mesh, material, transform, mass setting, joint or source asset is changed.
    Upstream RigidObject still assigns the root mass and material afterward.
    """
    from pxr import UsdPhysics

    if not root or not root.HasAPI(UsdPhysics.RigidBodyAPI):
        raise ValueError('插座迁移要求官方受控刚体根')
    bodies = _socket_body_plan(root)
    for body in bodies:
        if body.HasAPI(UsdPhysics.ArticulationRootAPI):
            if not body.RemoveAPI(UsdPhysics.ArticulationRootAPI):
                raise RuntimeError('无法移除已验证的零关节articulation标签')
        if not body.RemoveAPI(UsdPhysics.RigidBodyAPI):
            raise RuntimeError('无法迁移插座冗余子刚体')
    return [str(p.GetPath()) for p in bodies]


def particle_material_compat(native):
    """Drop only unauthored legacy properties, never requested physics values.

    RoboDojo passes drag=None/lift=None from its fluid metadata. In 5.1 these
    values authored no USD property; 6.2 removed the keyword arguments. Any
    explicitly requested value fails before touching the stage.
    """
    @wraps(native)
    def create(*args, **kwargs):
        for key in ('drag', 'lift'):
            if kwargs.pop(key, None) is not None:
                raise ValueError(f'Isaac Sim 6.2 不支持粒子材质参数 {key}；不能忽略显式物理参数。')
        return native(*args, **kwargs)
    create._robodojo_62 = True
    return create


def create_mdl_material(mtl_url, mtl_name, mtl_path):
    """Retain the removed 5.1 helper contract using Kit's real MDL command."""
    import omni.kit.commands
    import omni.usd
    from pxr import Sdf, UsdShade
    omni.kit.commands.execute('CreateMdlMaterialPrim', mtl_url=mtl_url, mtl_name=mtl_name, mtl_path=mtl_path)
    prim = omni.usd.get_context().get_stage().GetPrimAtPath(mtl_path)
    if not prim.IsValid():
        raise RuntimeError('Kit did not create the requested native MDL material: ' + mtl_path)
    shader = UsdShade.Shader(omni.usd.get_shader_from_material(prim, get_prim=True))
    for name, kind in (('diffuse_texture', Sdf.ValueTypeNames.Asset), ('project_uvw', Sdf.ValueTypeNames.Bool),
                       ('texture_scale', Sdf.ValueTypeNames.Float2), ('texture_rotate', Sdf.ValueTypeNames.Float)):
        shader.CreateInput(name, kind)
    return UsdShade.Material(prim)


# Read-only diagnostics for the pinned upstream stability windows. The
# native return value always determines readiness; observations add no steps.
def _stability_array(value):
    if hasattr(value, 'detach'):
        value = value.detach().cpu().numpy()
    return np.asarray(value, dtype=float).reshape(-1).copy()


def observe_stability_check(native, angular_distance):
    @wraps(native)
    def check(manager, env, *args, **kwargs):
        records, failures = {}, []
        read_pose = manager.get_instance_pose
        previous_override = manager.__dict__.get('get_instance_pose')
        had_override = 'get_instance_pose' in manager.__dict__
        env._embodi_layout_diagnostics = []

        def observe(*a, **k):
            result = read_pose(*a, **k)
            index, actor = k['env_idx'], k['inst_name']
            position, rotation = map(_stability_array, result)
            record = records.setdefault((index, actor), {'step': -1})
            record['step'] += 1
            step = record['step']
            if step == 0:
                record['first'] = (position, rotation)
                return result
            if step == 200:
                record['window'] = (position, rotation)
            anchors = [(0, record['first'], 30.)]
            if step >= 200:
                anchors.append((200, record['window'], 10.))
            if not record.get('failed'):
                for anchor_step, (p0, q0), limit in anchors:
                    angle = float(abs(angular_distance(q0, rotation) * 180 / np.pi))
                    distance = float(np.abs(position - p0).max())
                    floor = float(manager.table_info[index].get('height', .765)) - .05
                    if angle > limit or distance > .04 or position[2] < floor:
                        failures.append({'actor': actor, 'env_index': int(index), 'sample': step,
                            'anchor_sample': anchor_step, 'angle_deg': angle, 'angle_limit_deg': limit,
                            'max_axis_displacement_m': distance, 'position_limit_m': .04,
                            'height_m': float(position[2]), 'height_min_m': floor})
                        record['failed'] = True
                        break
            return result

        manager.get_instance_pose = observe
        try:
            result = native(manager, env, *args, **kwargs)
            # Only diagnose a failure actually returned by the official check.
            if not bool(result[0]):
                env._embodi_layout_diagnostics = failures[:8]
            return result
        finally:
            if had_override:
                manager.get_instance_pose = previous_override
            else:
                del manager.get_instance_pose

    check._embodi_stability_diagnostics = True
    return check


def stability_failure_note(rows):
    return '；'.join(
        f'actor={r["actor"]}, env={r["env_index"]}, sample={r["sample"]}, '
        f'anchor_sample={r["anchor_sample"]}, rotation={r["angle_deg"]:.6f}deg/'
        f'{r["angle_limit_deg"]:g}deg, max_axis_displacement={r["max_axis_displacement_m"]:.6f}m/'
        f'{r["position_limit_m"]:g}m, height={r["height_m"]:.6f}m(min={r["height_min_m"]:.6f}m)'
        for r in rows)
