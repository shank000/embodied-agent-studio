"""Local LeRobot policy adapter contracts without loading model weights."""
import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from server.policy import PolicyConfig, PolicyController, validate_local_model
from server.policy_service import _camera_for_key, _resolve_checkpoint, _so101_state, _x5_state
from server.vla_models import (
    MODELS, dimensions, find_spec, infer_profile, local_policy_port,
    policy_type_for_model, public_specs,
)


class LocalPolicyContractTests(unittest.TestCase):
    def test_lerobot_kind_is_configurable_without_an_endpoint(self):
        config = PolicyConfig(kind='lerobot', model='/models/pi05', device='cuda', horizon=50, dt_s=.04)
        self.assertEqual(config.kind, 'lerobot')
        self.assertEqual(config.endpoint, '')

    def test_x5_state_is_14d_in_left_then_right_order(self):
        robots = [
            {
                'id': 'arm1',
                'actuators': [
                    *({'name': f'left/j{i}', 'position': i * .1} for i in range(6)),
                    {'name': 'left/gripper', 'position': .25},
                ],
            },
            {
                'id': 'arm2',
                'actuators': [
                    *({'name': f'right/j{i}', 'position': -i * .1} for i in range(6)),
                    {'name': 'right/gripper', 'position': .75},
                ],
            },
        ]
        state, names = _x5_state({'robots': robots})
        self.assertEqual(len(state), 14)
        self.assertEqual(state[6], .25)
        self.assertEqual(state[13], .75)
        self.assertEqual(names[0], 'left/j0')
        self.assertEqual(names[7], 'right/j0')

    def test_pi05_camera_keys_map_to_platform_cameras(self):
        cameras = {'head': {}, 'left_wrist': {}, 'right_wrist': {}}
        self.assertEqual(_camera_for_key('observation.images.cam_high', 0, cameras), 'head')
        self.assertEqual(_camera_for_key('observation.images.cam_right_wrist', 2, cameras), 'right_wrist')

    def test_controller_exposes_a_local_lerobot_slot(self):
        controller = PolicyController(None)
        self.assertIn('lerobot', controller.configs)
        self.assertEqual(controller.configs['lerobot'].device, 'cuda')
        self.assertEqual(controller.configs['lerobot'].dt_s, .04)

    def test_catalog_is_the_same_source_for_pi_and_other_vlas(self):
        ids = {row['id'] for row in public_specs()}
        self.assertTrue({'robodojo-pi05-community', 'pi0-base', 'pi0fast-base',
                         'smolvla-base', 'wall-oss-05', 'xvla-base',
                         'molmoact2-libero', 'vla-jepa-libero'} <= ids)
        self.assertEqual(MODELS['pi0fast-base'].policy_type, 'pi0_fast')
        self.assertEqual(MODELS['smolvla-base'].profile, 'so101_norm6')

    def test_so101_degree_profile_is_converted_to_radians_at_the_boundary(self):
        obs = {'robot': 'so101', 'actuators': [
            {'name': f'j{i}', 'position': 0.1 * i} for i in range(6)]}
        state, names = _so101_state(obs, degrees=True)
        self.assertAlmostEqual(state[1], 5.729577951, places=5)
        self.assertEqual(names, [f'j{i}' for i in range(6)])

    def test_so101_and_empty_camera_aliases(self):
        cameras = {'front': {}, 'wrist': {}}
        self.assertEqual(_camera_for_key('observation.images.front', 0, cameras), 'front')
        self.assertEqual(_camera_for_key('observation.images.wrist', 1, cameras), 'wrist')
        self.assertIsNone(_camera_for_key('observation.images.empty_camera_0', 2, cameras))

    def test_nested_checkpoint_resolves_from_registered_target(self):
        with TemporaryDirectory() as folder:
            root = Path(folder) / 'lerobot/pi05_robodojo_step45000'
            checkpoint = root / 'checkpoints/step-45000'
            checkpoint.mkdir(parents=True)
            (checkpoint / 'config.json').write_text('{"type":"pi05"}', encoding='utf-8')
            (checkpoint / 'model.safetensors').write_bytes(b'fixture')
            self.assertEqual(_resolve_checkpoint(str(root)).resolve(), checkpoint.resolve())
            self.assertEqual(_resolve_checkpoint(str(checkpoint)).resolve(), checkpoint.resolve())

    def test_unknown_robot_action_space_is_rejected_not_truncated(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)
            (path / 'config.json').write_text(json.dumps({
                'type': 'pi0',
                'input_features': {'observation.state': {'shape': [32]}},
                'output_features': {'action': {'shape': [32]}},
            }), encoding='utf-8')
            self.assertEqual(dimensions(json.loads((path / 'config.json').read_text())),
                             (32, 32))
            profile, reason = infer_profile(path, 'arx_x5')
            self.assertEqual(profile, 'unsupported')
            self.assertIn('32', reason)

    def test_catalog_lookup_accepts_repo_and_local_checkpoint(self):
        spec = find_spec('lerobot/pi0_base')
        self.assertEqual(spec.policy_type, 'pi0')
        self.assertIsNotNone(find_spec('/opt/tieract-models/lerobot/pi05_base'))

    def test_known_incompatible_checkpoint_is_rejected_before_launch(self):
        with self.assertRaisesRegex(ValueError, '32D'):
            validate_local_model('lerobot', 'lerobot/pi05_base', 'arx_x5')
        validate_local_model(
            'lerobot', 'RoboColosseum/so101-stack-bowls-pi0.5', 'so101')

    def test_le_robot_plugin_types_use_the_isolated_sidecar(self):
        self.assertEqual(MODELS['wall-oss-05'].policy_type, 'wall_oss_05')
        self.assertEqual(MODELS['lingbot-vla-v2-base'].policy_type, 'lingbot_vla_v2')
        self.assertEqual(MODELS['wall-oss-05'].status, 'plugin_ready')
        self.assertEqual(MODELS['lingbot-vla-v2-base'].status, 'plugin_ready')
        self.assertEqual(local_policy_port(MODELS['wall-oss-05'].repo), 8011)
        self.assertEqual(local_policy_port(MODELS['lingbot-vla-v2-base'].repo), 8011)
        self.assertEqual(local_policy_port(MODELS['pi05-base'].repo), 8010)
        self.assertEqual(policy_type_for_model(MODELS['lingbot-vla-v2-base'].repo),
                         'lingbot_vla_v2')


if __name__ == '__main__':
    unittest.main()
