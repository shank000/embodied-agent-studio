"""Local login configuration and API isolation; no credential reads or paid calls."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch, AsyncMock
from server import codex_auth
from server.agent import AgentConfig, AgentController, AgentStart, validate_agent_access

class CodexLoginStatusTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.home=Path(self.folder.name)/'private-codex'
        self.env=patch.dict(os.environ, {'CODEX_HOME':str(self.home),'TIERACT_WORKSPACE':'1'})
        self.env.start();self.addCleanup(self.env.stop)

    def test_missing_home_is_not_login_and_never_spawns_or_creates(self):
        with patch('subprocess.run') as call:
            status=codex_auth.codex_login_status()
        self.assertEqual(status['state'],'missing_home');self.assertFalse(status['authenticated'])
        self.assertEqual(status['scope'],'workspace');self.assertIn('独立 Codex 登录',status['message'])
        self.assertFalse(self.home.exists());call.assert_not_called()

    def test_guest_empty_home_or_empty_auth_file_is_not_configured(self):
        self.home.mkdir()
        for contents in (None,''):
            if contents is not None:(self.home/'auth.json').write_text(contents)
            with patch('subprocess.run') as call:
                status=codex_auth.codex_login_status()
                with self.assertRaisesRegex(ValueError,'尚未配置'):
                    codex_auth.require_codex_login_configuration()
            self.assertEqual(status['state'],'credentials_missing');call.assert_not_called()

    def test_nonempty_login_file_is_unverified_and_contents_are_never_read(self):
        self.home.mkdir();(self.home/'auth.json').write_text('SECRET NOT EVEN VALID JSON')
        with patch.object(Path,'read_text',side_effect=AssertionError('credential read')),patch('subprocess.run') as call:
            status=codex_auth.require_codex_login_configuration()
        self.assertEqual(status['state'],'configured_unverified');self.assertIsNone(status['authenticated'])
        self.assertNotIn('SECRET',json.dumps(status));call.assert_not_called()

    def test_local_keyring_backend_is_not_rejected_by_missing_auth_file(self):
        self.home.mkdir()
        with patch.dict(os.environ,{'TIERACT_WORKSPACE':'0'}),patch('subprocess.run') as call:
            status=codex_auth.require_codex_login_configuration()
        self.assertEqual(status['state'],'login_unverified');self.assertIsNone(status['authenticated'])
        self.assertEqual(status['scope'],'backend');call.assert_not_called()

    def test_unreadable_home_is_an_explicit_configuration_error(self):
        with patch.object(Path,'is_dir',side_effect=PermissionError('sensitive path')):
            status=codex_auth.codex_login_status()
        self.assertEqual(status['state'],'home_unavailable');self.assertFalse(status['authenticated'])
        self.assertNotIn('sensitive path',json.dumps(status))

    def test_public_config_never_spawns_or_claims_authenticated(self):
        self.home.mkdir()
        with patch('server.agent.codex_executable',return_value='/native/codex'),patch('subprocess.run') as call:
            for _ in range(20): status=AgentController(None).public_config()
        self.assertTrue(status['codex_available']);self.assertFalse(status['codex_login']['authenticated'])
        self.assertEqual(status['codex_login']['state'],'credentials_missing');call.assert_not_called()

    def test_api_mode_does_not_require_a_codex_subscription_configuration(self):
        with patch('server.agent.codex_executable',return_value='/native/codex'),patch('server.codex_auth.require_codex_login_configuration') as check:
            validate_agent_access(AgentConfig(provider='openai',harness='codex_cli',model='api-fixture',api_key='model-key'))
        check.assert_not_called()

    def test_task_rejected_before_physics_recording_and_model_call(self):
        worker=AsyncMock();controller=AgentController(worker)
        controller.config=AgentConfig(provider='codex', model='login-fixture')
        with patch('server.agent.codex_executable',return_value='/native/codex'),patch('subprocess.run') as call:
            with self.assertRaisesRegex(ValueError,'尚未初始化'):
                asyncio.run(controller.start(AgentStart(task='lift 2 cm',one_round=True)))
        worker.execute.assert_not_awaited();call.assert_not_called()
        self.assertIsNone(controller.task);self.assertFalse(controller.state['active'])

class StartConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def test_two_http_starts_keep_one_owner_and_config_get_has_no_process_probe(self):
        import importlib
        import httpx
        from types import SimpleNamespace
        application=importlib.import_module('server.app')
        worker=AsyncMock();controller=AgentController(worker)
        controller.config=AgentConfig(provider='codex', model='login-fixture')
        async def run(_): await asyncio.Event().wait()
        controller.run=AsyncMock(side_effect=run)
        with tempfile.TemporaryDirectory() as folder:
            Path(folder,'auth.json').write_text('fixture-only')
            with patch.dict(os.environ,{'CODEX_HOME':folder,'TIERACT_WORKSPACE':'1'}),patch('subprocess.run') as probe,patch('server.agent.codex_executable',return_value='/native/codex'),patch('server.agent.enter_recorded_run',new=AsyncMock()),patch.object(application,'agent',controller),patch.object(application,'comparison',SimpleNamespace(state={'active':False})),patch.object(application,'policy',SimpleNamespace(state={'active':False})),patch.object(application,'research_active',return_value=False),patch.object(application,'ensure_no_repair_validation'):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=application.app),base_url='http://127.0.0.1:8004') as client:
                    replies=await asyncio.gather(client.post('/api/agent/start',json={'task':'fixture','one_round':True}),client.post('/api/agent/start',json={'task':'fixture','one_round':True}),client.get('/api/agent/config'))
                self.assertEqual(sorted(r.status_code for r in replies[:2]),[200,400])
                self.assertEqual(replies[2].status_code,200)
                self.assertEqual(replies[2].json()['codex_login']['state'],'configured_unverified')
                self.assertIsNone(replies[2].json()['codex_login']['authenticated'])
                self.assertEqual(controller.run.call_count,1);probe.assert_not_called()
                await controller.stop()

class CodexApiHomeTests(unittest.IsolatedAsyncioTestCase):
    async def test_action_api_uses_empty_home_and_cleans_it_after_response(self):
        from server.agent import codex_action
        from tests.test_provider_contracts import ACTION
        captured=[]
        async def spawn(*args, **options):
            directory=Path(options['env']['CODEX_HOME']); captured.append(directory)
            self.assertTrue(directory.is_dir()); self.assertEqual(list(directory.iterdir()), [])
            self.assertNotEqual(str(directory), '/missing/private/codex')
            output=Path(args[args.index('--output-last-message')+1]);output.write_text(json.dumps(ACTION))
            self.assertEqual(options['env']['EMBODIWORKS_CODEX_MODEL_KEY'],'api-secret')
            self.assertNotIn('api-secret',' '.join(args))
            self.assertNotIn('api-secret',''.join(f.read_text() for f in output.parent.rglob('*') if f.is_file()))
            process=AsyncMock();process.returncode=0
            process.communicate.return_value=(b'{"type":"turn.completed","usage":{"output_tokens":2}}\n',b'')
            return process
        with patch.dict(os.environ, {'CODEX_HOME':'/missing/private/codex'}), patch('server.agent.codex_executable',return_value='codex'), patch('server.agent.asyncio.create_subprocess_exec',side_effect=spawn):
            action,_=await codex_action(AgentConfig(provider='openai',harness='codex_cli',model='api-fixture',api_key='api-secret'), 'Task', [])
        self.assertEqual(action.status,'move'); self.assertFalse(captured[0].exists())

    async def test_autonomous_api_cleans_home_on_success_and_failure(self):
        from server.autonomy_cli import run_codex_session
        for failure in (False,True):
            captured=[]
            async def fake_run(args, env, folder, request, events):
                directory=Path(env['CODEX_HOME']);captured.append(directory)
                self.assertTrue(directory.is_dir());self.assertEqual(list(directory.iterdir()), [])
                self.assertEqual(env['EMBODIWORKS_CODEX_MODEL_KEY'],'api-secret')
                if failure: raise RuntimeError('fixture failure')
                return {'status':'completed'}
            with patch.dict(os.environ, {'CODEX_HOME':'/missing/private/codex'}), patch('server.agent.codex_executable',return_value='codex'), patch('server.autonomy_cli._run',side_effect=fake_run):
                config=AgentConfig(provider='openai',harness='codex_cli',model='api-fixture',harness_mode='autonomous',api_key='api-secret')
                if failure:
                    with self.assertRaisesRegex(RuntimeError,'fixture failure'):
                        await run_codex_session(config,'Task','http://127.0.0.1:8111/mcp','mcp-key',lambda _:None)
                else: await run_codex_session(config,'Task','http://127.0.0.1:8111/mcp','mcp-key',lambda _:None)
            self.assertFalse(captured[0].exists())

    async def test_subscription_session_keeps_its_own_home(self):
        from server.autonomy_cli import run_codex_session
        async def fake_run(args, env, folder, request, events):
            self.assertEqual(env['CODEX_HOME'],'/private/user-login')
            self.assertNotIn('EMBODIWORKS_CODEX_MODEL_KEY',env)
            return {'status':'completed'}
        with patch.dict(os.environ, {'CODEX_HOME':'/private/user-login'}), patch('server.agent.codex_executable',return_value='codex'), patch('server.autonomy_cli._run',side_effect=fake_run):
            await run_codex_session(AgentConfig(provider='codex', model='login-fixture', harness_mode='autonomous'),'Task','http://127.0.0.1:8111/mcp','mcp-key',lambda _:None)

if __name__ == '__main__': unittest.main()
