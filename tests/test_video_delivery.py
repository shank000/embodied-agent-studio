"""Delivery tests use strict fake workers that cannot render or step physics."""
import asyncio
import unittest
from types import SimpleNamespace
from server.video_delivery import PART_PREFIX, delivery_limits, stream_frames


class Clock:
    def __init__(self):
        self.now = 0.0
        self.waits = []
        self.after_sleep = None

    def __call__(self):
        return self.now

    async def sleep(self, delay):
        self.waits.append(delay)
        self.now += delay
        if self.after_sleep:
            self.after_sleep()
        await asyncio.sleep(0)


class Lock:
    def __init__(self):
        self.reads = 0
        self.held = False

    def __enter__(self):
        self.reads += 1
        self.held = True

    def __exit__(self, *args):
        self.held = False


class Connection:
    disconnected = False

    async def is_disconnected(self):
        return self.disconnected


class LimitsTests(unittest.TestCase):
    def test_defaults_invalid_and_nonfinite(self):
        self.assertEqual(delivery_limits({}), (30, None))
        for value in ['', 'oops', 'nan', 'inf', '-inf', None, [], '1e9999']:
            self.assertEqual(delivery_limits({'fps': value, 'max_kbps': value}), (30, None))

    def test_clamps_low_high_and_accepts_fractional(self):
        self.assertEqual(delivery_limits({'fps': -100, 'max_kbps': 0}), (1, 128))
        self.assertEqual(delivery_limits({'fps': '1000', 'max_kbps': 1e100}), (30, 8192))
        self.assertEqual(delivery_limits({'fps': '2.5', 'max_kbps': '512'}), (2.5, 512))


async def close_stream(stream):
    await stream.aclose()


class StreamTests(unittest.IsolatedAsyncioTestCase):
    def fixture(self, size=58000, **options):
        clock, connection = Clock(), Connection()
        worker = SimpleNamespace(lock=Lock(), frame=1, jpeg=b'x' * size, failure=None)
        stream = stream_frames(connection, worker, clock=clock, sleep=clock.sleep, **options)
        self.addAsyncCleanup(close_stream, stream)
        return stream, worker, connection, clock

    async def first(self, stream):
        self.assertEqual(await anext(stream), PART_PREFIX)
        return await anext(stream)

    async def test_initial_frame_is_original_and_headers_flush_paused_frame(self):
        stream, worker, connection, clock = self.fixture()
        body = await self.first(stream)
        self.assertEqual(body, worker.jpeg + b'\r\n' + PART_PREFIX)
        self.assertEqual(clock.waits, [])
        self.assertEqual(worker.frame, 1)
        self.assertFalse(worker.lock.held)
        self.assertEqual(await anext(stream), body)
        self.assertGreaterEqual(clock.now, 1)
        self.assertLessEqual(clock.now, 1.126)
        self.assertEqual(worker.frame, 1)

    async def test_normal_default_has_no_added_byte_cap_even_for_large_frames(self):
        stream, worker, connection, clock = self.fixture(size=2000000)
        first = await self.first(stream)
        worker.frame = 2
        self.assertEqual(await anext(stream), first)
        self.assertAlmostEqual(clock.now, 1 / 30)
        self.assertEqual(worker.lock.reads, 2)

    async def test_changing_frames_obey_fps_cap(self):
        stream, worker, connection, clock = self.fixture(size=100, fps=3, max_kbps=8192)
        await self.first(stream)
        for i in range(2, 7):
            worker.frame = i
            await anext(stream)
            self.assertAlmostEqual(clock.now, (i - 1) / 3)
        self.assertEqual(worker.lock.reads, 6)

    async def test_large_frames_obey_actual_byte_budget(self):
        stream, worker, connection, clock = self.fixture(fps=15, max_kbps=512)
        body = await self.first(stream)
        interval = len(body) * 8 / 512000
        for i in range(2, 12):
            worker.frame = i
            await anext(stream)
            self.assertAlmostEqual(clock.now, (i - 1) * interval)
        self.assertTrue(all(0 < delay <= .25 for delay in clock.waits))
        self.assertLessEqual(10 * len(body) * 8 / clock.now, 512000.001)
        self.assertEqual(worker.lock.reads, 11, 'no extra frame reads while pacing')

    async def test_paused_heartbeat_respects_low_budget_without_rendering(self):
        stream, worker, connection, clock = self.fixture(max_kbps=128)
        body = await self.first(stream)
        self.assertEqual(await anext(stream), body)
        self.assertAlmostEqual(clock.now, len(body) * 8 / 128000)
        self.assertEqual(worker.frame, 1)
        self.assertEqual(worker.jpeg, b'x' * 58000)

    async def test_slow_consumer_has_no_queue_or_frame_work_until_pull(self):
        stream, worker, connection, clock = self.fixture()
        await self.first(stream)
        before = worker.lock.reads
        for number in range(2, 100):
            worker.frame = number
            worker.jpeg = str(number).encode()
            clock.now += .1
            await asyncio.sleep(0)
        self.assertEqual(worker.lock.reads, before)
        self.assertEqual(clock.waits, [], 'no accumulated delivery tasks')
        self.assertEqual(await anext(stream), b'99\r\n' + PART_PREFIX)
        self.assertEqual(worker.lock.reads, before + 1)

    async def test_disconnect_during_large_frame_pacing_is_prompt(self):
        stream, worker, connection, clock = self.fixture(size=2000000, max_kbps=128)
        await self.first(stream)
        clock.after_sleep = lambda: setattr(connection, 'disconnected', True)
        with self.assertRaises(StopAsyncIteration):
            await anext(stream)
        self.assertLessEqual(clock.now, .25)
        self.assertEqual(worker.lock.reads, 1)

    async def test_failure_and_disconnected_start_do_not_read_frames(self):
        for failed in [True, False]:
            stream, worker, connection, clock = self.fixture()
            worker.failure = 'renderer unavailable' if failed else None
            connection.disconnected = not failed
            await anext(stream)
            with self.assertRaises(StopAsyncIteration):
                await anext(stream)
            self.assertEqual(worker.lock.reads, 0)

    async def test_empty_frame_waits_for_existing_frame_without_capture(self):
        stream, worker, connection, clock = self.fixture(size=0)
        await anext(stream)
        clock.after_sleep = lambda: (setattr(worker, 'jpeg', b'existing'), setattr(worker, 'frame', 2))
        self.assertEqual(await anext(stream), b'existing\r\n' + PART_PREFIX)
        self.assertAlmostEqual(clock.now, 1 / 30)
        self.assertEqual(worker.frame, 2)

    async def test_cancel_during_wait_leaves_no_lock_or_task(self):
        entered = asyncio.Event()
        async def blocked_sleep(delay):
            entered.set()
            await asyncio.Event().wait()
        worker = SimpleNamespace(lock=Lock(), frame=1, jpeg=b'jpeg', failure=None)
        stream = stream_frames(Connection(), worker, sleep=blocked_sleep)
        self.addAsyncCleanup(close_stream, stream)
        await self.first(stream)
        pending = asyncio.create_task(anext(stream))
        await entered.wait()
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertFalse(worker.lock.held)
        self.assertEqual(worker.lock.reads, 1)

    async def test_direct_caller_cannot_disable_bounds(self):
        stream, worker, connection, clock = self.fixture(size=1, fps=1e20, max_kbps=1e20)
        await self.first(stream)
        worker.frame = 2
        await anext(stream)
        self.assertAlmostEqual(clock.now, 1 / 30)


if __name__ == '__main__':
    unittest.main()
