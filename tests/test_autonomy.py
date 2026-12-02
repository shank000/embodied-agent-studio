"""Native harness ownership, real MCP transport, accounting and compatibility."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx
from pydantic import ValidationError

from server.agent import AgentConfig, AgentController, AgentStart, invoke_agent_action
from server.autonomy import SessionTelemetry, run_autonomous
from server.autonomy_mcp import robot_endpoint
from server.autonomy_tools import RobotToolSession
from server.runlog import RunLog
from tests.test_autonomy_tools import Worker, pose


async def rpc(client, url, token, method, params=None, ident=1):
    response = await client.post(url, headers={'Authorization': 'Bearer '+token,
        'Accept': 'application/json, text/event-stream'}, json={
        'jsonrpc':'2.0', 'id':ident, 'method':method, 'params':params or {}})
    response.raise_for_status()
    return response.json()


class AutonomousConfigurationTests(unittest.TestCase):
    def test_mode_is_independent_and_old_configs_keep_action_semantics(self):
        self.assertEqual(AgentConfig().harness_mode, 'action')
        for harness, provider in [('codex_cli','codex'),('claude_code','anthropic'),('dsh','compatible')]:
            self.assertEqual(AgentConfig(harness=harness,provider=provider,harness_mode='autonomous').harness_mode,'autonomous')
        for harness in ('workbench','http'):
            with self.assertRaises(ValidationError):
                AgentConfig(harness=harness,provider='openai',model='fixture',harness_url='http://localhost/agent',harness_mode='autonomous')

    def test_tool_credentials_follow_identity_and_never_enter_serialized_recipes(self):
        controller = AgentController(None)
        tool = {'name':'vision','kind':'perception','endpoint':'http://localhost/tool','model':'vision',
                'description':'Read image','api_key':'private-tool-key'}
        config = AgentConfig(autonomy_tools=[tool],harness_mode='autonomous')
        controller.configure(config)
        self.assertNotIn('private-tool-key', config.model_dump_json())
        public = controller.public_config()
        self.assertTrue(public['autonomy_tools'][0]['has_api_key'])
        self.assertNotIn('api_key', public['autonomy_tools'][0])
        controller.configure(AgentConfig(autonomy_tools=[{**tool,'api_key':''}],harness_mode='action'))
        self.assertEqual(controller.config.autonomy_tools[0].api_key.get_secret_value(),'private-tool-key')
        controller.configure(AgentConfig(autonomy_tools=[{**tool,'api_key':'','endpoint':'http://localhost/new'}]))
        self.assertFalse(controller.public_config()['autonomy_tools'][0]['has_api_key'])
        with self.assertRaises(ValidationError): AgentConfig(provider='openai', model='fixture', autonomy_tools=[tool,tool])


class AutonomousLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.worker = Worker()
        self.config = AgentConfig(harness='codex_cli', provider='openai', model='fixture',
                                  api_key='fixture', harness_mode='autonomous')
        self.owner = SimpleNamespace(worker=self.worker, _accepting=True, observation_id=0,
            state={'active':True,'status':'thinking','task':'Move twice, then verify.', 'history':[],
                   'round':0,'max_rounds':None,'max_sim_time_s':30,'max_environment_steps':30,'evaluator_stop':True})
        self.log = RunLog('agent', {'harness':'codex_cli','harness_mode':'autonomous'}, directory=Path(self.tmp.name))

    async def asyncTearDown(self):
        self.log.finish({'status':self.owner.state['status']})

    async def test_authenticated_mcp_validates_and_executes_real_robot_tools(self):
        session = RobotToolSession(self.owner,self.config,self.log,self.worker.snapshot)
        async with robot_endpoint(session) as (url,token), httpx.AsyncClient(trust_env=False) as client:
            denied = await client.post(url,json={'jsonrpc':'2.0','id':1,'method':'tools/list'})
            self.assertEqual(denied.status_code,401)
            listing = await rpc(client,url,token,'tools/list')
            self.assertIn('observe',[tool['name'] for tool in listing['result']['tools']])
            result = await rpc(client,url,token,'tools/call',{'name':'observe','arguments':{}})
            data=json.loads(result['result']['content'][0]['text'])
            ident=data['observation']['observation_id']
            invalid = await rpc(client,url,token,'tools/call',{'name':'execute_action','arguments':{'observation_id':ident,'action':pose(position_m=['bad',0,0])}})
            self.assertTrue(invalid['result']['isError']);self.assertEqual(len(self.worker.motions),0)
            result = await rpc(client,url,token,'tools/call',{'name':'execute_action','arguments':{'observation_id':ident,'action':pose()}})
            self.assertFalse(result['result'].get('isError'),result);self.assertEqual(len(self.worker.motions),1)
            self.assertNotIn('object_secret_xyz',json.dumps(result))
        self.assertTrue(session.finished.is_set())

    async def test_final_prose_is_not_success_and_usage_not_double_counted(self):
        async def adapter(config,prompt,url,token,on_event):
            async with httpx.AsyncClient(trust_env=False) as client:
                await rpc(client,url,token,'tools/call',{'name':'observe','arguments':{}})
            on_event({'type':'model_output','content':'Task completed!','usage_scope':'harness_session',
                      'usage':{'input_tokens':12,'output_tokens':5}})
            return {'content':'Task completed!'}
        with patch('server.autonomy_cli.run_codex_session',adapter):
            await run_autonomous(self.owner,self.config,self.log,deepcopy(self.worker.snapshot))
        self.assertEqual(self.owner.state['status'],'unverified')
        events=[json.loads(line) for line in self.log.path.read_text(encoding='utf-8').splitlines()]
        calls=[row['data'] for row in events if row['event']=='inference']
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0]['total_tokens'],17)
        self.assertIsNone(calls[0]['inference_s'])
        self.assertEqual(calls[0]['usage_scope'],'harness_session')
        self.assertEqual(self.log.timing_snapshot()['timing']['inference_unknown_calls'],1)

    async def test_cancel_revokes_tools_and_cancels_cli(self):
        entered=asyncio.Event();cancelled=asyncio.Event();endpoint={}
        async def adapter(config,prompt,url,token,on_event):
            self.assertEqual(self.worker.commands[0],{'action':'pause','value':True})
            endpoint.update(url=url,token=token);entered.set()
            try: await asyncio.Future()
            finally: cancelled.set()
        with patch('server.autonomy_cli.run_codex_session',adapter):
            task=asyncio.create_task(run_autonomous(self.owner,self.config,self.log,deepcopy(self.worker.snapshot)))
            await asyncio.wait_for(entered.wait(),5)
            self.owner._accepting=False;task.cancel()
            with self.assertRaises(asyncio.CancelledError):await task
        self.assertTrue(cancelled.is_set());self.assertEqual(self.worker.motions,[])
        async with httpx.AsyncClient(trust_env=False) as client:
            with self.assertRaises(httpx.TransportError):await rpc(client,endpoint['url'],endpoint['token'],'tools/call',{'name':'observe'})

    async def test_session_deadline_cancels_cli_without_a_tool_call(self):
        cancelled=asyncio.Event()
        async def adapter(config,prompt,url,token,on_event):
            try: await asyncio.Future()
            finally: cancelled.set()
        # Shorten the clock only inside this lifecycle test; API validation still
        # requires a positive user-configured budget of at least 15 seconds.
        config=self.config.model_copy(update={'autonomy_timeout_s':.04})
        with patch('server.autonomy_cli.run_codex_session',adapter):
            await run_autonomous(self.owner,config,self.log,deepcopy(self.worker.snapshot))
        self.assertTrue(cancelled.is_set());self.assertEqual(self.worker.motions,[])
        self.assertEqual(self.owner.state['status'],'limit')

    async def test_failed_environment_interrupts_thinking(self):
        async def adapter(config,prompt,url,token,on_event):
            self.worker.snapshot.update(ready=False,error='render worker disconnected')
            await asyncio.Future()
        with patch('server.autonomy_cli.run_codex_session',adapter):
            await asyncio.wait_for(run_autonomous(self.owner,self.config,self.log,deepcopy(self.worker.snapshot)),5)
        self.assertEqual(self.owner.state['status'],'error')
        self.assertIn('disconnected',self.owner.state['message'])

    async def test_one_action_paths_cannot_silently_use_autonomous_config(self):
        with self.assertRaisesRegex(ValueError,'完整 Agent'):
            await invoke_agent_action(self.config,'prompt',[])
        controller=AgentController(self.worker);controller.config=self.config
        with patch('server.agent.validate_agent_access'):
            with self.assertRaisesRegex(ValueError,'连续接管'):
                await controller.start(AgentStart(task='test',one_round=True))
        self.assertFalse(self.worker.commands)

    async def test_dsh_request_timing_excludes_tool_time(self):
        trace=SessionTelemetry(self.owner,AgentConfig(harness='dsh',provider='compatible',harness_mode='autonomous'),self.log,{})
        trace.event({'type':'model_start','call_id':'a'})
        trace.event({'type':'model_output','call_id':'a','inference_s':.2,'usage':{'input_tokens':10,'output_tokens':4},'reasoning':'Public summary'})
        await asyncio.sleep(.02)
        trace.event({'type':'model_start','call_id':'b'})
        trace.event({'type':'model_output','call_id':'b','inference_s':.3,'usage':{'input_tokens':14,'output_tokens':3}})
        trace.close('complete')
        self.assertAlmostEqual(self.log.timing_snapshot()['timing']['inference_elapsed_s'],.5)
        self.assertEqual(self.log._inference_count,2)

    async def test_partial_cli_output_followed_by_error_keeps_failure_status(self):
        trace=SessionTelemetry(self.owner,self.config,self.log,{})
        trace.event({'type':'model_output','status':'incomplete','usage':None,'content':'partial plan'})
        trace.event({'type':'session_end','status':'error','reason':'model service 503'})
        trace.close('error','model service 503')
        calls=[json.loads(line)['data'] for line in self.log.path.read_text(encoding='utf-8').splitlines()
               if json.loads(line)['event']=='inference']
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0]['status'],'error')
        self.assertEqual(calls[0]['public_text'],'partial plan')
        self.assertIn('503',calls[0]['error'])

    async def test_late_model_start_does_not_overwrite_environment_outcome(self):
        trace=SessionTelemetry(self.owner,AgentConfig(harness='dsh',provider='compatible',harness_mode='autonomous'),self.log,{})
        for status in ('verified','failed','error','limit','unverified','stopped'):
            self.owner.state.update(status=status,message='Environment result')
            trace.event({'type':'model_start','call_id':status})
            self.assertEqual(self.owner.state['status'],status)
            self.assertEqual(self.owner.state['message'],'Environment result')
        trace.close('cancelled')

    async def test_controller_summary_keeps_unreported_inference_time_unknown(self):
        worker = self.worker
        original = worker.execute
        async def execute(command):
            if command['action'] in ('record_start','record_stop'): return {}
            return await original(command)
        worker.execute = execute
        controller=AgentController(worker);controller.config=self.config
        controller.state={**self.owner.state,'record_video':False,'message':'Starting'}
        async def execute_session(owner,config,log,initial,policy):
            trace=SessionTelemetry(owner,config,log,{})
            trace.event({'type':'model_output','content':'No timing returned','usage':{'input_tokens':10,'output_tokens':2}})
            trace.close('complete');owner.state['status']='unverified'
        def make_log(kind,metadata,secrets,**kwargs):
            return RunLog(kind,metadata,secrets,directory=Path(self.tmp.name),**kwargs)
        with patch('server.autonomy.run_autonomous',execute_session),patch('server.agent.RunLog',make_log):
            await controller.run(False)
        self.assertIsNone(controller.state['metrics']['inference_s'])
        self.assertIsNone(controller.state['metrics']['mean_inference_s'])
        self.assertEqual(controller.state['metrics']['inference_unknown_calls'],1)


if __name__=='__main__': unittest.main()
