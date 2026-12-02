import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from server.pi_evidence import ActorJournal, JournalReader
from server.pi_actor_events import ActorEvents


class PiEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.log = ActorJournal()
        self.log.feed({'event': 'start'})
        self.event('hybrid_actor', model='pi05-community')

    def event(self, kind, **data):
        self.log.feed({'event': 'harness_event', 'data': {'type': kind, **data}})

    def submit(self, job='job1', token='req1'):
        self.event('tool_call', name='actor_act', round=13, tool_call_id=token)
        self.event('tool_result', name='actor_act', round=13, tool_call_id=token,
                   result={'content': [{'text': json.dumps({'job_id': job, 'status': 'queued'})}]})

    def result(self, receipt, number=313):
        self.event('tool_call', name='wait_for_tool', round=number, tool_call_id='wait', arguments={'job_id': 'job1'})
        self.event('tool_result', name='wait_for_tool', round=number, tool_call_id='wait', result=receipt)

    def test_ready_is_not_a_call(self):
        self.assertEqual(self.log.public(True)['state'], 'not_called')
        self.log.feed({'event': 'finish'})
        self.assertEqual(self.log.public(False)['acknowledged'], 0)

    def test_queue_at_end_is_not_proof_of_inference(self):
        self.submit()
        self.assertEqual(self.log.public(True)['state'], 'queued')
        row = self.log.public(False)
        self.assertEqual(row['state'], 'unconfirmed')
        self.assertIsNone(row['acknowledged'])
        self.log.feed({'event': 'finish'})
        self.assertFalse(self.log.public(True)['live'])

    def test_receipts_and_prediction_are_deduplicated(self):
        self.event('pi_actor_evidence', phase='predicted', job_id='job1', model='pi05-community')
        self.submit()
        receipt = {'execution': {'acknowledged_commands': 150, 'executed_actions': 150}, 'call_ok': True}
        self.result({'status': 'succeeded', 'output': {'text': json.dumps(receipt)}})
        self.result(receipt, number=314)
        row = self.log.public(False)
        self.assertEqual((row['state'], row['acknowledged'], len(row['calls'])), ('executed', 150, 1))
        self.assertEqual((row['calls'][0]['round'], row['calls'][0]['receipt_round']), (13,313))

    def test_reviewer_stop_and_failed_validation_are_distinct(self):
        self.submit()
        self.result({'call_ok':True, 'execution':{'acknowledged_commands':0, 'no_execution':True, 'stop_reason':'stop'}})
        self.event('tool_call', name='actor_act', round=314, tool_call_id='bad')
        self.event('tool_result', name='actor_act', round=314, tool_call_id='bad', result={'call_ok':False,'validation':{'errors':['invalid']}})
        self.log.feed({'event': 'finish'})
        row = self.log.public(False)
        self.assertEqual([r['state'] for r in row['calls']], ['inferred','failed'])
        self.assertEqual(row['acknowledged'], 0)

    def test_inference_in_flight_missing_ack_and_partial_execution(self):
        self.submit()
        self.event('pi_actor_evidence', phase='predicted', job_id='job1', model='pi05-community')
        self.assertEqual(self.log.public(True)['state'],'reviewing')
        self.result({'call_ok':False,'error_stage':'reviewer','execution':{'acknowledged_commands':0,'execution_uncertain':True}})
        self.assertIsNone(self.log.public(False)['acknowledged'])
        self.result({'call_ok':False,'error_stage':'reviewer','execution':{'acknowledged_commands':75,'execution_uncertain':True}})
        row=self.log.public(False)
        self.assertEqual((row['state'],row['acknowledged'],row['partial']),('executed',75,True))

    def test_batch_and_multiple_calls_in_one_round(self):
        self.submit(); self.submit('job2',token='req2')
        self.event('tool_result', name='wait_for_tools', round=38, tool_call_id='many',
                   result={'results':[{'job_id':k, 'output':{'call_ok':True,'execution':{'acknowledged_commands':n}}}
                                      for k,n in [('job1',4),('job2',7)]]})
        row=self.log.public(False)
        self.assertEqual((len(row['calls']),row['acknowledged']), (2,11))

    def test_other_actor_and_missing_model(self):
        self.event('hybrid_actor',model='other'); self.submit()
        self.log.feed({'event': 'finish'})
        self.assertEqual(self.log.public(False)['state'],'not_called')
        self.event('hybrid_actor',model=''); self.submit('job2',token='req2')
        self.assertEqual(self.log.public(False)['state'],'unconfirmed')

    def test_incremental_partial_line_and_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'journal'
            path.write_bytes(b'{"event":"start"}\n{"event":"harness_event","data":{"type":"hybrid_actor","model":"pi05-community"}}\n')
            reader=JournalReader()
            self.assertEqual(reader.read(path,True)['state'],'not_called')
            mark=reader.offset
            with path.open('ab') as out:out.write(b'{"event":"har')
            reader.read(path,True)
            self.assertEqual(reader.offset,mark)
            with path.open('ab') as out:out.write(b'ness_event","data":{"type":"pi_actor_evidence","phase":"started","job_id":"j","model":"pi05-community"}}\n')
            self.assertEqual(reader.read(path,True)['state'],'queued')
            self.assertEqual(len(reader.read(path,True)['calls']),1)
            replacement=path.with_name('other')
            replacement.write_bytes(b'{"event":"start"}\n{"event":"finish"}\n'); replacement.replace(path)
            self.assertEqual(reader.read(path,False)['state'],'not_called')

    def test_observer_preserves_prediction_and_omits_sensitive_payloads(self):
        frames=[]
        class Actor:
            info=types.SimpleNamespace(model='pi05-community')
            def predict(self,value):return value
        listener=ActorEvents(Actor(),frames.append)
        api=types.ModuleType('uni_robot_agent.execution'); api.current_execution_id=lambda:'ticket'
        with patch.dict(sys.modules,{'uni_robot_agent.execution':api}):
            obj={'private_observation':'not logged'}
            self.assertIs(listener.predict(obj),obj)
        self.assertEqual(frames,[{'type':'pi_actor_evidence','phase':'predicted','job_id':'ticket','model':'pi05-community'}])
        event=types.SimpleNamespace(phase='finished',tool_name='actor_act',job_id='ticket',execution_id='ticket',
            output=types.SimpleNamespace(extra={'execution':{'acknowledged_commands':2,'raw_observation':'not logged'}},success=True))
        listener.on_tool_event(event)
        self.assertEqual(frames[-1]['execution'],{'acknowledged_commands':2})
        event.tool_name='execute_action';listener.on_tool_event(event)
        self.assertEqual(len(frames),2)

    def test_official_executor_links_prediction_and_feedback_by_ticket(self):
        try:
            from uni_robot_agent.execution.scheduler import ToolExecutionPolicy
            from uni_robot_agent.tools.toolkit import ToolDef, ToolOutput
        except ModuleNotFoundError:
            self.skipTest('requires the installed uni-robot-agent environment')
        from server.robot_harness_worker import UniBridge

        class Actor:
            info = types.SimpleNamespace(model='pi05-community')
            def predict(self, observation):
                return observation

        runner = types.SimpleNamespace()
        def act():
            runner.actor.predict({'image': 'fixture'})
            return ToolOutput(extra={'execution': {'acknowledged_commands': 3}})

        domain = types.SimpleNamespace(
            episode=types.SimpleNamespace(task_success=False),
            hybrid=types.SimpleNamespace(client=Actor(), provider=types.SimpleNamespace(runner=runner)),
            tool_defs=[ToolDef('actor_act', {'name': 'actor_act', 'description': 'fixture',
                       'input_schema': {'type': 'object', 'properties': {}}}, act, provider_id='fixture')],
            policies={'actor_act': ToolExecutionPolicy(resource_key='episode', return_mode='background',
                                                       concurrency='exclusive', mutates_world=True)})
        bridge=UniBridge(None, [], None)
        frames=[]
        with patch('server.robot_harness_worker.emit', frames.append):
            bridge.attach(domain)
            try:
                ticket=bridge.executor.call('actor_act', {})
                result=bridge.executor.job_result(ticket.job_id, timeout=5)
                self.assertEqual(result.output.extra['execution']['acknowledged_commands'],3)
            finally:
                bridge.executor.close()
        records=[event for event in frames if event['type']=='pi_actor_evidence']
        self.assertEqual([r['phase'] for r in records], ['started','predicted','finished'])
        self.assertTrue(all(record['job_id']==ticket.job_id for record in records))
        self.assertEqual(records[-1]['execution']['acknowledged_commands'],3)
