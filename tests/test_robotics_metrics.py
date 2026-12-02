"""Offline tests for robotics physics, reliability, and failure-taxonomy metrics."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from server import analysis, runlog
from server.robotics_metrics import compute_robotics_metrics, MAX_SERIES_POINTS


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n', encoding='utf-8')


class RoboticsMetricsTests(unittest.TestCase):
    def test_extracts_kinematics_safety_latency_and_series_from_trajectory(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            frames = []
            for i in range(60):
                t = round(i * 0.05, 4)
                # Smooth ramp then contact spike at frame 30
                q0 = 0.02 * i
                v0 = 0.4 if i < 40 else 0.0
                ctrl0 = q0 + 0.01
                force0 = 5.0 + (12.0 if i == 30 else 0.0)
                contacts = 2 if i != 30 else 9
                frames.append({
                    'time': t,
                    'qpos': [q0, 0.1, -0.2, 0.0, 0.0],
                    'qvel': [v0, 0.0, 0.0],
                    'ctrl': [ctrl0, 0.1, -0.2],
                    'actuator_force': [force0, -2.0, 1.0],
                    'contacts': contacts,
                    'contact_scope': 'active_robot',
                    'evaluation': {'progress': min(1.0, i / 59.0), 'success': i == 59},
                })
            _write_jsonl(folder / 'trajectory.jsonl', frames)

            events = [
                {'event': 'start', 'timestamp': '2026-12-01T00:00:00+00:00', 'data': {'kind': 'agent'}},
                {'event': 'action', 'data': {'round': 1, 'ik_ok': False, 'error': 'IK unreachable'}},
                {'event': 'replan_trigger', 'data': {'step': 1, 'reason': 'ik'}},
                {'event': 'completion_verification', 'data': {'round': 2, 'accepted': False}},
                {'event': 'completion_verification', 'data': {'round': 3, 'accepted': True}},
            ]
            calls = [
                {'call_id': 'c1', 'round': 1, 'inference_s': 1.0},
                {'call_id': 'c2', 'round': 2, 'inference_s': 2.0},
                {'call_id': 'c3', 'round': 3, 'inference_s': 3.0},
            ]
            result = {
                'status': 'verified',
                'metrics': {
                    'success': True,
                    'wall_time_s': 10.0,
                    'sim_time_s': 2.95,
                    'evaluation': {'success': True, 'q_score': {'final': 0.96}, 'hold_s': 0.5, 'required_hold_s': 0.5},
                },
            }
            totals = {'calls': 3, 'inference_s': 6.0, 'known_inference_s': 6.0}
            rob = compute_robotics_metrics(folder, result, events, calls, totals, elapsed_s=10.0, include_trajectory=True)

            self.assertEqual(rob['failure']['category'], 'success')
            self.assertTrue(rob['task']['success'])
            self.assertAlmostEqual(rob['task']['q_score'], 0.96, places=4)
            self.assertEqual(rob['task']['completion_claims'], 2)
            self.assertEqual(rob['task']['false_completion_claims'], 1)

            self.assertEqual(rob['kinematics']['trajectory_frames'], 60)
            self.assertGreater(rob['kinematics']['joint_path_length_rad'], 1.1)
            self.assertIsNotNone(rob['kinematics']['smoothness_jerk_rms'])
            self.assertGreater(rob['kinematics']['control_tracking_rms'], 0.0)

            self.assertAlmostEqual(rob['safety']['peak_actuator_force'], 17.0, places=3)
            self.assertEqual(rob['safety']['peak_contacts'], 9)
            self.assertEqual(rob['safety']['contact_spike_count'], 1)
            self.assertEqual(rob['safety']['contact_scope'], 'active_robot')

            self.assertAlmostEqual(rob['timing']['inference_share'], 0.6, places=4)
            self.assertAlmostEqual(rob['timing']['non_inference_s'], 4.0, places=3)
            self.assertAlmostEqual(rob['timing']['p50_inference_s'], 2.0, places=3)
            self.assertGreater(rob['timing']['p95_inference_s'], 2.8)
            self.assertAlmostEqual(rob['timing']['effective_control_hz'], 0.3, places=3)

            self.assertEqual(rob['reliability']['ik_rejections'], 1)
            self.assertEqual(rob['reliability']['replan_count'], 1)
            self.assertTrue(rob['reliability']['self_recovered'])
            self.assertLessEqual(len(rob['series']), MAX_SERIES_POINTS)
            self.assertGreater(len(rob['series']), 10)

    def test_missing_trajectory_keeps_kinematics_and_safety_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            rob = compute_robotics_metrics(
                Path(tmp),
                {'status': 'unverified', 'metrics': {'success': False, 'evaluation': {'success': False, 'ever_success': True, 'hold_s': 0.1, 'required_hold_s': 0.5}}},
                [], [], {'calls': 0, 'inference_s': None, 'known_inference_s': 0},
                elapsed_s=5.0, include_trajectory=True,
            )
            self.assertEqual(rob['kinematics']['trajectory_frames'], 0)
            self.assertIsNone(rob['kinematics']['joint_path_length_rad'])
            self.assertIsNone(rob['kinematics']['smoothness_jerk_rms'])
            self.assertIsNone(rob['safety']['peak_actuator_force'])
            self.assertIsNone(rob['safety']['peak_contacts'])
            self.assertEqual(rob['failure']['category'], 'grasp_or_stability_loss')

    def test_failure_taxonomy_distinguishes_false_completion_and_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            fc = compute_robotics_metrics(
                Path(tmp),
                {'status': 'unverified', 'metrics': {'success': False}},
                [{'event': 'completion_verification', 'data': {'accepted': False}}],
                [], {'calls': 1, 'inference_s': 1.0, 'known_inference_s': 1.0},
                elapsed_s=4.0, include_trajectory=False,
            )
            self.assertEqual(fc['failure']['category'], 'false_completion')

            to = compute_robotics_metrics(
                Path(tmp),
                {'status': 'timed_out', 'limit_reached': 'max_wall_time', 'metrics': {'success': False}},
                [], [], {'calls': 1, 'inference_s': 1.0, 'known_inference_s': 1.0},
                elapsed_s=60.0, include_trajectory=False,
            )
            self.assertEqual(to['failure']['category'], 'timeout_or_stall')

    def test_analyze_run_robotics_and_experiments_include_new_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            runs_dir = Path(tmp)
            run_id = '20261201T100000-abcdef1234'
            folder = runs_dir / run_id
            folder.mkdir()
            _write_jsonl(folder / 'events.jsonl', [
                {'event': 'start', 'timestamp': '2026-12-01T10:00:00+00:00', 'data': {
                    'run_id': run_id, 'kind': 'agent', 'model': 'gpt-test', 'task': 'lift cube',
                    'robot': 'panda', 'scene_id': 'table', 'task_id': 'lift', 'harness': 'workbench',
                }},
                {'event': 'inference', 'timestamp': '2026-12-01T10:00:02+00:00', 'data': {
                    'call_id': 'c1', 'round': 1, 'model': 'gpt-test', 'reasoning_effort': 'high',
                    'input_tokens': 100, 'output_tokens': 50, 'total_tokens': 150, 'inference_s': 1.5,
                    'status': 'complete', 'cost': {'status': 'complete', 'amount_usd': 0.02, 'known_amount_usd': 0.02, 'known_amount_available': True, 'billable_calls': 1, 'total_calls': 1, 'priced_calls': 1, 'missing_calls': 0},
                }},
            ])
            (folder / 'summary.json').write_text(json.dumps({
                'run_id': run_id, 'kind': 'agent', 'status': 'verified', 'model': 'gpt-test',
                'task': 'lift cube', 'robot': 'panda', 'scene_id': 'table', 'task_id': 'lift',
                'started_at': '2026-12-01T10:00:00+00:00', 'ended_at': '2026-12-01T10:00:05+00:00',
                'elapsed_s': 5.0,
                'metrics': {'success': True, 'sim_time_s': 3.2, 'wall_time_s': 5.0, 'evaluation': {'success': True, 'q_score': 0.9}},
            }), encoding='utf-8')
            _write_jsonl(folder / 'trajectory.jsonl', [
                {'time': 0.0, 'qpos': [0.0, 0.0], 'qvel': [0.0, 0.0], 'ctrl': [0.0, 0.0], 'actuator_force': [1.0, 1.0], 'contacts': 1},
                {'time': 0.1, 'qpos': [0.1, 0.0], 'qvel': [1.0, 0.0], 'ctrl': [0.1, 0.0], 'actuator_force': [3.0, 1.0], 'contacts': 2},
            ])
            with patch.object(runlog, 'RUNS', runs_dir):
                rob = analysis.analyze_run_robotics(run_id)
                self.assertEqual(rob['run_id'], run_id)
                self.assertEqual(rob['failure']['category'], 'success')
                self.assertAlmostEqual(rob['safety']['peak_actuator_force'], 3.0, places=3)

                exp = analysis.analyze_experiments(model='gpt-test', task='lift cube', kind='agent')
                self.assertEqual(len(exp['groups']), 1)
                grp = exp['groups'][0]
                self.assertAlmostEqual(grp['mean_sim_time_s'], 3.2, places=3)
                self.assertAlmostEqual(grp['mean_q_score'], 0.9, places=4)
                self.assertAlmostEqual(grp['cost_per_success_usd'], 0.02, places=5)


if __name__ == '__main__':
    unittest.main()
