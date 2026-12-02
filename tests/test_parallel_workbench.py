"""Concurrent ownership checks, including two actual physics/render threads."""
import asyncio
import ast
from copy import deepcopy
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch
from fastapi import HTTPException
from server.lab_api import LabService
from server.lab_store import Store
from server.simulation import Simulation
from server.simulators import RUNTIMES, runtime_python
from tests import test_lab_worker_integration as fixtures


class ParallelGuards(unittest.TestCase):
    def scope(self):
        off=lambda:SimpleNamespace(state={'active':False},snapshot=lambda:{'active':False})
        ns={k:off() for k in ('composition','research','benchmark','behavior_benchmark','harnesspai','agent','policy','comparison')}
        ns.update(worker=SimpleNamespace(switching=False),HTTPException=HTTPException,
                  lab=SimpleNamespace(snapshot=lambda:{'active':True},jobs=SimpleNamespace(current={'kind':'evaluation'},task=SimpleNamespace(done=lambda:False))))
        fixtures.actual_app_node('research_active',ns)
        return ns

    def test_lab_does_not_lock_workbench_but_workbench_controller_does(self):
        ns=self.scope()
        guard=fixtures.actual_app_node('ensure_research_idle',ns)
        guard()
        ns['agent'].state['active']=True
        with self.assertRaises(HTTPException):guard()

    def test_code_repair_still_waits_for_lab(self):
        ns=self.scope()
        guard=fixtures.actual_app_node('ensure_idle_for_repair',ns)
        with self.assertRaises(HTTPException):guard()

    def test_independent_work_may_start_but_cannot_mutate_live_config(self):
        with tempfile.TemporaryDirectory() as folder:
            service=LabService(None,None,None,lambda:True,lambda _:None,Store(folder))
            service.idle(workbench=False)
            with self.assertRaises(ValueError):service.idle()
            service.jobs.cleanup_error='not cleaned'
            with self.assertRaises(ValueError):service.idle(workbench=False)


class ParallelNativeTests(unittest.IsolatedAsyncioTestCase):
    async def test_workbench_reload_and_stop_do_not_touch_evaluation_physics(self):
        await self.check_parallel_workers('mujoco')

    @unittest.skipUnless(runtime_python('mujoco4').is_file(), 'optional MuJoCo 4 runtime not installed')
    async def test_mujoco4_workbench_can_run_beside_mujoco3_evaluation(self):
        await self.check_parallel_workers('mujoco4')

    async def check_parallel_workers(self, workbench_engine):
        ns=dict(vars(fixtures),Simulation=Simulation,RUNTIMES=RUNTIMES,record_runtime_health=lambda *a,**k:None)
        ns['__package__']='server'
        Worker=fixtures.actual_app_node('Worker',ns)
        workbench,evaluation=Worker(),Worker()
        workbench.initial_engine_id=workbench_engine
        try:
            for worker in (workbench,evaluation):worker.thread.start()
            for worker in (workbench,evaluation):
                self.assertTrue(await asyncio.to_thread(worker.ready.wait,30))
                self.assertIsNone(worker.failure)
            await evaluation.execute({'action':'scene','scene_id':'stack_sort','task_id':'stack_and_sort','seed':7})
            await evaluation.execute({'action':'pause','value':False})
            before=deepcopy(evaluation.snapshot);evaluation_session=evaluation.session_id
            self.assertTrue(workbench.jpeg and evaluation.jpeg)
            self.assertNotEqual(workbench.session_id,evaluation_session)
            await workbench.execute({'action':'scene','scene_id':'rearrangement','task_id':'spatial_swap','seed':42})
            await workbench.execute({'action':'reset'})
            await workbench.execute({'action':'stop'})
            await asyncio.sleep(.15)
            after=deepcopy(evaluation.snapshot)
            self.assertEqual(evaluation.session_id,evaluation_session)
            self.assertEqual(after['generation'],before['generation'])
            self.assertEqual(after['scene_id'],'stack_sort')
            self.assertEqual(after['evaluation']['task_id'],'stack_and_sort')
            self.assertEqual(after['seed'],7)
            self.assertGreater(after['time'],before['time'])
            self.assertTrue(evaluation.thread.is_alive())
            self.assertNotEqual(workbench.jpeg,evaluation.jpeg)
            # Symmetric stop: closing the evaluator leaves the workbench alive.
            evaluation.shutdown.set();await asyncio.to_thread(evaluation.thread.join,10)
            await workbench.execute({'action':'pause','value':True})
            self.assertTrue(workbench.thread.is_alive())
        finally:
            for worker in (workbench,evaluation):
                worker.shutdown.set()
                if worker.thread.ident:await asyncio.to_thread(worker.thread.join,10)


if __name__=='__main__':unittest.main()
