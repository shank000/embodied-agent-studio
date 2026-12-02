"""Native lifecycle contract; physical restoration is tested in the GPU audit."""
import hashlib
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from server.backends.robodojo_native import NativeSession, RESEARCH_RENDER_SETTINGS, RESEARCH_SETTLING_RENDER_SETTINGS


class NativeResetTests(unittest.TestCase):
    def test_socket_usd_validation_runs_only_after_kit_chooses_its_binary_libraries(self):
        import sys
        events=[]
        app=SimpleNamespace(close=Mock())
        def launch(args):
            events.append('kit_started')
            return SimpleNamespace(app=app)
        def validate(asset):
            self.assertEqual(events,['kit_started'])
            events.append('usd_schema_probe')
        with tempfile.TemporaryDirectory() as folder, \
             patch('server.robodojo.runtime_config',return_value={'source_root':folder,'profile':'isaacsim62-research'}), \
             patch('server.backends.robodojo_native.os.chdir'), \
             patch('server.backends.robodojo_native._validate_research_isaaclab'), \
             patch.object(sys,'path',list(sys.path)), \
             patch.dict(sys.modules,{'isaaclab.app':SimpleNamespace(AppLauncher=launch),
                 'env.camera_manager.capture.render_sync':SimpleNamespace(add_zero_delay_kit_args=lambda args:None)}), \
             patch('server.backends.robodojo_isaac62.validate_socket_asset',side_effect=validate), \
             patch('server.backends.robodojo_isaac62.apply_api_migrations'), \
             patch.object(NativeSession,'reset') as reset:
            session=NativeSession('plug_in_charger',0)
            reset.assert_called_once_with('plug_in_charger',0)
        self.assertEqual(events,['kit_started','usd_schema_probe'])
        self.assertGreaterEqual(session.load_timing['kit_app_s'],0.)
        self.assertGreaterEqual(session.load_timing['sdk_compatibility_s'],0.)
        self.assertGreaterEqual(session.load_timing['initial_load_s'],0.)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.layouts = []
        for index in range(2):
            path = Path(self.tmp.name)/f'layout{index}.json'
            path.write_text(str(index));self.layouts.append(path)
        self.session = NativeSession.__new__(NativeSession)
        self.session.env = None
        self.session.load_timing = {}
        self.session.research_compatibility = True
        self.session.app = SimpleNamespace(set_setting=Mock())
        self.session.hold_action = Mock(return_value={'hold':'native measured joints'})
        self.created = []

        def create(task, seed):
            env = SimpleNamespace(
                seed_manager=SimpleNamespace(seed_info={i:{'scene_layout':str(p)} for i,p in enumerate(self.layouts)}),
                reset=Mock(),close=Mock(),run_reward=Mock(),env_origins=np.zeros((1,3)),
                dt=.004,obs_manager=SimpleNamespace(collect_interval=10),
                robot_manager=SimpleNamespace(robot_list=[SimpleNamespace(type='target',arm_name=side+'_x5') for side in ('left','right')]))
            self.created.append((task,seed,env));self.session.env=env
        self.session._create_environment = create

    def test_same_task_and_eval_seed_use_official_reset_without_rebuilding_physx(self):
        self.session.reset('push_T_random',0);env=self.session.env
        self.session.reset('push_T_random',0)
        self.assertIs(self.session.env,env);self.assertEqual(len(self.created),1)
        self.assertEqual(env.reset.call_count,2);env.close.assert_not_called()
        env.reset.assert_called_with(seed=[0])
        self.assertEqual(self.session.elapsed,0.)
        self.assertTrue(self.session.initial_state['load_timing']['environment_reused'])
        self.assertEqual(self.session.initial_state['load_timing']['environment_create_s'],0.)

    def test_different_layout_keeps_environment_and_reads_its_actual_layout_hash(self):
        self.session.reset('push_T',0);env=self.session.env
        self.session.reset('push_T',3)
        self.assertIs(self.session.env,env);env.reset.assert_called_with(seed=[1])
        self.assertEqual(self.session.initial_state['layout_index'],1)
        self.assertEqual(self.session.initial_state['layout_sha256'],hashlib.sha256(self.layouts[1].read_bytes()).hexdigest())

    def test_research_initial_state_discloses_actual_collision_migration(self):
        evidence = [{'asset': 'Clutter/pen/00001', 'hulls': 64, 'benchmark_equivalent': False}]
        with patch('server.backends.robodojo_isaac62.clutter_collision_migrations', return_value=evidence):
            self.session.reset('push_T_random', 1)
        self.assertEqual(self.session.initial_state['collision_migrations'], evidence)
        self.assertEqual(self.session.initial_state['eval_seed'], 1)

    def test_task_or_eval_seed_change_rebuilds_required_native_configuration(self):
        self.session.reset('push_T',0);first=self.session.env
        self.session.reset('push_T',1);second=self.session.env
        first.close.assert_called_once();self.assertIsNot(first,second)
        self.session.reset('stack_bowls',1)
        second.close.assert_called_once()
        self.assertEqual([(task,seed) for task,seed,_ in self.created],[('push_T',0),('push_T',1),('stack_bowls',1)])
        self.assertFalse(self.session.initial_state['load_timing']['environment_reused'])
        self.assertGreaterEqual(self.session.initial_state['load_timing']['environment_create_s'],0.)

    def test_missing_layout_is_not_wrapped_or_reset(self):
        self.session.reset('push_T',0);env=self.session.env;env.reset.reset_mock()
        with self.assertRaisesRegex(ValueError,'layout_index=2'):
            self.session.reset('push_T',6)
        env.reset.assert_not_called();env.close.assert_not_called()

    def test_native_reset_error_propagates(self):
        self.session.reset('push_T',0)
        error=RuntimeError('original stability failure');self.session.env.reset.side_effect=error
        with self.assertRaises(RuntimeError) as raised:self.session.reset('push_T',0)
        self.assertIs(raised.exception,error)
        self.assertFalse(getattr(error,'__notes__',[]))

    def test_native_instability_keeps_exception_and_records_actual_layout_selection(self):
        self.session.reset('hang_mugs_random',0)
        UnStableError=type('UnStableError',(RuntimeError,),{'__module__':'utils.cluttered_generator'})
        error=UnStableError('All scene Unstable Error!');self.session.env.reset.side_effect=error
        with self.assertRaises(UnStableError) as raised:self.session.reset('hang_mugs_random',0)
        self.assertIs(raised.exception,error)
        self.assertEqual(str(error),'All scene Unstable Error!')
        note=error.__notes__[0]
        for expected in ('task=hang_mugs_random','seed=0','eval_seed=0','layout_index=0',str(self.layouts[0]),
                         hashlib.sha256(self.layouts[0].read_bytes()).hexdigest(),'isaacsim62-research'):
            self.assertIn(expected,note)

    def test_native_instability_preserves_measured_actor_window_note(self):
        self.session.reset('hang_mugs_random', 0)
        self.session.env._embodi_layout_diagnostics = [{
            'actor': 'pokeball_4_11', 'env_index': 0, 'sample': 257, 'anchor_sample': 200,
            'angle_deg': 10.021424, 'angle_limit_deg': 10., 'max_axis_displacement_m': .006766,
            'position_limit_m': .04, 'height_m': .804496, 'height_min_m': .715}]
        error_type = type('UnStableError', (RuntimeError,), {'__module__': 'utils.cluttered_generator'})
        error = error_type('All scene Unstable Error!')
        self.session.env.reset.side_effect = error
        with self.assertRaises(error_type) as raised:
            self.session.reset('hang_mugs_random', 0)
        self.assertIs(raised.exception, error)
        self.assertIn('actor=pokeball_4_11', error.__notes__[1])
        self.assertIn('anchor_sample=200', error.__notes__[1])
        self.assertIn('rotation=10.021424deg/10deg', error.__notes__[1])

    def test_settling_uses_internal_mode_and_public_observations_restore_validated_profile(self):
        self.session.reset('push_T',0)
        self.session.app.set_setting.reset_mock()
        self.session.env.reset.side_effect=lambda **kwargs:self.assertEqual(
            dict(call.args for call in self.session.app.set_setting.call_args_list),RESEARCH_SETTLING_RENDER_SETTINGS)
        self.session.reset('push_T',0)
        settings=dict(call.args for call in self.session.app.set_setting.call_args_list)
        self.assertEqual(settings,RESEARCH_RENDER_SETTINGS)

    def test_failed_reset_still_restores_observation_profile_without_hiding_error(self):
        self.session.reset('push_T',0)
        self.session.app.set_setting.reset_mock()
        self.session.env.reset.side_effect=RuntimeError('native reset failed')
        with self.assertRaisesRegex(RuntimeError,'native reset failed'):
            self.session.reset('push_T',0)
        settings=dict(call.args for call in self.session.app.set_setting.call_args_list)
        self.assertEqual(settings,RESEARCH_RENDER_SETTINGS)

    def test_official_51_profile_keeps_existing_rebuild_lifecycle(self):
        self.session.research_compatibility=False
        self.session.reset('push_T',0);first=self.session.env
        self.session.reset('push_T',0)
        first.close.assert_called_once();self.assertEqual(len(self.created),2)
        self.session.app.set_setting.assert_not_called()

    def test_fast_shutdown_preserves_failure_exit_status(self):
        self.session.app.close=Mock()
        app=self.session.app
        try:
            raise RuntimeError('native layout unstable')
        except RuntimeError:
            self.session.close()
        app.close.assert_called_once_with(exit_code=1)
        self.assertIsNone(self.session.app)

    def test_successful_research_close_uses_zero_exit_status(self):
        self.session.app.close=Mock();app=self.session.app
        self.session.close()
        app.close.assert_called_once_with(exit_code=0)


if __name__ == '__main__':unittest.main()
