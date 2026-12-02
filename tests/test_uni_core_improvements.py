"""Core adaptation regressions; synthetic measurements are not native physics proof."""
from copy import deepcopy
import unittest
from unittest.mock import patch
import numpy as np

from server.camera_calibration import measured_calibration
from server.uni_native_geometry.camera_projection import projection_intrinsic, ProjectionUnavailable
from server.uni_visual_history import select_visual_history
from tests.test_robodojo_backend import SessionFixture
from server.backends.robodojo_backend import RoboDojoSimulation


def camera():
    return {'name': 'head', 'width': 12, 'height': 8, 'time': .04,
            'intrinsic_K': [[10, 0, 5.5], [0, 10, 3.5], [0, 0, 1]],
            'T_world_camera': np.eye(4).tolist(),
            'calibration': {'status': 'valid', 'source': 'render_projection',
                'camera_axes': 'ros_optical', 'frame': 'world', 'units': 'metres',
                'pixel_coordinates': 'integer_pixel_centers', 'render_resolution': [12, 8]}}


class CameraTests(unittest.TestCase):
    def test_render_projection_pixel_centers_and_off_center(self):
        projection = [[2, 0, 0, 0], [0, 3, 0, 0], [.1, -.2, -1.1, -1], [0, 0, -.2, 0]]
        k = projection_intrinsic({'cameraModel': 'pinhole', 'cameraProjection': projection}, (100, 200))
        np.testing.assert_allclose(k, [[200, 0, 89.5], [0, 150, 39.5], [0, 0, 1]])
        with self.assertRaises(ProjectionUnavailable):
            projection_intrinsic({'cameraModel': 'pinhole', 'cameraProjection': np.eye(4)}, (100, 200))

    def test_mismatched_pixels_time_and_invalid_transform_fail_closed(self):
        value = camera()
        self.assertIsNotNone(measured_calibration(value, image_size=(8, 12), time_s=.04))
        for kwargs in ({'image_size': (16, 24)}, {'time_s': .08}):
            with self.assertRaises(ValueError): measured_calibration(value, **kwargs)
        for changed in ({'T_world_camera': np.zeros((4, 4)).tolist()},
                        {'intrinsic_K': [[float('nan'), 0, 0], [0, 1, 0], [0, 0, 1]]},
                        {'calibration': {**value['calibration'], 'camera_axes': 'unknown'}}):
            with self.assertRaises(ValueError): measured_calibration({**value, **changed})
        self.assertIsNone(measured_calibration({'name': 'head'}))


class HistoryTests(unittest.TestCase):
    def body(self, n=24):
        items = [{'role': 'user', 'content': [{'type': 'input_image', 'image_url': 'user-image'}]}]
        for i in range(n):
            items += [{'type': 'function_call', 'name': 'capture_scene', 'call_id': str(i), 'arguments': '{}'},
                      {'type': 'function_call_output', 'call_id': str(i), 'output': [
                          {'type': 'input_text', 'text': f'camera metadata {i}'},
                          {'type': 'input_image', 'image_url': f'image-{i}'}]}]
        return {'input': items, 'model': 'fixture', 'instructions': 'keep this'}

    def test_batches_preserve_all_calls_text_user_images_and_retry_determinism(self):
        body = self.body(); original = deepcopy(body)
        selected, note = select_visual_history(body, 'responses')
        self.assertEqual(note['evicted_images'], 20)
        self.assertEqual(note['retained_images'], 4)
        self.assertEqual(body, original)
        self.assertEqual(selected, select_visual_history(original, 'responses')[0])
        self.assertEqual(selected['input'][0], original['input'][0])
        self.assertEqual(len(selected['input']), len(original['input']))
        for index in range(1, len(selected['input']), 2):
            self.assertEqual(selected['input'][index], original['input'][index])
            self.assertEqual(selected['input'][index+1]['output'][0], original['input'][index+1]['output'][0])
        self.assertEqual(selected['input'][-6:], original['input'][-6:])
        self.assertEqual(select_visual_history(self.body(22), 'responses')[1]['evicted_images'], 0)

    def test_messages_keep_tool_ids_errors_and_other_user_images(self):
        tool = {'type': 'tool_result', 'tool_use_id': 'call', 'is_error': True,
                'content': [{'type': 'image', 'source': {'data': str(i)}} for i in range(23)]}
        body = {'messages': [{'role': 'user', 'content': [tool, {'type': 'image', 'source': {'data': 'user'}}]}]}
        result, note = select_visual_history(body, 'messages')
        self.assertEqual(note['evicted_images'], 20)
        saved = result['messages'][0]['content'][0]
        self.assertEqual(saved['tool_use_id'], 'call'); self.assertTrue(saved['is_error'])
        self.assertEqual(result['messages'][0]['content'][1], body['messages'][0]['content'][1])
        self.assertEqual(saved['content'][-3:], tool['content'][-3:])

    def test_provider_owned_and_compact_input_not_fabricated(self):
        body = {**self.body(), 'previous_response_id': 'provider-history'}
        self.assertIs(select_visual_history(body, 'responses')[0], body)
        self.assertEqual(select_visual_history({'input': 'text'}, 'responses')[1]['evicted_images'], 0)


class SynchronizedTests(unittest.TestCase):
    def setUp(self):
        self.patch = patch('server.backends.robodojo_backend.NativeSession', SessionFixture)
        self.patch.start(); self.sim = RoboDojoSimulation()

    def tearDown(self): self.sim.close(); self.patch.stop()

    def targets(self):
        return {'arm1': {'kind': 'pose', 'position_m': [.31, .3, .5], 'quaternion_wxyz': [1., 0., 0., 0.], 'gripper': .6},
                'arm2': {'kind': 'joints', 'joints': [.1]*6, 'gripper': .3}}

    def test_mixed_arm_targets_one_physics_tick(self):
        self.sim.arm_step({'generation': 1, 'arms': self.targets()})
        self.assertEqual(len(self.sim.session.actions), 0)
        self.sim.step()
        self.assertEqual(len(self.sim.session.actions), 1)
        self.assertEqual(self.sim.time, .04)
        command = self.sim.session.actions[0]
        self.assertEqual(command['left_ee_joint_state'], [.6])
        self.assertEqual(command['right_arm_joint_state'], [.1]*6)
        self.assertTrue(self.sim.paused)

    def test_invalid_second_arm_never_moves_first_and_stale_generation_rejected(self):
        targets = self.targets(); targets['arm2']['joints'][0] = 999
        with self.assertRaises(ValueError): self.sim.arm_step({'generation': 1, 'arms': targets})
        with self.assertRaises(ValueError): self.sim.arm_step({'generation': 2, 'arms': self.targets()})
        self.assertFalse(self.sim.pending); self.assertFalse(self.sim.session.actions)

    def test_native_ik_failure_has_no_physical_replay(self):
        self.sim.session.fail_ik = True
        self.sim.arm_step({'generation': 1, 'arms': self.targets()}); self.sim.step()
        self.assertFalse(self.sim.session.actions); self.assertFalse(self.sim.pending)
        self.assertEqual(self.sim.task['status'], 'failed')
