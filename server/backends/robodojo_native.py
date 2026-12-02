"""Native RoboDojo session, imported only inside its Isaac Sim process.

Reuse the pinned EvalEnv, layout loader, IK, control interpolation, cameras and
task reward implementation. Host-driven research sessions do not start a policy
WebSocket client or write an official leaderboard result.
"""
from __future__ import annotations

import hashlib
from copy import deepcopy
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import numpy as np

from .rtx_rendering import SETTINGS as RESEARCH_RENDER_SETTINGS
from .robodojo_tracking import PoseTracking, take_with_pose_tracking
RESEARCH_SETTLING_RENDER_SETTINGS = {
    **RESEARCH_RENDER_SETTINGS,
    '/rtx/pathtracing/spp': 1,
    '/rtx/pathtracing/totalSpp': 1,
    '/rtx/pathtracing/clampSpp': 1,
    '/rtx/pathtracing/optixDenoiser/enabled': False,
}


def array(value):
    return value.detach().cpu().numpy() if hasattr(value, 'detach') else np.asarray(value)


def _physical_vector(value, size):
    vector = array(value).astype(float, copy=False)
    if vector.shape != (size,) or not np.isfinite(vector).all():
        raise ValueError('Invalid native physical vector')
    # Collapse signed zero without hiding real numeric differences.
    return [float(x) if x else 0. for x in vector]


def _physical_orientation(value):
    quaternion = _physical_vector(value, 4)
    if not np.isclose(np.linalg.norm(quaternion), 1., rtol=0., atol=1e-5):
        raise ValueError('Invalid native body quaternion')
    # A quaternion and its negation represent the same orientation.
    if next(x for x in quaternion if x) < 0.:
        return [-x if x else 0. for x in quaternion]
    return quaternion


def seed_parts(seed):
    if type(seed) is not int or not 0 <= seed <= 4294967295:
        raise ValueError('布局种子须为非负整数。')
    # Bijection, never wrap a finite layout pool and call it a new initial state.
    return seed % 3, seed // 3


def _validate_research_isaaclab(source_root):
    """Check the pinned editable fork without importing Lab's Kit launcher.

    The runtime source_root is authoritative, including in private app copies.
    A missing read-only SDK mount cannot be repaired by selecting the original
    5.1 fork or another environment's Lab through sys.path.
    """
    from importlib.util import find_spec

    lab_root = Path(source_root).resolve().parent / 'robodojo-isaaclab62'
    expected = lab_root / 'source/isaaclab/isaaclab/__init__.py'
    spec = find_spec('isaaclab')
    if not expected.is_file() or spec is None:
        raise ModuleNotFoundError(
            'RoboDojo isaacsim62-research 无法发现已适配的 IsaacLab：'
            f'需要 {expected}；请核对当前运行时 {sys.executable} 的 editable 安装，'
            f'并将 {lab_root} 的 source、apps 等运行文件按原绝对路径只读挂载到 guest。'
            '不能用 source_root/third_party/IsaacLab 的原5.1副本替代；'
            'benchmark_equivalent=false。', name='isaaclab')
    if not spec.origin or Path(spec.origin).resolve() != expected.resolve():
        raise ImportError(
            'RoboDojo isaacsim62-research 发现了不匹配的 IsaacLab：'
            f'{spec.origin}；需要 {expected}。请修复独立运行时的 editable 安装或挂载，'
            '不要通过 sys.path 切换 SDK；benchmark_equivalent=false。', name='isaaclab')


class HostPolicyBoundary:
    """EvalEnv.reset's policy reset is owned by the workbench controller.

    The native session receives explicit actions; accidental use of run_eval or
    its policy methods fails rather than silently returning dummy actions.
    """
    def __init__(self, **kwargs): pass

    def call(self, *, func_name, **kwargs):
        if func_name != 'reset':
            raise RuntimeError('交互会话由工作台提供动作，不运行官方外部策略客户端。')

    def close(self): pass


