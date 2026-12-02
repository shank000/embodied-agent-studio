"""Autonomous robot tool boundaries, using actual logs and fake physical I/O."""
import asyncio
import base64
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from PIL import Image

from server.autonomy_tools import RobotToolSession
from server import policy as policy_module
from server.harnesspai_primitives import HarnessTool
from server.policy import PolicyConfig
from server.runlog import CURRENT_LOG, RunLog


def pose(**changes):
    return {'status': 'move', 'frame': 'world', 'position_m': [.4, 0., .3],
            'quaternion_wxyz': [1., 0., 0., 0.], 'gripper_open': 1.,
            'duration_s': .5, 'explanation': 'Move above the target.', **changes}


class Worker:
    def __init__(self, mode='tcp_pose'):
        image = io.BytesIO()
        Image.new('RGB', (8, 8)).save(image, format='JPEG')
        self.image = base64.b64encode(image.getvalue()).decode()
        self.lock = threading.RLock()
        self.commands = []
        self.motion_status = 'complete'
        self.snapshot = {'ready': True, 'generation': 3, 'time': 0., 'seed': 42,
            'model_id': 'panda', 'scene_id': 'tabletop', 'task': {'status': 'idle'},
            'tcp_pose': pose(), 'backend': {'engine_id': 'mujoco', 'action_mode': mode,
                                         'camera_names': ['front', 'side', 'wrist']},
            'evaluation': {'source': 'mujoco_privileged_state', 'success': False,
                           'values': {'object_secret_xyz': [1., 2., 3.]}}}

    async def execute(self, command):
        self.commands.append(deepcopy(command))
        name = command['action']
        if name == 'observe':
            return {'generation': self.snapshot['generation'], 'time': self.snapshot['time'],
                    'robot': self.snapshot['model_id'], 'backend': deepcopy(self.snapshot['backend']),
                    'tcp': deepcopy(self.snapshot['tcp_pose']),
                    'cameras': [{'name': name, 'image_base64': self.image}
                                for name in self.snapshot['backend']['camera_names']],
                    'evaluation': deepcopy(self.snapshot['evaluation'])}
        if name in ('move_tcp', 'policy_chunk', 'native_action', 'environment_action'):
            self.snapshot['time'] += .5
            self.snapshot['task'] = {'status': self.motion_status, 'message': 'Controller feedback.'}
            if name == 'move_tcp': self.snapshot['tcp_pose'] = deepcopy(command['pose'])
            return {'controller': 'fake-physical-controller'}
        if name == 'verify_task': return deepcopy(self.snapshot['evaluation'])
        if name == 'stop': self.snapshot['task']['status'] = 'stopped'
        return {'ok': True}

    @property
    def motions(self):
        return [command for command in self.commands
                if command['action'] in ('move_tcp', 'policy_chunk', 'native_action', 'environment_action')]


def value(result):
    return json.loads(result['content'][0]['text'])


class RobotToolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.sessions = []

    async def asyncTearDown(self):
        for session in self.sessions:
            await session.close()
            session.log.finish({'status': session.owner.state['status']})
        self.directory.cleanup()

    def session(self, *, tools=(), policy=None, limit=None, mode='tcp_pose'):
        worker = Worker(mode)
        owner = SimpleNamespace(worker=worker, _accepting=True, observation_id=0,
            state={'active': True, 'status': 'thinking', 'history': [], 'max_rounds': limit,
                   'max_sim_time_s': 30., 'max_environment_steps': 30, 'evaluator_stop': True})
        config = SimpleNamespace(autonomy_tools=list(tools), max_rounds=limit)
        log = RunLog('agent', {}, directory=Path(self.directory.name))
        session = RobotToolSession(owner, config, log, worker.snapshot, policy)
        self.sessions.append(session)
        return session

    async def observe(self, session):
        result = await session.call('observe', {})
        self.assertFalse(result.get('isError'), result)
        return value(result)['observation']['observation_id']

    def events(self, session):
        return [json.loads(line) for line in session.log.path.read_text(encoding='utf-8').splitlines()]

    async def test_observe_execute_and_stale_observation_rejection(self):
        session = self.session()
        first = await self.observe(session)
        executed = await session.call('execute_action', {'observation_id': first, 'action': pose()})
        self.assertFalse(executed.get('isError'), executed)
        second = value(executed)['observation']['observation_id']
        self.assertGreater(second, first)
        stale = await session.call('execute_action', {'observation_id': first, 'action': pose()})
        self.assertTrue(stale['isError'])
        session.worker.snapshot['time'] += .1
        changed = await session.call('execute_action', {'observation_id': second, 'action': pose()})
        self.assertTrue(changed['isError'])
        self.assertEqual(len(session.worker.motions), 1)
        self.assertFalse(session.finished.is_set())
        self.assertEqual(len([event for event in self.events(session) if event['event'] == 'round_end']), 4)
        self.assertGreater(session.tool_time_s, 0)
        self.assertIsNone(CURRENT_LOG.get())

    async def test_action_round_reuses_post_action_observation_without_extra_pause(self):
        session = self.session()
        observation_id = await self.observe(session)
        before = len(session.worker.commands)
        result = await session.call('execute_action', {
            'observation_id': observation_id, 'action': pose()})
        self.assertFalse(result.get('isError'), result)
        commands = session.worker.commands[before:]
        self.assertEqual([item['action'] for item in commands],
                         ['move_tcp', 'pause', 'observe'])
        returned = value(result)['observation']
        after = next(event for event in reversed(self.events(session))
                     if event['event'] == 'observation_after')['data']['observation']
        self.assertEqual(after['time'], returned['time'])
        self.assertEqual(after['generation'], returned['generation'])

    async def test_uni_requests_calibration_only_for_native_robodojo(self):
        session = self.session()
        session.config.harness = 'uni_robot_agent'
        session.initial_state['backend']['engine_id'] = 'robodojo'
        result = await session.call('observe', {'calibrated': True})
        self.assertFalse(result.get('isError'))
        observe = [c for c in session.worker.commands if c['action'] == 'observe']
        self.assertTrue(any(c.get('calibrated') is True for c in observe))
        self.assertNotIn('success', value(result)['session'])
        session._end('succeeded', 'Privileged evaluator verdict')
        ended = value(await session.call('observe', {}))
        self.assertEqual(ended['session']['status'], 'ended')
        self.assertNotIn('Privileged evaluator', json.dumps(ended))
        self.assertNotIn('success', ended['session'])

    async def test_uni_controller_failure_returns_to_planner_without_hidden_model_call(self):
        session = self.session()
        session.config.harness = 'uni_robot_agent'
        observation_id = await self.observe(session)
        session.worker.motion_status = 'failed'
        with patch('server.autonomy_tools.recover_execution', new=AsyncMock()) as recovery:
            result = await session.call('execute_action', {'observation_id': observation_id, 'action': pose()})
        recovery.assert_not_awaited()
        self.assertTrue(result.get('isError'))
        self.assertGreater(value(result)['observation']['observation_id'], observation_id)

    async def test_stale_observation_returns_fresh_recovery_observation(self):
        session = self.session()
        first = await self.observe(session)
        executed = await session.call('execute_action', {'observation_id': first, 'action': pose()})
        second = value(executed)['observation']['observation_id']
        stale = await session.call('execute_action', {'observation_id': first, 'action': pose()})
        self.assertTrue(stale['isError'])
        recovered = value(stale)['observation']
        self.assertGreater(recovered['observation_id'], second)
        retry = await session.call('execute_action', {
            'observation_id': recovered['observation_id'], 'action': pose()})
        self.assertFalse(retry.get('isError'), retry)
        recovered_event = next(event for event in self.events(session)
                               if event['event'] == 'observation_recovery')
        self.assertEqual(recovered_event['data']['observation_id'], recovered['observation_id'])

    async def test_internal_policy_chunk_is_not_exposed_and_returns_new_observation(self):
        session = self.session()
        observation_id = await self.observe(session)
        self.assertNotIn('policy_chunk', [tool['name'] for tool in session.tools()])
        result = await session.call('policy_chunk', {
            'generation': 3, 'robot_id': 'arm1',
            'joint_names': ['left/joint1', 'left/joint2', 'left/joint3',
                            'left/joint4', 'left/joint5', 'left/joint6', 'left/gripper'],
            'actions': [[0., .1, -.1, 0., 0., 0., 1.]]})
        self.assertFalse(result.get('isError'), result)
        self.assertEqual(session.worker.motions[0]['action'], 'policy_chunk')
        self.assertEqual(value(result)['observation']['observation_id'], observation_id + 1)

    async def test_execution_failure_diagnosis_error_still_returns_fresh_observation(self):
        session = self.session()
        observation_id = await self.observe(session)
        session.worker.motion_status = 'failed'
        with patch('server.autonomy_tools.recover_execution',
                   new=AsyncMock(side_effect=RuntimeError('diagnosis service unavailable'))):
            failed = await session.call('execute_action', {
                'observation_id': observation_id, 'action': pose()})
        self.assertTrue(failed['isError'])
        payload = value(failed)
        self.assertIn('diagnosis service unavailable', payload['result']['message'])
        recovered = payload['observation']
        self.assertGreater(recovered['observation_id'], observation_id)
        session.worker.motion_status = 'complete'
        retry = await session.call('execute_action', {
            'observation_id': recovered['observation_id'], 'action': pose()})
        self.assertFalse(retry.get('isError'), retry)

    async def test_public_observations_and_completion_do_not_leak_evaluator_state(self):
        session = self.session()
        observed = await session.call('observe', {})
        text = observed['content'][0]['text']
        self.assertNotIn('object_secret_xyz', text)
        self.assertNotIn('evaluation', text)
        self.assertEqual(sum(block['type'] == 'image' for block in observed['content']), 3)
        rejected = await session.call('verify_task', {'observation_id': value(observed)['observation']['observation_id']})
        self.assertFalse(value(rejected)['result']['accepted'])
        self.assertFalse(session.finished.is_set())
        self.assertNotIn('object_secret_xyz', json.dumps(rejected))
        self.assertIn('object_secret_xyz', session.log.path.read_text(encoding='utf-8'))
        ended = await session.call('finish', {'observation_id': value(rejected)['observation']['observation_id']})
        self.assertFalse(value(ended)['session']['success'])
        self.assertEqual(session.owner.state['status'], 'unverified')
        self.assertTrue(session.finished.is_set())

    async def test_unverified_done_can_replan_and_environment_success_ends_session(self):
        session = self.session()
        observation_id = await self.observe(session)
        rejected = await session.call('execute_action', {'observation_id': observation_id, 'action': pose(status='done')})
        self.assertFalse(value(rejected)['result']['accepted'])
        self.assertFalse(session.finished.is_set())
        session.worker.snapshot['evaluation']['success'] = True
        terminal = await session.call('observe', {})
        self.assertTrue(value(terminal)['session']['success'])
        self.assertEqual(session.owner.state['status'], 'verified')
        self.assertTrue(session.finished.is_set())
        self.assertEqual(session.worker.motions, [])

    async def test_interaction_limit_counts_observation_and_plan(self):
        session = self.session(limit=2)
        await self.observe(session)
        result = await session.call('update_plan', {'steps': ['Reach', 'Grasp'], 'current_step': 0})
        self.assertEqual(value(result)['session']['status'], 'limit')
        self.assertTrue(session.finished.is_set())
        self.assertEqual(session.owner.state['round'], 2)
        blocked = await session.call('observe', {})
        self.assertTrue(blocked['isError'])
        self.assertEqual(session.owner.state['round'], 2)
        final = self.events(session)[-1]
        self.assertEqual(final['event'], 'tool_result')

    async def test_configured_tool_and_policy_use_same_log_with_secrets_kept_server_side(self):
        tool = HarnessTool(name='vision', model='vision-model', description='Find the target.',
                           endpoint='http://127.0.0.1:18000/vision', api_key='vision-secret-key')
        policy = PolicyConfig(kind='vla', model='action-model', endpoint='http://127.0.0.1:18000/policy', api_key='policy-secret-key')
        session = self.session(tools=[tool], policy=policy)
        tool.api_key = 'changed-after-snapshot'
        observation_id = await self.observe(session)
        requests = []

        def handle(request):
            body = json.loads(request.content)
            requests.append((request, body))
            self.assertEqual(body['observation']['observation_id'], observation_id)
            self.assertNotIn('evaluation', body['observation'])
            if request.url.path == '/vision':
                self.assertEqual(request.headers['authorization'], 'Bearer vision-secret-key')
                return httpx.Response(200, json={'protocol': 'embodied-tool-v1', 'result': {'label': 'cube'},
                    'usage': {'input_tokens': 20, 'output_tokens': 5}})
            self.assertEqual(request.headers['authorization'], 'Bearer policy-secret-key')
            return httpx.Response(200, json={'protocol': 'embodied-policy-v1', 'action_type': 'tcp_pose',
                    'pose': pose(), 'usage': {'input_tokens': 30, 'output_tokens': 7}})

        client = httpx.AsyncClient
        with patch('httpx.AsyncClient', side_effect=lambda **kwargs: client(transport=httpx.MockTransport(handle), **kwargs)):
            result = await session.call('call_tool', {'name': 'vision', 'observation_id': observation_id, 'instruction': 'Locate the cube.'})
            self.assertFalse(result.get('isError'), result)
            self.assertEqual(value(result)['result']['result']['label'], 'cube')
            self.assertEqual(session.worker.motions, [])
            result = await session.call('run_policy', {'observation_id': observation_id, 'instruction': 'Reach the cube.'})
            self.assertFalse(result.get('isError'), result)
        self.assertEqual(len(session.worker.motions), 1)
        self.assertEqual(len(requests), 2)
        self.assertTrue(requests[1][1]['reset'])
        records = self.events(session)
        calls = [event['data'] for event in records if event['event'] == 'inference']
        self.assertEqual(len(calls), 2)
        self.assertEqual({item['round'] for item in calls}, {2, 3})
        for key in ('vision-secret-key', 'policy-secret-key'):
            self.assertNotIn(key, json.dumps(session.tools()))
            self.assertNotIn(key, session.log.path.read_text(encoding='utf-8'))
        self.assertIsNone(CURRENT_LOG.get())

    async def test_cancel_discards_late_policy_response_and_queued_actions(self):
        policy = PolicyConfig(kind='vla', endpoint='http://127.0.0.1:18000/policy')
        session = self.session(policy=policy)
        observation_id = await self.observe(session)
        started = asyncio.Event()

        async def delayed_policy(*args):
            started.set()
            try: await asyncio.Event().wait()
            except asyncio.CancelledError: pass  # An external transport can finish during cancellation.
            return {'protocol': 'embodied-policy-v1', 'action_type': 'tcp_pose', 'pose': pose()}

        with patch('server.autonomy_tools.predict_policy', side_effect=delayed_policy):
            inference = asyncio.create_task(session.call('run_policy', {'observation_id': observation_id, 'instruction': 'Reach.'}))
            await started.wait()
            queued = asyncio.create_task(session.call('execute_action', {'observation_id': observation_id, 'action': pose()}))
            await asyncio.sleep(0)
            await session.close()
        self.assertTrue(inference.cancelled())
        self.assertTrue(queued.cancelled())
        self.assertEqual(session.worker.motions, [])
        self.assertIn('stop', [command['action'] for command in session.worker.commands])
        self.assertTrue(session.finished.is_set())

    async def test_cancel_running_motion_stops_physics(self):
        session = self.session()
        observation_id = await self.observe(session)
        session.worker.motion_status = 'running'
        action = asyncio.create_task(session.call('execute_action', {'observation_id': observation_id, 'action': pose()}))
        while not session.worker.motions: await asyncio.sleep(0)
        await session.close()
        self.assertTrue(action.cancelled())
        self.assertEqual(session.worker.snapshot['task']['status'], 'stopped')
        with self.assertRaises(asyncio.CancelledError): await session.call('observe', {})

    async def test_invalid_unknown_and_failed_actions_are_recoverable(self):
        session = self.session()
        observation_id = await self.observe(session)
        unknown = await session.call('call_tool', {'name': 'absent', 'observation_id': observation_id, 'instruction': 'Read.'})
        self.assertTrue(unknown['isError'])
        invalid = await session.call('execute_action', {'observation_id': observation_id, 'action': pose(position_m=[float('nan'), 0., 0.])})
        self.assertTrue(invalid['isError'])
        self.assertEqual(session.worker.motions, [])
        session.worker.motion_status = 'failed'
        failed = await session.call('execute_action', {'observation_id': observation_id, 'action': pose()})
        self.assertTrue(failed['isError'])
        payload = value(failed)
        self.assertIn('Controller feedback', payload['result']['message'])
        self.assertGreater(payload['observation']['observation_id'], observation_id)
        self.assertFalse(session.finished.is_set())
        await self.observe(session)

    async def test_native_action_schema_and_environment_failure(self):
        session = self.session(mode='native')
        schema = next(tool['inputSchema'] for tool in session.tools() if tool['name'] == 'execute_action')
        self.assertIn('steps', schema['properties']['action']['properties'])
        observation_id = await self.observe(session)
        result = await session.call('execute_action', {'observation_id': observation_id,
            'action': {'status': 'move', 'action': [0., .2, 0.], 'steps': 1, 'explanation': 'Small motion.'}})
        self.assertFalse(result.get('isError'), result)
        self.assertEqual(session.worker.motions[0]['action'], 'native_action')
        session.worker.snapshot['ready'] = False
        session.worker.snapshot['error'] = 'Native environment process disconnected.'
        failed = await session.call('observe', {})
        self.assertTrue(failed['isError'])
        self.assertTrue(session.finished.is_set())
        self.assertEqual(session.owner.state['status'], 'error')
        self.assertIn('disconnected', value(failed)['result'])

    async def test_native_policy_chunk_uses_configured_action_names(self):
        policy = PolicyConfig(kind='vla', endpoint='http://127.0.0.1:18000/policy')
        session = self.session(mode='native', policy=policy)
        observation_id = await self.observe(session)
        output = {'protocol': 'embodied-policy-v1', 'action_type': 'native',
                  'action_names': ['joint0', 'joint1'], 'actions': [[.1, .2], [.15, .2]], 'dt_s': .05}
        with patch('server.autonomy_tools.predict_policy', new=AsyncMock(return_value=output)):
            result = await session.call('run_policy', {'observation_id': observation_id, 'instruction': 'Reach.'})
        self.assertFalse(result.get('isError'), result)
        command = session.worker.motions[0]
        self.assertEqual(command['action'], 'policy_chunk')
        self.assertEqual(command['action_space'], 'native')
        self.assertEqual(command['action_names'], output['action_names'])
        self.assertEqual(command['generation'], 3)

    async def test_failed_local_policy_warmup_still_releases_owned_process(self):
        session = self.session(policy=PolicyConfig())
        session.worker.snapshot['model_id'] = 'so101'
        observation_id = await self.observe(session)
        started_process = object()

        async def failed_warmup(*args):
            policy_module._local_process = started_process
            raise RuntimeError('Weights could not be loaded.')

        release = AsyncMock(return_value=True)
        with patch.object(policy_module, '_local_process', None), \
             patch.object(policy_module, 'warmup_policy', side_effect=failed_warmup), \
             patch.object(policy_module, 'release_local_service', new=release):
            result = await session.call('run_policy', {'observation_id': observation_id, 'instruction': 'Reach.'})
            self.assertTrue(result['isError'])
            self.assertIn('Weights could not be loaded', value(result)['result'])
            await session.close()
            release.assert_awaited_once()
        self.assertEqual(session.worker.motions, [])

    async def test_policy_chunk_budget_stops_policy_calls_without_stopping_direct_actions(self):
        policy = PolicyConfig(kind='vla', endpoint='http://127.0.0.1:18000/policy', max_chunks=1)
        session = self.session(policy=policy)
        observation_id = await self.observe(session)
        predictor = AsyncMock(return_value={'protocol': 'embodied-policy-v1', 'action_type': 'tcp_pose', 'pose': pose()})
        with patch('server.autonomy_tools.predict_policy', new=predictor):
            first = await session.call('run_policy', {'observation_id': observation_id, 'instruction': 'Reach.'})
            self.assertFalse(first.get('isError'), first)
            latest = value(first)['observation']['observation_id']
            limited = await session.call('run_policy', {'observation_id': latest, 'instruction': 'Grasp.'})
            self.assertTrue(limited['isError'])
            self.assertIn('策略调用上限 1', value(limited)['result'])
            predictor.assert_awaited_once()
        self.assertFalse(session.finished.is_set())
        direct = await session.call('execute_action', {'observation_id': latest, 'action': pose()})
        self.assertFalse(direct.get('isError'), direct)
        self.assertEqual(len(session.worker.motions), 2)

    async def test_tool_annotations_distinguish_simulation_actions_and_external_services(self):
        tool = HarnessTool(name='vision', model='vision', description='Read camera images.',
                           endpoint='http://127.0.0.1:18000/vision')
        session = self.session(tools=[tool], policy=PolicyConfig(kind='vla'))
        definitions = {tool['name']: tool for tool in session.tools()}
        for name, definition in definitions.items():
            hints = definition['annotations']
            self.assertEqual(hints['readOnlyHint'], name in ('observe', 'verify_task'))
            self.assertEqual(hints['openWorldHint'], name in ('call_tool', 'run_policy'))
            self.assertFalse(hints['destructiveHint'])


if __name__ == '__main__': unittest.main()
