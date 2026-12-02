"""Run the official uni-robot-agent environment protocol over TierAct robot tools.

The TierAct robot session remains the physical authority. This module exposes
one prepared episode through the official protocol 4 service, then lets the
official client and tool providers own snapshots, receipts and motion programs.
Capabilities are derived from measurements; unavailable depth, calibration,
grasp-site geometry and actor services are never synthesized.
"""
from __future__ import annotations

import io
import json
import math
from pathlib import Path
import shutil
import tempfile
import time
from threading import RLock, local
from uuid import uuid4

import numpy as np
from PIL import Image
from .camera_calibration import measured_calibration

from uni_robot_agent.artifacts.store import ArtifactStore
from uni_robot_agent.integrations.prepared_episode import Episode
from uni_robot_agent.services.environment.client import EnvironmentClient
from uni_robot_agent.services.environment.contracts import (
    ArmControlCapabilities,
    ArmDescription,
    ArmState,
    CameraDescription,
    EnvironmentDescription,
    EnvironmentState,
    EpisodeInfo,
    JointCommand,
    JointTarget,
    NativeCommand,
    PathCommand,
    PoseCommand,
    RequestRejected,
    StepReceipt,
)
from uni_robot_agent.services.environment.routes import build_router
from uni_robot_agent.services.environment.service import EnvironmentService
from uni_robot_agent.services.environment.snapshots import CameraFrame, CapturedObservation
from uni_robot_agent.services.hosting import HttpServer, create_app
from uni_robot_agent.tools.episode import EpisodeTools, tool_policies as episode_policies
from uni_robot_agent.tools.gripper.provider import GripperTools, tool_policies as gripper_policies
from uni_robot_agent.tools.scene.provider import SceneTools, tool_policies as scene_policies
from uni_robot_agent.tools.skills import SkillTools, tool_policies as skill_policies


CONTROL_FREQUENCY_HZ = 25.0
CONTROL_DT_S = 1.0 / CONTROL_FREQUENCY_HZ
MAX_EPISODE_STEPS = 3000
T_NATIVE_FROM_GRASP = np.array([0.149335, -0.000002, -0.000854], dtype=float)
GRASP_SITE_DESCRIPTION = (
    "Nominal center between the two distal inner finger-pad area centroids; "
    "fixed to link6, not the fingertip or an object contact estimate. "
    "Local +X points toward the fingertips, fingers close along +/-Y, +Z completes "
    "the right-handed frame. Positions are metres and quaternions are wxyz. "
    "Calibrated tool openings use metres; native gripper values remain normalized 0 closed, 1 open. "
    "Neither is a contact sensor."
)
ROBOT_ALIASES = {
    "arm1": "left", "left": "left", "left_arm": "left",
    "arm2": "right", "right": "right", "right_arm": "right",
}


def _camera_role(name):
    return "scene" if name == "head" else "wrist" if name.endswith("_wrist") else "scene"


def _decode_image(data):
    with Image.open(io.BytesIO(data)) as image:
        return np.asarray(image.convert("RGB"), dtype=np.uint8).copy()


def _observation_robots(observation):
    robots = observation.get("robots")
    if isinstance(robots, list) and robots:
        result = {}
        for index, robot in enumerate(robots):
            if not isinstance(robot, dict):
                continue
            robot_id = robot.get("id") or f"arm{index + 1}"
            name = ROBOT_ALIASES.get(robot_id) or ROBOT_ALIASES.get(robot.get("side"))
            if name is None and len(robots) <= 2:
                name = ("left", "right")[index]
            if name in ("left", "right") and name not in result:
                result[name] = (robot_id, robot)
        if result:
            return result
    tcp = observation.get("tcp")
    if isinstance(tcp, dict):
        robot_id = observation.get("active_robot") or "arm1"
        return {ROBOT_ALIASES.get(robot_id, "left"): (robot_id, {
            "id": robot_id,
            "tcp": tcp,
            "joints": observation.get("joints") or [],
            "gripper": observation.get("gripper") or {},
            "actuators": observation.get("actuators") or [],
        })}
    raise RequestRejected("TierAct observation has no measured robot state")


