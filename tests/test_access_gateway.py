"""Real HTTP behavior of the optional public preview authentication boundary."""
import base64
import importlib.util
from datetime import datetime, timedelta, timezone
import unittest

from fastapi.testclient import TestClient
HAS_GATEWAY = importlib.util.find_spec('itsdangerous') is not None
if HAS_GATEWAY:
    from server.access_gateway import AccessSettings, COOKIE, create_app

ORIGIN = 'https://tieract.example.test'
PASSWORD = 'example-test-only-credential-32-char'


@unittest.skipUnless(HAS_GATEWAY, 'Optional login gateway: install requirements-gateway.txt')
class AccessGatewayTests(unittest.TestCase):
    def setUp(self):
        self.settings = AccessSettings('researcher', PASSWORD, ORIGIN,
            datetime.now(timezone.utc) + timedelta(hours=2), 'test-only-signing-key-not-for-deployment')
        self.client = TestClient(create_app(self.settings), base_url=ORIGIN)

    def login(self, **kwargs):
        return self.client.post('/login/session', headers={'Origin': ORIGIN},
                                json={'username': 'researcher', 'password': PASSWORD, **kwargs})

    def test_page_and_all_assets_are_public_but_not_api(self):
        page = self.client.get('/login')
        self.assertEqual(page.status_code, 200)
        self.assertIn('TierAct', page.text)
        self.assertNotIn(PASSWORD, page.text)
        for asset in ('login.css', 'login.js', 'mark.svg', 'robot-scene.svg'):
            self.assertEqual(self.client.get('/login/assets/' + asset).status_code, 200)
        denied = self.client.get('/access/verify', headers={'X-Forwarded-Uri': '/api/state'})
        self.assertEqual(denied.status_code, 401)
        self.assertNotIn('www-authenticate', denied.headers)
        page_request = self.client.get('/access/verify', headers={
            'X-Forwarded-Uri': '/?next=https://untrusted.example', 'Accept': 'text/html'}, follow_redirects=False)
        self.assertEqual(page_request.status_code, 303)
        self.assertEqual(page_request.headers['location'], '/login')

    def test_login_creates_secure_session_and_logout_removes_it(self):
        response = self.login()
        self.assertEqual(response.status_code, 200)
        cookie = response.headers['set-cookie']
        for attribute in ('HttpOnly', 'Secure', 'SameSite=lax', 'Path=/'):
            self.assertIn(attribute, cookie)
        self.assertNotIn(PASSWORD, response.text + cookie)
        self.assertEqual(self.client.get('/access/verify').status_code, 204)
        self.assertEqual(self.client.post('/login/logout', headers={'Origin': ORIGIN}).status_code, 200)
        self.assertEqual(self.client.get('/access/verify').status_code, 401)

    def test_forged_session_and_wrong_password_are_rejected(self):
        self.client.cookies.set(COOKIE, 'forged-session')
        self.assertEqual(self.client.get('/access/verify').status_code, 401)
        response = self.login(password='wrong')
        self.assertEqual(response.status_code, 401)
        self.assertNotIn('set-cookie', response.headers)

    def test_existing_basic_auth_clients_keep_working(self):
        auth = 'Basic ' + base64.b64encode(f'researcher:{PASSWORD}'.encode()).decode()
        self.assertEqual(self.client.get('/access/verify', headers={'Authorization': auth}).status_code, 204)
        self.assertEqual(self.client.get('/access/verify', headers={'Authorization': 'Basic not-base64!'}).status_code, 401)

    def test_cross_origin_and_invalid_payload_are_rejected(self):
        for origin in ('https://untrusted.example', ORIGIN + '.evil', 'null'):
            response = self.client.post('/login/session', headers={'Origin': origin},
                json={'username': 'researcher', 'password': PASSWORD})
            self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.post('/login/logout').status_code, 403)
        for body, status in (('not-json', 400), ('[]', 401), ('x' * 4100, 413)):
            response = self.client.post('/login/session', content=body,
                headers={'Origin': ORIGIN, 'Content-Type': 'application/json'})
            self.assertEqual(response.status_code, status)

    def test_repeated_bad_passwords_are_throttled(self):
        for _ in range(10):
            self.assertEqual(self.login(password='wrong').status_code, 401)
        response = self.login()
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers['retry-after'], '60')

    def test_deadline_applies_to_both_sessions_and_credentials(self):
        expired = AccessSettings('researcher', PASSWORD, ORIGIN,
            datetime.now(timezone.utc) - timedelta(seconds=1), self.settings.session_key)
        self.login()
        client = TestClient(create_app(expired), base_url=ORIGIN)
        client.cookies.update(self.client.cookies)
        self.assertEqual(client.get('/access/verify').status_code, 401)
        self.assertEqual(client.post('/login/session', headers={'Origin': ORIGIN},
            json={'username': 'researcher', 'password': PASSWORD}).status_code, 410)


if __name__ == '__main__':
    unittest.main()
