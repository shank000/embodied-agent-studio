import asyncio
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from server.access_gateway import AccessSettings
from server.analysis import analyze_experiments, analyze_run
from server.lab_api import job_record_summary
from server.lab_preflight import inspect_plan
from server.maintenance import ALLOWED_PAGES
from server.run_usage import _PRICE
from server.simulators import runtime_python
from server.subtask_episode import RoutedEpisode, SegmentLease
from server.subtask_routing import Config, Submission, bind_version, mount_subtask_routing
from server.workspace_gateway import create_app
from tests.test_subtask_routing import MID, METHOD, draft, episode, version


class PlatformLogicFixesTests(unittest.TestCase):
    def test_subtask_remaining_sim_ignores_physics_substeps_and_lease_recovers_on_failed_move(self):
        ep = episode()
        ep.spec['max_steps'] = 20
        ep.spec['max_sim_time_s'] = 60.0
        ep.initial['steps'] = 0
        ep.initial['timestep'] = 0.04
        ep.worker.snapshot.update(time=1.0, steps=25, timestep=0.04)
        # Must reflect remaining physical seconds (~59s), NOT (20-25)*0.04 = -0.2s!
        self.assertAlmostEqual(ep.remaining_sim(ep.worker.snapshot), 59.0, places=3)

        async def check_failed_receipt():
            lease = ep.lease = SegmentLease(ep, 2)
            lease.deadline = float('inf')
            await lease.execute({'action': 'policy_chunk', 'generation': 8})
            self.assertTrue(lease.pending)
            ep.worker.snapshot.update(time=1.08, paused=True, task={'status': 'failed'})
            lease.read_receipt()
            # Pending fence cleared so recovery action can proceed, without counting failed action as confirmed
            self.assertFalse(lease.pending)
            self.assertEqual(lease.confirmed, 0)
            await lease.execute({'action': 'policy_chunk', 'generation': 8})
            self.assertEqual(lease.submitted, 2)

        asyncio.run(check_failed_receipt())

    def test_subtask_register_handles_deleted_candidate_and_unhides_method(self):
        import server.artifacts as artifacts
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = FastAPI()
            present = {'ok': True}

            def lookup(mid):
                if not present['ok']:
                    raise FileNotFoundError(mid)
                return METHOD

            lab = SimpleNamespace(store=SimpleNamespace(root=root), in_library=lambda m: True, evaluation_method=lookup)
            models = SimpleNamespace(model_connection=None, overview=lambda: {'models': [], 'providers': []})
            mount_subtask_routing(app, lab, lambda req: None, models)
            client = TestClient(app)
            with patch.object(artifacts, 'list_methods', return_value=[METHOD]), patch.object(artifacts, 'METHODS', root / 'methods'):
                saved = client.post('/api/subtask-routing/versions', json={'config': draft(), 'bindings': {'agent': MID}})
                self.assertEqual(saved.status_code, 201)
                key = saved.json()['id']

                first = client.post(f'/api/subtask-routing/versions/{key}/register')
                self.assertEqual(first.status_code, 200)
                mid = first.json()['id']
                hidden_marker = root / 'hidden-methods' / mid
                hidden_marker.parent.mkdir(parents=True, exist_ok=True)
                hidden_marker.write_text('hidden', encoding='utf-8')
                self.assertTrue(hidden_marker.exists())

                # Re-registering un-hides the content-addressed method
                again = client.post(f'/api/subtask-routing/versions/{key}/register')
                self.assertEqual(again.status_code, 200)
                self.assertFalse(hidden_marker.exists())

                # Deleted candidate returns 409 instead of crashing with 500
                present['ok'] = False
                deleted = client.post(f'/api/subtask-routing/versions/{key}/register')
                self.assertEqual(deleted.status_code, 409)

    def test_job_record_summary_retains_batch_metrics_for_table_and_sorting(self):
        row = {
            'id': 'job-1', 'kind': 'evaluation', 'status': 'completed',
            'aggregate': {
                'planned': 10, 'statuses': {'completed': 10},
                'final_success_rate': 0.8, 'completed_success_rate': 0.8,
                'elapsed_s': 142.5, 'cost_known_usd': 0.1234, 'cost_unknown_attempts': 0,
                'huge_internal_blob': {'should_be_stripped': True},
            },
        }
        summary = job_record_summary(row)
        agg = summary['aggregate']
        self.assertEqual(agg['final_success_rate'], 0.8)
        self.assertEqual(agg['elapsed_s'], 142.5)
        self.assertEqual(agg['cost_known_usd'], 0.1234)
        self.assertNotIn('huge_internal_blob', agg)

    def test_preflight_converts_http_exception_from_deleted_recognizer_to_blocked_check(self):
        import server.lab_preflight as lp
        plan = {
            'id': 'p1', 'suite': 'platform-catalog',
            'spec': {'backend': 'robodojo', 'robot': 'arx_x5', 'protocol': 'platform-catalog', 'method_ids': [MID], 'tasks': ['t1'], 'seeds': [42], 'max_steps': 30, 'max_sim_time_s': 60, 'max_wall_time_s': 300},
            'methods': {MID: {'id': MID, 'recipe': {'mode': 'subtask_router', 'name': 'Route A'}}},
            'attempts': [{'method_id': MID, 'key': 't1', 'task_id': 't1', 'seed': 42, 'supported': True}],
        }
        svc = SimpleNamespace(
            method_credentials={},
            preflight=lambda method, robot: (_ for _ in ()).throw(HTTPException(404, '识别模型已删除。')),
        )
        with patch.object(lp, '_environment_check', return_value={}), \
             patch.object(lp, '_check_method_environment', return_value=None), \
             patch.object(lp, '_check_budgets', return_value=None):
            report, _, _ = inspect_plan(svc, plan, {})
        self.assertFalse(report['ready'])
        blocked = [c for c in report['checks'] if c['status'] == 'blocked']
        self.assertTrue(any('识别模型已删除' in c['message'] for c in blocked))

    def test_mujoco4_runtime_python_falls_back_to_app_root_in_workspace_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_root = Path(tmp) / 'app'
            data_root = Path(tmp) / 'data'
            py_bin = app_root / '.venv-mujoco4' / 'bin' / 'python'
            py_bin.parent.mkdir(parents=True, exist_ok=True)
            py_bin.write_text('#!/bin/sh\n', encoding='utf-8')
            with patch.dict(os.environ, {'TIERACT_WORKSPACE': '1', 'TIERACT_APP_ROOT': str(app_root), 'TIERACT_DATA_DIR': str(data_root)}):
                self.assertEqual(runtime_python('mujoco4'), py_bin)

    def test_allowed_pages_includes_routing_and_usage_keeps_price_rates(self):
        self.assertIn('routing', ALLOWED_PAGES)
        for field in ('input_per_million', 'output_per_million', 'cached_input_per_million'):
            self.assertIn(field, _PRICE)

    def test_subtask_router_analysis_aggregates_children_and_unpriced_experiments_have_null_cost(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cid = '20261201T150000-aaaaaaaaaa'
            pid = '20261201T150001-bbbbbbbbbb'
            child_dir = root / cid
            child_dir.mkdir()
            (child_dir / 'summary.json').write_text(json.dumps({
                'run_id': cid, 'kind': 'agent', 'status': 'finished', 'task': 'stack',
                'model': 'gpt-5', 'metrics': {'success': True, 'sim_time_s': 4.0},
            }), encoding='utf-8')
            (child_dir / 'events.jsonl').write_text(json.dumps({
                'event': 'inference',
                'data': {'call_id': 'c1', 'round': 1, 'provider': 'openai', 'model': 'gpt-5',
                         'input_tokens': 100, 'output_tokens': 50, 'total_tokens': 150, 'inference_s': 1.2,
                         'cost': {'status': 'unavailable', 'known_amount_usd': 0.0, 'known_amount_available': False}},
            }) + '\n', encoding='utf-8')

            parent_dir = root / pid
            parent_dir.mkdir()
            (parent_dir / 'summary.json').write_text(json.dumps({
                'run_id': pid, 'kind': 'subtask_router', 'status': 'finished', 'task': 'stack',
                'evaluation': {'success': True},
                'rows': [{'run_id': cid, 'status': 'finished'}],
            }), encoding='utf-8')
            (parent_dir / 'events.jsonl').write_text('', encoding='utf-8')

            with patch('server.analysis.run_folder', side_effect=lambda rid: root / rid), \
                 patch('server.run_management.run_folder', side_effect=lambda rid: root / rid), \
                 patch('server.experiment_costs.run_folder', side_effect=lambda rid: root / rid), \
                 patch('server.analysis.list_runs', return_value=[{'run_id': cid}]):
                parent = analyze_run(pid, include_trajectory=False)
                self.assertEqual(parent['total']['calls'], 1)
                self.assertEqual(parent['total']['total_tokens'], 150)
                self.assertTrue(parent['metrics']['success'])

                exp = analyze_experiments()
                self.assertEqual(len(exp['groups']), 1)
                self.assertIsNone(exp['groups'][0]['known_cost_usd'])
                self.assertIsNone(exp['groups'][0]['cost_per_success_usd'])

    def test_gateway_reconciles_crash_recovery_409_emits_etag_and_preserves_range_content_length(self):
        async def check():
            state_payload = {
                'ready': True, 'paused': True, 'backend': {'engine_id': 'mujoco'}, 'backend_switching': False,
                'load_operation': {'id': 'backend-new-id', 'status': 'succeeded', 'started_at': 10**12},
            }
            select_calls = {'n': 0}

            def handler(request: httpx.Request):
                if request.url.path == '/api/simulators/select':
                    select_calls['n'] += 1
                    if select_calls['n'] == 1:
                        return httpx.Response(504, json={'detail': 'gateway timeout'})
                    return httpx.Response(200, json={'ok': True})
                if request.url.path == '/api/state':
                    return httpx.Response(200, json=state_payload)
                if request.url.path == '/api/runs/r1/artifact/video.mp4':
                    chunk = b'0' * 100
                    return httpx.Response(206, content=chunk, headers={
                        'Content-Type': 'video/mp4',
                        'Content-Range': 'bytes 0-99/1000',
                        'Content-Length': '100',
                    })
                return httpx.Response(200, json={'ok': True})

            with tempfile.TemporaryDirectory() as tmp:
                settings = AccessSettings('maint', 'pw-123456', 'https://tieract.test',
                                          datetime.now(timezone.utc) + timedelta(hours=1), 'secret-key')
                fake_monitor = SimpleNamespace(start=lambda: None, stop=lambda: None, snapshot=lambda: {})
                app = create_app(settings, directory=Path(tmp), transport=httpx.MockTransport(handler), monitor=fake_monitor)
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=settings.origin, headers={'Origin': settings.origin}) as client:
                    login = await client.post('/login/session', json={'username': 'maint', 'password': 'pw-123456'})
                    self.assertEqual(login.status_code, 200)

                    # 1. First select times out (504), leaving gateway tracker running
                    r1 = await client.post('/api/simulators/select', json={'engine_id': 'mujoco'}, headers={'Idempotency-Key': 'req-recovery-1'})
                    self.assertEqual(r1.status_code, 504)

                    # 2. /api/state returns newer native load_operation with a different ID -> reconciles & returns ETag
                    st1 = await client.get('/api/state')
                    self.assertEqual(st1.status_code, 200)
                    etag = st1.headers.get('etag')
                    self.assertTrue(etag)
                    # Conditional GET returns 304 Not Modified
                    st2 = await client.get('/api/state', headers={'If-None-Match': etag})
                    self.assertEqual(st2.status_code, 304)

                    # 3. Subsequent select succeeds (200) instead of permanent 409 deadlock!
                    r2 = await client.post('/api/simulators/select', json={'engine_id': 'mujoco'}, headers={'Idempotency-Key': 'req-recovery-2'})
                    self.assertEqual(r2.status_code, 200)

                    # 4. 206 Partial Content preserves Content-Length!
                    vid = await client.get('/api/runs/r1/artifact/video.mp4', headers={'Range': 'bytes=0-99'})
                    self.assertEqual(vid.status_code, 206)
                    self.assertEqual(vid.headers.get('content-length'), '100')

        asyncio.run(check())


if __name__ == '__main__':
    unittest.main()
