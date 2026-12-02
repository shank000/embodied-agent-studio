"""Official dsh autonomous sessions: callbacks, cancellation and real MCP loop."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pydantic import SecretStr

from server.autonomy_dsh import run_dsh_session
from tests.test_dsh_harness import cameras


MODEL_KEY = 'autonomous-model-fixture-key'
MCP_KEY = 'autonomous-mcp-fixture-key'


def configuration(provider='compatible', base_url='http://127.0.0.1:1/v1'):
    return SimpleNamespace(provider=provider, base_url=base_url, model='fixture',
        api_key=SecretStr(MODEL_KEY), reasoning='high', deepseek_thinking='enabled',
        timeout_s=15, max_output_tokens=2048, autonomy_timeout_s=180)


SCRIPT = '''import json, os, sys, time
from pathlib import Path
capture, mode = sys.argv[1:3]
args=sys.argv[3:]
record={'patch':Path(args[args.index('--patch')+1]).read_text(encoding='utf-8'),
        'argv':args,'model_key':os.environ.get('EMBODIWORKS_DSH_API_KEY'),
        'mcp_auth':os.environ.get('EMBODIWORKS_MCP_AUTHORIZATION'),
        'ambient_key':os.environ.get('UNRELATED_API_KEY'),'cwd':os.getcwd(),'requests':[]}
def emit(obj):print(json.dumps(obj),flush=True)
def event(session,seq,kind,data,stamp):
 emit({'method':'session.event','params':{'sessionId':session,'event':{'seq':seq,'type':kind,'data':data,'time':stamp}}})
for line in sys.stdin:
 request=json.loads(line);record['requests'].append(request)
 Path(capture).write_text(json.dumps(record),encoding='utf-8')
 method=request['method'];params=request.get('params',{})
 if method=='initialize':emit({'id':request['id'],'result':{'serverInfo':{'name':'deepseek-harness-sdk-runtime'}}})
 elif method=='session/prompt':
  session=params['sessionId'];emit({'id':request['id'],'result':{'messageId':'task'}})
  if mode=='hang':time.sleep(60)
  if mode=='error':
   print('original fixture failure '+os.environ['EMBODIWORKS_DSH_API_KEY']+' '+os.environ['EMBODIWORKS_MCP_AUTHORIZATION'],file=sys.stderr,flush=True)
   sys.exit(3)
  for step in (1,2):
   event(session,step*10,'step/start',{'turn':1,'step':step},step*1000)
   content=[{'type':'text','text':'Plan then verify '+str(step)},{'type':'reasoning','text':'Public fixture summary'}]
   if step==1:content.append({'type':'tool-call','id':'robot-call','name':'mcp__robot__observe','arguments':'{}'})
   event(session,step*10+1,'assistant/message',{'turn':1,'step':step,'message':{'content':content,'source':{'model':'fixture'}},
     'usage':{'inputTokens':100,'outputTokens':20,'totalTokens':120} if step==1 or mode!='missing' else None},step*1000+100)
   if step==1:
    event(session,12,'tool/call',{'turn':1,'step':step,'callId':'robot-call','name':'mcp__robot__observe','arguments':'{}'},1200)
    event(session,13,'tool/result',{'turn':1,'step':step,'message':{'toolCallId':'robot-call','content':[{'type':'text','text':'fresh observation'}],'isError':False}},1800)
  event(session,30,'turn/end',{'turn':1,'reason':{'kind':'completed'}},2200)
 elif method=='session/wait':emit({'id':request['id'],'result':{}})
 elif method=='shutdown':emit({'id':request['id'],'result':{}});break
'''


class DshAutonomyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.script = self.root / 'sdk_fixture.py'
        self.script.write_text(SCRIPT, encoding='utf-8')
        self.capture = self.root / 'capture.json'
        self.processes = []
        self.events = []

    async def run_fixture(self, mode='ok'):
        original = asyncio.create_subprocess_exec
        async def launch(*args, **kwargs):
            process = await original(sys.executable, '-u', str(self.script), str(self.capture), mode, *args[1:], **kwargs)
            self.processes.append(process)
            return process
        with patch('server.autonomy_dsh.dsh_command', return_value=[sys.executable]), \
             patch('server.autonomy_dsh.asyncio.create_subprocess_exec', side_effect=launch), \
             patch.dict(os.environ, {'UNRELATED_API_KEY': 'private-ambient-fixture'}):
            return await run_dsh_session(configuration(), 'Complete a compound robot task.',
                                         'http://127.0.0.1:1/mcp', MCP_KEY, self.events.append)

    async def test_one_persistent_session_records_each_model_step_and_tool_feedback(self):
        result = await self.run_fixture()
        self.assertEqual(result['status'], 'completed')
        self.assertNotIn('success', result, 'Only the environment can declare task success')
        self.assertEqual(result['dsh_assistant_messages'], 2)
        self.assertEqual(result['usage']['input_tokens'], 200)
        outputs = [event for event in self.events if event['type'] == 'model_output']
        self.assertEqual(len(outputs), 2)
        self.assertEqual([event['inference_s'] for event in outputs], [.1, .1])
        self.assertEqual(outputs[0]['reasoning'], 'Public fixture summary')
        self.assertEqual(outputs[0]['tool_calls'][0]['name'], 'mcp__robot__observe')
        self.assertEqual([e['type'] for e in self.events],
            ['model_start','model_output','tool_call','tool_result','model_start','model_output','session_end'])
        captured = json.loads(self.capture.read_text())
        self.assertEqual([r['method'] for r in captured['requests']], ['initialize','session/prompt','session/wait','shutdown'])
        self.assertEqual(captured['model_key'], MODEL_KEY)
        self.assertEqual(captured['mcp_auth'], 'Bearer '+MCP_KEY)
        self.assertIsNone(captured['ambient_key'])
        for secret in (MODEL_KEY, MCP_KEY):
            self.assertNotIn(secret, captured['patch'])
            self.assertNotIn(secret, json.dumps(captured['argv']))
        self.assertIn('!!js process.env.EMBODIWORKS_MCP_AUTHORIZATION', captured['patch'])
        self.assertIn('"id": "connection"', captured['patch'])
        self.assertFalse(Path(captured['cwd']).exists())

    async def test_missing_step_usage_stays_unknown_in_session_aggregate(self):
        result = await self.run_fixture('missing')
        self.assertIsNone(result['usage'])
        self.assertIsNone([e for e in self.events if e['type']=='model_output'][-1]['usage'])

    async def test_provider_failure_preserves_cause_but_redacts_model_and_mcp_keys(self):
        with self.assertRaisesRegex(RuntimeError, 'original fixture failure') as caught:
            await self.run_fixture('error')
        self.assertNotIn(MODEL_KEY, str(caught.exception))
        self.assertNotIn(MCP_KEY, str(caught.exception))
        self.assertIsNotNone(self.processes[0].returncode)

    async def test_cancellation_stops_owned_runtime_and_no_further_tools_run(self):
        task = asyncio.create_task(self.run_fixture('hang'))
        for _ in range(100):
            if self.capture.exists() and len(json.loads(self.capture.read_text())['requests']) >= 2: break
            await asyncio.sleep(.01)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError): await task
        self.assertIsNotNone(self.processes[0].returncode)
        self.assertEqual(self.events, [])


class _AutonomyFixture(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'
    def log_message(self, *args): pass

    def send_json(self, value, status=200):
        data = json.dumps(value).encode()
        self.send_response(status)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self): self.send_json({'error':'No unsolicited event stream'},405)
    def do_DELETE(self): self.send_json({})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))))
        if self.path == '/mcp': return self.mcp(body)
        self.server.requests.append(body)
        number = len(self.server.requests)
        if self.server.block_model:
            self.server.request_started.set()
            self.server.release_request.wait(10)
            try: self.send_json({'error':{'message':'Cancelled local fixture'}},503)
            except (BrokenPipeError, ConnectionResetError): pass
            return
        name = 'mcp__robot__robot_act' if number == 2 else 'mcp__robot__robot_observe'
        arguments = json.dumps({'raise_m':.02} if number == 2 else {})
        final = number >= 4
        text = 'Completed after fresh observation at height 0.42.'
        model = body['model']
        usage = {'input_tokens':100,'output_tokens':20,'total_tokens':120}
        if '/chat/completions' in self.path:
            delta = {'role':'assistant','content':text} if final else {'role':'assistant','tool_calls':[{
                'index':0,'id':'call_'+str(number),'type':'function','function':{'name':name,'arguments':arguments}}]}
            chunks = [{'id':'fixture','object':'chat.completion.chunk','model':model,'created':0,
                       'choices':[{'index':0,'delta':delta,'finish_reason':None}]},
                      {'id':'fixture','object':'chat.completion.chunk','model':model,'created':0,
                       'choices':[{'index':0,'delta':{},'finish_reason':'stop' if final else 'tool_calls'}],
                       'usage':{'prompt_tokens':100,'completion_tokens':20,'total_tokens':120}}]
            encoded = (''.join('data: '+json.dumps(c)+'\n\n' for c in chunks)+'data: [DONE]\n\n').encode()
        elif '/messages' in self.path:
            block = {'type':'text','text':''} if final else {'type':'tool_use','id':'call_'+str(number),'name':name,'input':{}}
            delta = {'type':'text_delta','text':text} if final else {'type':'input_json_delta','partial_json':arguments}
            chunks = [('message_start',{'message':{'id':'msg_fixture','type':'message','role':'assistant','model':model,
                'content':[],'stop_reason':None,'stop_sequence':None,'usage':{'input_tokens':100,'output_tokens':0}}}),
                ('content_block_start',{'index':0,'content_block':block}),
                ('content_block_delta',{'index':0,'delta':delta}),('content_block_stop',{'index':0}),
                ('message_delta',{'delta':{'stop_reason':'end_turn' if final else 'tool_use','stop_sequence':None},
                                  'usage':{'output_tokens':20}}),('message_stop',{})]
            encoded = ''.join('event: '+kind+'\ndata: '+json.dumps({'type':kind,**payload})+'\n\n' for kind,payload in chunks).encode()
        else:
            item = ({'id':'msg_fixture','type':'message','status':'completed','role':'assistant',
                     'content':[{'type':'output_text','text':text,'annotations':[]}]} if final else
                    {'id':'fc_'+str(number),'type':'function_call','status':'completed','call_id':'call_'+str(number),
                     'name':name,'arguments':arguments})
            response = {'id':'resp_fixture','object':'response','status':'completed','model':model,'created_at':0,
                        'output':[item],'usage':usage,'error':None}
            chunks = [('response.created',{'response':{**response,'status':'in_progress','output':[]}}),
                      ('response.output_item.added',{'output_index':0,'item':{**item,'status':'in_progress',
                          **({'content':[]} if final else {'arguments':''})}})]
            if final:
                chunks.extend([('response.content_part.added',{'item_id':item['id'],'output_index':0,'content_index':0,
                                     'part':{'type':'output_text','text':'','annotations':[]}}),
                    ('response.output_text.delta',{'item_id':item['id'],'output_index':0,'content_index':0,'delta':text}),
                    ('response.output_text.done',{'item_id':item['id'],'output_index':0,'content_index':0,'text':text})])
            else:
                chunks.extend([('response.function_call_arguments.delta',{'item_id':item['id'],'output_index':0,'delta':arguments}),
                    ('response.function_call_arguments.done',{'item_id':item['id'],'output_index':0,'arguments':arguments})])
            chunks.extend([('response.output_item.done',{'output_index':0,'item':item}),('response.completed',{'response':response})])
            encoded = ''.join('event: '+kind+'\ndata: '+json.dumps({'type':kind,'sequence_number':i,**payload})+'\n\n'
                              for i,(kind,payload) in enumerate(chunks)).encode()
        self.send_response(200)
        self.send_header('Content-Type','text/event-stream')
        self.send_header('Content-Length',str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def mcp(self, body):
        if self.headers.get('Authorization') != 'Bearer '+MCP_KEY:
            return self.send_json({'error':'Robot MCP authentication rejected'},401)
        method = body.get('method')
        if 'id' not in body:
            self.send_response(202); self.end_headers(); return
        if method == 'initialize':
            result = {'protocolVersion':body['params']['protocolVersion'],'capabilities':{'tools':{}},
                      'serverInfo':{'name':'robot-fixture','version':'1.0'}}
        elif method == 'tools/list':
            result = {'tools':[{'name':'robot_observe','description':'Read new cameras and robot state',
                'inputSchema':{'type':'object','properties':{},'additionalProperties':False}},
                {'name':'robot_act','description':'Execute a small robot move and receive fresh feedback',
                'inputSchema':{'type':'object','properties':{'raise_m':{'type':'number'}},
                               'required':['raise_m'],'additionalProperties':False}}]}
        elif method == 'tools/call':
            name = body['params']['name']; self.server.calls.append(name)
            if name == 'robot_act': self.server.height += body['params']['arguments']['raise_m']
            result = {'content':[{'type':'text','text':json.dumps({'height':self.server.height,
                                        'feedback':'fresh-'+str(len(self.server.calls))})}] +
                      [{'type':'image','data':camera['image_base64'],'mimeType':'image/jpeg'} for camera in cameras()]}
        else:
            return self.send_json({'jsonrpc':'2.0','id':body['id'],'error':{'code':-32601,'message':'Unsupported '+str(method)}})
        self.send_json({'jsonrpc':'2.0','id':body['id'],'result':result})


@unittest.skipUnless(os.getenv('RUN_DSH_RUNTIME_TESTS') == '1', 'Opt in to installed official dsh; loopback model and MCP only')
class DshAutonomyNativeTests(unittest.TestCase):
    def fixture(self):
        server = ThreadingHTTPServer(('127.0.0.1',0), _AutonomyFixture)
        server.requests = []; server.calls = []; server.height = .4
        server.block_model = False
        server.request_started = threading.Event(); server.release_request = threading.Event()
        thread = threading.Thread(target=server.serve_forever,daemon=True); thread.start()
        self.addCleanup(thread.join,2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def test_real_official_agent_plans_calls_tools_and_reads_new_images_for_three_protocols(self):
        for provider in ('openai','compatible','anthropic'):
            with self.subTest(provider=provider):
                server = self.fixture(); events = []
                root = f'http://127.0.0.1:{server.server_port}'
                result = asyncio.run(run_dsh_session(configuration(provider,root+('' if provider=='anthropic' else '/v1')),
                    'Observe, raise 2cm, observe again, then report height.', root+'/mcp', MCP_KEY, events.append))
                self.assertEqual(server.calls, ['robot_observe','robot_act','robot_observe'])
                self.assertEqual(len(server.requests),4)
                self.assertAlmostEqual(server.height,.42)
                self.assertIn('0.42',result['content'])
                self.assertEqual(result['dsh_assistant_messages'],4)
                self.assertEqual(result['usage']['output_tokens'],80)
                def image_count(value):
                    if isinstance(value,dict):
                        return int(value.get('type') in ('image','image_url','input_image'))+sum(image_count(v) for v in value.values())
                    if isinstance(value,list): return sum(image_count(v) for v in value)
                    return 0
                self.assertEqual([image_count(r) for r in server.requests],[0,3,6,9])
                for i in range(1,4): self.assertIn('fresh-'+str(i),json.dumps(server.requests[i]))
                names = [tool.get('name') or tool.get('function',{}).get('name') for tool in server.requests[0]['tools']]
                self.assertTrue(all(name.startswith('mcp__robot__') for name in names), names)
                self.assertEqual(len([event for event in events if event['type']=='model_output']),4)

    def test_mcp_authentication_failure_prevents_any_model_call(self):
        server = self.fixture(); root = f'http://127.0.0.1:{server.server_port}'
        with self.assertRaisesRegex(RuntimeError, '401|authentication|connect'):
            asyncio.run(run_dsh_session(configuration(base_url=root+'/v1'),'Use robot tools.',root+'/mcp','wrong-token',lambda e:None))
        self.assertEqual(server.requests,[])
        self.assertEqual(server.calls,[])

    def test_native_cancellation_ends_runtime_without_late_tool_execution(self):
        server = self.fixture(); server.block_model = True
        root = f'http://127.0.0.1:{server.server_port}'
        processes = []; original = asyncio.create_subprocess_exec
        async def launch(*args, **kwargs):
            process = await original(*args, **kwargs); processes.append(process); return process
        async def run():
            with patch('server.autonomy_dsh.asyncio.create_subprocess_exec',side_effect=launch):
                task = asyncio.create_task(run_dsh_session(configuration(base_url=root+'/v1'),
                    'Observe the environment.',root+'/mcp',MCP_KEY,lambda e:None))
                try:
                    self.assertTrue(await asyncio.to_thread(server.request_started.wait,15))
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError): await task
                finally:
                    if not task.done(): task.cancel(); await asyncio.gather(task,return_exceptions=True)
                    server.release_request.set()
        asyncio.run(run())
        self.assertTrue(processes)
        self.assertTrue(all(process.returncode is not None for process in processes))
        self.assertEqual(server.calls,[])
