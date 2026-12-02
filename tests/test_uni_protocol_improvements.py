from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from tests.test_uni_environment_protocol import Bridge, TierActProtocolEnvironment

if TierActProtocolEnvironment is not None:
    from uni_robot_agent.services.environment.contracts import ArmCommand, JointTarget, Pose, PoseCommand
    from uni_robot_agent.tools.toolkit import ToolOutput


@unittest.skipUnless(TierActProtocolEnvironment is not None, 'official isolated runtime required')
class CoreProtocolTests(unittest.TestCase):
    def setUp(self):
        self.bridge = Bridge()
        self.environment = TierActProtocolEnvironment(self.bridge, task='Stack the bowls.', task_id='stack_bowls')

    def tearDown(self): self.environment.shutdown()

    def test_finish_reads_actual_parent_envelope_and_only_accepts_boolean_true(self):
        for accepted in (True, False, 'true', 1, None):
            output = ToolOutput(extra={'feedback': [json.dumps({'round': 4,
                'result': {'accepted': accepted, 'message': 'operator-only verdict'},
                'session': {'finished': True, 'status': 'ended'}})]})
            with patch.object(self.environment, '_call', return_value=output):
                result = self.environment.finish('claimed', 'success')
            self.assertEqual(result['task_success'], accepted is True)
            self.environment._outcome = None

    def test_both_arms_submit_once_and_unknown_execution_is_not_replayed(self):
        self.bridge.latest_observation['control_capabilities'] = {'arm_step': 'synchronized'}
        state = self.environment.read_state()
        arms = {name: ArmCommand(pose=Pose(position=[arm.control_pose.position[0]+.01,
                    *arm.control_pose.position[1:]], quaternion=arm.control_pose.quaternion), gripper=.7)
                for name, arm in state.arms.items()}
        with patch.object(self.environment, '_call', return_value=ToolOutput()) as call:
            receipt = self.environment.step_pose(PoseCommand(arms=arms))
            self.assertTrue(receipt.accepted); self.assertEqual(call.call_count, 1)
            self.assertEqual(call.call_args.args[0], 'arm_step')
            self.assertEqual(set(call.call_args.args[1]['arms']), {'arm1', 'arm2'})
            self.assertEqual(receipt.diagnostics['adapter'], 'synchronized_native_tick')
        with patch.object(self.environment, '_call', side_effect=TimeoutError('response lost')) as call:
            receipt = self.environment.step_pose(PoseCommand(arms=arms))
            self.assertFalse(receipt.accepted); self.assertEqual(call.call_count, 1)
            self.assertEqual(receipt.execution_outcome, 'unknown')

    def test_calibration_bound_to_image_grid_and_original_snapshot_is_immutable(self):
        transform = [[1,0,0,.1],[0,1,0,.2],[0,0,1,.3],[0,0,0,1]]
        for camera in self.bridge.latest_observation['cameras']:
            camera.update(width=12,height=8,time=0.,intrinsic_K=[[10,0,5.5],[0,10,3.5],[0,0,1]],
                T_world_camera=deepcopy(transform),calibration={'status':'valid','source':'render_projection',
                    'frame':'world','camera_axes':'ros_optical','units':'metres',
                    'pixel_coordinates':'integer_pixel_centers','render_resolution':[12,8]})
        self.environment.shutdown()
        self.environment = TierActProtocolEnvironment(self.bridge, task='Stack the bowls.')
        self.assertTrue(all(c.has_calibration and not c.has_depth for c in self.environment.description.cameras))
        first = self.environment.capture()
        self.assertIsNone(first.cameras['head'].depth_m)
        self.bridge.latest_observation['cameras'][0]['T_world_camera'][0][3] = 9
        self.assertEqual(first.cameras['head'].T_world_from_optical[0,3], .1)
        self.bridge.latest_observation['cameras'][0]['width'] = 24
        with self.assertRaises(ValueError): self.environment.capture()

    def test_pose_command_can_move_one_arm_and_hold_other_with_joint_target(self):
        self.bridge.latest_observation['control_capabilities'] = {'arm_step': 'synchronized'}
        state = self.environment.read_state()
        names = list(state.arms)
        first, second = (state.arms[name] for name in names)
        targets = {
            names[0]: ArmCommand(pose=Pose(position=[first.control_pose.position[0]+.01,
                *first.control_pose.position[1:]], quaternion=first.control_pose.quaternion), gripper=.7),
            names[1]: JointTarget(joints=[second.joints[0]+.01, *second.joints[1:]], gripper=.7),
        }
        with patch.object(self.environment, '_call', return_value=ToolOutput()) as call:
            receipt = self.environment.step_pose(PoseCommand(arms=targets))
        self.assertTrue(receipt.accepted)
        self.assertEqual(call.call_count, 1)
        arms = call.call_args.args[1]['arms']
        self.assertEqual({arm['kind'] for arm in arms.values()}, {'pose','joints'})
