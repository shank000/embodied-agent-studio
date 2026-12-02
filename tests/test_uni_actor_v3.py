"""Actor.v3 and Hybrid wiring tests without a simulator."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx

try:
    from server.uni_actor_runtime import (
        LeRobotActorBackend,
        checkpoint_identity,
        review_config,
    )
    from server.uni_hybrid import create_binding
    from uni_robot_agent.services.actor.contracts import NumericChunk
    from uni_robot_agent.services.actor.routes import build_router
    from uni_robot_agent.services.actor.service import ActorService
    from uni_robot_agent.services.environment.contracts import (
        ArmControlCapabilities,
        ArmDescription,
        CameraDescription,
        EnvironmentDescription,
        EpisodeInfo,
    )
    from uni_robot_agent.services.hosting import HttpServer, create_app
    from uni_robot_agent.tools.hybrid.reviewer import ChunkReviewer
except ModuleNotFoundError:
    LeRobotActorBackend = None


def _episode_info():
    def arm(name):
        return ArmDescription(
            name=name, control_frame='x5_grasp_site',
            grasp_site_description='measured grasp site',
            rotation_radius_m=.15,
            joint_names=[f'joint{index}' for index in range(1, 7)],
            control=ArmControlCapabilities(
                commands=['pose', 'joints'], pose_solver='native',
                gripper='continuous', joint_preview=False),
        )

    return EpisodeInfo(
        episode_id='actor-fixture', task='stack bowls',
        environment=EnvironmentDescription(
            arms=[arm('left'), arm('right')],
            cameras=[
                CameraDescription(name=name, role='scene',
                                  has_depth=False, has_calibration=False)
                for name in ('head', 'left_wrist', 'right_wrist')
            ],
            control_frequency_hz=25, max_episode_steps=3000,
            observation_interval_steps=5,
        ),
        integration='robodojo',
    )


@unittest.skipUnless(LeRobotActorBackend is not None, 'official actor runtime is not installed')
class ActorV3Tests(unittest.TestCase):
    def test_checkpoint_digest_is_stable_and_local_profile_is_exact(self):
        backend = LeRobotActorBackend('robodojo-pi05-community')
        first = checkpoint_identity('robodojo-pi05-community')
        second = checkpoint_identity('robodojo-pi05-community')
        self.assertEqual(first, second)
        self.assertEqual(len(first[1]), 64)
        self.assertEqual(backend.info.protocol, 'uni_robot_agent.actor.v3')
        self.assertEqual(backend.info.profile.name, 'robodojo_x5_joint')
        self.assertEqual(backend.info.profile.action_horizon, 50)
        self.assertEqual(len(backend.info.profile.action_fields), 14)

    def test_binding_accepts_measured_tieract_x5_capabilities(self):
        backend = LeRobotActorBackend('robodojo-pi05-community')
        binding = create_binding('robodojo_x5_joint', _episode_info(), backend.info)
        self.assertEqual(binding.capabilities.groups, ('left', 'right'))
        self.assertEqual(binding.action_horizon, 50)
        self.assertTrue(binding.reviewer_supported)

    def test_actor_service_round_trip_without_inference(self):
        backend = LeRobotActorBackend('robodojo-pi05-community')
        service = ActorService(
            backend, max_batch_size=1, batch_wait_ms=0, max_queue_size=4,
            max_sessions=1)
        server = HttpServer(create_app(build_router(service), on_close=service.close))
        url = server.start_background()
        try:
            with mock.patch('server.uni_actor_runtime.ensure_policy_service'):
                from uni_robot_agent.services.actor.client import ActorClient
                client = ActorClient(
                    url, expected_profile=backend.info.profile,
                    checkpoint_sha256=backend.info.checkpoint_sha256)
                try:
                    self.assertEqual(client.session.status, 'ready')
                    self.assertEqual(client.info.checkpoint_sha256,
                                     backend.info.checkpoint_sha256)
                finally:
                    client.close()
        finally:
            server.stop(timeout_s=5)
            service.close()

    def test_reviewer_uses_responses_contract_and_echoes_request_id(self):
        context = {
            'request_id': 'review-fixture',
            'state_version': 0,
            'episode_started': False,
            'capabilities': {
                'groups': ['left'],
                'constraints': {},
                'corrections': {},
                'default_actions': 1,
                'max_actions': 1,
                'default_max_chunks': 1,
                'max_correction_actions': 5,
            },
            'active_groups': ['left'],
            'constraints': {},
            'current_state': {},
            'scope': {'active_groups': ['left'], 'openings': {}},
        }
        decision = {
            'request_id': context['request_id'], 'mode': 'student', 'steps': 1,
            'reason': 'visible alignment supports one sample',
            'continuation': 'continue',
            'assessment': {
                'task_progress': {
                    'verified_completed': [],
                    'currently_attempting': 'approach the bowl',
                    'remaining': ['grasp'],
                },
                'current_subgoal': 'approach the bowl',
                'execution_status': 'not_started',
                'execution_evidence': 'initial observation',
                'expected_next_intent': 'reach toward the bowl',
                'predicted_next_intent': 'reach toward the bowl',
                'intent_status': 'aligned',
                'intent_evidence': 'proposal matches the current subgoal',
            },
        }

        response_body = json.dumps({
            'status': 'completed',
            'output': [{
                'type': 'function_call', 'name': 'submit_review',
                'arguments': json.dumps(decision),
            }],
        }).encode()
        with tempfile.NamedTemporaryFile('w', suffix='.md', delete=False) as prompt:
            prompt.write('review one proposal')
            prompt_path = Path(prompt.name)
        try:
            reviewer = ChunkReviewer(
                enabled=True, model='reviewer', base_url='http://review.test/v1',
                api_key='fixture', adapter='passthrough.responses',
                prompt_path=prompt_path,
                validator=lambda value, *_ : value,
            )
            reviewer._client._model_transport = mock.Mock()
            reviewer._client._model_transport.request.return_value = httpx.Response(
                200, headers={}, content=response_body)
            result = reviewer.decide(
                context=context, images={}, actions_per_chunk=1)
            self.assertEqual(result['request_id'], context['request_id'])
            self.assertEqual(result['mode'], 'student')
        finally:
            prompt_path.unlink(missing_ok=True)

    def test_reviewer_is_disabled_without_an_api_endpoint(self):
        settings, reason = review_config({
            'autonomy_actor_review': True, 'provider': 'codex',
            'base_url': 'https://api.openai.com/v1', 'model': 'gpt-5',
        }, '')
        self.assertIsNone(settings)
        self.assertIn('API key', reason)


if __name__ == '__main__':
    unittest.main()

