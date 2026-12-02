"""SDK-free regression for the upstream Isaac6 scene robot filter contract."""
import unittest
import sys
from contextlib import contextmanager
from unittest.mock import Mock, patch, MagicMock
from types import SimpleNamespace
import numpy as np

from server.backends.omnigibson_native import NativeSession, camera_intrinsics, configured_robot_scene_filter


class NativePhysicsStepTests(unittest.TestCase):
    def session(self, advance=1/30, profile='isaacsim62-research', failure=None):
        sim = SimpleNamespace(current_time=1., _render_on_step=True, render=Mock())
        calls = []
        @contextmanager
        def render_on_step(enabled):
            # Match the pinned SDK's context manager, including its missing
            # exception cleanup, so the adapter's finally is exercised.
            previous=sim._render_on_step;sim._render_on_step=enabled
            yield
            sim._render_on_step=previous
        sim.render_on_step=render_on_step
        def step(action, **kwargs):
            calls.append({'render_enabled':sim._render_on_step, **kwargs})
            if failure: raise failure
            sim.current_time += advance
            for _ in range(kwargs.get('n_render_iterations',1)-1): sim.render()
            return [{'native_observation':True}], np.array([.25]), np.array([False]), np.array([False]), [{}]
        session=NativeSession.__new__(NativeSession)
        session.terminated=session.truncated=False
        session.runtime_identity={'profile':profile}
        session.torch=SimpleNamespace(tensor=lambda action, **kwargs:np.array(action),float32=np.float32)
        session.og=SimpleNamespace(sim=sim);session.env=SimpleNamespace(step=step)
        session.timestep=1/30;session.steps=0;session.elapsed=0.
        return session,calls

    def test_explicit_physics_precedes_rendered_observation_and_counts_one_action(self):
        session,calls=self.session()
        session.advance([.15])
        self.assertEqual(calls,[{'render_enabled':False,'n_render_iterations':2}])
        self.assertTrue(session.og.sim._render_on_step)
        self.assertEqual(session.steps,1)
        self.assertAlmostEqual(session.elapsed,1/30)
        self.assertTrue(session.latest['native_observation'])

    def test_stalled_wrong_or_nonfinite_physics_clock_never_counts_successful_action(self):
        for advance in (0.,1/120,2/30,float('nan')):
            with self.subTest(advance=advance):
                session,_=self.session(advance)
                with self.assertRaisesRegex(RuntimeError,'原生物理时钟推进异常'):
                    session.advance([.15])
                self.assertEqual(session.steps,0);self.assertEqual(session.elapsed,0.)
                self.assertTrue(session.og.sim._render_on_step)

    def test_native_error_restores_render_mode_and_preserves_original_exception(self):
        failure=ValueError('native failure');session,_=self.session(failure=failure)
        with self.assertRaises(ValueError) as rejected: session.advance([.15])
        self.assertIs(rejected.exception,failure)
        self.assertEqual(session.steps,0);self.assertTrue(session.og.sim._render_on_step)

    def test_official_profile_retains_its_original_native_step(self):
        session,calls=self.session(profile='official-5.1')
        session.advance([.15], render=False)
        self.assertEqual(calls,[{'render_enabled':True}]);self.assertEqual(session.steps,1)

    def test_unobserved_actions_keep_physics_rewards_and_render_final_pose_twice(self):
        session,calls=self.session()
        session.og.sim.render=Mock()
        session.og.sim.viewer_camera=SimpleNamespace(get_obs=lambda:({'rgb':np.full((2,3,3),17,dtype=np.uint8)},{}))
        for _ in range(3): session.advance([.15],render=False)
        self.assertEqual(calls,[{'render_enabled':False,'n_render_iterations':1}]*3)
        self.assertAlmostEqual(session.og.sim.current_time,1.1)
        self.assertEqual(session.steps,3)
        self.assertAlmostEqual(session.elapsed,.1)
        self.assertEqual(session.reward,.25)
        self.assertIsNone(session.latest)
        session.og.sim.render.assert_not_called()
        np.testing.assert_array_equal(session.viewer_rgb(),np.full((2,3,3),17,dtype=np.uint8))
        self.assertEqual(session.og.sim.render.call_count,2)
        self.assertEqual(session._pose_renders,2)
        session.advance([.15],render=False)
        session.viewer_rgb()
        self.assertEqual(session.og.sim.render.call_count,4)
        self.assertEqual(session._pose_renders,2)

    def test_paused_reads_accumulate_to_four_and_do_not_advance_physics(self):
        session,_=self.session()
        session.og.sim.viewer_camera=SimpleNamespace(get_obs=lambda:({'rgb':np.zeros((2,3,3),dtype=np.uint8)},{}))
        session.advance([.15],render=False)
        clock,steps,elapsed=session.og.sim.current_time,session.steps,session.elapsed
        for count in (2,3,4,4,4):
            session.viewer_rgb()
            self.assertEqual(session.og.sim.render.call_count,count)
            self.assertEqual(session._pose_renders,count)
            self.assertEqual((session.og.sim.current_time,session.steps,session.elapsed),(clock,steps,elapsed))

    def test_eager_final_step_counts_once_and_viewer_supplies_second_render(self):
        session,_=self.session()
        session.og.sim.viewer_camera=SimpleNamespace(get_obs=lambda:({'rgb':np.zeros((2,3,3),dtype=np.uint8)},{}))
        session.advance([.15])
        self.assertEqual(session.og.sim.render.call_count,1)
        self.assertEqual(session._pose_renders,1)
        session.viewer_rgb()
        self.assertEqual(session.og.sim.render.call_count,2)
        self.assertEqual(session._pose_renders,2)

    def test_observation_refreshes_before_reading_all_native_sensors(self):
        session,_=self.session(); events=[]
        session.robot=SimpleNamespace(name='robot0')
        session.camera_map={}
        for name in ('head','left_wrist','right_wrist'):
            sensor=SimpleNamespace(intrinsic_matrix=np.diag([259.,259.,1.]),
                get_position_orientation=lambda:(np.zeros(3),np.array([0.,0.,0.,1.])))
            session.camera_map[name]=(name,sensor)
        session.og.sim.render=lambda:events.append('render')
        def get_obs():
            events.append('get_obs')
            return [{'robot0':{name:{'rgb':np.full((2,3,4),23,dtype=np.uint8),
                                    'depth':np.ones((2,3),dtype=np.float32)} for name in session.camera_map}}],{}
        session.env.get_obs=get_obs
        session.advance([.15],render=False)
        images=session.images()
        self.assertEqual(events,['render','render','get_obs'])
        self.assertEqual(set(images),set(session.camera_map))
        for data in images.values():
            self.assertTrue(np.all(data['rgb']==23));self.assertTrue(np.all(data['depth']==1.))
        self.assertIn('robot0',session.latest)
        session.images()
        self.assertEqual(events,['render','render','get_obs','render','get_obs'])

    def test_render_failure_preserves_remaining_budget_and_never_publishes_old_frame(self):
        session,_=self.session(); failure=RuntimeError('native RTX failure')
        session.og.sim.render=Mock(side_effect=[None,failure,None,None,None])
        camera=Mock();camera.get_obs.return_value=({'rgb':np.zeros((2,3,3),dtype=np.uint8)}, {})
        session.og.sim.viewer_camera=camera
        session.advance([.15],render=False)
        with self.assertRaises(RuntimeError) as rejected: session.viewer_rgb()
        self.assertIs(rejected.exception,failure);self.assertEqual(session._pose_renders,1)
        camera.get_obs.assert_not_called()
        for count in (2,3,4,4):
            session.viewer_rgb()
            self.assertEqual(session._pose_renders,count)
        self.assertEqual(session.og.sim.render.call_count,5)  # four successes + original failure

    def test_render_that_advances_physics_is_rejected_without_counting_it(self):
        session,_=self.session()
        def wrong_render(): session.og.sim.current_time += 1/120
        session.og.sim.render=wrong_render
        session.advance([.15],render=False)
        with self.assertRaisesRegex(RuntimeError,'纯渲染意外推进'):
            session.viewer_rgb()
        self.assertEqual(session._pose_renders,0)

    def test_recording_boundary_gets_each_samples_frame_not_final_batch_frame(self):
        import base64
        import io
        from PIL import Image
        from server.backends.runtime import dispatch
        session,_=self.session()
        rendered=[]
        session.og.sim.render=lambda:rendered.append(session.steps)
        session.og.sim.viewer_camera=SimpleNamespace(get_obs=lambda:({'rgb':np.full((2,3,3),rendered[-1],dtype=np.uint8)},{}))
        sim=SimpleNamespace(paused=False,render_suspended=False,
            step=lambda:session.advance([.15],render=False),
            state=lambda:{'time':session.elapsed},
            trajectory_frame=lambda:{'time':session.elapsed},render_rgb=session.viewer_rgb)
        result=dispatch(sim,'advance',{'steps':3,'recording':{'video_enabled':True,'video_fps':30}})
        self.assertEqual(result['result']['advanced'],3)
        self.assertEqual(rendered,[1,1,2,2,3,3])
        for index,sample in enumerate(result['samples'],1):
            self.assertAlmostEqual(sample['trajectory']['time'],index/30)
            with Image.open(io.BytesIO(base64.b64decode(sample['png_base64']))) as frame:
                self.assertTrue(np.all(np.asarray(frame)==index))

    def test_paused_camera_move_invalidates_frame_without_advancing_physics(self):
        session,_=self.session();session._pose_renders=4
        session.og.sim.viewer_camera=Mock()
        session.og.sim.viewer_camera.get_position_orientation.return_value=(np.zeros(3),[0.,0.,0.,1.])
        # Geometry is an SDK dependency, absent from the lightweight web venv.
        # This test covers frame invalidation, not scipy's rotation algebra.
        rotation=MagicMock()
        rotation.__mul__.return_value=rotation
        rotation.as_matrix.return_value=np.eye(3)
        rotation.as_quat.return_value=np.array([0.,0.,0.,1.])
        factory=SimpleNamespace(from_quat=lambda q:rotation,from_rotvec=lambda v:rotation)
        with patch.dict(sys.modules,{'scipy.spatial.transform':SimpleNamespace(Rotation=factory)}):
            session.camera({'dx':1.})
        self.assertEqual(session._pose_renders,0);self.assertEqual(session.steps,0)
        self.assertEqual(session.og.sim.current_time,1.)
        session.og.sim.viewer_camera.set_position_orientation.assert_called_once()


