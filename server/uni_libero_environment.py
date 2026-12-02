"""Standard LIBERO and Panda binding for the uni-robot-agent protocol 4 runtime."""
import math

from uni_robot_agent.context.prompt import Prompt, PromptContext, assemble_prompt
from uni_robot_agent.services.environment.contracts import (
    ArmCommand, ArmControlCapabilities, ArmDescription, ArmState, PoseCommand,
    RequestRejected, StepReceipt,
)
from uni_robot_agent.tools.episode import EpisodeTools
from uni_robot_agent.tools.gripper.provider import GripperTools
from uni_robot_agent.tools.scene.provider import SceneTools

from .uni_environment_protocol import TierActProtocolEnvironment, _json_payload, _robot_joints, _robot_pose
from .uni_libero_profile import LIBERO_ADAPTER, LIBERO_CONTROL_FRAME, LIBERO_CONTROL_HZ, LIBERO_MAX_NATIVE_STEPS


class TierActLiberoProtocolEnvironment(TierActProtocolEnvironment):
    """Bind the existing Panda controller and private BDDL evaluator to uni tools."""

    integration = 'libero'
    adapter = LIBERO_ADAPTER
    control_frame = native_frame = LIBERO_CONTROL_FRAME
    control_frequency_hz = LIBERO_CONTROL_HZ
    max_episode_steps = LIBERO_MAX_NATIVE_STEPS

    def __init__(self, bridge, *, task, task_id=None):
        self._requires_fresh_observation = False
        super().__init__(bridge, task=task, task_id=task_id)

    def _robot_entries(self, observation):
        backend = observation.get('backend') or {}
        robots = observation.get('robots') or []
        if (backend.get('engine_id') != self.integration or observation.get('robot') != 'panda'
                or backend.get('control_frame') != 'world_z_up_m_wxyz'
                or not isinstance(robots, list) or len(robots) != 1):
            raise RequestRejected('This adapter requires the standard LIBERO Panda world-frame episode')
        robot = robots[0]
        if (not isinstance(robot, dict) or robot.get('id') != 'arm1' or robot.get('model') != 'panda'
                or (robot.get('tcp') or {}).get('frame') != 'world' or len(_robot_joints(robot)) != 7):
            raise RequestRejected('LIBERO did not report the expected Panda pose and seven measured joints')
        return {'arm': ('arm1', robot)}

    @staticmethod
    def _camera_role(name):
        return 'wrist' if name == 'wrist' else 'scene'

    def _describe_arm(self, name, robot):
        return ArmDescription(
            name=name, control_frame=self.control_frame,
            grasp_site_description='Native robosuite Panda gripper grip site in the MuJoCo world frame.',
            rotation_radius_m=.15,
            joint_names=[joint['name'] for joint in robot['joints']],
            control=ArmControlCapabilities(commands=['pose'], pose_solver='native', gripper='binary'),
        )

    def _environment_metadata(self, task_id):
        return {
            'instruction': self._instruction, 'task_id': task_id, 'adapter': self.adapter,
            'measurement_source': 'TierAct standard LIBERO / MuJoCo / robosuite Panda',
            'camera_calibration': 'measured' if self._calibrated else 'unavailable',
            'depth_support': 'unavailable', 'normalized_opening_tolerance': .075,
            'control_constraints': self._observation().get('limits', {}),
            'finish_statuses': ['success'],
        }

    def _episode_capabilities(self):
        return ['motion', 'capture']

    def _direct_providers(self):
        return (
            SceneTools(self.episode, names=('view_env_state', 'capture_scene')),
            GripperTools(self.episode),
            EpisodeTools(self.episode),
        )

    def _read_arm(self, robot):
        position, quaternion = _robot_pose(robot)
        gripper = robot.get('gripper') or {}
        bounds = gripper.get('opening_range_m_per_finger') or ()
        measured, command = gripper.get('position'), gripper.get('target_open_fraction')
        if (gripper.get('unit') != 'm_per_finger' or not isinstance(bounds, (list, tuple)) or len(bounds) != 2
                or any(type(value) not in (int, float) or not math.isfinite(value)
                       for value in (measured, command, *bounds))
                or not 0 <= bounds[0] < bounds[1] or not 0 <= command <= 1):
            raise RequestRejected('LIBERO did not report calibrated Panda finger opening and drive intent')
        opening = max(0., min(1., (measured-bounds[0])/(bounds[1]-bounds[0])))
        return ArmState(
            control_pose={'position': position, 'quaternion': quaternion},
            joints=_robot_joints(robot), gripper=opening, gripper_command=command,
            metadata={'measured': True, 'control_frame': self.control_frame,
                      'native_frame': self.native_frame, 'gripper_opening_measured': True},
        )

    def validate_commands(self, commands, mode):
        for command in commands:
            if (mode != 'pose' or not isinstance(command, PoseCommand) or command.solver != 'native'
                    or set(command.arms) != {'arm'} or not isinstance(command.arms['arm'], ArmCommand)):
                raise RequestRejected('Supply a native Panda pose for the single arm')
            if command.arms['arm'].gripper not in (0., 1.):
                raise RequestRejected('Panda gripper accepts only 0 closed or 1 open; omit to retain the command')

    def step_pose(self, command):
        with self._lock:
            self.validate_commands([command], 'pose')
            if self._requires_fresh_observation:
                raise RequestRejected('Capture a current observation before issuing another physical command')
            before = self.read_state()
            target = command.arms['arm']
            observation = self._observation()
            try:
                output = self._call('execute_action', {
                    'observation_id': observation['observation_id'],
                    'action': {
                        'status': 'move', 'frame': 'world', 'robot_id': 'arm1',
                        'position_m': list(target.pose.position), 'quaternion_wxyz': list(target.pose.quaternion),
                        'gripper_open': target.gripper, 'duration_s': 1/self.control_frequency_hz,
                        'explanation': 'uni-robot-agent LIBERO Panda pose step',
                    },
                })
            except Exception as error:
                return self._uncertain_motion(error)
            payload = _json_payload(output) or {}
            result = payload.get('result') or {}
            after = self.read_state()
            advanced = after.native_steps-before.native_steps
            if (not output.success or not isinstance(result, dict) or result.get('status') != 'complete'
                    or advanced < 1):
                message = output.error or (result.get('message') if isinstance(result, dict) else None)
                return self._uncertain_motion(message or 'LIBERO did not confirm the physical action')
            self._version += 1
            return StepReceipt(
                accepted=True, state=self.read_state(),
                diagnostics={'adapter': self.adapter, 'controller': 'robosuite.OSC_POSE',
                             'executed_commands': 1, 'executed_native_steps': advanced,
                             'stop_confirmed': True},
                stop_confirmed=True,
            )

    def _uncertain_motion(self, error):
        self._requires_fresh_observation = True
        self._version += 1
        return self._error_receipt(error, outcome='unknown')

    def capture(self, cameras=None, *, high_resolution=False):
        with self._lock:
            if self._requires_fresh_observation:
                output = self._call('observe', {'calibrated': True})
                if not output.success:
                    raise RequestRejected(output.error or 'A fresh LIBERO observation is unavailable')
                self._requires_fresh_observation = False
            return super().capture(cameras, high_resolution=high_resolution)

    def step_joints(self, command):
        raise RequestRejected('This Direct adapter only dispatches native Panda pose commands')


