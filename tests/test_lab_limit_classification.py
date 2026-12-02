import tempfile
from types import SimpleNamespace
import unittest

from server.lab_evaluation import NativeExecutor, WallClockLimitReached, WallClockBudget, freeze_plan
from unittest.mock import patch
from server.lab_jobs import LabJobs
from server.lab_store import Store
from tests.test_lab_jobs import CAT, METHOD, SPEC


class LimitClassificationTests(unittest.IsolatedAsyncioTestCase):
    async def test_expired_budget_never_schedules_a_new_operation(self):
        calls=[]
        async def operation(): calls.append('must not execute')
        def expired(): raise WallClockLimitReached(1)
        executor=NativeExecutor(lambda:None,{})
        coroutine=operation()
        with self.assertRaises(WallClockLimitReached):
            await executor._within_budget(coroutine,SimpleNamespace(remaining=expired))
        self.assertEqual(calls,[]);self.assertIsNone(coroutine.cr_frame)

    def test_previous_loading_wait_does_not_extend_the_new_task_budget(self):
        clock=[100.];wait=[90.]
        tracker=SimpleNamespace(waiting_seconds=lambda:wait[0])
        with patch('server.lab_evaluation.time.monotonic',lambda:clock[0]):
            budget=WallClockBudget(10,lambda:tracker)
            clock[0]+=5
            self.assertEqual(budget.remaining(),5)
            wait[0]+=3;clock[0]+=3
            self.assertEqual(budget.remaining(),5)
            clock[0]+=6
            with self.assertRaises(WallClockLimitReached):budget.remaining()

    async def test_wall_clock_limit_is_terminal_incomplete_not_failed(self):
        class Executor:
            async def run(self, plan, item, update):
                raise WallClockLimitReached(1)

            async def close(self):
                pass

        with tempfile.TemporaryDirectory() as directory:
            jobs = LabJobs(Store(directory))
            created = jobs.benchmark(
                freeze_plan(SPEC | {'tasks': ['s/t0'], 'seeds': [1]}, CAT, METHOD),
                Executor,
                lambda _: METHOD,
            )
            await jobs.task
            row = jobs.store.get('jobs', created['id'])
            item = row['attempts'][0]
            self.assertEqual(item['status'], 'timed_out')
            self.assertEqual(item['limit_reached'], 'max_wall_time')
            self.assertEqual(item['limit_s'], 1)
            self.assertIsNone(item['success'])
            self.assertEqual(row['aggregate']['statuses'], {'timed_out': 1})
            self.assertEqual(row['aggregate']['unfinished'], 0)
            self.assertIsNone(row['aggregate']['final_success_rate'])

    async def test_plain_timeout_keeps_its_real_failure(self):
        class Executor:
            async def run(self, plan, item, update):
                raise TimeoutError('模型服务请求超时')

            async def close(self):
                pass

        with tempfile.TemporaryDirectory() as directory:
            jobs = LabJobs(Store(directory))
            created = jobs.benchmark(
                freeze_plan(SPEC | {'tasks': ['s/t0'], 'seeds': [1]}, CAT, METHOD),
                Executor,
                lambda _: METHOD,
            )
            await jobs.task
            item = jobs.store.get('jobs', created['id'])['attempts'][0]
            self.assertEqual(item['status'], 'failed')
            self.assertEqual(item['error'], '模型服务请求超时')
            self.assertNotIn('limit_reached', item)

    async def test_executor_only_relabels_timeout_after_the_frozen_budget_expires(self):
        async def inner_timeout():
            raise TimeoutError('内部请求超时')

        budget = SimpleNamespace(seconds=60, remaining=lambda: 10)
        executor = NativeExecutor(lambda: None, {})
        with self.assertRaises(TimeoutError) as plain:
            await executor._within_budget(inner_timeout(), budget)
        self.assertNotIsInstance(plain.exception, WallClockLimitReached)

        calls = iter([10, WallClockLimitReached(60)])
        def remaining():
            value = next(calls)
            if isinstance(value, Exception):
                raise value
            return value
        budget = SimpleNamespace(seconds=60, remaining=remaining)
        with self.assertRaises(WallClockLimitReached):
            await executor._within_budget(inner_timeout(), budget)


if __name__ == '__main__':
    unittest.main()