def _robot_joints(robot):
    values = robot.get("joints") or []
    result = []
    for item in values:
        value = item.get("position_rad") if isinstance(item, dict) else item
        if type(value) not in (int, float) or not math.isfinite(value):
            raise RequestRejected("TierAct observation contains an invalid measured joint")
        result.append(float(value))
    return result


def _robot_pose(robot):
    tcp = robot.get("tcp") or {}
    position = tcp.get("position_m")
    quaternion = tcp.get("quaternion_wxyz")
    if (not isinstance(position, list) or len(position) != 3
            or not isinstance(quaternion, list) or len(quaternion) != 4
            or not np.isfinite(np.asarray(position + quaternion, dtype=float)).all()):
        raise RequestRejected("TierAct observation has no finite measured TCP pose")
    length = float(np.linalg.norm(quaternion))
    if length <= 1e-12:
        raise RequestRejected("TierAct observation has a zero TCP quaternion")
    return [float(value) for value in position], [float(value / length) for value in quaternion]


def _grippers(robot):
    gripper = robot.get("gripper") or {}
    measured = gripper.get("position", 1.0)
    command = gripper.get("target_open_fraction", measured)
    if type(measured) not in (int, float) or not 0 <= measured <= 1:
        raise RequestRejected("TierAct observation has an invalid measured gripper opening")
    if type(command) not in (int, float) or not 0 <= command <= 1:
        command = measured
    return float(measured), float(command)


def _json_payload(output):
    for text in reversed(list((output.extra or {}).get("feedback") or [])):
        if not isinstance(text, str):
            continue
        try:
            value = json.loads(text)
        except (TypeError, ValueError):
            continue
        if isinstance(value, dict):
            return value
    return None


def _pose_distance(left, right):
    position = float(np.linalg.norm(np.asarray(left.position) - np.asarray(right.position)))
    dot = abs(float(np.dot(left.quaternion, right.quaternion)))
    return position, 2 * math.acos(max(-1.0, min(1.0, dot)))


def _rotate(quaternion, vector):
    w, x, y, z = quaternion
    axis = np.array([x, y, z], dtype=float)
    value = np.asarray(vector, dtype=float)
    twice = 2 * np.cross(axis, value)
    return value + w * twice + np.cross(axis, twice)


def _grasp_pose(position, quaternion):
    return (np.asarray(position, dtype=float) + _rotate(quaternion, T_NATIVE_FROM_GRASP)).tolist(), list(quaternion)


def _native_pose(position, quaternion):
    return (np.asarray(position, dtype=float) - _rotate(quaternion, T_NATIVE_FROM_GRASP)).tolist(), list(quaternion)


