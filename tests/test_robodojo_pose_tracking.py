import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from server.backends.robodojo_native import NativeSession
from server.backends.robodojo_tracking import (
    POSE_SPEED_RAD_S, PoseTracking, next_setpoint, select_solution, take_with_pose_tracking,
)


class TrackingTests(unittest.TestCase):
    def setUp(self):
        self.robots = [
            SimpleNamespace(arm_name=f'{side}_arm', robot_name=side, arm_joint_indices=list(range(6)),
                            entity_origin_pose=[0., 0., 0., 1., 0., 0., 0.])
            for side in ('left', 'right')
        ]
        self.limits = np.tile([-2., 2.], (6, 1))
        self.joints = np.zeros(6)
        self.default = {'left_arm_joint_state': self.joints.tolist(),
                        'right_arm_joint_state': self.joints.tolist(),
                        'left_ee_joint_state': [1.], 'right_ee_joint_state': [.5]}
        self.pose = [.1, .2, .3, 1., 0., 0., 0.]
        self.track = PoseTracking(.04)
        self.manager = SimpleNamespace(
            robot_list=self.robots,
            robot_key=[SimpleNamespace(data=SimpleNamespace(soft_joint_pos_limits=self.limits[None]))
                       for _ in self.robots],
            get_joint=lambda robot, env_idx_list: [self.joints.tolist()],
            ik_solver={'left': 'left-planner', 'right': 'right-planner'},
        )

    def with_pose(self, *arms):
        action = self.default.copy()
        for side in arms:
            del action[f'{side}_arm_joint_state']
            action[f'{side}_ee_pose'] = self.pose
        return action

    def test_selection_rejects_invalid_and_preserves_joint_branch(self):
        solutions = np.array([[1.8]*6, [.19]*6, [4.]*6, [np.nan]*6])
        np.testing.assert_array_equal(select_solution(solutions, self.joints, self.limits), [.19]*6)
        self.assertIsNone(select_solution(solutions[2:], self.joints, self.limits))

    def test_setpoints_ramp_and_hold_without_accumulating_contact_error(self):
        reference = np.full(6, .64)
        command = self.joints
        velocity = self.joints
        for _ in range(20):
            last = command
            command, velocity = next_setpoint(last, velocity, reference, last, self.limits, .04)
            self.assertLessEqual(np.max(np.abs(velocity)), POSE_SPEED_RAD_S + 1e-12)
            self.assertTrue(np.all(last <= command))
            self.assertTrue(np.all(command <= reference))
        np.testing.assert_array_equal(command, reference)
        command, velocity = next_setpoint(np.full(6, .2), self.joints, reference, self.joints, self.limits, .04)
        np.testing.assert_array_equal(command, [.2]*6)
        np.testing.assert_array_equal(velocity, self.joints)

    def test_shared_ramp_does_not_change_joint_ratios(self):
        goal = np.array([.64, -.32, .08, .32, 0, .16])
        command, _ = next_setpoint(self.joints, self.joints, goal, self.joints, self.limits, .04)
        np.testing.assert_allclose(command, goal * command[0] / goal[0])

    def test_falls_back_to_native_ik_seeds_before_rejecting(self):
        with patch('server.backends.robodojo_tracking.ik_candidates',
                   side_effect=[np.empty((0, 6)), np.full((1, 6), .3)]) as solve:
            _, planned, _, _ = self.track.prepare(self.manager, self.robots, self.with_pose('left'), self.default)
        self.assertIsNone(solve.call_args.args[-1])
        np.testing.assert_array_equal(planned['left'].solution, [.3]*6)

    def test_pose_entry_keeps_nearby_applied_joint_command(self):
        held = {**self.default, 'left_arm_joint_state': [.12]*6}
        with patch('server.backends.robodojo_tracking.ik_candidates', return_value=np.full((1, 6), .15)):
            _, _, ramps, _ = self.track.prepare(self.manager, self.robots, self.with_pose('left'), held)
        np.testing.assert_array_equal(ramps['left_arm_joint_state'][0], [.12]*6)

    def test_pose_reuse_accepts_quaternion_sign_and_is_serializable(self):
        action = self.with_pose('left')
        with patch('server.backends.robodojo_tracking.ik_candidates', return_value=np.full((1, 6), .3)) as solve:
            _, self.track.arms, _, _ = self.track.prepare(self.manager, self.robots, action, self.default)
            action['left_ee_pose'] = self.pose[:3] + [-1., 0., 0., 0.]
            sent, planned, ramps, details = self.track.prepare(self.manager, self.robots, action, self.default)
        solve.assert_called_once()
        self.assertIs(details['left']['reused_solution'], True)
        self.assertIn('"reused_solution": true', json.dumps(details))
        self.assertEqual(sent['left_arm_joint_state'], planned['left'].command.tolist())
        np.testing.assert_array_equal(ramps['left_arm_joint_state'][0], self.track.arms['left'].command)
        self.assertEqual(sent['right_arm_joint_state'], self.default['right_arm_joint_state'])

    def test_raw_joint_motion_invalidates_cached_pose_and_keeps_raw_target(self):
        with patch('server.backends.robodojo_tracking.ik_candidates', return_value=np.full((1, 6), .3)) as solve:
            sent, self.track.arms, _, _ = self.track.prepare(self.manager, self.robots, self.with_pose('left'), self.default)
            frozen, _, ramps, _ = self.track.prepare(self.manager, self.robots, sent, sent)
            self.assertEqual(frozen, sent)
            self.assertEqual(ramps, {})
            raw = {**sent, 'left_arm_joint_state': [.1]*6}
            forwarded, self.track.arms, ramps, details = self.track.prepare(self.manager, self.robots, raw, sent)
            self.assertFalse(self.track.arms)
            self.assertEqual((forwarded, ramps, details), (raw, {}, {}))
            self.track.prepare(self.manager, self.robots, self.with_pose('left'), self.default)
        self.assertEqual(solve.call_count, 2)

    def test_rejected_second_arm_cannot_mutate_first_arm_or_advance(self):
        session = NativeSession.__new__(NativeSession)
        session.pose_tracking = self.track
        session.applied_joint_action = self.default
        session._robots = self.robots
        session.elapsed = 0.
        session.timestep = .04
        sent = []
        session.env = SimpleNamespace(robot_manager=self.manager, take_action_cnt=[0], take_action=sent.append)
        with patch('server.backends.robodojo_tracking.ik_candidates',
                   side_effect=[np.full((1, 6), .3), np.empty((0, 6)), np.empty((0, 6))]):
            with self.assertRaisesRegex(ValueError, 'right_ee_pose'):
                session.advance(self.with_pose('left', 'right'))
        self.assertEqual((sent, self.track.arms, session.elapsed), ([], {}, 0.))
        self.assertIs(session.applied_joint_action, self.default)
        self.assertIsNone(session.last_control)

    def test_ramp_preserves_gripper_and_support_and_restores_native_callback(self):
        def native_interpolation(control, index):
            return [{key: {'position': value['position'][:]} for key, value in control.items()} for _ in range(4)]

        def take_action(action):
            env.frames = env.process_control_info({key: {'position': value} for key, value in action.items()}, 0)

        env = SimpleNamespace(process_control_info=native_interpolation, take_action=take_action)
        commands = {'left_arm_joint_state': [1.]*6, 'left_ee_joint_state': [.4], 'support_joint_state': [.7]}
        ramps = {'left_arm_joint_state': (np.zeros(6), np.ones(6))}
        take_with_pose_tracking(env, commands, ramps)
        self.assertIs(env.process_control_info, native_interpolation)
        self.assertEqual([f['left_arm_joint_state']['position'][0] for f in env.frames], [.25, .5, .75, 1.])
        self.assertTrue(all(f['left_ee_joint_state']['position'] == [.4] for f in env.frames))
        self.assertTrue(all(f['support_joint_state']['position'] == [.7] for f in env.frames))
        with patch.object(env, 'take_action', side_effect=RuntimeError('native fault')):
            with self.assertRaisesRegex(RuntimeError, 'native fault'):
                take_with_pose_tracking(env, commands, ramps)
        self.assertIs(env.process_control_info, native_interpolation)
