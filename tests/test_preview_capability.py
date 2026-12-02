"""Real /api/state endpoint AST with fake controllers, no native engine startup."""
import ast
from pathlib import Path
import sys
from threading import Lock
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch
import httpx
from fastapi import FastAPI


class PreviewCapabilityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = FastAPI()
        self.worker = SimpleNamespace(lock=Lock(), snapshot={'ready': True, 'paused': True},
            recorder=None, switching=False, loading=SimpleNamespace(snapshot=lambda: {}))
        namespace = {'__package__': 'server', 'app': self.app, 'worker': self.worker,
                     'read_registry': lambda: {}}
        for name in ['agent', 'policy', 'comparison', 'composition', 'research', 'repair',
                     'behavior_benchmark', 'benchmark', 'harnesspai', 'lab']:
            namespace[name] = SimpleNamespace(snapshot=lambda: {}, state={})
        source = Path(__file__).resolve().parents[1] / 'server/app.py'
        node = next(n for n in ast.parse(source.read_text()).body
                    if isinstance(n, ast.AsyncFunctionDef) and n.name == 'state')
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), 'exec'), namespace)
        admission = ModuleType('server.resource_admission')
        admission.pending_resources = lambda: []
        self.modules = patch.dict(sys.modules, {'server.resource_admission': admission})
        self.modules.start()
        self.addCleanup(self.modules.stop)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url='http://test')
        self.addAsyncCleanup(self.client.aclose)

    async def test_state_declares_exact_preview_protocol_without_mutating_simulation(self):
        original = self.worker.snapshot.copy()
        response = await self.client.get('/api/state')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['preview_delivery'], {'version': 1, 'fps': True, 'max_kbps': True})
        self.assertEqual(self.worker.snapshot, original)
        self.assertTrue(response.json()['paused'])
        self.assertNotIn('preview_delivery', self.worker.snapshot)

    async def test_capability_is_implementation_owned_not_inferred_from_source_or_ready(self):
        self.worker.snapshot = {'ready': False, 'source_policy_identity': 'arbitrary',
                                'preview_delivery': {'version': 99}}
        response = await self.client.get('/api/state')
        self.assertFalse(response.json()['ready'])
        self.assertEqual(response.json()['preview_delivery'], {'version': 1, 'fps': True, 'max_kbps': True})
        self.assertEqual(self.worker.snapshot['preview_delivery'], {'version': 99})


if __name__ == '__main__':
    unittest.main()