class TierActProtocolEnvironment:
    """One official protocol 4 episode backed by the TierAct robot MCP."""

    integration = "robodojo"
    adapter = "tieract_protocol4_research"
    control_frame = "x5_grasp_site"
    native_frame = "link6"
    control_frequency_hz = CONTROL_FREQUENCY_HZ
    max_episode_steps = MAX_EPISODE_STEPS

    def __init__(self, bridge, *, task, task_id=None, episode_id=None, timeout_s=450,
                 hybrid_config=None, api_key=''):
        self.bridge = bridge
        observation = bridge.latest_observation or {}
        self._lock = RLock()
        self._closed = False
        self._version = 0
        self._ended = False
        self._outcome = None
        self._shutdown = local()
        self._episode_id = episode_id or "tieract-" + uuid4().hex
        self._task = task_id or task or self.integration
        self._instruction = observation.get("task_instruction") or task or self._task
        self._robots = self._robot_entries(observation)
        cameras = []
        for item in observation.get("cameras") or []:
            if isinstance(item, dict) and isinstance(item.get("name"), str):
                cameras.append(item["name"])
        if not cameras:
            raise RequestRejected("TierAct observation has no camera streams")
        self._camera_names = list(dict.fromkeys(cameras))
        self._calibrated = {item['name'] for item in observation.get('cameras', [])
                            if measured_calibration(item, time_s=observation.get('time')) is not None}
        self.description = EnvironmentDescription(
            arms=[self._describe_arm(name, robot) for name, (_, robot) in self._robots.items()],
            cameras=[
                CameraDescription(name=name, role=self._camera_role(name), has_depth=False,
                                  has_calibration=name in self._calibrated)
                for name in self._camera_names
            ],
            control_frequency_hz=self.control_frequency_hz,
            max_episode_steps=self.max_episode_steps,
            observation_interval_steps=5,
            metadata=self._environment_metadata(task_id or task),
        )
        self.info_model = EpisodeInfo(
            episode_id=self._episode_id,
            task=self._task,
            environment=self.description,
            capabilities=self._episode_capabilities(),
            integration=self.integration,
            metadata={
                "task_id": task_id or task,
                "instruction": self._instruction,
                "skill_namespace": self.integration,
                "adapter": self.adapter,
            },
        )
        self._root = Path(tempfile.mkdtemp(prefix="tieract-uni-episode-"))
        self._server_root = self._root / "environment"
        self._episode_root = self._root / "episode"
        self._server_root.mkdir()
        self._episode_root.mkdir()
        self.service = None
        self.server = None
        self.url = None
        self.client = None
        self.episode = None
        self.providers = ()
        self.hybrid = None
        self.hybrid_config = hybrid_config
        self.api_key = api_key
        self.timeout_s = timeout_s

    def _robot_entries(self, observation):
        robots = _observation_robots(observation)
        return {name: robots[name] for name in ("left", "right") if name in robots}

    _camera_role = staticmethod(_camera_role)

    def _describe_arm(self, name, robot):
        commands = ["pose"]
        if any(_robot_joints(entry) for _, entry in self._robots.values()):
            commands.append("joints")
        return ArmDescription(
            name=name,
            control_frame=self.control_frame,
            grasp_site_description=GRASP_SITE_DESCRIPTION,
            rotation_radius_m=float(np.linalg.norm(T_NATIVE_FROM_GRASP)),
            joint_names=[
                item.get("name", "") if isinstance(item, dict) else str(index)
                for index, item in enumerate(robot.get("joints") or [])
            ],
            control=ArmControlCapabilities(
                commands=commands, pose_solver="native", gripper="continuous", joint_preview=False,
            ),
        )

    def _environment_metadata(self, task_id):
        return {
            "instruction": self._instruction,
            "task_id": task_id,
            "skill_namespace": self.integration,
            "adapter": self.adapter,
            "measurement_source": "TierAct RoboDojo isaacsim62-research",
            "depth_support": "unavailable",
            "camera_calibration": "measured" if self._calibrated else "unavailable",
            "grasp_site": "official_x5_grasp_site_fixed_to_link6",
            "grasp_site_offset_m": T_NATIVE_FROM_GRASP.tolist(),
            "finish_statuses": ["success"],
        }

    def _episode_capabilities(self):
        return ["motion", "capture", "joint_prefix"]

    def _direct_providers(self):
        return (
            SkillTools(self.episode),
            SceneTools(self.episode, names=("view_env_state", "capture_scene")),
            GripperTools(self.episode),
            EpisodeTools(self.episode),
        )

    def _read_arm(self, robot):
        position, quaternion = _grasp_pose(*_robot_pose(robot))
        measured, command = _grippers(robot)
        return ArmState(
            control_pose={"position": position, "quaternion": quaternion},
            joints=_robot_joints(robot),
            gripper=measured,
            gripper_command=command,
            metadata={"measured": True, "control_frame": self.control_frame,
                      "native_frame": self.native_frame},
        )

    def start(self):
        if self.service is not None:
            return self
        self.service = EnvironmentService(
            self, self.info_model, ArtifactStore(self._server_root),
        )
        self.service.initialize()
        self.server = HttpServer(create_app(build_router(self.service)))
        self.url = self.server.start_background()
        self.client = EnvironmentClient(self.url, timeout_s=self.timeout_s)
        info = self.client.connect()
        self.episode = Episode(
            self.client, info, self._episode_root,
            artifacts=ArtifactStore(self._episode_root),
        )
        self.providers = self._direct_providers()
        if self.hybrid_config is not None:
            from .uni_hybrid import start_hybrid
            self.hybrid = start_hybrid(self.episode, self.hybrid_config, self.api_key)
            self.providers = (*self.providers, self.hybrid.provider)
        return self

    @property
    def tool_defs(self):
        return [tool for provider in self.providers for tool in provider.get_tools()]

    @property
    def policies(self):
        result = {}
        for provider in self.providers:
            if isinstance(provider, SkillTools):
                result.update(skill_policies())
            elif isinstance(provider, SceneTools):
                result.update(scene_policies())
            elif isinstance(provider, GripperTools):
                result.update(gripper_policies())
            elif isinstance(provider, EpisodeTools):
                result.update(episode_policies())
            else:
                from uni_robot_agent.tools.hybrid.provider import HybridTools, tool_policies as hybrid_policies
                if isinstance(provider, HybridTools):
                    result.update(hybrid_policies())
        return result

    @property
    def prompt_contributions(self):
        return tuple(
            contribution
            for provider in self.providers
            for contribution in provider.prompt_contributions
        )

    def _call(self, name, arguments):
        if self._closed:
            raise RequestRejected("The TierAct episode is closed")
        return self.bridge.parent_call(name, arguments)

    def _observation(self):
        observation = self.bridge.latest_observation
        if not isinstance(observation, dict) or not observation:
            raise RequestRejected("TierAct has not published an observation")
        return observation

    def _robot(self, name):
        entry = self._robots.get(name)
        if entry is None:
            raise RequestRejected(f"Unknown arm {name!r}")
        robot_id, _ = entry
        observation = self._observation()
        current = self._robot_entries(observation)
        if name not in current:
            raise RequestRejected(f"TierAct observation no longer reports arm {name!r}")
        return current[name]

    def _native_steps(self, observation):
        value = observation.get("steps")
        if type(value) is int and value >= 0:
            return value
        measured = observation.get("time")
        if type(measured) not in (int, float) or not math.isfinite(measured):
            return 0
        return max(0, round(float(measured) * self.control_frequency_hz))

    def read_state(self):
        with self._lock:
            observation = self._observation()
            arms = {}
            for name in self._robots:
                _, robot = self._robot(name)
                arms[name] = self._read_arm(robot)
            return EnvironmentState(
                arms=arms,
                state_version=self._version,
                native_steps=self._native_steps(observation),
                ended=self._ended,
                metadata={
                    "instruction": observation.get("task_instruction", self._instruction),
                    "native_time_s": observation.get("time"),
                    "control_frame": self.control_frame,
                    "camera_calibration": "measured" if self._calibrated else "unavailable",
                    "depth": "unavailable",
                },
            )

    def _error_receipt(self, error, *, outcome):
        return StepReceipt(
            accepted=False,
            state=self.read_state(),
            diagnostics={"reason": "tieract_rejected", "message": str(error)},
            execution_outcome=outcome,
            stop_confirmed=True if outcome == "none" else None,
            requires_operator_recovery=False,
        )

    def _execute_pose(self, name, target):
        observation = self._observation()
        robot_id, _ = self._robot(name)
        position, quaternion = _native_pose(target.pose.position, target.pose.quaternion)
        action = {
            "status": "move",
            "frame": "world",
            "position_m": position,
            "quaternion_wxyz": quaternion,
            "gripper_open": float(target.gripper),
            "duration_s": CONTROL_DT_S,
            "explanation": "uni-robot-agent protocol 4 pose step",
            "hand_joint_positions_rad": None,
            "robot_id": robot_id,
        }
        output = self._call("execute_action", {
            "observation_id": observation.get("observation_id"),
            "action": action,
        })
        error = output.error or ""
        if not output.success and "duration_s" in error and "greater than or equal" in error:
            # A running workbench process may still carry the former 0.5 s
            # validation floor. Validation rejected the request before any
            # physical command, so one compatibility resend is not a replay.
            action["duration_s"] = 0.5
            output = self._call("execute_action", {
                "observation_id": observation.get("observation_id"),
                "action": action,
            })
        return output

    def _execute_joints(self, name, target):
        observation = self._observation()
        robot_id, robot = self._robot(name)
        actuators = robot.get("actuators") or []
        names = [item.get("name") for item in actuators if isinstance(item, dict)]
        if len(names) != 7 or any(not isinstance(item, str) for item in names):
            raise RequestRejected("TierAct joint control is unavailable without measured actuator names")
        if len(target.joints) != 6:
            raise RequestRejected("TierAct joint control requires six arm joints")
        output = self._call("policy_chunk", {
            "generation": observation.get("generation"),
            "robot_id": robot_id,
            "joint_names": names,
            "actions": [[*target.joints, float(target.gripper)]],
        })
        return output

    def _changed(self, name, target, current):
        if isinstance(target, JointTarget):
            old = current.joints
            if len(old) != len(target.joints):
                return True
            return (
                max((abs(a - b) for a, b in zip(target.joints, old)), default=0.0) > 1e-5
                or abs(target.gripper - current.gripper_command) > 1e-5
            )
        position, rotation = _pose_distance(target.pose, current.control_pose)
        return position > 1e-4 or rotation > 1e-4 or abs(target.gripper - current.gripper_command) > 1e-5

    def _step_operations(self, operations, before_version):
        observation = self._observation()
        if observation.get('control_capabilities', {}).get('arm_step') == 'synchronized':
            arms = {}
            for kind, name, target in operations:
                robot_id, _ = self._robot(name)
                if kind == 'pose':
                    position, quaternion = _native_pose(target.pose.position, target.pose.quaternion)
                    arms[robot_id] = {'kind': 'pose', 'position_m': position,
                                     'quaternion_wxyz': quaternion, 'gripper': float(target.gripper)}
                else:
                    arms[robot_id] = {'kind': 'joints', 'joints': list(target.joints),
                                     'gripper': float(target.gripper)}
            try:
                output = self._call('arm_step', {'observation_id': observation.get('observation_id'),
                                               'generation': observation.get('generation'), 'arms': arms})
            except Exception as error:
                self._version = before_version + 1
                return self._error_receipt(error, outcome='unknown')
            if not output.success:
                # No automatic resend: a transport failure may follow a physical step.
                no_execution = bool(output.extra.get('no_execution'))
                if not no_execution: self._version = before_version + 1
                return self._error_receipt(output.error or 'Synchronized command failed',
                                           outcome='none' if no_execution else 'unknown')
            self._version = before_version + 1
            return StepReceipt(accepted=True, state=self.read_state(),
                diagnostics={'reason': 'tieract_protocol4', 'adapter': 'synchronized_native_tick',
                             'arms': {name: {'status': 'accepted'} for _, name, _ in operations},
                             'executed_commands': 1, 'stop_confirmed': True},
                execution_outcome=None, stop_confirmed=True, requires_operator_recovery=False)
        executed = 0
        outcomes = {}
        for kind, name, target in operations:
            try:
                output = self._execute_pose(name, target) if kind == "pose" else self._execute_joints(name, target)
            except Exception as error:
                if executed:
                    self._version = before_version + 1
                outcomes[name] = {"status": "unknown", "message": str(error)}
                return self._error_receipt(error, outcome="unknown")
            if not output.success:
                reason = output.error or "TierAct rejected the operation"
                no_execution = bool(output.extra.get("no_execution"))
                if not no_execution and "观察已过期" in str(reason):
                    no_execution = True
                outcome = "none" if no_execution else "partial" if executed else "unknown"
                if executed:
                    self._version = before_version + 1
                outcomes[name] = {"status": "rejected", "message": str(reason)}
                receipt = self._error_receipt(reason, outcome=outcome)
                receipt.diagnostics["arms"] = outcomes
                receipt.diagnostics["executed_commands"] = executed
                return receipt
            executed += 1
            outcomes[name] = {"status": "accepted"}
        if executed:
            self._version = before_version + 1
        diagnostics = {
            "reason": "tieract_protocol4",
            "arms": outcomes,
            "executed_commands": executed,
            "adapter": "sequential_tieract_commands",
            "stop_confirmed": True,
        }
        return StepReceipt(
            accepted=True,
            state=self.read_state(),
            diagnostics=diagnostics,
            execution_outcome=None,
            stop_confirmed=True,
            requires_operator_recovery=False,
        )

    def step_pose(self, command: PoseCommand):
        with self._lock:
            before = self.read_state()
            if command.solver != "native":
                raise RequestRejected("TierAct research adapter exposes only native pose control")
            operations = []
            for name, target in command.arms.items():
                if name not in self._robots:
                    raise RequestRejected(f"Unknown arm {name!r}")
                current = before.arms[name]
                if isinstance(target, JointTarget):
                    if len(target.joints) != len(current.joints) or not current.joints:
                        raise RequestRejected('TierAct joint command does not match measured arm joints')
                    if self._changed(name, target, current):
                        operations.append(('joints', name, target))
                    continue
                position, rotation = _pose_distance(target.pose, current.control_pose)
                if position > 1e-4 or rotation > 1e-4:
                    operations.append(("pose", name, target))
                elif abs(target.gripper - current.gripper_command) > 1e-5:
                    operations.append(("joints", name, JointTarget(
                        joints=list(current.joints), gripper=float(target.gripper),
                    )))
            if not operations:
                name = next(iter(self._robots))
                current = before.arms[name]
                if not current.joints:
                    raise RequestRejected("TierAct hold requires measured joint positions")
                operations.append(("joints", name, JointTarget(
                    joints=list(current.joints), gripper=float(current.gripper_command),
                )))
            return self._step_operations(operations, before.state_version)

    def step_joints(self, command: JointCommand):
        with self._lock:
            before = self.read_state()
            operations = []
            for name, target in command.arms.items():
                if name not in self._robots:
                    raise RequestRejected(f"Unknown arm {name!r}")
                current = before.arms[name]
                if len(target.joints) != len(current.joints) or not current.joints:
                    raise RequestRejected("TierAct joint command does not match measured arm joints")
                if self._changed(name, target, current):
                    operations.append(("joints", name, target))
            if not operations:
                name = next(iter(self._robots))
                current = before.arms[name]
                if not current.joints:
                    raise RequestRejected("TierAct hold requires measured joint positions")
                operations.append(("joints", name, JointTarget(
                    joints=list(current.joints), gripper=float(current.gripper_command),
                )))
            return self._step_operations(operations, before.state_version)

    def step_native(self, command: NativeCommand):
        raise RequestRejected("TierAct research adapter does not accept opaque native actions")

    def validate_commands(self, commands, mode):
        for command in commands:
            if isinstance(command, (NativeCommand, PathCommand)):
                raise RequestRejected("This command kind is not available in the TierAct research adapter")
            if isinstance(command, PoseCommand) and command.solver != "native":
                raise RequestRejected("TierAct research adapter exposes only native pose control")

    def preview_joints(self, commands):
        raise RequestRejected("Joint preview is unavailable in the TierAct research adapter")

    def capture(self, cameras=None, *, high_resolution=False):
        with self._lock:
            selected = self._camera_names if cameras is None else list(cameras)
            if (not selected or len(set(selected)) != len(selected)
                    or not set(selected) <= set(self._camera_names)):
                raise RequestRejected("cameras must name distinct available views")
            observation = self._observation()
            if self._calibrated and any(item.get('calibration', {}).get('status') != 'valid'
                                       for item in observation.get('cameras', []) if item.get('name') in selected):
                output = self._call('observe', {'calibrated': True})
                if not output.success:
                    raise RequestRejected(output.error or 'Calibrated RGB capture failed')
                observation = self._observation()
            images = dict(self.bridge.latest_images)
            metadata = {item['name']: item for item in observation.get('cameras', [])}
            frames = {}
            for name in selected:
                data = images.get(name)
                if data is None:
                    raise RequestRejected(f"Camera {name!r} has no measured frame")
                rgb = _decode_image(data)
                measured = measured_calibration(metadata.get(name, {}), image_size=rgb.shape[:2],
                                                time_s=observation.get('time'))
                if measured is None and name in self._calibrated:
                    raise RequestRejected(f'Camera {name!r} lost its measured calibration')
                frames[name] = CameraFrame(rgb, intrinsic_K=measured[0] if measured else None,
                    T_world_from_optical=measured[1] if measured else None,
                    calibration=measured[2] if measured else {
                        'status': 'unavailable', 'reason': 'The backend has not provided measured calibration'})
            state = self.read_state()
            return CapturedObservation(
                self._episode_id,
                state.state_version,
                time.time(),
                state.model_dump(mode="json"),
                frames,
                terminated=self._ended,
                truncated=False,
            ).freeze()

    def finish(self, reason, status=None):
        with self._lock:
            if self._outcome is not None:
                return self._outcome
            # EnvironmentService.close calls finish on its own thread. Closing
            # a failed or cancelled worker must not submit a completion claim.
            if getattr(self._shutdown, 'active', False):
                self._ended = True
                self._outcome = {
                    "task_success": False,
                    "accepted": False,
                    "complete": False,
                    "terminated": False,
                    "truncated": False,
                    "native_steps": self._native_steps(self.bridge.latest_observation or {}),
                    "finish_request": None,
                    "stop_reason": reason,
                    "message": "Harness closed without a completion request",
                    "adapter": self.adapter,
                }
                return self._outcome
            observation = self._observation()
            accepted = False
            message = "TierAct completion verification did not run"
            try:
                output = self._call("finish", {
                    "observation_id": observation.get("observation_id"),
                    "explanation": reason,
                })
                payload = _json_payload(output) or {}
                if isinstance(payload.get('result'), dict):
                    payload = payload['result']
                accepted = payload.get("accepted") is True and output.success
                message = payload.get("message") or output.error or message
            except Exception as error:
                message = str(error)
            self._ended = True
            self._outcome = {
                "task_success": accepted,
                "accepted": accepted,
                "complete": True,
                "terminated": accepted,
                "truncated": False,
                "native_steps": self.read_state().native_steps,
                "finish_request": {"reason": reason, "status": status},
                "stop_reason": "completion_claimed",
                "message": message,
                "adapter": self.adapter,
            }
            return self._outcome

    def close(self):
        # EnvironmentService calls this on finish while its HTTP response must
        # still be delivered; the owning harness stops the host in shutdown().
        self._closed = True

    def shutdown(self):
        try:
            if self.hybrid is not None:
                try:
                    self.hybrid.close()
                except Exception:
                    pass
            if self.service is not None:
                self._shutdown.active = True
                try:
                    self.service.close(reason="harness_shutdown")
                except Exception:
                    pass
                finally:
                    self._shutdown.active = False
            if self.client is not None:
                self.client.close()
            if self.server is not None:
                try:
                    self.server.stop()
                except Exception:
                    pass
            for store in (getattr(self.episode, "artifacts", None),):
                if store is not None:
                    store.close()
        finally:
            shutil.rmtree(self._root, ignore_errors=True)


