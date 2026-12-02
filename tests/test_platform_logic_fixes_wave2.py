"""Wave-2 platform deep-audit regression tests covering simulators, training workspace,
catalog/harnesses/recovery/repair, and lab remote/jobs/retest contracts.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
import httpx
from pydantic import SecretStr, ValidationError

from server.agent import AgentConfig, retain_agent_credentials
from server.app import Worker
from server.lab_api import LabService, job_record_summary
from server.lab_jobs import LabJobs
from server.lab_remote import RemoteHTTPError, RemoteTrainer
from server.lab_retest import reconcile_retest
from server.lab_store import Store
from server.lab_training import from_runs
from server.model_api import ModelCatalog, ModelFields, ModelPatch, PreferencesUpdate, ProviderCreate
from server.model_api_adoption import _add_router_target
from server.model_api_reference import ModelCatalogRef, connection_digest
from server.model_router import RouterConfig, RouterTarget
from server.policy import wait_for_policy_motion
from server.policy_service import InferenceRequest, load_policy
from server.recovery import RecoveryCoordinator
from server.repair import RepairController
from server.simulation import Simulation
from server.training_dataset import smolvla_base_path
from server.training_plan_provenance import is_smolvla_base_model
from server.training_workspace import mount_training_workspace


class SimulatorAndPolicyWave2Tests(unittest.IsolatedAsyncioTestCase):
    def test_mujoco_run_limits_preserves_evaluator_and_paused_load(self):
        sim = Simulation(model_id='so101', render=False, scene_id='tabletop', seed=42, paused=True)
        self.assertTrue(sim.paused)
        self.assertEqual(sim.data.time, 0.0)
        original_evaluator = sim.evaluator
        sim.command({'action': 'run_limits', 'duration_s': 15.0, 'evaluator_stop': True})
        self.assertIs(sim.evaluator, original_evaluator)
        self.assertEqual(sim.run_deadline, 15.0)
        self.assertTrue(sim.stop_on_success)
        # Re-loading with paused=True must leave the episode paused at t=0.0.
        sim.command({'action': 'load', 'model': 'so101', 'scene_id': 'tabletop', 'seed': 7, 'paused': True})
        self.assertTrue(sim.paused)
        self.assertEqual(sim.data.time, 0.0)

    def test_policy_service_accepts_recovery_feedback_and_recovers_ready_status(self):
        req = InferenceRequest(
            task='lift',
            observation={'robot': 'so101'},
            recovery_feedback='Previous attempt failed; adjust height.',
        )
        self.assertEqual(req.recovery_feedback, 'Previous attempt failed; adjust height.')

        import server.policy_service as ps
        saved_loaded = dict(ps.loaded)
        saved_status = dict(ps.status)
        try:
            ps.loaded = {'model': 'lerobot/smolvla_base', 'device': 'cpu', 'policy_type': 'smolvla', 'artifact_evidence': None}
            ps.status.update(status='error', message='previous unrelated failure')
            load_policy('lerobot/smolvla_base', 'cpu')
            self.assertEqual(ps.status['status'], 'ready')
        finally:
            ps.loaded = saved_loaded
            ps.status.clear()
            ps.status.update(saved_status)

    async def test_wait_for_policy_motion_prefers_task_message(self):
        class FakeWorker:
            def __init__(self):
                import threading
                self.lock = threading.Lock()
                self.snapshot = {
                    'ready': True,
                    'generation': 1,
                    'time': 0.5,
                    'task': {'status': 'failed', 'title': '动作块', 'message': '原生控制器未在容差内到达目标'},
                    'evaluation': {'success': False},
                }

        with self.assertRaisesRegex(RuntimeError, '原生控制器未在容差内到达目标'):
            await wait_for_policy_motion(FakeWorker(), generation=1, sim_deadline=10.0)

    def test_omnigibson_native_selection_updates_default_task_on_scene_change(self):
        current = {
            'model': 'r1pro',
            'scene_id': 'scene_a',
            'seed': 0,
            'evaluation': {'task_id': 'task_a'},
        }
        fake_scenes = {
            'scene_a': {'tasks': ['task_a']},
            'scene_b': {'tasks': ['task_b1', 'task_b2']},
        }
        with patch('server.backends.omnigibson_catalog.catalog', return_value=({}, fake_scenes, {})):
            selected = Worker.native_selection('omnigibson', current, {'scene_id': 'scene_b'})
            self.assertEqual(selected['scene_id'], 'scene_b')
            self.assertEqual(selected['task_id'], 'task_b1')
            kept = Worker.native_selection('omnigibson', current, {'scene_id': 'scene_a'})
            self.assertEqual(kept['task_id'], 'task_a')


class TrainingWorkspaceAndRoutingWave2Tests(unittest.TestCase):
    def test_smolvla_base_path_and_aliases_honor_model_root(self):
        with patch.dict(os.environ, {'TIERACT_MODEL_ROOT': '/tmp/custom-models'}):
            path = smolvla_base_path()
            self.assertEqual(path, Path('/tmp/custom-models/lerobot/smolvla_base'))
            self.assertTrue(is_smolvla_base_model(str(path)))
        for alias in ('lerobot/smolvla_base', 'smolvla-base', '/opt/tieract-models/lerobot/smolvla_base'):
            self.assertTrue(is_smolvla_base_model(alias))
        self.assertFalse(is_smolvla_base_model('other/model'))

    def test_edit_draft_preserves_settings_and_supplemental_locked_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'lab')
            app = FastAPI()
            router = APIRouter(prefix='/api/lab')
            mount_training_workspace(router, SimpleNamespace(store=store, lock=asyncio.Lock(), authorize=lambda r: None))
            app.include_router(router)
            client = TestClient(app)

            pid = client.post('/api/lab/training-workspace/projects', json={'name': 'P1'}).json()['id']
            draft = client.post(
                f'/api/lab/training-workspace/projects/{pid}/drafts',
                json={'name': 'D1', 'kind': 'collection', 'settings': {'backend': 'mujoco', 'task_id': 't1', 'split': 'development', 'episode_count': 2}},
            ).json()

            # Omitting settings during rename must NOT wipe existing settings.
            renamed = client.patch(
                f'/api/lab/training-workspace/projects/{pid}/drafts/{draft["id"]}',
                json={'name': 'D1-renamed', 'expected_revision': 1},
            )
            self.assertEqual(renamed.status_code, 200, renamed.text)
            self.assertEqual(renamed.json()['settings']['episode_count'], 2)
            self.assertEqual(renamed.json()['settings']['task_id'], 't1')

            # Manually attach source to simulate a supplemental draft and verify locked keys survive PATCH.
            draft_path = Path(tmp) / 'lab' / 'training-workspace' / 'project-drafts' / pid / 'drafts' / (draft['id'] + '.json')
            raw = json.loads(draft_path.read_text(encoding='utf-8'))
            raw['source'] = {'report_id': 'job-' + '1' * 32, 'task_key': 't1', 'split_role': 'development'}
            draft_path.write_text(json.dumps(raw, ensure_ascii=False), encoding='utf-8')

            patched = client.patch(
                f'/api/lab/training-workspace/projects/{pid}/drafts/{draft["id"]}',
                json={'name': 'D1-supp', 'expected_revision': 2, 'settings': {'episode_count': 4}},
            )
            self.assertEqual(patched.status_code, 200, patched.text)
            self.assertEqual(patched.json()['settings']['backend'], 'mujoco')
            self.assertEqual(patched.json()['settings']['task_id'], 't1')
            self.assertEqual(patched.json()['settings']['split'], 'development')
            self.assertEqual(patched.json()['settings']['episode_count'], 4)

    def test_job_record_summary_retains_training_provenance_fields(self):
        row = {
            'id': 'job-' + 'a' * 32,
            'kind': 'evaluation',
            'status': 'completed',
            'name': 'Eval A',
            'dataset_id': 'dataset-' + '1' * 24,
            'policy_artifact_id': 'policy-artifact-' + '2' * 24,
            'spec': {'backend': 'mujoco', 'model': 'so101', 'training_type': 'vla', 'dataset_ref': 'ds-1'},
            'methods': {
                'method-1': {
                    'name': 'M1',
                    'recipe': {
                        'name': 'M1',
                        'controller': {
                            'training_job_id': 'job-src',
                            'training_policy_id': 'policy-src',
                            'verified_policy_artifact': {'artifact_id': 'pa-1'},
                        },
                    },
                }
            },
        }
        summary = job_record_summary(row)
        self.assertEqual(summary['name'], 'Eval A')
        self.assertEqual(summary['dataset_id'], 'dataset-' + '1' * 24)
        self.assertEqual(summary['policy_artifact_id'], 'policy-artifact-' + '2' * 24)
        self.assertEqual(summary['spec']['training_type'], 'vla')
        self.assertEqual(summary['methods']['method-1']['recipe']['controller']['training_job_id'], 'job-src')

    def test_from_runs_ignores_auxiliary_routing_decision_calls(self):
        def exporter(_run_id):
            return {
                'backend': 'mujoco',
                'robot': 'panda',
                'transitions': [{
                    'round': 1,
                    'reward_version': 'native-success-transition-v1',
                    'training_eligible': True,
                    'reward': 1.0,
                    'observation': {'task_id': 't1'},
                    'privileged_evaluation': {'after': {'evaluation_valid': True}},
                    'action': [{'status': 'move'}],
                    'events': [{'event': 'execution'}],
                    'calls': [
                        {'request_kind': 'auxiliary_routing_decision', 'status': 'complete'},
                        {
                            'status': 'complete',
                            'probability_router': {
                                'target_id': 'target_a',
                                'eligible_target_ids': ['target_a', 'target_b'],
                                'probability': 0.5,
                            },
                        },
                    ],
                }]
            }

        data, rejected = from_runs(['20261201T000000-0123456789'], exporter)
        self.assertEqual(len(data['samples']), 1)
        self.assertEqual(data['samples'][0]['action'], 'target_a')
        self.assertEqual(rejected, {})


class CatalogHarnessRepairRecoveryWave2Tests(unittest.TestCase):
    def test_agent_config_normalizes_empty_strings_and_validates_routed_harness(self):
        # Empty harness/provider/base_url allowed when clearing config.
        cleared = AgentConfig.model_validate({'harness': '', 'provider': '', 'model': '', 'base_url': ''})
        self.assertIsNone(cleared.harness)
        self.assertIsNone(cleared.provider)
        self.assertEqual(cleared.base_url, '')

        # Active direct provider with empty base_url must still fail.
        with self.assertRaises(ValidationError):
            AgentConfig.model_validate({'harness': 'workbench', 'provider': 'openai', 'model': 'gpt-4o', 'base_url': ''})

        # Routed Workbench connection probe with provider=None & base_url='' must succeed!
        routed_probe = AgentConfig.model_validate({
            'harness': 'workbench',
            'harness_mode': 'action',
            'provider': None,
            'model': '',
            'base_url': '',
            'router': {
                'enabled': True,
                'targets': [{'id': 't1', 'provider': 'compatible', 'model': 'm1', 'base_url': 'https://api.example.com/v1', 'weight': 1}],
            },
        })
        self.assertTrue(routed_probe.router.enabled)

        # Incompatible harness (claude_code) with router.enabled=True must be rejected even if provider is None!
        with self.assertRaises(ValidationError):
            AgentConfig.model_validate({
                'harness': 'claude_code',
                'harness_mode': 'autonomous',
                'provider': None,
                'model': '',
                'base_url': '',
                'router': {
                    'enabled': True,
                    'targets': [{'id': 't1', 'provider': 'anthropic', 'model': 'claude-3-5', 'base_url': 'https://api.anthropic.com', 'weight': 1}],
                },
            })

    def test_recovery_settings_preserves_managed_catalog_runtime_keys_and_fingerprint(self):
        ref = ModelCatalogRef(
            model_id='model-' + 'a' * 24,
            provider_id='provider-' + 'b' * 24,
            revision=1,
            provider_revision=1,
            managed=True,
            settings_sha256=connection_digest({
                'provider': 'compatible',
                'base_url': 'https://api.example.com/v1',
                'model': 'qwen-vl',
            }),
        )
        direct_cfg = AgentConfig.model_validate({
            'harness': 'workbench',
            'provider': 'compatible',
            'model': 'qwen-vl',
            'base_url': 'https://api.example.com/v1',
            'catalog_ref': ref.model_dump(),
            'api_key': 'sk-direct-resolved',
            'max_output_tokens': 4096,
        })
        updated, changes = RecoveryCoordinator._settings(direct_cfg, {'settings': {'max_output_tokens': 8192}})
        self.assertEqual(changes, {'max_output_tokens': 8192})
        self.assertEqual(updated.max_output_tokens, 8192)
        self.assertEqual(updated.api_key.get_secret_value(), 'sk-direct-resolved')
        self.assertEqual(updated.catalog_ref, ref)

        routed_cfg = AgentConfig.model_validate({
            'harness': 'workbench',
            'provider': None,
            'model': '',
            'base_url': '',
            'router': {
                'enabled': True,
                'targets': [{
                    'id': 't1',
                    'provider': 'compatible',
                    'model': 'qwen-vl',
                    'base_url': 'https://api.example.com/v1',
                    'catalog_ref': ref.model_dump(),
                    'api_key': 'sk-routed-resolved',
                    'weight': 1,
                }],
            },
        })
        updated_r, _ = RecoveryCoordinator._settings(routed_cfg, {'settings': {'timeout_s': 240}}, target_id='t1')
        self.assertEqual(updated_r.router.targets[0].timeout_s, 240)
        self.assertEqual(updated_r.router.targets[0].api_key.get_secret_value(), 'sk-routed-resolved')

        # Fingerprint must detect legacy router target secret changes despite exclude=True.
        routed_legacy_a = AgentConfig.model_validate({
            'harness': 'workbench',
            'router': {'enabled': True, 'targets': [{'id': 't1', 'provider': 'compatible', 'model': 'm1', 'base_url': 'https://api.example.com/v1', 'api_key': 'sk-old', 'weight': 1}]},
        })
        routed_legacy_b = AgentConfig.model_validate({
            'harness': 'workbench',
            'router': {'enabled': True, 'targets': [{'id': 't1', 'provider': 'compatible', 'model': 'm1', 'base_url': 'https://api.example.com/v1', 'api_key': 'sk-new', 'weight': 1}]},
        })
        self.assertEqual(routed_legacy_a.model_dump(), routed_legacy_b.model_dump())
        self.assertNotEqual(
            RecoveryCoordinator._config_fingerprint(routed_legacy_a),
            RecoveryCoordinator._config_fingerprint(routed_legacy_b),
        )

    def test_repair_agent_clears_restart_required_on_restored_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repairs_dir = root / 'repairs'
            job_id = 'a' * 32
            folder = repairs_dir / job_id
            (folder / 'before' / 'server').mkdir(parents=True)
            (folder / 'after' / 'server').mkdir(parents=True)
            (root / 'server').mkdir(parents=True)
            (root / 'server' / 'agent.py').write_text('# stub\n', encoding='utf-8')
            (folder / 'before' / 'server' / 'agent.py').write_bytes(b'# stub\n')
            (folder / 'after' / 'server' / 'agent.py').write_bytes(b'# stub2\n')
            (repairs_dir / 'last_applied.json').write_text(json.dumps({'job_id': job_id}), encoding='utf-8')
            (folder / 'applied.json').write_text(json.dumps({
                'files': ['server/agent.py'],
                'existed': {'server/agent.py': True},
                'state': {'active': False, 'status': 'restored', 'restart_required': True, 'message': '已恢复'},
            }), encoding='utf-8')
            agent = RepairController(root=root, repairs_dir=repairs_dir)
            self.assertFalse(agent.state.get('restart_required'))

    def test_model_catalog_disable_clears_default_and_roles_and_fresh_router_adopt(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ModelCatalog(Path(tmp) / 'catalog')
            provider = store.create_provider(ProviderCreate(name='P1', provider='compatible', base_url='https://api.example.com/v1'))
            model = store.create_model(ModelFields(name='M1', provider_id=provider['id'], model='m1', enabled=True))
            # Seed model as default and planner role in catalog state, then disable via update_model.
            raw = store._read()
            raw['default_model_id'] = model['id']
            raw['roles']['planner'] = model['id']
            store._write(raw)
            store.update_model(model['id'], ModelPatch(expected_revision=1, enabled=False))
            catalog = store._read()
            self.assertIsNone(catalog['default_model_id'])
            self.assertIsNone(catalog['roles'].get('planner'))

            # Adopting to router on fresh workspace (harness=None) defaults harness to 'workbench'.
            fresh = AgentConfig()
            self.assertIsNone(fresh.harness)
            model_enabled = store.create_model(ModelFields(name='M2', provider_id=provider['id'], model='m2', enabled=True))
            updated, target_id = _add_router_target(fresh, model_enabled, provider, weight=1.0)
            self.assertEqual(updated.harness, 'workbench')
            self.assertEqual(target_id, model_enabled['id'])


class LabRemoteJobsRetestWave2Tests(unittest.IsolatedAsyncioTestCase):
    async def test_remote_vla_4xx_rejection_404_reconcile_cancel_and_snapshot_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = LabService(
                worker_factory=lambda: SimpleNamespace(),
                agent=SimpleNamespace(),
                composition=SimpleNamespace(),
                is_busy=lambda: False,
                authorize=lambda _r: None,
                store=Store(Path(tmp) / 'lab'),
            )
            app = FastAPI()
            app.include_router(service.mount())
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
                # 1) Definitive 422 rejection marks job 'failed' instead of deadlocking 'unconfirmed'.
                def reject_422(req):
                    if req.url.path == '/capabilities':
                        return httpx.Response(200, json={'protocol': 'tieract-vla-training-v1', 'training': True, 'operations': ['submit', 'query', 'cancel']})
                    return httpx.Response(422, json={'error': 'bad dataset'})

                service.remote = RemoteTrainer(httpx.MockTransport(reject_422))
                service.remote.configure({'endpoint': 'https://train.invalid', 'api_key': 'sk-test'})
                resp = await client.post('/api/lab/vla/jobs', json={'dataset_ref': 'ds1', 'base_model': 'm1'})
                self.assertEqual(resp.status_code, 400)
                jobs = service.store.list('jobs')
                self.assertEqual(jobs[0]['status'], 'failed')
                self.assertFalse(service.snapshot()['remote_active'])

                # 2) Timeout produces 'unconfirmed', snapshot reports active=True, and 404 reconcile clears it to 'failed'.
                def timeout_then_404(req):
                    if req.url.path == '/capabilities':
                        return httpx.Response(200, json={'protocol': 'tieract-vla-training-v1', 'training': True, 'operations': ['submit', 'query', 'cancel']})
                    if req.method == 'POST':
                        raise httpx.ReadTimeout('timed out')
                    return httpx.Response(404, json={'error': 'not found'})

                service.remote = RemoteTrainer(httpx.MockTransport(timeout_then_404))
                service.remote.configure({'endpoint': 'https://train.invalid', 'api_key': 'sk-test'})
                resp2 = await client.post('/api/lab/vla/jobs', json={'dataset_ref': 'ds2', 'base_model': 'm1'})
                self.assertEqual(resp2.status_code, 400)
                unconfirmed_id = next(j['id'] for j in service.store.list('jobs') if j['status'] == 'unconfirmed')
                self.assertTrue(service.snapshot()['active'])
                self.assertTrue(service.snapshot()['remote_active'])

                reconciled = await client.post(f'/api/lab/vla/jobs/{unconfirmed_id}/query', json={})
                self.assertEqual(reconciled.status_code, 200, reconciled.text)
                self.assertEqual(reconciled.json()['status'], 'failed')
                self.assertFalse(service.snapshot()['remote_active'])

                # 3) Cancel on unconfirmed job without remote_id resolves cleanly even if remote is offline.
                def always_timeout(req):
                    if req.url.path == '/capabilities':
                        return httpx.Response(200, json={'protocol': 'tieract-vla-training-v1', 'training': True, 'operations': ['submit', 'query', 'cancel']})
                    raise httpx.ReadTimeout('offline')

                service.remote = RemoteTrainer(httpx.MockTransport(always_timeout))
                service.remote.configure({'endpoint': 'https://train.invalid', 'api_key': 'sk-test'})
                await client.post('/api/lab/vla/jobs', json={'dataset_ref': 'ds3', 'base_model': 'm1'})
                unconfirmed2 = next(j['id'] for j in service.store.list('jobs') if j['status'] == 'unconfirmed')
                cancelled = await client.post(f'/api/lab/vla/jobs/{unconfirmed2}/cancel', json={})
                self.assertEqual(cancelled.status_code, 200, cancelled.text)
                self.assertEqual(cancelled.json()['status'], 'cancelled')
                self.assertFalse(service.snapshot()['remote_active'])

                # 4) Secret in /datasets returns 400 (not 500), missing method_id in /vla/jobs returns 404 (not 500).
                ds_resp = await client.post('/api/lab/datasets', json={
                    'selection_kind': 'router_target',
                    'provenance': 'https://example.com/ds?api_key=leak',
                    'samples': [{
                        'episode_id': 'ep1',
                        'decision_id': '1',
                        'context': {'backend': 'mujoco', 'robot': 'panda', 'task_id': 't1'},
                        'available_actions': ['a', 'b'],
                        'action': 'a',
                        'propensity': 0.5,
                        'reward': 1.0,
                        'reward_source': 'native-success-transition-v1',
                        'status': 'complete',
                        'action_executed': True,
                        'evaluation_valid': True,
                        'evidence_ref': 'ep1/round/1',
                    }],
                })
                self.assertEqual(ds_resp.status_code, 400, ds_resp.text)
                missing_method = await client.post('/api/lab/vla/jobs', json={
                    'dataset_ref': 'ds4',
                    'base_model': 'm1',
                    'method_id': 'method-' + 'f' * 24,
                })
                self.assertEqual(missing_method.status_code, 404)

    async def test_lab_jobs_late_stop_does_not_overwrite_completed_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'lab')
            jobs = LabJobs(store)
            gate = asyncio.Event()

            async def operation():
                jobs.current['status'] = 'completed'
                await jobs._save_async(jobs.current)
                await gate.wait()

            started = jobs.launch('evaluation', {'backend': 'mujoco'}, operation)
            await asyncio.sleep(0.05)
            # Trigger stop AFTER job already transitioned to 'completed', then release task.
            gate.set()
            result = await jobs.stop(started['id'])
            self.assertEqual(result['status'], 'completed')

    def test_retest_merge_updates_origin_status_when_all_attempts_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'lab')
            origin_id = 'job-' + '1' * 32
            child_id = 'job-' + '2' * 32
            slot = {'key': 'tabletop/reach_up', 'seed': 42, 'method_id': 'method-' + 'a' * 24, 'repeat_index': 1}
            store.put('jobs', {
                'id': origin_id,
                'kind': 'evaluation',
                'status': 'cancelled',
                'error': '作业已停止',
                'plan_hash': 'hash-origin',
                'spec': {'backend': 'mujoco', 'robot': 'so101', 'method_id': slot['method_id']},
                'attempts': [{**slot, 'status': 'not_run'}],
                'frozen_plan': {'attempts': [slot], 'spec': {'method_id': slot['method_id']}},
            }, origin_id)
            child = {
                'id': child_id,
                'kind': 'evaluation',
                'status': 'completed',
                'ended_at': '2026-12-02T05:00:00Z',
                'retest_origin_job_id': origin_id,
                'retest_origin_plan_hash': 'hash-origin',
                'retest_source_attempt_indices': [0],
                'spec': {'backend': 'mujoco', 'robot': 'so101', 'method_id': slot['method_id']},
                'attempts': [{**slot, 'status': 'completed', 'success': True, 'evaluation_valid': True, 'run_id': '20261202T050000-abcdef1234'}],
                'frozen_plan': {'attempts': [slot], 'spec': {'method_id': slot['method_id']}},
            }
            receipt = reconcile_retest(store, child, {'queued', 'loading', 'running', 'cancelling'})
            self.assertEqual(receipt['retest_merge_status'], 'merged')
            updated = store.get('jobs', origin_id)
            self.assertEqual(updated['status'], 'completed')
            self.assertIsNone(updated['error'])


if __name__ == '__main__':
    unittest.main()
