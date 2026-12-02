"""Paused workers sleep until a command instead of polling at render rate."""
import asyncio
from threading import Lock
import time
import unittest
from unittest.mock import patch

from server import app as application


class IdleSimulation:
    def __init__(self):
        self.lock = Lock()
        self.state_calls = 0
        self.paused = True
        self.speed = 1.
        self.render_suspended = False
        self.timestep = .01
        self.generation = 1

    def state(self):
        with self.lock:
            self.state_calls += 1
            calls = self.state_calls
        return {'ready': True, 'model': 'panda', 'generation': self.generation,
                'paused': self.paused, 'speed': self.speed, 'timestep': self.timestep,
                'backend': {'engine_id': 'mujoco'}, 'actuators': [{'index': 0}],
                'state_calls': calls}

    def command(self, payload):
        if payload['action'] == 'pause':
            self.paused = bool(payload['value'])
        return {'ok': True}

    def render(self):
        return b'fixture-jpeg'

    def close(self):
        pass


class WorkerIdleWakeTests(unittest.IsolatedAsyncioTestCase):
    async def test_paused_worker_sleeps_and_command_wakes_it_promptly(self):
        simulation = IdleSimulation()
        with patch.object(application.Worker, 'create_backend',
                          staticmethod(lambda *args, **kwargs: simulation)):
            worker = application.Worker()
            worker.thread.start()
            try:
                self.assertTrue(await asyncio.to_thread(worker.ready.wait, 2))
                self.assertFalse(worker.failure)
                first = simulation.state_calls
                await asyncio.sleep(1.)
                self.assertLessEqual(simulation.state_calls - first, 10)
                started = time.monotonic()
                await worker.execute({'action': 'pause', 'value': True})
                self.assertLess(time.monotonic() - started, .5)
            finally:
                worker.shutdown.set()
                worker.wake.set()
                await asyncio.to_thread(worker.thread.join, 2)


if __name__ == '__main__':
    unittest.main()