class ViewerInitializationTests(unittest.TestCase):
    def reset_fixture(self):
        """Buffered camera fixture: setup renders do not publish the new view."""
        events=[]
        buffers={'calibrated':set(),'viewer_pixel':9}
        names=('robot0:left_realsense_link:Camera:0','robot0:zed_link:Camera:0')
        class Sensor:
            modalities={'rgb'}
            def __init__(self,name):
                self.name=name
                self.get_obs=Mock(return_value=({'rgb':np.full((2,3,3),201,dtype=np.uint8)},{}))
            def get_position_orientation(self):
                return np.array([6.,1.5,1.7]),np.array([0.,0.,0.,1.])
            def initialize_sensors(self,*,names): events.append('initialize:'+self.name)
            @property
            def intrinsic_matrix(self):
                events.append('calibrate:'+self.name)
                buffers['calibrated'].add(self.name)
                return np.diag([259.,259.,1.])
        sensors={name:Sensor(name) for name in names}
        viewer=Mock()
        viewer.set_position_orientation.side_effect=lambda **kwargs:events.append('viewer_pose')
        def viewer_obs():
            events.append('viewer_read')
            return {'rgb':np.full((2,3,3),buffers['viewer_pixel'],dtype=np.uint8)},{}
        viewer.get_obs.side_effect=viewer_obs
        def render():
            events.append('render')
            if buffers['calibrated']==set(names):buffers['viewer_pixel']=17
        def reset():
            events.append('reset')
            buffers.update(calibrated=set(),viewer_pixel=9)
            return [{'reset_observation':True}],{}
        task=SimpleNamespace(_termination_conditions={'timeout':SimpleNamespace(_max_steps=300)},
            get_goal_option_satisfaction=lambda index:[[False]])
        session=NativeSession.__new__(NativeSession)
        session.env=SimpleNamespace(reset=reset,task=task)
        session.og=SimpleNamespace(__version__='fixture',sim=SimpleNamespace(current_time=1.,render=render,viewer_camera=viewer))
        session.robot=SimpleNamespace(sensors=sensors)
        session.runtime_identity={'profile':'isaacsim62-research'}
        session.selection={'scene_model':'fixture'}
        session.hold_action=Mock(return_value=[0.]*23)
        return session,events,viewer,sensors

    def test_first_viewer_read_renders_after_all_camera_initialization(self):
        session,events,viewer,sensors=self.reset_fixture()
        session.reset()
        setup=list(events)
        self.assertEqual(setup.count('render'),4)
        self.assertLess(setup.index('viewer_pose'),setup.index('render'))
        self.assertTrue(setup[-1].startswith('calibrate:'))
        frame=session.viewer_rgb()
        # A cached setup frame has pixel 9; a head-sensor fallback has pixel
        # 201. Only a fresh read of the original free viewer returns 17.
        self.assertTrue(np.all(frame==17))
        self.assertEqual(events[len(setup):],['render','render','viewer_read'])
        viewer.set_position_orientation.assert_called_once()
        for sensor in sensors.values():sensor.get_obs.assert_not_called()
        self.assertEqual((session.steps,session.elapsed,session.og.sim.current_time),(0,0.,1.))

    def test_repeated_reset_invalidates_a_previously_converged_viewer(self):
        session,events,viewer,_=self.reset_fixture()
        for _ in range(2):
            session.reset()
            start=len(events)
            for count in (2,3,4,4):
                self.assertTrue(np.all(session.viewer_rgb()==17))
                self.assertEqual(session._pose_renders,count)
            self.assertEqual(events[start:].count('render'),4)
            self.assertEqual((session.steps,session.elapsed,session.og.sim.current_time),(0,0.,1.))

    def test_first_post_setup_render_failure_does_not_return_cached_viewer(self):
        session,_,viewer,_=self.reset_fixture()
        session.reset()
        failure=RuntimeError('first public render failed')
        session.og.sim.render=Mock(side_effect=failure)
        with self.assertRaises(RuntimeError) as rejected:session.viewer_rgb()
        self.assertIs(rejected.exception,failure)
        viewer.get_obs.assert_not_called()
        self.assertEqual(session._pose_renders,0)

    def test_default_uses_native_head_pose_without_replacing_wrist_cameras(self):
        wrist = Mock(); wrist.get_position_orientation.return_value = ([1, 0, 0], [0, 0, 0, 1])
        head = Mock(); head.get_position_orientation.return_value = ([0, 0, 1.7], [0, 0, 0, 1])
        viewer = Mock()
        session = SimpleNamespace(camera_map={'wrist': ('robot0:left_realsense_link:Camera:0', wrist),
            'head': ('robot0:zed_link:Camera:0', head)}, initial_state={},
            og=SimpleNamespace(sim=SimpleNamespace(viewer_camera=viewer)))
        NativeSession._setup_viewer(session)
        viewer.set_position_orientation.assert_called_once_with(position=[0, 0, 1.7], orientation=[0, 0, 0, 1])
        wrist.get_position_orientation.assert_not_called()
        self.assertEqual(len(session.camera_map), 2)
        self.assertEqual(session.initial_state['viewer_initial_camera'], 'robot0:zed_link:Camera:0')