def episode_prompt(episode, task, tool_names, contributions=(), *, tool_return_mode="background",
                   tool_profile="direct", action_model_name=None):
    """Build the official RoboDojo prompt from this prepared episode."""
    from uni_robot_agent.context.prompt import (
        PromptContext,
        assemble_prompt,
        get_prompt_builder,
    )

    context = PromptContext(
        integration_name="robodojo",
        task=task,
        episode=episode,
        session_dir=episode.output,
        action_model_name=action_model_name,
        action_profile=tool_profile,
        tool_profile=tool_profile,
        tool_return_mode=tool_return_mode,
        resource_scheduling="per-resource",
        tool_names=tuple(tool_names),
        tool_prompt_resources=("hybrid.md",) if tool_profile == "hybrid" else (),
    )
    base = get_prompt_builder("robodojo")(context)
    base = base.append(
        system=(
            "TierAct research boundary: simulator depth is not exposed. Use measured calibration only when "
            "the current camera snapshot provides it; never infer missing calibration. locate is not exposed. "
            "control_pose and move use the official fixed x5_grasp_site offset from the measured link6 pose. "
            "Native gripper values are normalized 0 closed to 1 open. Follow each tool's declared opening units; "
            "gripper commands do not prove object contact. Use only parameters present in the current tool schemas. "
            "A backend advertising synchronized arm_step submits both arms in one native control tick; "
            "otherwise receipts explicitly report sequential execution. Never replay a command with unknown physical outcome."
            + (" actor_act uses the official actor.v3/Hybrid runner and reviewer; the connected model "
               "remains the explicitly declared backend, not an implied official checkpoint."
               if tool_profile == "hybrid" else "")
        ),
        source="tieract_protocol4",
    )
    for contribution in contributions:
        base = base.append(
            system=contribution.system,
            user=contribution.user,
            source=contribution.source,
        )
    return assemble_prompt(base, context)
