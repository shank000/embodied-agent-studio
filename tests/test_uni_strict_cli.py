"""Opt-in real CLI + real local gateway; fake provider, no paid calls/robot actions."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from server.agent import AgentConfig
from server.autonomy_cli import run_codex_session, run_claude_session
from server.provider_gateway import ProviderGateway
from tests.test_autonomy_cli import NativeAutonomousCliTests


@unittest.skipUnless(os.getenv('TIERACT_STRICT_CLI_TESTS') == '1', 'opt-in local native CLIs')
class StrictCliTests(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, provider, resumable=False):
        fixture = NativeAutonomousCliTests('test_real_codex_continues_after_camera_and_action_feedback')
        fixture.setUp()
        fixture.premature_turn = resumable
        self.addCleanup(fixture.doCleanups)
        config = AgentConfig(provider=provider, harness='uni_robot_agent', harness_mode='autonomous',
            model='claude-sonnet-4-6' if provider == 'anthropic' else 'gpt-6-astra',
            api_key='fixture-model', base_url=fixture.base + ('/v1' if provider == 'openai' else ''), timeout_s=30)
        with tempfile.TemporaryDirectory() as folder:
            # Deliberately synthetic API-key login. Never reads the user's login.
            (Path(folder) / 'auth.json').write_text(json.dumps({'OPENAI_API_KEY': 'fixture-model'}))
            with patch.dict(os.environ, {'CODEX_HOME': folder, 'OPENAI_API_KEY': 'fixture-model'}):
                async with ProviderGateway(config) as gateway:
                    transport = None
                    if provider == 'codex':
                        # Authentication forwarding keeps fixed production URLs;
                        # intercept that sole transport here, before any network.
                        actual = gateway._client
                        async def send(request):
                            self.assertEqual(request.url.host, 'api.openai.com')
                            rewritten = actual.build_request('POST', fixture.base + request.url.path,
                                content=request.content, headers=request.headers)
                            return await actual.send(rewritten, stream=True)
                        transport = httpx.AsyncClient(transport=httpx.MockTransport(send))
                        gateway._client = transport
                    try:
                        fn = run_claude_session if provider == 'anthropic' else run_codex_session
                        turns = []
                        async def after_turn(output):
                            turns.append(output)
                            return None if 'finish' in fixture.calls else 'Continue the original robot task from its recorded observation.'
                        result = await asyncio.wait_for(fn(gateway.client_config(config),
                            'Observe, execute_action, verify_task, then finish the robot task.',
                            fixture.base + '/mcp', 'fixture-mcp', fixture.events.append,
                            system_prompt='Robot system instructions. Use only the supplied robot tools.',
                            on_turn_end=after_turn if resumable else None), 90)
                    finally:
                        if transport is not None:
                            await transport.aclose()
                            gateway._client = actual
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(fixture.calls, ['observe', 'execute_action', 'verify_task', 'finish'])
        self.assertEqual(len(fixture.requests), 6 if resumable else 5)
        if resumable:
            self.assertEqual(len(turns), 2)
            self.assertEqual(turns[0]['session_id'], turns[1]['session_id'])
            resumed = json.dumps(fixture.requests[2]['body'])
            self.assertIn('physical feedback returned', resumed)
            self.assertIn('Continue the original robot task', resumed)
            self.assertEqual(len([e for e in fixture.events if e['type'] == 'session_end']), 1)
        self.assertTrue(all(not row['body'].get('previous_response_id') for row in fixture.requests))
        self.assertTrue(all(row['model_key'] in ('fixture-model', 'Bearer fixture-model') for row in fixture.requests))
        self.assertIn('Robot system instructions.', json.dumps(fixture.requests[0]['body']))
        print('Native gateway verified:', provider, 'requests=', len(fixture.requests), 'tools=', len(fixture.calls))

    async def test_codex_login_gateway(self):
        await self.exercise('codex')

    async def test_native_openai_gateway(self):
        await self.exercise('openai')

    async def test_native_anthropic_gateway(self):
        await self.exercise('anthropic')

    async def test_resume_codex_login_gateway(self):
        await self.exercise('codex', resumable=True)

    async def test_resume_native_openai_gateway(self):
        await self.exercise('openai', resumable=True)

    async def test_resume_native_anthropic_gateway(self):
        await self.exercise('anthropic', resumable=True)
