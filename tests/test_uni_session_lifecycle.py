"""Episode continuation must preserve jobs, history, cancellation and budgets."""
import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from server.autonomy_cli import _run_turns, _SessionEvents
from server.autonomy_mcp import robot_endpoint
from server.uni_session_lifecycle import UniSessionLifecycle


class Session:
    def __init__(self):
        self.state = {'schema': 'uni-session-lifecycle-v1', 'active': True,
                      'finish_submitted': False, 'jobs': []}
        self.closed = False

    def tools(self):
        return []

    def turn_status(self):
        return self.state

    async def close(self):
        self.closed = True


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_drains_running_and_queued_jobs_without_acknowledging_or_replaying(self):
        session, events = Session(), []
        session.state['jobs'] = [{'job_id': 'a', 'tool_name': 'move', 'status': 'running'},
                                 {'job_id': 'b', 'tool_name': 'move', 'status': 'queued'}]
        async with robot_endpoint(session) as (url, token):
            guard = UniSessionLifecycle(url, token, events.append)
            task = asyncio.create_task(guard.after_turn({}))
            await asyncio.sleep(.3)
            self.assertFalse(task.done())
            session.state['jobs'][0]['status'] = 'completed'
            await asyncio.sleep(.3)
            self.assertFalse(task.done())
            session.state['jobs'][1]['status'] = 'completed'
            prompt = await asyncio.wait_for(task, 2)
            self.assertIn('remaining original budget', prompt)
            self.assertIn('do not submit those actions again', prompt)
            self.assertIn('"tool_name": "move"', prompt)
            self.assertEqual(len(session.state['jobs']), 2)
            self.assertFalse(session.closed)
            self.assertEqual([e['phase'] for e in events], ['waiting_for_actions', 'resuming_planner'])
        self.assertTrue(session.closed)

    async def test_explicit_finish_ends_but_empty_turns_are_bounded(self):
        session = Session()
        async with robot_endpoint(session) as (url, token):
            guard = UniSessionLifecycle(url, token, lambda _: None, max_continuations=2)
            self.assertIsNotNone(await guard.after_turn({}))
            self.assertIsNotNone(await guard.after_turn({}))
            with self.assertRaisesRegex(RuntimeError, '连续提前结束'):
                await guard.after_turn({})
            session.state['finish_submitted'] = True
            self.assertIsNone(await guard.after_turn({}))

    async def test_stop_and_outer_deadline_interrupt_wait_without_touching_job(self):
        session = Session()
        session.state['jobs'] = [{'job_id': 'a', 'status': 'running'}]
        async with robot_endpoint(session) as (url, token):
            guard = UniSessionLifecycle(url, token, lambda _: None)
            task = asyncio.create_task(guard.after_turn({}))
            await asyncio.sleep(.1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(guard.after_turn({}), .1)
            self.assertEqual(guard.continuations, 0)
            self.assertEqual(session.state['jobs'][0]['status'], 'running')

    async def test_status_is_authenticated_get_only_and_incompatible_runtime_fails_closed(self):
        session = Session()
        async with robot_endpoint(session) as (url, token):
            guard = UniSessionLifecycle(url, token, lambda _: None)
            async with httpx.AsyncClient(trust_env=False) as client:
                self.assertEqual((await client.get(guard.url)).status_code, 401)
                self.assertEqual((await client.post(guard.url,
                    headers={'Authorization': 'Bearer ' + token})).status_code, 405)
            session.state['schema'] = 'old'
            with self.assertRaisesRegex(RuntimeError, '缺少会话衔接协议'):
                await guard.after_turn({})

    async def test_same_id_used_for_resume_and_one_final_event(self):
        for kind in ('codex_cli', 'claude_code'):
            events, calls = [], []
            session_id = '11111111-2222-4333-8444-555555555555'
            collector = _SessionEvents(kind, SimpleNamespace(model='fixture', harness='uni_robot_agent'), events.append, ())
            async def run(args, env, folder, request, event):
                calls.append((args, request))
                event.remember_session(session_id)
                return {'status': 'completed'}
            guard = AsyncMock(side_effect=['Continue same task.', None])
            args = ['codex', 'exec', '--sandbox', 'read-only', '-'] if kind == 'codex_cli' else ['claude', '--bare']
            with patch('server.autonomy_cli._run', run):
                await _run_turns(args, {}, '/tmp', 'original', collector, on_turn_end=guard)
            self.assertEqual(len(calls), 2)
            self.assertIn(session_id, calls[1][0])
            self.assertIn('Continue same task.', calls[1][1])
            self.assertEqual(len([e for e in events if e['type'] == 'session_end']), 1)
            self.assertEqual(events[-1]['continued_turns'], 1)

    async def test_missing_or_changed_history_never_restarts_fresh(self):
        for missing in (True, False):
            count = 0
            events = _SessionEvents('codex_cli', SimpleNamespace(model='fixture', harness='uni_robot_agent'), lambda _: None, ())
            async def run(args, env, folder, request, event):
                nonlocal count
                count += 1
                if not missing:
                    event.remember_session('11111111-2222-4333-8444-' + ('555555555555' if count == 1 else '666666666666'))
                return {}
            with patch('server.autonomy_cli._run', run), self.assertRaisesRegex(RuntimeError, '会话标识'):
                await _run_turns(['codex', 'exec', '-'], {}, '/tmp', 'task', events,
                                on_turn_end=AsyncMock(return_value='continue'))
            self.assertEqual(count, 1 if missing else 2)

    async def test_failed_cli_is_not_resumed(self):
        events = _SessionEvents('codex_cli', SimpleNamespace(model='fixture', harness='uni_robot_agent'), lambda _: None, ())
        guard = AsyncMock()
        with patch('server.autonomy_cli._run', AsyncMock(side_effect=RuntimeError('provider error'))):
            with self.assertRaisesRegex(RuntimeError, 'provider error'):
                await _run_turns(['codex', 'exec', '-'], {}, '/tmp', 'task', events, on_turn_end=guard)
        guard.assert_not_called()
