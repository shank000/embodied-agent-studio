"""Public behavior of a private API behind a separately deployed frontend."""
import importlib
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from starlette.requests import Request

application = importlib.import_module('server.app')


class OriginTests(unittest.TestCase):
    def request(self, origin, host='research.example.test', scheme='https'):
        headers = [(b'host', host.encode())]
        if origin is not None:
            headers.append((b'origin', origin.encode()))
        return Request({'type': 'http', 'method': 'POST', 'path': '/api/command',
                        'scheme': scheme, 'server': (host, 443), 'headers': headers,
                        'query_string': b''})

    def test_frontend_origin_requires_explicit_allowlist(self):
        with patch.dict(os.environ, {'EMBODI_ALLOWED_ORIGINS': ''}):
            with self.assertRaises(HTTPException) as raised:
                application.local_request(self.request('https://research.example.test'))
            self.assertEqual(raised.exception.status_code, 403)
        with patch.dict(os.environ, {'EMBODI_ALLOWED_ORIGINS': ' https://research.example.test/ , https://second.example.test'}):
            application.local_request(self.request('https://research.example.test'))
            application.local_request(self.request('https://second.example.test'))
            for origin in ('https://research.example.test.attacker.test', 'http://research.example.test', 'null'):
                with self.assertRaises(HTTPException):
                    application.local_request(self.request(origin))

    def test_ssh_loopback_and_non_browser_clients_remain_supported(self):
        with patch.dict(os.environ, {'EMBODI_ALLOWED_ORIGINS': ''}):
            application.local_request(self.request('http://127.0.0.1:18000', '127.0.0.1:18000', 'http'))
            application.local_request(self.request(None))

    def test_wildcard_does_not_allow_arbitrary_websites(self):
        with patch.dict(os.environ, {'EMBODI_ALLOWED_ORIGINS': '*'}):
            with self.assertRaises(HTTPException):
                application.local_request(self.request('https://attacker.test'))


class ApiOnlyDeploymentTests(unittest.TestCase):
    def test_backend_only_serves_api_without_frontend_mount(self):
        script = '''
import asyncio, importlib, httpx
app = importlib.import_module('server.app').app
async def check():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:8000') as client:
        assert (await client.get('/')).status_code == 404
        assert (await client.get('/api/state')).status_code == 200
asyncio.run(check())
'''
        result = subprocess.run([sys.executable, '-c', script],
                                cwd=Path(__file__).resolve().parents[1],
                                env={**os.environ, 'EMBODI_SERVE_FRONTEND': '0'},
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
