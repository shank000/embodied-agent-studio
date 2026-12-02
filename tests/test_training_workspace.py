"""Regression tests for the simulation training workspace's first persistence batch."""
import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, patch

from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.testclient import TestClient

from server.lab_store import Store
from server.training_plan_provenance import SCHEMA
from server.training_workspace import mount_training_workspace


API = '/api/lab/training-workspace/projects'
RUN_ID = '20260101T000000-012345abcd'
METHOD_ID = 'method-' + '1' * 24
PLAN_ID = 'plan-' + '2' * 32
REPORT_ID = 'job-' + '3' * 32
DATASET_ID = 'dataset-' + '4' * 24
COLLECTION_ID = 'collection-' + '5' * 32
SOURCE_RUN_ID = '20260101T000100-abcdef0123'
MANIFEST_SHA = '6' * 64
STATE_ID = '7' * 64


class TrainingWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.store = Store(Path(self.root.name) / 'lab')
        self.client = self.client_for(self.store)

    @staticmethod
    def client_for(store):
        def authorize(request):
            if request.headers.get('origin') == 'https://foreign.example':
                raise HTTPException(403, '仅允许工作区页面')
        app = FastAPI()
        router = APIRouter(prefix='/api/lab')
        mount_training_workspace(router, SimpleNamespace(
            store=store, lock=asyncio.Lock(), authorize=authorize, training_data_jobs=object(),
        ))
        app.include_router(router)
        return TestClient(app)

    def project(self, name='空白研究项目'):
        response = self.client.post(API, json={'name': name})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def draft(self, project_id, name, kind='training'):
        response = self.client.post(f'{API}/{project_id}/drafts',
                                    json={'name': name, 'kind': kind, 'settings': {'seed': 42}})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def report(self, project_id, *, split='development', allow_feedback=True, provenance=True):
        identity = {'key': 'stack_bowls/stack_bowls', 'seed': 42, 'method_id': METHOD_ID, 'repeat_index': 1}
        slot = dict(identity)
        attempt = {**identity, 'success': False, 'evaluation_valid': True, 'run_id': RUN_ID}
        source = None
        if provenance:
            source = {
                'schema': SCHEMA, 'project_id': project_id, 'dataset_id': DATASET_ID,
                'dataset_manifest_sha256': MANIFEST_SHA, 'collection_id': COLLECTION_ID,
                'source_run_id': SOURCE_RUN_ID, 'split_role': split, 'allow_feedback': allow_feedback,
                'seed': 42, 'state_id': STATE_ID, 'initial_group': 'development-example',
                'source_summary_sha256': '8' * 64,
            }
            slot['training_provenance'] = source
            attempt['training_initial_state'] = {
                'schema': SCHEMA, 'source_run_id': SOURCE_RUN_ID, 'state_id': STATE_ID,
                'initial_group': source['initial_group'],
            }
        self.store.put('jobs', {
            'kind': 'evaluation', 'status': 'completed', 'attempts': [attempt],
            'frozen_plan': {'id': PLAN_ID, 'attempts': [slot]},
        }, REPORT_ID)
        return source

    def test_empty_create_independent_drafts_cancel_and_read_after_remount(self):
        self.assertEqual(self.client.get(API).json(), [])
        project = self.project()
        pid = project['id']
        project_path = f'{API}/{pid}'
        self.assertEqual(self.client.get(project_path).json()['drafts'], [])
        first = self.draft(pid, 'Router SFT')
        second = self.draft(pid, 'Planner SFT')
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(first['revision'], 1)
        editor_buffer = dict(first, name='取消后应消失')
        self.assertNotEqual(first['name'], editor_buffer['name'])
        restarted = self.client_for(self.store)
        rows = restarted.get(project_path).json()['drafts']
        self.assertEqual({row['name'] for row in rows}, {'Router SFT', 'Planner SFT'})
        self.assertEqual(restarted.get(project_path + '/drafts/' + first['id']).json(), first)

    def test_revision_compare_and_swap_rejects_stale_save(self):
        project = self.project()
        first = self.draft(project['id'], '采集草稿', 'collection')
        url = f"{API}/{project['id']}/drafts/{first['id']}"
        update = {'name': '已保存版本', 'expected_revision': 1, 'settings': {'seed': 43}}
        changed = self.client.patch(url, json=update)
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(changed.json()['revision'], 2)
        self.assertEqual(self.client.patch(url, json={**update, 'name': '过期覆盖'}).status_code, 409)
        self.assertEqual(self.client.get(url).json()['name'], '已保存版本')

    def test_project_isolation_origin_and_credential_fields(self):
        first, other = self.project('项目 1'), self.project('项目 2')
        draft = self.draft(first['id'], '仅属于项目 1')
        self.assertEqual(self.client.get(f"{API}/{other['id']}/drafts/{draft['id']}").status_code, 404)
        separate = self.client_for(Store(Path(self.root.name) / 'isolated-workspace' / 'lab'))
        self.assertEqual(separate.get(API).json(), [])
        self.assertEqual(separate.get(f"{API}/{first['id']}").status_code, 404)
        self.assertEqual(self.client.get(API, headers={'origin': 'https://foreign.example'}).status_code, 403)
        self.assertEqual(self.client.post(f"{API}/{first['id']}/drafts", json={
            'name': '候选训练', 'kind': 'training', 'settings': {'api_key': 'test-placeholder'},
        }).status_code, 422)
        self.assertEqual(self.client.post(f"{API}/{first['id']}/drafts", json={
            'name': '候选训练', 'kind': 'training', 'source': {'run_id': RUN_ID},
        }).status_code, 422)

    def test_feedback_needs_authoritative_development_split(self):
        pid = self.project()['id']
        body = {'report_id': REPORT_ID, 'attempt_index': 0}
        base = f'{API}/{pid}'
        for opts in ({'provenance': False}, {'split': 'final_test'}, {'allow_feedback': False}):
            self.report(pid, **opts)
            probe = self.client.get(base + '/supplemental-source', params=body)
            self.assertEqual(probe.status_code, 200)
            self.assertFalse(probe.json()['eligible'])
            self.assertEqual(self.client.post(base + '/supplemental-drafts', json=body).status_code, 409)
            self.assertEqual(self.client.get(base).json()['drafts'], [])

    def test_supplemental_identity_saved_and_revision_edit_preserves_source(self):
        pid = self.project()['id']
        other = self.project()['id']
        source = self.report(pid)
        body = {'report_id': REPORT_ID, 'attempt_index': 0}
        base = f'{API}/{pid}'
        with (patch('server.training_workspace.safe_artifact_path') as asset,
              patch('server.training_workspace.source_record', return_value=source) as lookup):
            self.assertEqual(self.client.post(f'{API}/{other}/supplemental-drafts', json=body).status_code, 409)
            lookup.assert_not_called()
            lookup.return_value = {**source, 'state_id': '9' * 64}
            self.assertEqual(self.client.post(base + '/supplemental-drafts', json=body).status_code, 409)
            asset.assert_not_called()
            lookup.reset_mock(return_value=True)
            lookup.return_value = source
            outcome = self.client.post(base + '/supplemental-drafts', json=body)
            lookup.assert_called_once_with(
                ANY, pid, DATASET_ID, MANIFEST_SHA, COLLECTION_ID, SOURCE_RUN_ID,
            )
            asset.assert_called_once_with(RUN_ID, 'summary.json')
        self.assertEqual(outcome.status_code, 201, outcome.text)
        draft = outcome.json()
        evidence = draft['source']
        self.assertEqual(evidence, {
            'report_id': REPORT_ID, 'plan_id': PLAN_ID, 'attempt_index': 0, 'run_id': RUN_ID,
            'task_key': 'stack_bowls/stack_bowls', 'method_id': METHOD_ID, 'seed': 42, 'repeat_index': 1,
            'split_role': 'development', 'failure_type': 'native_evaluation_failed',
            'dataset_id': DATASET_ID, 'dataset_manifest_sha256': MANIFEST_SHA,
            'source_collection_id': COLLECTION_ID, 'source_run_id': SOURCE_RUN_ID,
        })
        updated = self.client.patch(base + '/drafts/' + draft['id'], json={'name': '回流版本 A', 'expected_revision': 1})
        self.assertEqual(updated.json()['source'], evidence)


if __name__ == '__main__':
    unittest.main()
