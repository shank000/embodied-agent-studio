"""Regression checks for cancellation ownership and Hybrid execution contracts."""
import asyncio
from contextlib import asynccontextmanager
import copy
from types import SimpleNamespace
import unittest
from unittest.mock import patch,Mock

import httpx

from server import autonomy_native


class NativeCancellationTests(unittest.IsolatedAsyncioTestCase):
    async def test_episode_limit_reaches_native_cli_without_losing_reason(self):
        entered=asyncio.Event();seen=[]
        @asynccontextmanager
        async def runtime(*args):
            worker=asyncio.create_task(asyncio.sleep(30))
            try:
                yield {'version':'test','implementation':'fixture','tools':[],
                       'url':'http://127.0.0.1:1/mcp','prompt':'task','system_prompt':'system'},worker
            finally:
                worker.cancel();await asyncio.gather(worker,return_exceptions=True)
        async def cli(*args,system_prompt=None,**kwargs):
            entered.set()
            try:await asyncio.sleep(30)
            except asyncio.CancelledError as exc:seen.append(exc.args);raise
        with patch.object(autonomy_native,'runtime_session',runtime),patch('server.autonomy_cli.run_codex_session',cli):
            job=asyncio.create_task(autonomy_native._run_native_session(
                SimpleNamespace(harness='uni_robot_agent',harness_mode='autonomous',provider='openai',model='test'),
                'task','http://127.0.0.1:1/mcp','fixture',lambda _:None))
            await asyncio.wait_for(entered.wait(),1)
            job.cancel('episode_limit')
            with self.assertRaises(asyncio.CancelledError):await job
        self.assertEqual(seen,[('episode_limit',)])


try:
    from server.uni_actor_runtime import LeRobotActorBackend,PolicySession,review_config
    from server.uni_hybrid import start_hybrid
    import uni_robot_agent.services.actor.contracts
except ModuleNotFoundError:
    LeRobotActorBackend=None


@unittest.skipUnless(LeRobotActorBackend is not None,'requires the isolated official actor runtime')
class HybridContractTests(unittest.TestCase):
    def backend(self):
        backend=LeRobotActorBackend.__new__(LeRobotActorBackend)
        backend.model_path='/fixture/pi05';backend.device='cpu';backend.timeout_s=1
        backend.info=SimpleNamespace(policy_rng_seed=0,checkpoint_sha256='a'*64)
        backend.profile=SimpleNamespace(cameras=['head','left_wrist','right_wrist'],
            action_horizon=2,action_fields=list(range(14)),control_frequency_hz=25)
        observation=SimpleNamespace(state=[0.]*14,instruction='task',
            images={n:SimpleNamespace(data='fixture') for n in backend.profile.cameras})
        return backend,observation

    def response(self):
        return {'protocol':'embodied-policy-v1','model':'/fixture/pi05',
                'action_type':'actuator_targets','actions':[[0.]*14]*2}

    def test_declared_seed_and_first_request_reset_are_used(self):
        backend,obs=self.backend();client=Mock()
        client.post.return_value=httpx.Response(200,json=self.response())
        session=PolicySession(client)
        backend._predict(session,obs);backend._predict(session,obs)
        bodies=[call.kwargs['json'] for call in client.post.call_args_list]
        self.assertEqual([b['seed'] for b in bodies],[0,1])
        self.assertEqual([b['reset'] for b in bodies],[True,False])

    def test_wrong_model_protocol_and_nonfinite_values_are_never_accepted(self):
        backend,obs=self.backend()
        changes=[{'model':'another'}, {'protocol':'unknown'}, {'action_type':'pose'},
                 {'actions':[[float('nan')]*14]*2},{'actions':[[True]*14]*2}]
        for change in changes:
            with self.subTest(change=str(change)[:70]):
                client=Mock();client.post.return_value=httpx.Response(200,json={**self.response(),**change}) if 'nan' not in str(change) else Mock(is_success=True,json=lambda:{**self.response(),**change})
                session=PolicySession(client)
                with self.assertRaises(ValueError):backend._predict(session,obs)
                self.assertEqual(session.sequence,0)

    def test_requested_reviewer_never_silently_disappears(self):
        with patch('server.uni_hybrid.LeRobotActorBackend') as actor:
            with self.assertRaisesRegex(ValueError,'不会静默跳过'):
                start_hybrid(None,{'provider':'codex','autonomy_actor_review':True},'')
            actor.assert_not_called()

    def test_local_checkpoint_mismatch_is_rejected_before_service_start(self):
        with patch('server.uni_hybrid.LeRobotActorBackend',return_value=SimpleNamespace(info=SimpleNamespace(checkpoint_sha256='a'*64),close=Mock())):
            with self.assertRaisesRegex(ValueError,'检查点'):
                start_hybrid(None,{'autonomy_actor_review':False,'autonomy_actor_checkpoint_sha256':'b'*64},'')

    def test_provider_construction_failure_closes_reviewer_and_actor_client(self):
        client=Mock();reviewer=Mock()
        binding=SimpleNamespace(reviewer_prompt=None,validate_decision=Mock())
        with patch('uni_robot_agent.services.actor.client.ActorClient',return_value=client),\
             patch('server.uni_hybrid.create_binding',return_value=binding),\
             patch('uni_robot_agent.tools.hybrid.reviewer.ChunkReviewer',return_value=reviewer),\
             patch('uni_robot_agent.tools.hybrid.provider.HybridTools',side_effect=ValueError('fixture failure')):
            with self.assertRaisesRegex(ValueError,'fixture failure'):
                start_hybrid(SimpleNamespace(description=None),{'autonomy_actor_url':'http://127.0.0.1:1',
                    'autonomy_actor_review':False},'')
        reviewer.close.assert_called_once_with();client.close.assert_called_once_with()

    def test_review_vendor_matching_uses_actual_host_boundaries(self):
        for host in ('notaliyuncs.com','moonshot.example.com'):
            settings,_=review_config({'provider':'compatible','base_url':'https://'+host,'model':'fixture'},'fixture-key')
            self.assertIsNone(settings)


if __name__=='__main__':unittest.main()
