"""Actual optional SDK processes and authenticated MCP; model HTTP is a fixture."""
import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import httpx
from pydantic import ValidationError

from server.agent import AgentConfig
from server.autonomy_mcp import robot_endpoint
from server.autonomy_native import runtime_python, runtime_session, run_native_session
from server.autonomy_tools import RobotToolSession
from server.runlog import RunLog
from tests.test_autonomy import rpc
from tests.test_autonomy_tools import Worker
from tests.test_autonomy_native import ModelFixture


async def complete_job(client, url, token, result):
    payload = json.loads(next(c['text'] for c in result['content'] if c['type'] == 'text'))
    if not payload.get('job_id'):
        return result
    return (await rpc(client, url, token, 'tools/call', {
        'name': 'wait_for_tool', 'arguments': {'job_id': payload['job_id'], 'timeout': 60}}))['result']


class ConfigurationTests(unittest.TestCase):
    def test_robodojo_task_match_prefers_the_specific_task(self):
        from server.robot_harness_worker import robodojo_task_id
        self.assertEqual(robodojo_task_id("stack bowls random"), "stack_bowls_random")
        self.assertEqual(robodojo_task_id("stack bowls"), "stack_bowls")

    def test_native_harness_mode_and_provider_contract(self):
        for harness, providers in [('uni_robot_agent', ('codex','openai','compatible','anthropic')),
                                    ('strands', ('openai','compatible','anthropic'))]:
            for provider in providers:
                config = AgentConfig(harness=harness, provider=provider, model='fixture-model', harness_mode='autonomous')
                self.assertEqual(config.harness, harness)
                with self.assertRaises(ValidationError):
                    AgentConfig(harness=harness, provider=provider, model='fixture-model', harness_mode='action')
            with self.assertRaises(ValidationError):
                AgentConfig(harness=harness, provider='custom', model='fixture-model', harness_mode='autonomous')

    def test_official_prompt_uses_robodojo_supplements(self):
        try:
            from server.robot_harness_worker import official_prompt
        except ImportError:
            self.skipTest('official runtime is not installed in this interpreter')
        try:
            prompt = official_prompt('User task:\nstack bowls\nBudgets: {}',
                                     ('list_skills', 'read_skill', 'view_env_state', 'finish'))
        except ModuleNotFoundError:
            self.skipTest('official runtime is not installed in this interpreter')
        self.assertIn('robodojo', prompt.system.lower())
        self.assertIn('Additional task requirements: stack_bowls', prompt.user)
        self.assertNotIn('task_requirements.json', prompt.user)


try: OPTIONAL_RUNTIME = Path(runtime_python()).is_file()
except ValueError: OPTIONAL_RUNTIME = False


