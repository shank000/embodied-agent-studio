"""Real Codex + real MCP + gateway; local fake provider, no inference costs."""
import asyncio
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json,os,tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from server.agent import AgentConfig
from server.autonomy_cli import run_codex_session
from server.autonomy_mcp import robot_endpoint
from server.provider_gateway import ProviderGateway
from tests.test_uni_context_media import picture


@unittest.skipUnless(os.getenv('TIERACT_BACKEND_CLI_TESTS')=='1','opt-in real CLI with local model fixture')
class CameraWireTests(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_three_camera_result_reaches_next_model_as_images(self):
        requests=[];calls=[];events=[];image=picture()
        class Camera:
            def tools(self):return [{'name':'capture_scene','description':'Read the robot cameras',
                'inputSchema':{'type':'object','properties':{},'additionalProperties':False}}]
            async def call(self,name,arguments):
                calls.append(name)
                envelope={'content':[{'type':'image','data':image,'mimeType':'image/png'}]*3+
                    [{'type':'text','text':'calibrated receipt; scene unchanged'}],'isError':False}
                return {'content':[{'type':'text','text':json.dumps(envelope)}],'isError':False}
            async def close(self):pass
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])));requests.append(body)
                message={'role':'assistant','content':'Camera received.'};reason='stop'
                if len(requests)==1:
                    wire=next(t['function']['name'] for t in body['tools'] if t['function']['name'].endswith('exec'))
                    script='const r=await tools.mcp__robot__capture_scene({}); for(const c of r.content){if(c.type==="image") image(c);else if(c.type==="text") text(c.text);}'
                    message={'role':'assistant','content':None,'tool_calls':[{'id':'camera-call','type':'function',
                        'function':{'name':wire,'arguments':json.dumps({'input':script})}}]};reason='tool_calls'
                data=json.dumps({'id':'fixture','model':'fixture-model','choices':[{'index':0,'message':message,'finish_reason':reason}],
                    'usage':{'prompt_tokens':10,'completion_tokens':10,'total_tokens':20}}).encode()
                self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        http=ThreadingHTTPServer(('127.0.0.1',0),Handler);Thread(target=http.serve_forever,daemon=True).start()
        self.addCleanup(http.server_close);self.addCleanup(http.shutdown)
        config=AgentConfig(provider='codex',harness='uni_robot_agent',harness_mode='autonomous',model='gpt-6-astra',
            router={'enabled':True,'targets':[{'id':'test','weight':1,'provider':'compatible','model':'fixture-model',
            'api_key':'test-only','base_url':f'http://127.0.0.1:{http.server_port}','timeout_s':30}]},timeout_s=30)
        async with robot_endpoint(Camera(),token='test-mcp') as (url,_),ProviderGateway(config) as gateway:
            with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'CODEX_HOME':folder}):
                result=await asyncio.wait_for(run_codex_session(gateway.client_config(config),'Capture the scene.',url,'test-mcp',events.append,
                    tool_names=('capture_scene',),system_prompt='Use the robot camera and inspect the images.'),60)
        self.assertEqual(result['status'],'completed')
        self.assertEqual(calls,['capture_scene'],repr(requests[-1]['messages'][-2:])[:2000])
        self.assertEqual(len(requests),2)
        parts=[p for m in requests[1]['messages'] for p in (m.get('content') or []) if isinstance(p,dict)]
        images=[p for p in parts if p.get('type')=='image_url']
        self.assertEqual(len(images),3,repr([(m['role'],str(m.get('content'))[:120],len(str(m.get('content')))) for m in requests[1]['messages'][-3:]]))
        self.assertTrue(all(p['image_url']['url']=='data:image/png;base64,'+image for p in images))
        self.assertIn('calibrated receipt',json.dumps(requests[1]))
        self.assertNotIn(image,json.dumps(events))


if __name__=='__main__':unittest.main()
