"""Catalog/selection contracts only; no native physics is started."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from server import robodojo
from server.simulators import RUNTIMES, catalog, supported_catalog, validate_selection
from server.backends.robodojo_backend import TASKS, SCENES, RoboDojoSimulation
from server.backends.robodojo_isaac62 import task_compatibility, validate_task_compatibility

CLOTH = {'fold_clothes', 'fold_clothes_random'}

class RoboDojoTaskAvailabilityTests(unittest.TestCase):
    def test_research_catalog_keeps_all_ids_and_marks_exactly_two_material_blocks(self):
        with patch.object(robodojo, 'runtime_config', return_value={'profile':'isaacsim62-research'}):
            models, scenes, tasks = supported_catalog('robodojo')
        self.assertEqual(list(tasks), list(TASKS))
        self.assertEqual(list(scenes), list(SCENES))
        self.assertEqual(len(tasks), 54)
        self.assertEqual({k for k,v in tasks.items() if v['supported'] is False}, CLOTH)
        self.assertEqual({k for k,v in scenes.items() if v['supported'] is False}, CLOTH)
        for task in CLOTH:
            self.assertEqual(tasks[task]['compatibility_code'], 'material_migration')
            self.assertEqual(scenes[task]['reason'], tasks[task]['reason'])
            self.assertIn('adhesion=0.1', tasks[task]['reason'])
            self.assertIn('gravity_scale=2', tasks[task]['reason'])
            self.assertIn('benchmark_equivalent=false', tasks[task]['reason'])
            with self.assertRaises(ValueError) as error:
                validate_task_compatibility(task, 'isaacsim62-research')
            self.assertEqual(str(error.exception), tasks[task]['reason'])
        # Public /api/scenes payload can serialize the same metadata without SDK imports.
        payload=json.loads(json.dumps({'scenes':[{'id':key,**value} for key,value in scenes.items()], 'tasks':tasks}))
        self.assertFalse(payload['tasks']['fold_clothes']['supported'])

    def test_original_runtime_is_not_blocked_after_research_catalog_read(self):
        for profile in ['isaacsim62-research', 'official-5.1', None, 'official-5.1']:
            with self.subTest(profile=profile), patch.object(robodojo, 'runtime_config', return_value={'profile':profile}):
                _,scenes,tasks=supported_catalog('robodojo')
                for task in CLOTH:
                    self.assertEqual(tasks[task]['supported'], profile!='isaacsim62-research')
                    if profile!='isaacsim62-research':
                        self.assertNotIn('reason',tasks[task])
                        validate_selection('robodojo','arx_x5',task,task)
        self.assertTrue(all('supported' not in t for t in TASKS.values()))
        self.assertTrue(all('supported' not in s for s in SCENES.values()))

    def test_selection_rejects_before_native_session_creation(self):
        with patch.object(robodojo,'runtime_config',return_value={'profile':'isaacsim62-research'}), patch('server.backends.robodojo_backend.NativeSession') as native:
            for task in CLOTH:
                with self.assertRaisesRegex(ValueError,'材料迁移阻塞'):
                    validate_selection('robodojo','arx_x5',task,task)
                with self.assertRaisesRegex(ValueError,'材料迁移阻塞'):
                    RoboDojoSimulation(scene_id=task, task_id=task)
            validate_selection('robodojo','arx_x5','stack_bowls','stack_bowls')
            native.assert_not_called()

    def test_real_runtime_file_profile_is_resolved_for_each_catalog_read(self):
        with tempfile.TemporaryDirectory() as temp:
            config=Path(temp)/'runtime.json'
            with patch.object(robodojo,'runtime_config_path',return_value=config):
                for profile,supported in [('isaacsim62-research',False),('official-5.1',True)]:
                    config.write_text(json.dumps({'kind':'native','source_root':'/fixture/robodojo','python':'/fixture/python','profile':profile}))
                    self.assertEqual(supported_catalog('robodojo')[2]['fold_clothes']['supported'],supported)

    def test_invalid_runtime_profile_does_not_break_the_environment_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            config=Path(temp)/'runtime.json'
            config.write_text(json.dumps({'kind':'native','source_root':'/fixture/robodojo','python':'/fixture/python','profile':'unrecognized-profile'}))
            with patch.object(robodojo,'runtime_config_path',return_value=config):
                with self.assertRaises(ValueError) as error:
                    robodojo.runtime_config()
                directory=catalog('mujoco')
                rows={row['id']:row for row in directory['backends']}
                self.assertEqual(set(rows), {'mujoco', *RUNTIMES})
                self.assertEqual(directory['active'],'mujoco')
                self.assertTrue(rows['mujoco']['loadable'])
                row=rows['robodojo']
                self.assertEqual(row['status'],'unavailable')
                self.assertEqual(row['error'],str(error.exception))
                self.assertFalse(row['loadable'])
                self.assertFalse(row['dependencies_ready'])
                self.assertEqual(row['scenes'],[])
                # Direct task selection also remains a real configuration error, not 5.1 fallback.
                with self.assertRaisesRegex(ValueError,'未知 RoboDojo profile'):
                    supported_catalog('robodojo')

    @unittest.skipIf(os.name == 'nt' or not hasattr(os, 'geteuid') or os.geteuid() == 0, 'Requires Unix file permission enforcement')
    def test_unreadable_runtime_config_is_isolated_and_keeps_the_os_error(self):
        with tempfile.TemporaryDirectory() as temp:
            config=Path(temp)/'runtime.json'
            config.write_text('{}')
            config.chmod(0)
            try:
                with patch.object(robodojo,'runtime_config_path',return_value=config):
                    with self.assertRaises(OSError) as error:
                        robodojo.runtime_config()
                    rows={row['id']:row for row in catalog('mujoco')['backends']}
                    self.assertEqual(set(rows), {'mujoco', *RUNTIMES})
                    self.assertTrue(rows['mujoco']['loadable'])
                    self.assertEqual(rows['robodojo']['status'],'unavailable')
                    self.assertEqual(rows['robodojo']['error'],str(error.exception))
                    self.assertFalse(rows['robodojo']['loadable'])
            finally:
                config.chmod(0o600)

    def test_other_backends_and_selection_errors_keep_their_contract(self):
        models,scenes,tasks=supported_catalog('mujoco')
        scene_id=next(iter(scenes));task_id=scenes[scene_id]['tasks'][0]
        validate_selection('mujoco',next(iter(models)),scene_id,task_id)
        with self.assertRaisesRegex(ValueError,'不支持场景'):
            validate_selection('robodojo','arx_x5','missing','stack_bowls')
        with self.assertRaisesRegex(ValueError,'不支持该任务'):
            validate_selection('robodojo','arx_x5','stack_bowls','fold_clothes')

if __name__=='__main__': unittest.main()
