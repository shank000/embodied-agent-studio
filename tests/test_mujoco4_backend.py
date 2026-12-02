"""Run with the optional MuJoCo 4 interpreter; never replaces the 3.x runtime."""
import unittest
import mujoco
from server.backends.mujoco4_backend import MuJoCo4Simulation
from server.composite_scenes import SCENES
from tests.test_extended_tasks import run_reference


@unittest.skipUnless(mujoco.__version__ == '4.0.1', 'requires the isolated MuJoCo 4.0.1 runtime')
class MuJoCo4Tests(unittest.TestCase):
    def test_render_observe_and_checkpoint_version_are_consistent(self):
        sim = MuJoCo4Simulation(render=True, scene_id='rearrangement')
        try:
            self.assertGreater(len(sim.render()), 1000)
            for result in (sim.state(), sim.observe(), sim.checkpoint()):
                self.assertEqual(result['backend']['engine_id'], 'mujoco4')
                self.assertEqual(result['backend']['engine_version'], '4.0.1')
            self.assertTrue(sim.model.opt.enableflags & int(mujoco.mjtEnableBit.mjENBL_SPECULATIVE))
            checkpoint = sim.checkpoint()
            sim.reset(); sim.restore(checkpoint)
            checkpoint['backend']['engine_id'] = 'mujoco'
            checkpoint['backend']['engine_version'] = '3.13.0'
            with self.assertRaises(ValueError): sim.restore(checkpoint)
        finally:
            sim.close()

    def test_new_tasks_complete_with_physical_controls(self):
        for scene in SCENES:
            with self.subTest(scene=scene):
                sim = MuJoCo4Simulation(render=False, scene_id=scene)
                try:
                    run_reference(sim)
                    self.assertTrue(sim.evaluator.success, sim.evaluator.snapshot())
                    checkpoint = sim.checkpoint()
                    sim.reset(); sim.restore(checkpoint)
                    self.assertTrue(sim.evaluator.success)
                finally:
                    sim.close()


if __name__ == '__main__': unittest.main()
