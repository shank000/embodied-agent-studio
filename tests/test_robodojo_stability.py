"""Failure windows and native checker/pose restoration contract, without Kit."""
import unittest
from types import SimpleNamespace

import numpy as np

from server.backends.robodojo_isaac62 import observe_stability_check, stability_failure_note


def rotation(angle):
    theta = np.deg2rad(angle) / 2
    return np.array([np.cos(theta), 0, 0, np.sin(theta)])


def distance(a, b):
    return 2 * np.arccos(np.clip(abs(np.dot(a, b)), 0, 1))


class StabilityDiagnosticsTests(unittest.TestCase):
    def run_trace(self, angles, verdict=False, heights=None, original=None):
        class Manager:
            table_info = [{'height': .765}]
            def get_instance_pose(self, *, env_idx, inst_name):
                index = self.index
                return (np.array([0, 0, heights[index] if heights else .8]), rotation(angles[index]))
        manager = Manager()
        env = SimpleNamespace(_embodi_layout_diagnostics=['stale'])
        calls = []
        def native(m, e):
            for index in range(len(angles)):
                m.index = index
                pose = m.get_instance_pose(env_idx=0, inst_name='original_actor')
                calls.append(pose)
            if original:
                raise original
            return verdict, [0] if not verdict else []
        wrapped = observe_stability_check(native, distance)
        if original:
            with self.assertRaises(type(original)) as raised:
                wrapped(manager, env)
            self.assertIs(raised.exception, original)
        else:
            self.assertEqual(wrapped(manager, env), (verdict, [0] if not verdict else []))
        self.assertNotIn('get_instance_pose', manager.__dict__)
        self.assertEqual(len(calls), len(angles))
        return env._embodi_layout_diagnostics

    def test_window_anchor_is_sample200_not_sample199(self):
        angles = [0.] * 199 + [9., 1.] + [1.] * 56 + [11.1]
        rows = self.run_trace(angles)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]['sample'], rows[0]['anchor_sample']), (257, 200))
        self.assertAlmostEqual(rows[0]['angle_deg'], 10.1)
        self.assertIn('rotation=10.100000deg/10deg', stability_failure_note(rows))

    def test_initial_window_detects_pen_without_extra_reads(self):
        rows = self.run_trace([0.] * 23 + [30.133])
        self.assertEqual((rows[0]['sample'], rows[0]['anchor_sample']), (23, 0))
        self.assertEqual(rows[0]['angle_limit_deg'], 30.)

    def test_success_never_overridden_by_observer(self):
        self.assertEqual(self.run_trace([0., 40.], verdict=True), [])

    def test_actual_height_failure_is_reported(self):
        rows = self.run_trace([0., 0.], heights=[.8, .7])
        self.assertAlmostEqual(rows[0]['height_min_m'], .715)

    def test_native_exception_identity_and_method_restoration(self):
        self.run_trace([0., 1.], original=ValueError('original error'))

    def test_existing_instance_override_is_restored(self):
        original_pose = (np.array([0, 0, .8]), rotation(0.))
        pose = lambda **kwargs: original_pose
        manager = SimpleNamespace(get_instance_pose=pose, table_info=[{}])
        def native(m, e):
            self.assertIs(m.get_instance_pose(env_idx=0, inst_name='actor'), original_pose)
            return True, []
        observe_stability_check(native, distance)(manager, SimpleNamespace())
        self.assertIs(manager.get_instance_pose, pose)


if __name__ == '__main__':
    unittest.main()
