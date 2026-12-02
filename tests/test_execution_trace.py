import unittest
from server.execution_trace import execution_trace, tool_interactions


class ExecutionTraceTests(unittest.TestCase):
    def test_overlapping_requests_keep_times_and_missing_history_is_not_invented(self):
        events=[{'event':'start','timestamp':'2026-11-05T00:00:00+00:00','data':{}}]
        calls=[{'call_id':'a','round':1,'model':'one','started_at':'2026-11-05T00:00:01+00:00','ended_at':'2026-11-05T00:00:05+00:00','inference_s':4,'status':'complete'},
               {'call_id':'b','round':1,'model':'two','started_at':'2026-11-05T00:00:03+00:00','ended_at':'2026-11-05T00:00:06+00:00','inference_s':3,'status':'error'}]
        trace=execution_trace(events,calls)
        self.assertEqual([(s['start_s'],s['end_s']) for s in trace['spans']],[(1,5),(3,6)])
        self.assertFalse(trace['phase_timing_available'])

    def test_tool_errors_and_interrupted_spans_remain_explicit(self):
        def event(kind,t,data):return {'event':kind,'timestamp':f'2026-11-05T00:00:0{t}+00:00','data':data}
        events=[event('start',0,{}),event('tool_call',1,{'round':1,'name':'look'}),
                event('tool_error',2,{'round':1,'name':'look','message':'service failure'}),
                event('tool_call',3,{'round':2,'name':'act'}),event('finish',6,{})]
        rows=execution_trace(events,[])['spans']
        self.assertEqual([s['status'] for s in rows],['error','interrupted'])
        self.assertEqual(rows[0]['error'],'service failure')
        self.assertEqual(rows[1]['end_s'],6)

    def test_physical_rejection_is_not_displayed_as_success(self):
        events=[{'event':'start','timestamp':'2026-11-05T00:00:00+00:00','data':{}},
                {'event':'phase_end','timestamp':'2026-11-05T00:00:02+00:00','data':{'span_id':'1:phase:2','round':1,'phase':'execution','label':'move_tcp','started_at':'2026-11-05T00:00:01+00:00','ended_at':'2026-11-05T00:00:02+00:00','duration_s':1,'status':'complete'}},
                {'event':'execution','data':{'round':1,'result':'IK/动作被拒绝：关节限制'}}]
        row=execution_trace(events,[])['spans'][0]
        self.assertEqual(row['label'],'move_tcp');self.assertEqual(row['status'],'error')
        self.assertIn('关节限制',row['error'])

    def test_repeated_tools_keep_individual_intervals_and_explicit_receipts(self):
        def e(kind, time, **data):
            return {'event':kind, 'timestamp':f'2026-11-05T00:00:0{time}+00:00', 'data':data}
        events = [e('start',0), e('tool_call',1,round=7,name='move',tool_call_id='a',arguments={'robot':'left'}),
                  e('tool_call',2,round=7,name='move',tool_call_id='b',arguments={'robot':'right'}),
                  e('tool_result',3,round=7,name='move',result='ambiguous receipt'),
                  e('tool_result',4,round=7,tool_call_id='b',result='right arm receipt'),
                  e('tool_error',5,round=7,name='move',tool_call_id='a',message='left arm failure')]
        tools = tool_interactions(events)
        self.assertEqual([t['key'] for t in tools], ['tool:7:1','tool:7:2','tool:7:3'])
        self.assertEqual(tools[0]['receipt']['data']['message'], 'left arm failure')
        self.assertEqual(tools[1]['receipt']['data']['result'], 'right arm receipt')
        self.assertIsNone(tools[2]['request'])
        spans = execution_trace(events, [])['spans']
        self.assertEqual([(s['id'],s['start_s'],s['end_s'],s['status']) for s in spans],
                         [('tool:7:1',1,5,'error'),('tool:7:2',2,4,'complete')])
