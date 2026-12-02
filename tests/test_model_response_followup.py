import json
import unittest
import httpx
from unittest.mock import patch
from server.provider_chat_codec import decode_response, parse_response, ResponseConversionError, response_diagnostic
from server.connection_probe import _inference_check, probe_agent_connection
from server.agent import AgentConfig
import asyncio

class ResponseCompatibilityTests(unittest.TestCase):
    def test_multiline_sse_crlf_bom_comments_and_usage(self):
        raw = ('\ufeff: heartbeat\r\n\r\nevent: message\r\ndata: {"id":"x", "model":"qwen",\r\ndata: "choices":[{"delta":{"content":"OK"}}]}\r\n\r\n'
               'data: {"choices":[],"usage":{"prompt_tokens":4,"completion_tokens":1}}\r\n\r\ndata: [DONE]\r\n\r\n').encode()
        body=json.loads(decode_response(raw,{}))
        self.assertEqual(body['output'][0]['content'][0]['text'],'OK')
        self.assertEqual(body['model'],'qwen')
        self.assertEqual(body['usage']['input_tokens'],4)

    def test_truncated_stream_does_not_execute_partial_tool(self):
        raw=b'data: {"choices":[{"delta":{"tool_calls":[{"id":"a","function":{"name":"move","arguments":"{"}}]}}]}\n\n'
        with self.assertRaises(ResponseConversionError) as caught:decode_response(raw,{})
        self.assertEqual(caught.exception.code,'incomplete_stream')

    def test_length_termination_is_not_claimed_complete(self):
        raw=json.dumps({'choices':[{'finish_reason':'length','message':{'content':'partial'}}]}).encode()
        body=json.loads(decode_response(raw,{}));self.assertEqual(body['status'],'incomplete')
        stream=decode_response(raw,{'responses_stream':True});self.assertIn(b'response.incomplete',stream);self.assertNotIn(b'response.completed',stream)

    def test_token_limited_tool_never_emits_executable_completion(self):
        for reason in ('length', 'content_filter'):
            raw=json.dumps({'choices':[{'finish_reason':reason,'message':{'tool_calls':[
                {'id':'move-1','function':{'name':'move','arguments':'{"position":'}}]}}]}).encode()
            with self.assertRaises(ResponseConversionError) as caught:
                decode_response(raw,{'responses_stream':True})
            self.assertEqual(caught.exception.code,'incomplete_tool_call')

    def test_diagnostics_never_copy_provider_content(self):
        secret='private-token-in-error-and-output'
        for payload in ({'error':{'message':secret}}, {'choices':[],'output':secret}):
            raw=json.dumps(payload).encode()
            with self.assertRaises(ResponseConversionError) as caught:parse_response(raw)
            diagnostic=response_diagnostic(caught.exception,raw)
            self.assertNotIn(secret,json.dumps(diagnostic));self.assertEqual(diagnostic['format'],'json')
        with self.assertRaises(ResponseConversionError):parse_response(b'data: {"usage":{"total_tokens":1}}\n\ndata: [DONE]\n\n')

    def test_probe_rejects_http_success_without_model_response(self):
        for raw in (b'<html>Login</html>',b'{"ok":true}',b'{"error":{"message":"invalid key"}}'):
            state,_=_inference_check(httpx.Response(200,content=raw),'compatible','fixture-key')
            self.assertEqual(state,'error')
        response=httpx.Response(200,json={'choices':[{'message':{'content':'OK'}}]})
        self.assertEqual(_inference_check(response,'compatible','key')[0],'ok')

    def test_login_configuration_is_warning_not_inference_success(self):
        config=AgentConfig(provider='codex',harness='codex_cli',model='fixture')
        with patch('server.codex_auth.codex_login_status',return_value={'authenticated':None,'message':'配置存在'}):
            result=asyncio.run(probe_agent_connection(config))
        self.assertFalse(result['ok']);self.assertEqual(result['checks'][0]['status'],'warning')

if __name__=='__main__':unittest.main()