@unittest.skipUnless(OPTIONAL_RUNTIME, 'Install requirements-robot-harness.txt in its isolated environment')
class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.worker = Worker()
        self.owner = SimpleNamespace(worker=self.worker, _accepting=True, observation_id=0,
            state={'active': True, 'status': 'thinking', 'task': 'Move then verify', 'history': [],
                   'round': 0, 'max_rounds': None, 'max_sim_time_s': 30, 'max_environment_steps': 30})
        self.log = RunLog('agent', {'native_harness_acceptance': True}, directory=Path(self.tmp.name))

    async def asyncTearDown(self):
        self.log.finish({'status': self.owner.state['status']})

    async def test_uni_official_queue_images_motion_and_revocation(self):
        config = AgentConfig(harness='uni_robot_agent', harness_mode='autonomous')
        session = RobotToolSession(self.owner, config, self.log, self.worker.snapshot)
        events = []
        async with robot_endpoint(session) as (parent_url, token):
            async with runtime_session(config, 'Observe and move.', parent_url, token, events.append) as (ready, task):
                self.assertEqual(ready['version'], '0.2.0')
                self.assertIn('wait_for_tool', ready['tools'])
                self.assertNotIn('execute_action', ready['tools'])
                self.assertNotIn('verify_task', ready['tools'])
                for name in ('list_skills', 'read_skill', 'view_env_state', 'capture_scene',
                             'move', 'grasp', 'release', 'hold', 'finish'):
                    self.assertIn(name, ready['tools'])
                async with httpx.AsyncClient(trust_env=False, timeout=30) as client:
                    response = await client.post(ready['url'], json={'jsonrpc':'2.0','id':1,'method':'tools/list'})
                    self.assertEqual(response.status_code, 401)
                    skills = (await rpc(client, ready['url'], token, 'tools/call',
                                        {'name':'list_skills','arguments':{}}))['result']
                    self.assertFalse(skills.get('isError'), skills)
                    skill_payload = json.loads(next(c['text'] for c in skills['content'] if c['type'] == 'text'))
                    self.assertIn('general/index.md', skill_payload['entries'])
                    guidance = (await rpc(client, ready['url'], token, 'tools/call',
                                          {'name':'read_skill','arguments':{'path':'general/index.md'}}))['result']
                    self.assertFalse(guidance.get('isError'), guidance)
                    guidance_payload = json.loads(next(c['text'] for c in guidance['content'] if c['type'] == 'text'))
                    self.assertTrue(guidance_payload['content'].strip())
                    result = (await rpc(client, ready['url'], token, 'tools/call',
                                        {'name':'view_env_state','arguments':{'step':0}}))['result']
                    self.assertEqual(sum(c['type']=='image' for c in result['content']), 3)
                    payload = json.loads(next(c['text'] for c in result['content'] if c['type']=='text'))
                    self.assertEqual(payload['state']['state_version'], 0)
                    target = list(payload['state']['arms']['left']['control_pose']['position'])
                    target[2] += .02
                    args = {'targets': [{'arm': 'left',
                        'pose': [*target, 0., 0., 0.]}], 'max_steps': 24}
                    moved = (await rpc(client, ready['url'], token, 'tools/call',
                                       {'name':'move','arguments':args}))['result']
                    moved = await complete_job(client, ready['url'], token, moved)
                    self.assertFalse(moved.get('isError'), moved)
                    self.assertEqual(len(self.worker.motions), 1)
                    self.assertTrue(any(e['type']=='tool_queue' for e in events))
                    await session.close()
                    result = await rpc(client, ready['url'], token, 'tools/call', {'name':'move','arguments':args})
                    await asyncio.sleep(.1)
                    self.assertEqual(len(self.worker.motions), 1)
            self.assertTrue(task.done())

    async def test_uni_official_finish_is_a_submission_only(self):
        config = AgentConfig(harness='uni_robot_agent', harness_mode='autonomous')
        session = RobotToolSession(self.owner, config, self.log, self.worker.snapshot)
        events = []
        async with robot_endpoint(session) as (parent_url, token):
            async with runtime_session(config, 'User task:\nInspect the scene.\nBudgets: {}',
                                       parent_url, token, events.append) as (ready, task):
                async with httpx.AsyncClient(trust_env=False, timeout=30) as client:
                    result = (await rpc(client, ready['url'], token, 'tools/call', {
                        'name': 'finish', 'arguments': {
                            'status': 'success', 'summary': 'Observed the requested state.'}}))['result']
                    self.assertFalse(result.get('isError'), result)
                    payload = json.loads(next(c['text'] for c in result['content'] if c['type'] == 'text'))
                    self.assertEqual(payload.get('submitted'), True)
                    self.assertNotIn('session', payload)
                    self.assertNotIn('accepted', payload)
                    self.assertNotIn('success', payload)
                    await asyncio.sleep(.1)
                    self.assertTrue(session.finished.is_set())

    async def test_uni_official_move_splits_backend_bounded_segments(self):
        config = AgentConfig(harness='uni_robot_agent', harness_mode='autonomous')
        session = RobotToolSession(self.owner, config, self.log, self.worker.snapshot)
        events = []
        async with robot_endpoint(session) as (parent_url, token):
            async with runtime_session(config, 'User task:\nMove the arm.\nBudgets: {}',
                                       parent_url, token, events.append) as (ready, task):
                async with httpx.AsyncClient(trust_env=False, timeout=30) as client:
                    result = (await rpc(client, ready['url'], token, 'tools/call', {
                        'name': 'view_env_state', 'arguments': {'step': 0}}))['result']
                    payload = json.loads(next(c['text'] for c in result['content'] if c['type'] == 'text'))
                    target = list(payload['state']['arms']['left']['control_pose']['position'])
                    target[0] += .25
                    moved = (await rpc(client, ready['url'], token, 'tools/call', {
                        'name': 'move', 'arguments': {
                            'targets': [{'arm': 'left', 'pose': [*target, 0., 0., 0.]}],
                            'max_steps': 24}}))['result']
                    moved = await complete_job(client, ready['url'], token, moved)
                    self.assertFalse(moved.get('isError'), moved)
                    self.assertGreaterEqual(len(self.worker.motions), 3)
                    await session.close()

    async def _strands(self, provider):
        fixture = ModelFixture(tool_prefix='', responses_functions=True)
        fixture.sequence = ('observe', 'execute_action', 'verify_task', 'finish')
        config = AgentConfig(harness='strands', harness_mode='autonomous', provider=provider,
            model='fixture-robot-model', base_url=fixture.base+'/v1', api_key='fixture-secret', timeout_s=30)
        session = RobotToolSession(self.owner, config, self.log, self.worker.snapshot)
        events = []
        try:
            async with robot_endpoint(session) as (url, token):
                await asyncio.wait_for(run_native_session(config, 'Use robot tools to move once and verify.', url, token, events.append), 60)
            self.assertEqual(len(self.worker.motions), 1, self.log.path.read_text(encoding='utf-8')[-6000:])
            self.assertEqual(self.owner.state['status'], 'unverified')
            calls = [e for e in events if e['type']=='model_output']
            self.assertEqual(len(calls), len(fixture.requests))
            self.assertTrue(all(e['inference_s'] >= 0 for e in calls))
            self.assertTrue(all(e['usage']['output_tokens'] == 7 for e in calls), calls)
            self.assertNotIn('fixture-secret', json.dumps(events))
            self.assertNotIn('object_secret_xyz', json.dumps(fixture.requests))
        finally:
            fixture.close()

    async def test_strands_chat_completions(self): await self._strands('compatible')
    async def test_strands_responses(self): await self._strands('openai')
    async def test_strands_messages(self): await self._strands('anthropic')

    @unittest.skipUnless(os.getenv('EMBODIWORKS_ROBOT_HARNESS_NATIVE_TESTS') == '1', 'opt-in official Codex planner')
    async def test_uni_official_codex_planner(self):
        fixture = ModelFixture(uni_jobs=True)
        fixture.sequence = ('view_env_state', 'move', 'finish')
        config = AgentConfig(harness='uni_robot_agent', harness_mode='autonomous', provider='openai',
            model='gpt-6-astra', base_url=fixture.base+'/v1', api_key='fixture-secret', timeout_s=30)
        session = RobotToolSession(self.owner, config, self.log, self.worker.snapshot)
        events = []
        try:
            async with robot_endpoint(session) as (url, token):
                await asyncio.wait_for(run_native_session(config, 'Move up once, wait, verify and finish.', url, token, events.append), 90)
            self.assertEqual(len(self.worker.motions), 1, events)
            self.assertEqual(self.owner.state['status'], 'unverified')
            self.assertFalse(fixture.errors, fixture.errors)
            self.assertTrue(any(e['type']=='tool_queue' for e in events))
            self.assertTrue(any(e['type']=='model_output' for e in events))
        finally: fixture.close()


