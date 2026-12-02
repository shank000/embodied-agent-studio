"""Exercise the installed official async scheduler, not a shape-mirroring mock."""
import threading
from types import SimpleNamespace
import unittest

try:
    from uni_robot_agent.execution import ParallelToolExecutor
    from uni_robot_agent.execution.scheduler import ToolExecutionPolicy
    from uni_robot_agent.tools.toolkit import Toolkit, ToolDef, ToolOutput
except ModuleNotFoundError:
    ParallelToolExecutor = None

from server.robot_harness_worker import UniBridge


@unittest.skipIf(ParallelToolExecutor is None, 'run with installed Uni harness Python')
class ExecutorLifecycleTests(unittest.TestCase):
    def test_poll_preserves_queued_jobs_and_terminal_outputs_and_omits_evaluator(self):
        released = threading.Event()
        started = threading.Event()
        calls = []
        def move():
            calls.append('move')
            started.set()
            released.wait(5)
            return ToolOutput(extra={'result': 'physical-feedback'})
        toolkit = Toolkit()
        toolkit.register_tools([ToolDef('move', {'name': 'move', 'description': 'fixture',
            'input_schema': {'type': 'object', 'properties': {}}}, move, provider_id='fixture')])
        executor = ParallelToolExecutor(toolkit, policies={'move': ToolExecutionPolicy(
            resource_key='episode', concurrency='exclusive', return_mode='background', mutates_world=True)})
        bridge = UniBridge(None, [], None)
        bridge.domain = SimpleNamespace(_outcome=None, privileged_score=.95)
        bridge.executor = executor
        first = executor.call('move', {})
        second = executor.call('move', {})
        try:
            self.assertTrue(started.wait(5))
            state = bridge.turn_status()
            self.assertEqual(len(state['jobs']), 2)
            self.assertEqual({j['status'] for j in state['jobs']}, {'queued', 'running'})
            self.assertTrue(all(set(j) == {'job_id', 'tool_name', 'status'} for j in state['jobs']))
            released.set()
            self.assertEqual(executor.job_result(first.job_id, timeout=5).output.extra['result'], 'physical-feedback')
            self.assertEqual(executor.job_result(second.job_id, timeout=5).output.extra['result'], 'physical-feedback')
            self.assertTrue(all(j['status'] == 'succeeded' for j in bridge.turn_status()['jobs']))
            self.assertEqual(executor.job_result(first.job_id, timeout=0).output.extra['result'], 'physical-feedback')
            self.assertEqual(calls, ['move', 'move'])
            bridge.domain._outcome = {'success': False, 'privileged_metric': .9}
            self.assertTrue(bridge.turn_status()['finish_submitted'])
            self.assertNotIn('success', str(bridge.turn_status()))
            self.assertNotIn('privileged', str(bridge.turn_status()))
        finally:
            released.set()
            executor.close()
