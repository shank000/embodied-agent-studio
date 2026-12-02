import json
import unittest

from server.provider_output import capture_output, MAX_TEXT, MAX_CAPTURE_BYTES


def sse(*events):
    return b''.join(b'data: '+json.dumps(event).encode()+b'\n\n' for event in events)


class ProviderOutputTests(unittest.TestCase):
    def test_chat_records_public_content_and_tools_without_unverified_reasoning(self):
        record = capture_output(json.dumps({'choices':[{'message':{
            'content':'Ready', 'reasoning_content':'private-trace',
            'tool_calls':[{'id':'call1','function':{'name':'move','arguments':'{"x":1}'}}],
            'encrypted_content':'private-secret', 'signature':'signature-secret'}}]}).encode())
        self.assertEqual(record['public_text'],'Ready')
        self.assertIsNone(record['reasoning']['text'])
        self.assertEqual(record['public_tool_calls'][0]['name'],'move')
        self.assertNotIn('private-secret',json.dumps(record))
        self.assertNotIn('signature-secret',json.dumps(record))
        self.assertNotIn('private-trace',json.dumps(record))

    def test_responses_sse_final_snapshot_does_not_duplicate_deltas(self):
        payload=sse({'type':'response.output_text.delta','output_index':0,'delta':'Hello'},
            {'type':'response.reasoning_summary_text.delta','output_index':1,'delta':'Check'},
            {'type':'response.output_item.done','output_index':0,'item':{'type':'message','content':[{'type':'output_text','text':'Hello'}]}},
            {'type':'response.completed','response':{'output':[
                {'type':'message','content':[{'type':'output_text','text':'Hello'}]},
                {'type':'reasoning','summary':[{'type':'summary_text','text':'Check'}], 'encrypted_content':'secret'}]}})
        result=capture_output(payload,stream=True)
        self.assertEqual(result['public_text'],'Hello')
        self.assertEqual(result['reasoning']['text'],'Check')
        self.assertNotIn('secret',json.dumps(result))

    def test_interrupted_stream_keeps_actual_partial_output(self):
        result=capture_output(sse(
            {'type':'response.output_text.delta','output_index':0,'delta':'part'},
            {'type':'response.output_text.delta','output_index':0,'delta':'ial'},
            {'type':'response.reasoning_summary_text.delta','output_index':1,'delta':'summary'})+b'data: {',stream=True,complete=False)
        self.assertEqual(result['public_text'],'partial')
        self.assertEqual(result['reasoning']['text'],'summary')
        self.assertEqual(result['output_capture']['status'],'partial')

    def test_anthropic_stream_ignores_signature_and_redacts_credentials(self):
        result=capture_output(sse(
            {'type':'content_block_start','index':0,'content_block':{'type':'thinking','thinking':''}},
            {'type':'content_block_delta','index':0,'delta':{'type':'thinking_delta','thinking':'Check'}},
            {'type':'content_block_delta','index':0,'delta':{'type':'signature_delta','signature':'hidden'}},
            {'type':'content_block_start','index':1,'content_block':{'type':'text','text':''}},
            {'type':'content_block_delta','index':1,'delta':{'type':'text_delta','text':'visible api-secret'}},
            {'type':'content_block_start','index':2,'content_block':{'type':'tool_use','id':'t','name':'move','input':{}}},
            {'type':'content_block_delta','index':2,'delta':{'type':'input_json_delta','partial_json':'{"x":1}'}}),stream=True,secrets=('api-secret',))
        self.assertEqual(result['public_text'],'visible [REDACTED]')
        self.assertIsNone(result['reasoning']['text'])
        self.assertNotIn('Check',json.dumps(result))
        self.assertEqual(result['public_tool_calls'][0]['arguments'],'{"x":1}')
        self.assertNotIn('hidden',json.dumps(result))

    def test_tool_only_and_private_reasoning_are_not_invented_text(self):
        result=capture_output(json.dumps({'output':[
            {'type':'reasoning','encrypted_content':'encrypted'},
            {'type':'custom_tool_call','call_id':'c','name':'exec','input':'await move()'}]}).encode())
        self.assertIsNone(result['public_text'])
        self.assertIsNone(result['reasoning']['text'])
        self.assertEqual(result['public_tool_calls'][0]['arguments'],'await move()')

    def test_bounded_capture_does_not_break_model_response(self):
        result=capture_output(json.dumps({'content':[{'type':'text','text':'x'*(MAX_TEXT+20)}]}).encode())
        self.assertEqual(len(result['public_text']),MAX_TEXT)
        self.assertTrue(result['output_capture']['truncated'])
        self.assertEqual(capture_output(b'x'*(MAX_CAPTURE_BYTES+1))['output_capture']['status'],'limit')
        self.assertEqual(capture_output(b'{"choices":[{"message":42}]}')['output_capture']['status'],'unparsed')

if __name__=='__main__':unittest.main()
