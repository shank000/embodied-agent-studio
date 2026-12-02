"""Real assets and controls; no model API and no synthetic benchmark success."""
import io
import json
import os
from pathlib import Path
import time
import unittest
import numpy as np
from PIL import Image
from server.backends.robocasa_backend import RoboCasaSimulation
from server.backends.robocasa_catalog import TASKS, SCENES
from server.backends.robocasa_long_tasks import CURATED
from server.native_environment import native_environment


class TaskLibraryContracts(unittest.TestCase):
    def test_guides_are_unique_native_composite_tasks(self):
        self.assertEqual(len(TASKS), 365)
        self.assertEqual(set(SCENES['robocasa_composite']['recommended_tasks']), set(CURATED))
        for key in CURATED:
            self.assertIn(key, SCENES['robocasa_composite']['tasks'])
            self.assertEqual(TASKS[key]['env_id'], key)
            self.assertEqual(TASKS[key]['family'], 'composite')
            self.assertNotIn('stages', TASKS[key]['task_spec'])

    def test_reproducibility_setting_is_scoped_to_kitchen_child(self):
        base={'PYTHONHASHSEED':'random', 'HOME':'/tmp'}
        self.assertEqual(native_environment('robocasa365',base)['PYTHONHASHSEED'], '0')
        self.assertEqual(native_environment('mujoco',base)['PYTHONHASHSEED'], 'random')
        self.assertEqual(base['PYTHONHASHSEED'], 'random')


@unittest.skipUnless(os.getenv('EMBODI_TEST_KITCHEN_LONG')=='1', 'opt-in real kitchen assets')
class LongKitchenNative(unittest.TestCase):
    def test_all_featured_tasks_load_render_step_and_restore(self):
        records=[]
        for task in CURATED:
            with self.subTest(task=task):
                start=time.perf_counter()
                sim=RoboCasaSimulation(scene_id='robocasa_composite',task_id=task,seed=42)
                try:
                    self.assertFalse(sim.evaluation['success'])
                    self.assertEqual(sim.evaluation['source'],'robocasa_official_state')
                    self.assertEqual(sim.evaluation['instruction'],sim.env.get_ep_meta()['lang'])
                    frame=sim.render()
                    self.assertEqual(Image.open(io.BytesIO(frame)).size,(1280,800))
                    saved=sim.checkpoint()
                    for _ in range(10):sim.step()
                    self.assertTrue(np.isfinite(sim.sim.data.qpos).all())
                    sim.restore(saved)
                    np.testing.assert_allclose(sim.sim.get_state().flatten(),saved['state'],atol=1e-8)
                    self.assertFalse(sim.evaluation['success'])
                    records.append({'task':task,'name':TASKS[task]['name'],'seconds':round(time.perf_counter()-start,2),'native_instruction':sim.env.get_ep_meta()['lang'],'image_bytes':len(frame)})
                finally:sim.close()
        path=os.getenv('EMBODI_KITCHEN_ACCEPTANCE_JSON')
        if path:Path(path).write_text(json.dumps(records,ensure_ascii=False,indent=2))

    def test_human_view_does_not_change_policy_cameras_or_physics(self):
        sim=RoboCasaSimulation(task_id='MultistepSteaming',seed=7)
        try:
            before=sim.observe();qpos=sim.sim.data.qpos.copy();qvel=sim.sim.data.qvel.copy()
            for view in ('overview','perspective','top'):
                sim.set_view(view);self.assertEqual(sim.render_rgb().shape,(800,1280,3))
            after=sim.observe()
            self.assertEqual([c['image_base64'] for c in before['cameras']],[c['image_base64'] for c in after['cameras']])
            np.testing.assert_array_equal(sim.sim.data.qpos,qpos)
            np.testing.assert_array_equal(sim.sim.data.qvel,qvel)
            self.assertEqual(sim.render_video_rgb().shape,(426,640,3))
        finally:sim.close()


if __name__=='__main__':unittest.main()