class NativeSession:
    def __init__(self, task_id, seed):
        self.app = self.env = None
        self.load_timing = {}
        started = time.perf_counter()
        from server.robodojo import runtime_config
        config = runtime_config()
        if config is None:
            raise ValueError('未配置 RoboDojo 原生运行时；请提供包含 Isaac Sim 5.1 与官方资产的 Linux GPU 环境。')
        self.source_root = Path(config['source_root']).resolve()
        compatibility = config.get('profile') == 'isaacsim62-research'
        self.research_compatibility = compatibility
        os.chdir(self.source_root)
        sys.path[:0] = [str(self.source_root), str(self.source_root / 'XPolicyLab')]
        try:
            if compatibility:
                _validate_research_isaaclab(self.source_root)
            imported = time.perf_counter()
            from isaaclab.app import AppLauncher
            from env.camera_manager.capture.render_sync import add_zero_delay_kit_args
            self.load_timing['python_import_s'] = time.perf_counter()-imported
            args = SimpleNamespace(headless=True, enable_cameras=True, device='cuda:0',
                kit_args='--enable isaacsim.replicator.behavior --enable isaacsim.sensors.camera')
            if compatibility:
                # The pinned Lab experience fixes a 5.1 URDF extension binary.
                # Use the installed 6.2 experience; keep the task/physics code.
                args.experience = 'isaacsim.exp.base.python.kit'
                # RT2's DLSS reconstruction is unavailable on this runtime.
                # Use native path tracing + OptiX for usable RGB observations.
                # The explicit research profile is not benchmark-equivalent.
                # Native startup/reset renders hundreds of settling frames
                # that are not exposed to the agent. Keep those inexpensive;
                # the validated observation profile is applied after reset.
                args.renderer = 'PathTracing'
                args.samples_per_pixel_per_frame = 1
                args.denoiser = False
                args.anti_aliasing = 1
                # The base experience does not automatically register the
                # native conveyor node used by RoboDojo's authored USD graphs.
                args.kit_args += ' --enable isaacsim.asset.gen.conveyor'
            add_zero_delay_kit_args(args)
            launched = time.perf_counter()
            self.app = AppLauncher(vars(args)).app
            self.load_timing['kit_app_s'] = time.perf_counter()-launched
            if compatibility:
                migrated = time.perf_counter()
                # Kit must select its own USD binaries before any pxr import.
                # A pre-Kit schema probe can otherwise load the standalone
                # usd-core wheel and break PhysX extension ABI resolution.
                if task_id == 'plug_in_charger':
                    from .robodojo_isaac62 import validate_socket_asset
                    validate_socket_asset(self.source_root / 'Assets/Object/RoboDojo/Rigid/socket/00000/object.usdz')
                from .robodojo_isaac62 import apply_api_migrations
                apply_api_migrations()
                self.load_timing['sdk_compatibility_s'] = time.perf_counter()-migrated
            else:
                self.load_timing['sdk_compatibility_s'] = 0.
            self.initial_state = {}
            self.reset(task_id, seed)
            self.load_timing['initial_load_s'] = time.perf_counter()-started
            self.initial_state.setdefault('load_timing', {})['initial_load_s'] = self.load_timing['initial_load_s']
        except BaseException as exc:
            import traceback
            traceback.print_exception(exc)
            self._startup_failed = True
            from .native_lifecycle import defer_startup_cleanup
            if not compatibility or not defer_startup_cleanup(self.close):
                try: self.close()
                except Exception as cleanup: exc.add_note(f'RoboDojo 初始化清理失败：{cleanup}')
            raise

    def _create_environment(self, task_id, eval_seed):
        from omegaconf import OmegaConf
        from env.global_configs import ENV_CONFIG_PATH, BENCHMARK
        from utils.load_file import load_yaml
        from utils.pipeline_utils import process_config, process_randomization
        from task.RoboDojo import task_registry
        from src.eval_client import eval_env
        base = Path(ENV_CONFIG_PATH)
        cfg = load_yaml(str(base / 'arx_x5.yml'))
        cfg.update(task_name=task_id, num_envs=1, device_id=0, eval_batch=False,
                   policy_name='embodiworks_interactive', additional_info='research',
                   seed=eval_seed, physx_monitor_enabled=False)
        sections = {key: load_yaml(str(base / key / (cfg['config'][key] + '.yml')))
                    for key in ('sim', 'scene', 'camera', 'robot')}
        if self.research_compatibility:
            render = dict(sections['sim'].get('render') or {})
            # Lab's DLAA helper selects RT2 again after SimulationApp startup.
            # Apply the renderer at the final RenderCfg layer and leave that
            # helper unset; neither simulation nor task settings are changed.
            render['antialiasing_mode'] = None
            render['enable_dl_denoiser'] = False
            settings = dict(render.get('carb_settings') or {})
            settings.update(RESEARCH_SETTLING_RENDER_SETTINGS)
            render['carb_settings'] = settings
            sections['sim']['render'] = render
        sections['task_env'] = load_yaml(task_registry.task_config_path(
            str(self.source_root / 'task' / BENCHMARK / 'config'), task_id))
        sections['eval_cfg'] = cfg
        sections['deploy_cfg'] = {'port': 1, 'host': '127.0.0.1', 'policy_name': 'embodiworks_interactive'}
        full = OmegaConf.create(sections)
        full.sim.scene.num_envs = 1
        full.sim.seed = [0]
        full = process_randomization(full)
        full, eval_num = process_config(full, task_name=task_id)
        full.eval_cfg.eval_num = eval_num
        full.camera.default_frequency = cfg['observation']['collect_freq']
        # The official factory has no client injection argument. Bind only for
        # construction in this isolated process and restore it immediately.
        original = eval_env.WsModelClient
        try:
            eval_env.WsModelClient = HostPolicyBoundary
            self.env = eval_env.create_eval_env(full, self.app)
        finally:
            eval_env.WsModelClient = original
        # Platform video recorder owns recording; avoid an unfinalized duplicate
        # in the official evaluator's temporary video directory.
        self.env._stream_vision = lambda env_idx, frame: None

    def reset(self, task_id, seed):
        reset_started = time.perf_counter()
        eval_seed, layout_index = seed_parts(seed)
        environment_key = (task_id, eval_seed)
        rebuild = (not self.research_compatibility or self.env is None
                   or getattr(self, '_environment_key', None) != environment_key)
        self.load_timing['environment_reused'] = not rebuild
        if not rebuild:
            self.load_timing['environment_create_s'] = 0.
        if rebuild:
            if self.env is not None:
                self.env.close()
                self.env = None
            created = time.perf_counter()
            self._create_environment(task_id, eval_seed)
            self.load_timing['environment_create_s'] = time.perf_counter()-created
            self._environment_key = environment_key
        # The upstream reset reloads the selected official layout, clears
        # rewards/actions, and resets the native robots/cameras. Rebuilding a
        # second PhysX scene in the same Kit app left stale tensor callbacks on
        # 6.2 and crashed push_T_random. Keep the official reset lifecycle.
        info = self.env.seed_manager.seed_info.get(layout_index)
        if info is None:
            raise ValueError(f'{task_id} 的官方 seed={eval_seed} 没有 layout_index={layout_index}；'
                             '请选已有布局，平台不会取模复用初态。')
        path = Path(info['scene_layout'])
        self.initial_state = {'task_id': task_id, 'eval_seed': eval_seed, 'layout_index': layout_index,
                              'layout_file': str(path),
                              'layout_sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
        if self.research_compatibility:
            # Keep the renderer type stable across native USD reloads. Only
            # the sampling cost of internal, unobserved settling frames varies.
            for key, value in RESEARCH_SETTLING_RENDER_SETTINGS.items():
                self.app.set_setting(key, value)
        native_reset_started = time.perf_counter()
        try:
            self.env.reset(seed=[layout_index])
        except Exception as exc:
            if (type(exc).__name__ == 'UnStableError'
                    and type(exc).__module__ == 'utils.cluttered_generator'):
                profile = 'isaacsim62-research' if self.research_compatibility else 'official-5.1'
                exc.add_note(f'RoboDojo 原生布局初始化不稳定：task={task_id}, seed={seed}, '
                             f'eval_seed={eval_seed}, layout_index={layout_index}, profile={profile}；'
                             f'layout={path}；sha256={self.initial_state["layout_sha256"]}。'
                             '请用上述同一实例和原始堆栈复现，检查布局与物体动力学。')
                rows = getattr(self.env, '_embodi_layout_diagnostics', [])
                if rows:
                    from .robodojo_isaac62 import stability_failure_note
                    exc.add_note('原生稳定检查的观测诊断（零基采样，不改判据）：' + stability_failure_note(rows))
            raise
        finally:
            self.load_timing['native_reset_s'] = time.perf_counter()-native_reset_started
            if self.research_compatibility:
                # Restore the usable observation mode even if native reset
                # raises. No initialization frames are returned to callers.
                for key, value in RESEARCH_RENDER_SETTINGS.items():
                    self.app.set_setting(key, value)
        if self.research_compatibility:
            from .robodojo_isaac62 import clutter_collision_migrations
            self.initial_state['collision_migrations'] = clutter_collision_migrations()
            self.initial_state['render_profile'] = {
                'renderer': 'PathTracing', 'samples_per_frame': 16,
                'max_accumulated_samples': 64, 'denoiser': 'OptiX'}
        # Official EE actions use coordinates relative to each replicated env
        # origin. This adapter exposes one world-frame environment only.
        origin = array(self.env.env_origins)[0]
        if origin.shape != (3,) or not np.allclose(origin, 0., atol=1e-7):
            raise ValueError('单场景原点不为零，不能将原生相对坐标标记为 world；请检查官方场景配置。')
        self.env.run_reward()
        if hasattr(self.env, 'get_score'): self.env.get_score()
        if getattr(self.env, 'interact', False) and hasattr(self.env, 'query_support_arm_traj'):
            self.env.query_support_arm_traj(env_idx=0)
        self.timestep = float(self.env.dt * int(self.env.obs_manager.collect_interval))
        if not np.isfinite(self.timestep) or self.timestep <= 0:
            raise ValueError('RoboDojo 官方观察/动作周期无效。')
        self.elapsed = 0.
        self._robots = [r for r in self.env.robot_manager.robot_list if r.type == 'target']
        if len(self._robots) != 2:
            raise ValueError('该官方任务当前未提供双 ARX X5 目标机械臂。')
        # Sort by native arm labels, not unspecified model construction order.
        self._robots.sort(key=lambda r: 0 if r.arm_name.startswith('left_') else 1)
        if [r.arm_name.split('_')[0] for r in self._robots] != ['left', 'right']:
            raise ValueError('无法确认官方左右臂身份。')
        self.home_action = self.hold_action()
        self.pose_tracking = PoseTracking(self.timestep) if self.research_compatibility else None
        self.applied_joint_action = deepcopy(self.home_action) if self.pose_tracking is not None else None
        self.last_control = None
        self.load_timing['reset_total_s'] = time.perf_counter()-reset_started
        self.initial_state['load_timing'] = dict(self.load_timing)

    def robot_states(self):
        manager = self.env.robot_manager
        result = []
        for idx, robot in enumerate(self._robots):
            key = manager.robot_key[manager.robot_list.index(robot)]
            indices = robot.arm_joint_indices
            q = array(key.data.joint_pos)[0, indices]
            v = array(key.data.joint_vel)[0, indices]
            limits = array(key.data.soft_joint_pos_limits)[0, indices]
            names = [key.joint_names[i] for i in indices]
            pose = array(manager.get_real_endpose(robot, [0], is_relative=True)[0])
            actual = float(manager.get_end_effector_real_val(robot, [0])[0][0])
            lo, hi = robot.gripper_scale
            openness = (actual - lo) / (hi - lo)
            if robot.gripper_move['sign'] != 1: openness = 1 - openness
            target = manager.control_manager.prev_control[0][manager.process_name(robot.gripper_name)]['position'][0]
            target = (target - lo) / (hi - lo)
            if robot.gripper_move['sign'] != 1: target = 1 - target
            values = np.r_[q, v, limits.ravel(), pose, actual, openness, target]
            if not np.isfinite(values).all(): raise RuntimeError('RoboDojo 机器人状态出现非有限值。')
            if len(q) != 6: raise ValueError('当前双 X5 适配要求每臂 6 个关节。')
            result.append({'id': f'arm{idx+1}', 'side': ('left', 'right')[idx],
                'joint_names': names, 'qpos': q.tolist(), 'qvel': v.tolist(), 'limits': limits.tolist(),
                'pose': pose.tolist(), 'gripper_actual': actual, 'gripper_open': float(np.clip(openness, 0, 1)),
                'gripper_target': float(np.clip(target, 0, 1))})
        return result

    def evaluation_initial_physics(self):
        """Read privileged native state strictly for the one-off evaluator fingerprint."""
        if self.elapsed != 0. or self.env.take_action_cnt[0] != 0:
            raise ValueError('Native environment has already advanced')

        layout_manager = self.env.scene_manager.layout_manager
        # Layout record order is replayed from the same source file. Runtime
        # instance names contain allocation counters and are only lookup keys.
        layout = layout_manager.saved_layouts[0]
        if any(layout.get(kind) or layout_manager.get_layout_records(0, kind)
               for kind in ('Dynamic', 'Articulation', 'Garment', 'Fluid')):
            raise ValueError('The layout also contains unsupported dynamic state')
        groups = layout['Rigid']
        expected_count = sum(len(instances) for instances in groups.values())
        records = layout_manager.get_layout_records(0, 'Rigid')
        names = [record['inst_name'] for record in records]
        if not names or len(names) != expected_count or len(set(names)) != expected_count:
            raise ValueError('Some layout rigid bodies could not be identified')
        bodies = []
        for name in names:
            body = layout_manager.get_scene_object(0, name)
            # Isaac's accessors fall back to USD attributes without a live PhysX view.
            if not body._rigid_prim_view.is_physics_handle_valid():
                raise ValueError('Unavailable native rigid body physics handle')
            position, orientation = body.get_world_pose()
            bodies.append({
                'position_m': _physical_vector(position, 3),
                'orientation_wxyz': _physical_orientation(orientation),
                'linear_velocity_m_s': _physical_vector(body.get_linear_velocity(), 3),
                'angular_velocity_rad_s': _physical_vector(body.get_angular_velocity(), 3),
            })

        manager = self.env.robot_manager
        arms = []
        for arm, side in zip(self._robots, ('left', 'right'), strict=True):
            if not arm.arm_name.startswith(side + '_'):
                raise ValueError('Unexpected native arm order')
            articulation = manager.robot_key[manager.robot_list.index(arm)]
            joints = list(arm.arm_joint_indices)
            fingers = list(arm.gripper_joint_indices)
            if len(joints) != 6 or not fingers or len(set(joints + fingers)) != len(joints + fingers):
                raise ValueError('Native arm or gripper joints are incomplete')
            joint_positions = array(articulation.data.joint_pos)[0]
            joint_velocities = array(articulation.data.joint_vel)[0]
            arms.append({
                'side': side,
                'joint_names': [articulation.joint_names[i] for i in joints + fingers],
                'arm_position_rad': _physical_vector(joint_positions[joints], 6),
                'arm_velocity_rad_s': _physical_vector(joint_velocities[joints], 6),
                'gripper_position_rad': _physical_vector(joint_positions[fingers], len(fingers)),
                'gripper_velocity_rad_s': _physical_vector(joint_velocities[fingers], len(fingers)),
            })
        dt = float(self.env.dt)
        interval = int(self.env.obs_manager.collect_interval)
        if not np.isfinite(dt) or dt <= 0. or interval < 1:
            raise ValueError('Invalid native timestep')
        return {'physics_step_s': dt, 'steps_per_control': interval, 'arms': arms, 'bodies': bodies}

    def hold_action(self):
        result = {}
        for r in self.robot_states():
            result[r['side'] + '_arm_joint_state'] = r['qpos']
            result[r['side'] + '_ee_joint_state'] = [r['gripper_target']]
        return result

    def advance(self, action):
        self.last_control = None
        manager = self.env.robot_manager
        tracker = getattr(self, 'pose_tracking', None)
        ramps = {}
        if tracker is not None:
            native_action, planned, ramps, details = tracker.prepare(
                manager, self._robots, action, self.applied_joint_action)
            if ramps:
                # An inactive arm holds its last applied setpoint while the
                # other arm moves. Do not retarget it to a drifting measurement.
                for name, previous in self.applied_joint_action.items():
                    if (name.endswith('_arm_joint_state') and name not in ramps
                            and np.array_equal(action.get(name), previous)):
                        hold = np.asarray(previous)
                        ramps[name] = (hold, hold)
        else:
            # Validate both IK results before take_action can move either arm.
            native_action = deepcopy(action)
            for robot in self._robots:
                name = robot.arm_name.split('_')[0] + '_ee_pose'
                if name in action:
                    solved = manager.solve_ik(target_pose=action[name], env_idx=0, robot=robot)
                    if solved is None or solved.get('status') != 'Success':
                        raise ValueError(f'{name} 的官方 IK 无解，未执行该动作。')
                    joints = array(solved['joint_value']).reshape(-1)
                    if joints.size != 6 or not np.isfinite(joints).all():
                        raise ValueError(f'{name} 的官方 IK 返回无效关节结果，未执行该动作。')
                    native_action.pop(name)
                    native_action[robot.arm_name + '_joint_state'] = joints.tolist()
        before = int(self.env.take_action_cnt[0])
        # Feed the already verified official IK solution to the official joint
        # path. Re-running stochastic IK in take_action could fail silently.
        try:
            take_with_pose_tracking(self.env, native_action, ramps)
        except Exception as exc:
            # The native call can advance physics before reward/capture fails.
            # Only the pre-execution IK check is a recoverable ValueError.
            raise RuntimeError(f'RoboDojo 原生动作执行失败，物理状态可能已变化：{type(exc).__name__}: {exc}') from exc
        after = int(self.env.take_action_cnt[0])
        if after == before and (self.env.end_flag[0] or before >= self.env.step_lim):
            return False
        if after != before + 1:
            raise RuntimeError('RoboDojo 原生仿真未确认恰好一次新动作，物理状态无法确认。')
        self.elapsed += self.timestep
        if tracker is not None:
            tracker.arms = planned
            self.applied_joint_action = native_action
            if details:
                self.last_control = {'time': self.elapsed, 'arms': details}
        return True

    def observe(self, *, calibrated=False):
        if calibrated:
            from ..uni_native_geometry.geometry import capture_geometry, CAMERA_ALIASES
            # RGB and K come from the SAME render product. Never pair the tiled
            # preview with Camera.initialize's aperture approximation.
            frames = capture_geometry(self.env, slot=0, cameras=list(CAMERA_ALIASES),
                                      depth_enabled=False, calibration_enabled=True)
            return {'instruction': self.env.obs_manager.instruction[0], 'vision': {
                CAMERA_ALIASES[name][0]: {
                    'color': frame['rgb'], 'intrinsic_K': frame['intrinsic'].tolist(),
                    'T_world_camera': frame['extrinsic'].tolist(),
                    'calibration': {**frame['calibration'], 'frame': 'world',
                                    'camera_axes': 'ros_optical', 'units': 'metres'},
                } for name, frame in frames.items()}}
        self.env.obs_manager.render_for_capture()
        return self.env.obs_manager.get_obs(env_idx_list=[0])[0]

    def video_views(self, cameras):
        """Capture tiled RGB once using the recording profile."""
        try:
            if self.research_compatibility:
                for key, value in RESEARCH_SETTLING_RENDER_SETTINGS.items():
                    self.app.set_setting(key, value)
            vision = self.observe()['vision']
            images = {}
            for name in cameras:
                color = vision.get(name, {}).get('color')
                if color is not None:
                    images[name] = np.array(color[..., :3], copy=True, order='C')
            return images
        finally:
            if self.research_compatibility:
                for key, value in RESEARCH_RENDER_SETTINGS.items():
                    self.app.set_setting(key, value)

    def video_rgb(self):
        """Return a cheap video-only RGB frame and restore the observation profile."""
        if not self.research_compatibility:
            return np.asarray(self.observe()['vision']['cam_head']['color'])[..., :3]
        for key, value in RESEARCH_SETTLING_RENDER_SETTINGS.items():
            self.app.set_setting(key, value)
        try:
            observation = self.observe()
            color = observation['vision']['cam_head']['color']
            return np.array(color[..., :3], copy=True, order='C')
        finally:
            for key, value in RESEARCH_RENDER_SETTINGS.items():
                self.app.set_setting(key, value)

    def evaluate(self):
        try:
            self.env.is_episode_end()
            scores = self.env.reward_manager.get_score() if hasattr(self.env, 'get_score') else None
        except Exception as exc:
            raise RuntimeError(f'RoboDojo 原生任务判定失败：{type(exc).__name__}: {exc}') from exc
        end = bool(self.env.end_flag[0])
        unstable = 0 in self.env.unstable_envs
        score = float(scores[0]) if scores is not None else None
        if score is not None and not np.isfinite(score):
            raise RuntimeError('RoboDojo 官方奖励返回非有限分数。')
        return {'terminal': end, 'success': end and bool(self.env.success[0]) and not unstable,
                'unstable': unstable, 'score': score,
                'instruction': self.env.obs_manager.instruction[0],
                'action_count': int(self.env.take_action_cnt[0]), 'action_limit': int(self.env.step_lim)}

    def close(self):
        try:
            if self.env is not None: self.env.close()
        finally:
            self.env = None
            app, self.app = self.app, None
            if app is not None:
                if getattr(self, 'research_compatibility', False):
                    # 6.2 fast shutdown exits directly. A native failure must
                    # not become an apparently successful exit status.
                    app.close(exit_code=int(getattr(self, '_startup_failed', False) or sys.exc_info()[0] is not None))
                else:
                    app.close()
