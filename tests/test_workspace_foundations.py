import json
import os
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from types import SimpleNamespace

from server.access_gateway import AccessSettings, COOKIE
from server.data_paths import data_path, SOURCE_ROOT
from server.loading import LoadingState
from server.workspace_auth import IdentityStore, GUEST_COOKIE


class WorkspaceFoundationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.settings = AccessSettings('maint-test', 'test-only-secret', 'https://tieract.test',
            datetime.now(timezone.utc) + timedelta(hours=1), 'test-only-signing-material')

    def test_legacy_storage_default_and_all_private_root_paths(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(data_path('runs'), SOURCE_ROOT / 'runs')
        for folder in ('a', 'b'):
            with patch.dict(os.environ, {'EMBODI_DATA_ROOT': str(self.root / folder)}):
                for name in ('runs', 'methods', 'protocols', 'artifacts/repairs', '.runtime/simulator-health'):
                    self.assertTrue(data_path(name).is_relative_to(self.root / folder))
                with self.assertRaises(ValueError): data_path('../escape')

    def test_symlink_data_escape_is_rejected(self):
        a = self.root / 'a'; a.mkdir()
        (a / 'linked').symlink_to(self.root, target_is_directory=True)
        with patch.dict(os.environ, {'EMBODI_DATA_ROOT': str(a)}):
            with self.assertRaises(ValueError): data_path('linked', 'outside')

    def test_two_cookie_identities_are_server_owned_and_persist(self):
        store = IdentityStore(self.root / 'identities.sqlite', self.settings)
        token_a, a = store.create_guest(); token_b, b = store.create_guest()
        self.assertNotEqual(a.workspace_id, b.workspace_id)
        self.assertNotEqual(token_a, token_b)
        store = IdentityStore(self.root / 'identities.sqlite', self.settings)
        request = SimpleNamespace(cookies={GUEST_COOKIE: token_a}, headers={'x-workspace-id': b.workspace_id})
        self.assertEqual(store.resolve(request), a)
        self.assertIsNone(store.guest(a.workspace_id))
        store.rename(a, '我的实验 A')
        self.assertEqual(store.guest(token_a).name, '我的实验 A')
        self.assertEqual(store.guest(token_b), b)
        self.assertNotIn(token_a.encode(), (self.root / 'identities.sqlite').read_bytes())

    def test_expiry_revocation_and_forgery_do_not_select_another_workspace(self):
        store = IdentityStore(self.root / 'identities.sqlite', self.settings)
        token, identity = store.create_guest()
        self.assertIsNone(store.guest(token + 'forged'))
        store.revoke(token); self.assertIsNone(store.guest(token))
        token, _ = store.create_guest()
        store.clock = lambda: self.settings.expires_at.timestamp() + 1
        self.assertIsNone(store.guest(token))
        with self.assertRaises(PermissionError): store.create_guest()

    def test_admin_uses_legacy_signing_contract_not_guest_headers(self):
        store = IdentityStore(self.root / 'identities.sqlite', self.settings)
        token, guest = store.create_guest()
        request = SimpleNamespace(cookies={GUEST_COOKIE: token}, headers={'x-role': 'maintenance'})
        self.assertEqual(store.resolve(request).role, 'guest')
        request.cookies[COOKIE] = store.signer.dumps({'user': self.settings.username})
        self.assertEqual(store.resolve(request).workspace_id, 'legacy')

    def test_loading_clock_never_invents_completed_stages(self):
        now = [10.]
        tracker = LoadingState(clock=lambda: now[0])
        tracker.begin('scene', {'scene_id': 'tabletop', 'api_key': 'never publish'}, 'fixture-request')
        tracker.stage('scene'); now[0] = 80.
        value = tracker.snapshot()
        self.assertEqual(value['elapsed_s'], 70)
        self.assertEqual(value['stage'], 'scene')
        self.assertNotIn('api_key', value['target'])
        self.assertNotIn('percent', value)
        tracker.finish('UnStableError: original cause')
        now[0] = 100
        value = tracker.snapshot()
        self.assertEqual(value['elapsed_s'], 70)
        self.assertEqual(value['error'], 'UnStableError: original cause')
        tracker.stage('succeeded')
        self.assertEqual(tracker.snapshot()['status'], 'failed')


if __name__ == '__main__': unittest.main()