class CameraCalibrationTests(unittest.TestCase):
    def sensor(self, values):
        class Sensor:
            name = 'robot0:left_realsense_link:Camera:0'
            @property
            def intrinsic_matrix(self):
                value=values.pop(0) if len(values)>1 else values[0]
                if isinstance(value,Exception):raise value
                return value
        return Sensor()

    def test_transient_native_degeneracy_uses_render_only_then_actual_matrix(self):
        real=np.array([[259.,0,160.],[0,259.,120.],[0,0,1.]])
        failure=AssertionError('intrinsic matrix for sensor: robot0:left_realsense_link:Camera:0 is degenerate!')
        render=Mock();sensor=self.sensor([failure,failure,real])
        result=camera_intrinsics(sensor,render)
        np.testing.assert_array_equal(result,real)
        self.assertEqual(render.call_count,2)
        self.assertIsNot(result,real)

    def test_persistent_native_failure_has_bounded_renders_and_no_fabricated_calibration(self):
        failure=AssertionError('intrinsic matrix for sensor: robot0:left_realsense_link:Camera:0 is degenerate!')
        render=Mock()
        with self.assertRaisesRegex(RuntimeError,'8 次纯渲染') as result:
            camera_intrinsics(self.sensor([failure]),render)
        self.assertEqual(render.call_count,8)
        self.assertIs(result.exception.__cause__,failure)

    def test_other_native_errors_are_not_swallowed_or_retried(self):
        for failure in (AssertionError('camera path was removed'),TypeError('changed SDK contract')):
            render=Mock()
            with self.assertRaises(type(failure)):
                camera_intrinsics(self.sensor([failure]),render)
            render.assert_not_called()

    def test_nonfinite_or_zero_focal_matrix_cannot_be_returned(self):
        for invalid in (np.full((3,3),np.nan),np.diag([0.,0.,1.]),np.eye(4)):
            render=Mock()
            with self.assertRaises(RuntimeError):
                camera_intrinsics(self.sensor([invalid]),render,max_rerenders=1)
            render.assert_called_once()