def libero_episode_prompt(episode, task, tool_names, contributions):
    base = Prompt(
        system=(
            'You control one Franka Panda robot in standard LIBERO simulation. '
            'Use the supplied RGB views and measured calibration with robot state to plan closed-loop actions. '
            'Your arm is named arm. Its pose is the native Panda gripper site, in world metres and wxyz quaternion. '
            'For move, supply XYZ in metres and fixed-axis XYZ roll, pitch, yaw in radians. '
            'Supply gripper 0 to close or 1 to open, or omit the gripper to retain its current command. '
            'Gripper opening is measured, but does not establish object contact. '
            'Capture the front, side and wrist views as needed. Depth and privileged object poses are unavailable. '
            'Wait for and inspect physical feedback before dependent actions. '
            'After an uncertain action use a fresh observation before replanning and never replay blindly. '
            'Only finish after observations support completion of the entire instruction. '
            'The environment independently evaluates completion with its BDDL predicates.'
        ),
        user=f'Task: {task}\nInstruction: {task}\n',
    )
    context = PromptContext(
        integration_name='libero', task=task, episode=episode, session_dir=episode.output,
        action_profile='direct', tool_profile='direct', tool_return_mode='background',
        resource_scheduling='per-resource', tool_names=tuple(tool_names),
    )
    return assemble_prompt(base, context, contributions=tuple(contributions))
