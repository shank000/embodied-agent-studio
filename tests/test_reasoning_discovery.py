from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from server.agent import AgentConfig
from server.connection_probe import _inference_check, probe_agent_connection
from server.model_capabilities import discover_model_capabilities, discover_router_capabilities, parse_model_capabilities
from server.reasoning_catalog import documented_capabilities


def cfg(model='my-model',provider='compatible',base='https://api.example/v1',**kwargs):
    return AgentConfig(provider=provider,model=model,base_url=base,harness='workbench',**kwargs)


class ModelChecksTests(unittest.IsolatedAsyncioTestCase):
    async def test_official_profiles_are_specific_to_model_service_and_protocol(self):
        examples=[('https://dashscope.aliyuncs.com/compatible-mode/v1','compatible','qwen4-max',['low','high','xhigh']),
                  ('https://unit.cn-beijing.maas.aliyuncs.com/compatible-mode/v1','openai','qwen3.8-flash',['low','medium','xhigh']),
                  ('https://api.deepseek.com','compatible','deepseek-flash',['low','high','max']),
                  ('https://api.moonshot.cn/v1','compatible','kimi-k3.1-pro',['low','high','max']),
                  ('https://api.z.ai/api/paas/v4','compatible','glm-5.3',['low','high','max']),
                  ('https://api.siliconflow.cn/v1','compatible','deepseek-ai/DeepSeek-V4-Flash',['high','max']),
                  ('https://generativelanguage.googleapis.com/v1beta/openai','compatible','gemini-4-hydrogen',['minimal','low','medium','high','xhigh']),
                  ('https://api.x.ai/v1','compatible','grok-4.5',['low','medium','high']),
                  ('https://api.x.ai/v1','openai','grok-4.7',['low','medium','high','xhigh']),
                  ('https://api.mistral.ai/v1','compatible','mistral-large-4',['low','medium','high']),
                  ('https://api.mistral.ai/v1','compatible','mistral-small-2603',['none','high']),
                  ('https://api.openai.com/v1','openai','gpt-6.2-astra',['low','medium','high','xhigh','max']),
                  ('https://api.anthropic.com','anthropic','claude-opus-5-5',['low','medium','high','xhigh','max'])]
        for endpoint,provider,model,levels in examples:
            with self.subTest(model=model):
                report=await discover_model_capabilities(cfg(model,provider,endpoint))
                self.assertEqual(report['levels'],levels)
                self.assertEqual(report['reasoning_control'],'effort')
                self.assertEqual(report['metadata_status'],'credentials_missing')
                self.assertTrue(report['source_url'].startswith('https://'))
                self.assertIsNone(documented_capabilities({'provider':provider,'model':model,'base_url':endpoint+'/proxy'}))
        custom=await discover_model_capabilities(cfg('qwen4-max',base='https://customer.example/v1'))
        self.assertIsNone(custom['levels'])
        glm=await discover_model_capabilities(cfg('glm-5.1',base='https://open.bigmodel.cn/api/paas/v4'))
        self.assertEqual(glm['reasoning_control'],'toggle')
        self.assertIsNone(glm['levels'])
        gemini = await discover_model_capabilities(cfg('gemini-4-neon',base='https://generativelanguage.googleapis.com/v1beta/openai'))
        self.assertIsNone(gemini['default_level'])
        self.assertEqual(gemini['level_aliases'],{'minimal':'low'})
        self.assertIsNone(documented_capabilities({'provider':'openai','model':'gemini-4-neon','base_url':'https://generativelanguage.googleapis.com/v1beta/openai'}))
        self.assertIsNone(documented_capabilities({'provider':'compatible','model':'grok-4.20-multi-agent','base_url':'https://api.x.ai/v1'}))

    async def test_live_metadata_alias_and_model_specific_list_are_get_only(self):
        requests=[]
        async def handle(req):
            requests.append((req.method,req.url.path))
            data={'id':'alias','object':'model'} if req.url.path.endswith('/alias') else {
                'data':[{'id':'unrelated','reasoning_levels':['wrong']},
                        {'id':'concrete','aliases':['alias'],'reasoning_effort':{'enum':['fast','deep'],'default':'fast'}}]}
            return httpx.Response(200,json=data)
        real=httpx.AsyncClient
        with patch('server.model_capabilities.httpx.AsyncClient',side_effect=lambda **kw:real(**kw,transport=httpx.MockTransport(handle))):
            report=await discover_model_capabilities(cfg('alias',api_key='demo'))
        self.assertEqual(requests,[('GET','/v1/models/alias'),('GET','/v1/models')])
        self.assertEqual((report['levels'],report['default_level'],report['resolved_model']),(['fast','deep'],'fast','concrete'))
        duplicate={'data':[{'id':'a','aliases':['alias'],'levels':['fast']},{'id':'b','aliases':['alias'],'levels':['slow']}]}
        self.assertIsNone(parse_model_capabilities(duplicate,model='alias',provider='compatible')['levels'])

    async def test_router_distinguishes_identically_named_targets_and_auth_errors(self):
        routes=cfg('selector',router={'enabled':True,'targets':[
            {'id':'one','provider':'compatible','model':'shared','weight':80,'base_url':'https://one.example/v1','api_key':'good'},
            {'id':'two','provider':'compatible','model':'shared','weight':20,'base_url':'https://two.example/v1','api_key':'bad'},
            {'id':'unused','provider':'compatible','model':'other','weight':0,'base_url':'https://other.example/v1'}]})
        seen=[]
        def handle(req):
            seen.append(req.url.host)
            if req.url.host=='one.example':return httpx.Response(200,json={'id':'shared','reasoning_levels':['fast']})
            return httpx.Response(403,json={'error':'credential not permitted'})
        real=httpx.AsyncClient
        with patch('server.model_capabilities.httpx.AsyncClient',side_effect=lambda **kw:real(**kw,transport=httpx.MockTransport(handle))):
            entries=(await discover_router_capabilities(routes))['models']
        self.assertEqual([e['target_id'] for e in entries],['one','two'])
        self.assertEqual([e['metadata_status'] for e in entries],['read','unauthorized'])
        self.assertCountEqual(seen,['one.example','two.example'])

    async def test_openrouter_public_fields_do_not_fabricate_levels(self):
        routes=[]
        model='author/model-A'
        endpoints=[{'supported_parameters':['tools','reasoning']}]
        def handle(req):
            routes.append(req)
            return httpx.Response(200,json={'data':{'id':model,'endpoints':endpoints}})
        real=httpx.AsyncClient
        with patch('server.model_capabilities.httpx.AsyncClient',side_effect=lambda **kw:real(**kw,transport=httpx.MockTransport(handle))):
            config=cfg(model,base='https://openrouter.ai/api/v1')
            live=await discover_model_capabilities(config)
            self.assertTrue(live['reasoning_supported'])
            self.assertIsNone(live['levels'])
            endpoints=None
            self.assertFalse((await discover_model_capabilities(config))['verified'])
        self.assertTrue(all(r.method=='GET' and r.url.path=='/api/v1/models/author/model-A/endpoints' for r in routes))
        self.assertTrue(all('authorization' not in r.headers for r in routes))

    async def test_documented_support_does_not_verify_denied_credentials(self):
        real=httpx.AsyncClient
        failed=httpx.MockTransport(lambda req:httpx.Response(403,json={'error':{'message':'forbidden'}}))
        config=cfg('qwen4-max',base='https://dashscope.aliyuncs.com/compatible-mode/v1',api_key='private')
        with patch('server.model_capabilities.httpx.AsyncClient',side_effect=lambda **kw:real(**kw,transport=failed)):
            report=await discover_model_capabilities(config)
        self.assertEqual((report['source'],report['metadata_status']),('official_docs','unauthorized'))
        with patch('server.connection_probe.httpx.AsyncClient',side_effect=lambda **kw:real(**kw,transport=failed)):
            checked=(await probe_agent_connection(config))['checks'][0]
        self.assertFalse(checked['inference_verified'])

    async def test_endpoint_controls_precede_documented_model_defaults(self):
        config=cfg('qwen4-max',base='https://dashscope.aliyuncs.com/compatible-mode/v1',api_key='private')
        rows=[
            ({'supports_reasoning':True,'thinking_modes':['enabled']},'fixed',None),
            ({'supports_reasoning':True,'thinking_modes':['enabled','disabled']},'toggle',None),
            ({'reasoning_control':'fixed','reasoning_levels':['low','high']},'fixed',[]),
            ({'reasoning_control':'toggle'},'toggle',[]),
            ({'supports_reasoning':True,'supports_reasoning_effort':False},'fixed',[]),
            ({'supports_reasoning':True,'thinking_modes':['disabled']},'none',[]),
            ({'supports_reasoning':False,'reasoning_levels':['high']},'none',[]),
            ({'thinking_modes':['adaptive'],'effort':{'supported':False}},'fixed',[]),
            ({'supports_reasoning':True},'effort',['low','high','xhigh']),
        ]
        real=httpx.AsyncClient
        for metadata,control,levels in rows:
            with self.subTest(metadata=metadata):
                def get(req):
                    self.assertEqual(req.method,'GET')
                    return httpx.Response(200,json={'id':'qwen4-max',**metadata})
                with patch('server.model_capabilities.httpx.AsyncClient',side_effect=lambda **kw:real(**kw,transport=httpx.MockTransport(get))):
                    result=await discover_model_capabilities(config)
                self.assertEqual((result['reasoning_control'],result['levels']),(control,levels))
                self.assertEqual(result['source'],'official_docs' if control=='effort' else 'service_metadata')

    async def test_anonymous_probe_matches_formal_model_run_contract(self):
        from server.agent import validate_agent_access
        for endpoint in ('https://internal.example/v1','http://127.0.0.1:9189/v1'):
            with self.subTest(endpoint=endpoint):
                config=cfg('local-chat',base=endpoint)
                with self.assertRaisesRegex(ValueError,'API Key'):
                    validate_agent_access(config)
                with patch('server.connection_probe.httpx.AsyncClient',side_effect=AssertionError('unexpected inference call')):
                    result=(await probe_agent_connection(config))['checks'][0]
                self.assertEqual(result['status'],'error')
                self.assertFalse(result['inference_verified'])
        real=httpx.AsyncClient
        seen=[]
        def public_metadata(req):
            seen.append((req.method,req.url.host,'authorization' in req.headers))
            return httpx.Response(200,json={'id':'local-chat','levels':['fast','slow']})
        with patch('server.model_capabilities.httpx.AsyncClient',side_effect=lambda **kw:real(**kw,transport=httpx.MockTransport(public_metadata))):
            catalog=await discover_model_capabilities(config)
        self.assertEqual(catalog['levels'],['fast','slow'])
        self.assertEqual(seen,[('GET','127.0.0.1',False)])

    async def test_manual_probe_checks_real_output_for_all_three_protocols(self):
        good={'compatible':{'choices':[{'message':{'role':'assistant','content':'OK'}}]},
              'openai':{'status':'completed','output':[{'type':'message','content':[{'type':'output_text','text':'OK'}]}]},
              'anthropic':{'content':[{'type':'text','text':'OK'}]}}
        for protocol,reply in good.items(): self.assertEqual(_inference_check(httpx.Response(200,json=reply),protocol,'')[0],'ok')
        for protocol,reply in [('compatible',{'choices':[{'message':{'content':''}}]}),('openai',{'status':'completed','output':[]}),
                               ('openai',{'status':'incomplete','output':[{'type':'reasoning'}]}),('anthropic',{'content':[]}),
                               ('compatible',{'choices':[{'finish_reason':'length','message':{'content':'o'}}]})]:
            self.assertEqual(_inference_check(httpx.Response(200,json=reply),protocol,'')[0],'warning')
        tool={'choices':[{'message':{'tool_calls':[{'function':{'name':'noop','arguments':'{}'}}]}}]}
        self.assertEqual(_inference_check(httpx.Response(200,json=tool),'compatible','')[0],'ok')
        tool['choices'][0]['message']['tool_calls'][0]['function']['arguments']='incomplete'
        self.assertNotEqual(_inference_check(httpx.Response(200,json=tool),'compatible','')[0],'ok')
        posted=[]
        def handle(req):
            import json
            posted.append(json.loads(req.content))
            return httpx.Response(200,json={**good['compatible'],'model':'resolved/version-1'})
        real=httpx.AsyncClient
        with patch('server.connection_probe.httpx.AsyncClient',side_effect=lambda **kw:real(**kw,transport=httpx.MockTransport(handle))):
            result=await probe_agent_connection(cfg('deepseek-private-alias',api_key='demo',reasoning='high',reasoning_native=True))
        self.assertTrue(result['checks'][0]['inference_verified'])
        self.assertEqual(result['checks'][0]['resolved_model'],'resolved/version-1')
        self.assertEqual(len(posted),1)
        self.assertNotIn('thinking',posted[0])
        self.assertEqual(posted[0]['reasoning_effort'],'high')
        self.assertGreater(posted[0]['max_tokens'],16)

    async def test_short_probe_timeout_leaves_inference_unconfirmed(self):
        def slow(req):
            raise httpx.ReadTimeout('probe deadline',request=req)
        real=httpx.AsyncClient
        with patch('server.connection_probe.httpx.AsyncClient',side_effect=lambda **kw:real(**kw,transport=httpx.MockTransport(slow))):
            result=await probe_agent_connection(cfg('slow-model',api_key='demo'))
        self.assertFalse(result['ok'])
        self.assertEqual(result['checks'][0]['status'],'warning')
        self.assertFalse(result['checks'][0]['inference_verified'])

    async def test_codex_probe_uses_one_ephemeral_call_and_no_simulator_input(self):
        config=AgentConfig(model='codex-selected',provider='codex',harness='codex_cli')
        invoked=AsyncMock(return_value=(SimpleNamespace(reply='OK'),{}))
        with patch('server.codex_auth.codex_login_status',return_value={'authenticated':None}),patch('server.agent.codex_action',invoked):
            check=(await probe_agent_connection(config))['checks'][0]
            self.assertTrue(check['inference_verified'])
            self.assertEqual(invoked.await_args.args[0].model,'codex-selected')
            self.assertLessEqual(invoked.await_args.args[0].timeout_s,30)
            self.assertEqual(invoked.await_args.args[2],[])
            self.assertEqual(invoked.await_count,1)
            self.assertFalse((await probe_agent_connection(config,host_scope=True))['ok'])
            self.assertEqual(invoked.await_count,1)
        with patch('server.codex_auth.codex_login_status',return_value={'authenticated':False,'message':'登录缺失'}),patch('server.agent.codex_action',invoked):
            self.assertFalse((await probe_agent_connection(config))['ok'])
            self.assertEqual(invoked.await_count,1)