class SceneRobotFilterTests(unittest.TestCase):
    def setUp(self):
        class Scene:
            _include_robots = False
            def _should_load_object(self, info, metadata):
                if metadata == 'error': raise ValueError('upstream filtering failed')
                return info.get('class_name') != 'FilteredObject'
        self.Scene = Scene
        self.original = Scene._should_load_object
        self.robot = {'class_module':'omnigibson.robots.robot','class_name':'Robot',
                      'args':{'model':'r1pro','obs_modalities':[]}}

    def test_excludes_saved_generic_robot_when_configured_robot_is_requested(self):
        with configured_robot_scene_filter(self.Scene):
            self.assertFalse(self.Scene()._should_load_object(self.robot, {}))
        self.assertIs(self.Scene._should_load_object, self.original)

    def test_included_robots_and_nonrobot_objects_preserve_original_filter(self):
        with configured_robot_scene_filter(self.Scene):
            scene = self.Scene();scene._include_robots = True
            self.assertTrue(scene._should_load_object(self.robot, {}))
            self.assertFalse(scene._should_load_object({'class_name':'FilteredObject'}, {}))
            scene._include_robots = False
            self.assertTrue(scene._should_load_object({'class_name':'Robot','class_module':'other.module'}, {}))

    def test_errors_propagate_and_filter_is_restored(self):
        with self.assertRaisesRegex(ValueError, 'upstream filtering failed'):
            with configured_robot_scene_filter(self.Scene):
                self.Scene()._should_load_object({'class_name':'Table'}, 'error')
        self.assertIs(self.Scene._should_load_object, self.original)

    def test_constructor_failure_does_not_leave_global_patch(self):
        with self.assertRaisesRegex(RuntimeError, 'construction failed'):
            with configured_robot_scene_filter(self.Scene):
                raise RuntimeError('construction failed')
        self.assertIs(self.Scene._should_load_object, self.original)


if __name__ == '__main__': unittest.main()
