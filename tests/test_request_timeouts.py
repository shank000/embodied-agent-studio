import asyncio
import unittest
import httpx
from server.agent import AgentConfig
from server.provider_gateway import ProviderGateway, _timeout_detail, _read_chat_body


class Recorder:
    def __init__(self):self.ends=[]
    def begin_inference(self,*args):pass
    def end_inference(self,value):self.ends.append(value)


class RequestTimeoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_complete_sse_does_not_wait_for_hanging_http_close(self):
        import json
        event={'id':'test','model':'test','choices':[{'index':0,'delta':{'content':'ok'},'finish_reason':'stop'}]}
        data=b'data: '+json.dumps(event).encode()+b'\r\n\r\ndata: [DONE]\r\n\r\n'
        class Body(httpx.AsyncByteStream):
            async def __aiter__(self):
                for byte in data:yield bytes([byte])
                raise httpx.RemoteProtocolError('proxy did not terminate chunked HTTP')
        response=httpx.Response(200,headers={'content-type':'text/event-stream'},stream=Body());outcome={}
        try:
            received=await _read_chat_body(response,outcome)
            self.assertEqual(received,data);self.assertEqual(outcome['stream_completion'],'sse_done')
        finally:await response.aclose()

    async def test_partial_sse_is_not_accepted_when_transport_breaks(self):
        class Body(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
                raise httpx.RemoteProtocolError('interrupted')
        response=httpx.Response(200,stream=Body())
        try:
            with self.assertRaises(httpx.RemoteProtocolError):await _read_chat_body(response,{})
        finally:await response.aclose()

    def config(self):
        return AgentConfig(provider='compatible',model='qwen-fixture',base_url='https://fixture.invalid/v1',
            api_key='test-key',harness='uni_robot_agent',harness_mode='autonomous',timeout_s=120)

    async def test_partial_output_timeout_is_classified_without_replaying_or_executing(self):
        calls=[];closed=[];log=Recorder();config=self.config()
        class SlowBody(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'{"choices":[{"message":{"tool_calls":['
                await asyncio.sleep(2)
            async def aclose(self):closed.append(True)
        async def upstream(request):
            calls.append(request)
            return httpx.Response(200,headers={'content-type':'application/json'},stream=SlowBody())
        async with ProviderGateway(config,log=log) as gateway:
            await gateway._client.aclose();gateway._client=httpx.AsyncClient(transport=httpx.MockTransport(upstream))
            gateway.direct_target.timeout_s=.08
            client=gateway.client_config(config)
            async with httpx.AsyncClient() as http:
                response=await http.post(client.base_url+'/responses',headers={'Authorization':'Bearer '+gateway.token},
                    json={'model':'qwen-fixture','input':'test'})
        self.assertEqual(response.status_code,504);self.assertEqual(len(calls),1);self.assertTrue(closed)
        detail=response.json()['error'];self.assertEqual(detail['code'],'model_response_timeout')
        self.assertEqual(detail['phase'],'response_body');self.assertNotIn('连接超时',detail['message'])
        self.assertNotIn('tool_calls',response.text)
        self.assertEqual(log.ends[0]['error_type'],'model_response_timeout')
        self.assertFalse(log.ends[0]['response_complete']);self.assertIsNone(log.ends[0]['usage'])

    async def test_router_target_300s_is_not_cut_off_by_parent_120s(self):
        config=self.config();config.router.enabled=True
        from server.model_router import RouterTarget
        config.router.targets=[RouterTarget(id='slow',weight=1,provider='compatible',model='qwen-fixture',
            base_url='https://fixture.invalid/v1',api_key='test-key',timeout_s=300)]
        async with ProviderGateway(config) as gateway:
            client=gateway.client_config(config)
            self.assertEqual(client.timeout_s,300)
            self.assertEqual(client._gateway_response_wait_s,310)
            self.assertEqual(config.timeout_s,120);self.assertEqual(config.router.targets[0].timeout_s,300)
            self.assertNotIn('_gateway_response_wait_s',client.model_dump())

    def test_connection_timeout_has_a_different_cause(self):
        connect=_timeout_detail(httpx.ConnectTimeout('secret must not leak'),'connect',300)
        read=_timeout_detail(httpx.ReadTimeout('secret must not leak'),'response_body',300)
        self.assertEqual(connect['code'],'connect_timeout');self.assertEqual(read['code'],'model_response_timeout')
        self.assertNotIn('secret',str(connect)+str(read))


if __name__=='__main__':unittest.main()
