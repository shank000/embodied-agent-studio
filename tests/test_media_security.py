"""Exercise authenticated video delivery without a running simulator or real credentials."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

import httpx

from server.access_gateway import AccessSettings, create_app as access_app
from server.workspace_gateway import create_app
from tests.test_workspace_gateway import FakeManager, FakeMonitor


def directives(response):
    return {part.strip().split()[0]: part.strip().split()[1:]
            for part in response.headers['content-security-policy'].split(';') if part.strip()}


class MediaSecurityTests(unittest.IsolatedAsyncioTestCase):
    def settings(self):
        return AccessSettings('fixture', 'fixture-password', 'https://tieract.test',
                              datetime.now(timezone.utc) + timedelta(hours=1), 'fixture-signing-key')

    async def test_document_allows_only_same_origin_media_and_retains_access_boundaries(self):
        requests = []

        async def upstream(request):
            requests.append(request)
            if request.url.path.endswith('.mp4'):
                self.assertEqual(request.headers.get('range'), 'bytes=0-7')
                return httpx.Response(206, content=b'video123', headers={
                    'content-type': 'video/mp4', 'accept-ranges': 'bytes',
                    'content-range': 'bytes 0-7/100'})
            return httpx.Response(200, text='<video controls src="/api/runs/fixture/artifact/video.mp4"></video>')

        with tempfile.TemporaryDirectory() as directory:
            app = create_app(self.settings(), directory=Path(directory), manager=FakeManager(),
                             monitor=FakeMonitor(), transport=httpx.MockTransport(upstream))
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='https://tieract.test') as client:
                path = '/api/runs/fixture/artifact/video.mp4'
                denied = await client.get(path, headers={'Range': 'bytes=0-7'})
                self.assertEqual(denied.status_code, 401)
                self.assertFalse(requests)
                login = await client.post('/login/guest', headers={'Origin': 'https://tieract.test'})
                self.assertEqual(login.status_code, 200)
                page = await client.get('/')
                policy = directives(page)
                self.assertEqual(policy['media-src'], ["'self'"])
                self.assertEqual(policy['default-src'], ["'none'"])
                self.assertEqual(policy['script-src'], ["'self'"])
                self.assertEqual(policy['frame-ancestors'], ["'none'"])
                video = await client.get(path, headers={'Range': 'bytes=0-7'})
                self.assertEqual(video.status_code, 206)
                self.assertEqual(video.headers['content-type'], 'video/mp4')
                self.assertEqual(video.headers['content-range'], 'bytes 0-7/100')
                self.assertEqual(video.headers['accept-ranges'], 'bytes')
                self.assertEqual(video.content, b'video123')
                self.assertNotIn('cookie', requests[-1].headers)

    async def test_legacy_access_page_uses_the_same_media_policy(self):
        app = access_app(self.settings())
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='https://tieract.test') as client:
            policy = directives(await client.get('/login'))
            self.assertEqual(policy['media-src'], ["'self'"])
            self.assertEqual(policy['default-src'], ["'none'"])


if __name__ == '__main__':
    unittest.main()
