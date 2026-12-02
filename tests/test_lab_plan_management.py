from copy import deepcopy
from collections import deque
import unittest
from unittest.mock import patch

from tests.test_lab_api import ApiTests


class PlanManagementTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = ApiTests.asyncSetUp
    asyncTearDown = ApiTests.asyncTearDown

    def plan(self):
        return self.service.store.put('plans', {'created_at': '2026-11-16', 'spec': {'tasks': ['a']},
            'attempts': [{'key': 'a', 'seed': 42}], 'methods': {'m': {'recipe': {'name': 'method'}}},
            'catalog_hash': 'original-catalog', 'runtime_identity': {'version': 'fixture'}})

    async def test_rename_changes_only_display_metadata_and_uses_optimistic_lock(self):
        key = self.plan(); original = deepcopy(self.service.store.get('plans', key))
        response = await self.client.post(f'/api/lab/plans/{key}/rename', json={'name': '  长程操作 · 复测  ', 'expected_name': None})
        self.assertEqual(response.status_code, 200, response.text)
        value = self.service.store.get('plans', key)
        self.assertEqual(value.pop('display_name'), '长程操作 · 复测'); value.pop('renamed_at')
        self.assertEqual(value, original)
        response = await self.client.post(f'/api/lab/plans/{key}/rename', json={'name': 'stale', 'expected_name': None})
        self.assertEqual(response.status_code, 409)
        rows = (await self.client.get('/api/lab/records/plans')).json()
        self.assertEqual(rows[0]['display_name'], '长程操作 · 复测')

    async def test_validation_and_authorization_cannot_mutate_records(self):
        key = self.plan()
        for name in (' ', 'a\nb', 'x'*81):
            response = await self.client.post(f'/api/lab/plans/{key}/rename', json={'name': name})
            self.assertEqual(response.status_code, 422)
        response = await self.client.post('/api/lab/plans/delete', json={'plan_ids': [key]}, headers={'Origin': 'https://evil.invalid'})
        self.assertEqual(response.status_code, 403)
        for ids in ([key, key], [key, '../escape']):
            response = await self.client.post('/api/lab/plans/delete', json={'plan_ids': ids})
            self.assertEqual(response.status_code, 400)
        self.assertTrue(self.service.store.path('plans', key).exists())

    async def test_active_and_queued_plans_retained_other_plans_deleted_without_touching_jobs(self):
        first, active, queued = [self.plan() for _ in range(3)]
        frozen = {**self.service.store.get('plans', first), 'id': first}
        job = self.service.store.put('jobs', {'status': 'completed', 'frozen_plan': frozen, 'attempts': frozen['attempts']})
        original_job = self.service.store.get('jobs', job)
        self.service.jobs.current = {'status': 'running', 'frozen_plan': {'id': active}}
        self.service.jobs.pending = deque([{'job': {'status': 'queued', 'frozen_plan': {'id': queued}}}])
        try:
            response = await self.client.post('/api/lab/plans/delete', json={'plan_ids': [first, active, queued]})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['deleted'], [first]); self.assertEqual(len(response.json()['blocked']), 2)
            self.assertEqual(self.service.store.get('jobs', job), original_job)
            self.assertTrue(self.service.store.path('plans', active).exists())
            self.assertTrue(self.service.store.path('plans', queued).exists())
            retry = await self.client.post('/api/lab/plans/delete', json={'plan_ids': [first]})
            self.assertEqual(retry.json()['deleted'], [first])
        finally:
            self.service.jobs.current = None; self.service.jobs.pending.clear()

    async def test_partial_disk_error_is_reported_and_successes_are_explicit(self):
        first, second = self.plan(), self.plan(); delete = self.service.store.delete
        def failing(kind, key):
            if key == second: raise OSError('fixture')
            return delete(kind, key)
        with patch.object(self.service.store, 'delete', side_effect=failing):
            response = await self.client.post('/api/lab/plans/delete', json={'plan_ids': [first, second]})
        self.assertEqual(response.json()['deleted'], [first])
        self.assertEqual(response.json()['blocked'][0]['id'], second)
        self.assertTrue(self.service.store.path('plans', second).exists())