@unittest.skipUnless(OPTIONAL_RUNTIME and os.getenv('EMBODIWORKS_ROBOT_HARNESS_NATIVE_TESTS') == '1',
                     'opt-in real MuJoCo physics with official robot harness runtimes')
class NativeRuntimeTests(RuntimeTests):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        from tests.worker_health import isolate_worker_health
        isolate_worker_health()
        from server.app import Worker as RealWorker
        self.worker = RealWorker()
        self.worker.thread.start()
        if not await asyncio.to_thread(self.worker.ready.wait, 45) or self.worker.failure:
            self.worker.shutdown.set()
            raise AssertionError(self.worker.failure or 'MuJoCo startup timed out')
        await self.worker.execute({'action':'load','model':'panda','scene_id':'tabletop','seed':42,'task_id':'lift_red'})
        await self.worker.execute({'action':'settle'})
        await self.worker.execute({'action':'pause','value':True})
        original = self.worker.execute
        self.worker.motions = []
        async def execute(command):
            if command['action'] == 'move_tcp': self.worker.motions.append(deepcopy(command))
            return await original(command)
        self.worker.execute = execute
        self.owner.worker = self.worker
        self.initial_z = self.worker.snapshot['tcp_pose']['position_m'][2]

    async def asyncTearDown(self):
        try:
            if self.worker.motions:
                self.assertGreater(self.worker.snapshot['tcp_pose']['position_m'][2], self.initial_z+.005)
                self.assertGreater(self.log.artifacts['observation_count'], 0)
                self.assertNotEqual(self.owner.state['status'], 'verified')
        finally:
            await super().asyncTearDown()
            self.worker.shutdown.set()
            await asyncio.to_thread(self.worker.thread.join, 10)
            self.assertFalse(self.worker.thread.is_alive())
