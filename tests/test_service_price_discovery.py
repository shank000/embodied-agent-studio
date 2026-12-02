import asyncio
from collections import OrderedDict
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic
import unittest
from unittest.mock import patch

import httpx
from pydantic import SecretStr

from server import pricing, pricing_metadata
from server.agent import AgentConfig
from server.costing import calculate_call_cost
from server.model_capabilities import discover_model_capabilities
from server.pricing_discovery import ServicePriceDiscovery
from server.provider_gateway import ProviderGateway
from server.run_usage import UsageIndex
from server.runlog import CURRENT_LOG, RunLog
from server.telemetry import note_response, track_inference


def tariff(model, currency='USD'):
    return {'id':model, 'pricing':{'currency':currency, 'unit':'per_million', 'input':2,
                                   'output':4, 'cached_input':1}}


class ModelEndpoint(BaseHTTPRequestHandler):
    def log_message(self, *args): pass

    def do_GET(self):
        self.server.gets.append((self.path, self.headers.get('Authorization'),self.headers.get('x-api-key')))
        status, body = self.server.resources.get(self.path, (404,{}))
        self.send_response(status)
        if status == 302:
            self.send_header('Location', '/other-tenant')
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.posts.append((self.path,self.headers.get('Authorization'),payload['model']))
        self.send_response(200)
        self.send_header('Content-Type','application/json')
        self.end_headers()
        body={'id':'cmpl-demo', 'object':'chat.completion','model':payload['model'],
              'choices':[{'index':0,'finish_reason':'stop','message':{'role':'assistant','content':'done'}}],
              'usage':{'prompt_tokens':100,'completion_tokens':20,'total_tokens':120,
                       'prompt_tokens_details':{'cached_tokens':20}}}
        self.wfile.write(json.dumps(body).encode())


class Recorder:
    id = 'price-fixture'
    current_round = 2

    def __init__(self):
        self.events=[]

    def begin_inference(self, record, started): self.events.append(('inference_start',dict(record)))
    def end_inference(self, record): self.events.append(('inference',dict(record)))
    def write(self, name, data): self.events.append((name,data))


class DiscoveryIntegration(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1',0),ModelEndpoint)
        cls.thread = Thread(target=cls.server.serve_forever,daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}/v1'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        self.use = {'provider':'compatible','base_url':self.base,'model':'research-demo',
                    'api_key':SecretStr('private-price-fixture-a')}
        self.server.resources = {}
        self.server.gets = []
        self.server.posts = []
        self.discovery=ServicePriceDiscovery(concurrency=2)
        self.enterContext(patch.object(pricing,'service_discovery',self.discovery))
        self.enterContext(patch.object(pricing_metadata,'_entries',OrderedDict()))

    async def wait_fetches(self):
        tasks=[item[0] for item in self.discovery.pending.values()]
        if tasks: await asyncio.wait_for(asyncio.gather(*tasks),2)

    async def test_manual_exact_model_only_including_namespaced_ids_and_tenant_isolation(self):
        self.use['model']='org/demo'
        self.server.resources['/v1/models/org%2Fdemo']=(200,tariff('org/demo','CNY'))
        # Only the exact endpoint may publish a price. The collection can
        # independently supply the missing reasoning levels for the same ID.
        self.server.resources['/v1/models']=(200,{'data':[
            {**tariff('org/demo','USD'),'supported_reasoning_levels':['high']}]})
        await discover_model_capabilities(self.use)
        quote=pricing.catalog.quote(self.use)
        self.assertEqual((quote['provider'],quote['currency']),('service_metadata','CNY'))
        self.assertTrue(quote['display_fx']['cny_per_usd']>0)
        self.assertEqual(self.server.gets,[(path,'Bearer private-price-fixture-a',None)
                                          for path in ('/v1/models/org%2Fdemo','/v1/models')])
        self.assertEqual(pricing.catalog.quote({**self.use,'api_key':SecretStr('private-price-fixture-b')})['status'],'unavailable')
        self.assertEqual(pricing.catalog.quote({k:v for k,v in self.use.items() if k!='api_key'})['status'],'unavailable')
        self.assertNotIn('private-price-fixture',json.dumps(quote))

    async def test_list_fallback_does_not_publish_and_redirect_does_not_forward_credentials(self):
        self.server.resources['/v1/models']=(200,{'data':[tariff('research-demo')]})
        await discover_model_capabilities(self.use)
        self.assertIsNone(pricing_metadata.lookup(self.use))
        self.server.gets.clear()
        self.server.resources['/v1/models/research-demo']=(302,{})
        await pricing.quote_for_call(self.use)
        await self.wait_fetches()
        await pricing.quote_for_call(self.use)
        await self.wait_fetches()
        self.assertEqual([r[0] for r in self.server.gets],['/v1/models/research-demo'])
        self.assertIsNone(pricing_metadata.lookup(self.use))

    async def test_official_catalog_precedes_self_description_and_is_never_probed(self):
        cfg={**self.use,'model':'qwen4-max','base_url':'https://dashscope.aliyuncs.com/compatible-mode/v1'}
        pricing_metadata.observe(cfg,tariff('qwen4-max'),response_url=cfg['base_url']+'/models/qwen4-max')
        quote=await pricing.quote_for_call(cfg)
        self.assertEqual((quote['provider'],quote['region']),('qwen','china-beijing'))
        self.assertFalse(self.discovery.pending)

    async def test_public_model_fallback_preserved_until_the_configured_service_has_a_tariff(self):
        cfg={**self.use,'model':'gpt-4.1'}
        before=await pricing.quote_for_call(cfg)
        await self.wait_fetches()
        self.assertEqual(before['reference_kind'],'public_model_reference')
        self.assertEqual(pricing.catalog.quote(cfg)['billing_kind'],'reference')
        self.server.resources['/v1/models/gpt-4.1']=(200,tariff('gpt-4.1'))
        await discover_model_capabilities(cfg)
        now=pricing.catalog.quote(cfg)
        self.assertEqual((now['billing_kind'],now['price_origin']),('api','service_model_metadata'))
        self.assertEqual(pricing.catalog.quote({**cfg,'api_key':'another-account'})['billing_kind'],'reference')

    async def test_inflight_deduplication_limit_and_negative_cooldown(self):
        entered=[]
        release=asyncio.Event()
        async def unavailable(settings):
            entered.append(settings['model'])
            await release.wait()
        with patch('server.pricing_discovery.discover_endpoint_price',unavailable):
            for model in ('first','first','second','third'):
                await pricing.quote_for_call({**self.use,'model':model})
            await asyncio.sleep(0)
            self.assertCountEqual(entered,['first','second'])
            release.set()
            await self.wait_fetches()
            await pricing.quote_for_call({**self.use,'model':'first'})
            await self.wait_fetches()
            self.assertEqual(entered.count('first'),1)
            self.discovery.starts_per_minute=2
            await pricing.quote_for_call({**self.use,'model':'different'})
            await self.wait_fetches()
            self.assertNotIn('different',entered)

    async def test_first_call_is_priced_at_completion_and_never_writes_credential(self):
        cfg=self.use
        self.server.resources['/v1/models/research-demo']=(200,tariff('research-demo'))
        log=Recorder()
        @track_inference('planning')
        async def inference(config):
            await self.wait_fetches()
            note_response({'model':config['model'],'usage':{'input_tokens':100,'output_tokens':20,
                          'input_tokens_details':{'cached_tokens':20}}})
            return 'complete'
        token=CURRENT_LOG.set(log)
        try: self.assertEqual(await inference(cfg),'complete')
        finally: CURRENT_LOG.reset(token)
        self.assertEqual([n for n,_ in log.events],['inference_start','inference'])
        end=log.events[-1][1]
        self.assertEqual(end['cost']['evidence_type'],'service_published_estimate')
        self.assertAlmostEqual(end['cost']['amount_usd'],.00026)
        self.assertNotIn('private-price-fixture',json.dumps(log.events))

    async def test_router_first_inference_returns_before_slow_quote_and_later_receipt_merges_once(self):
        entered=asyncio.Event()
        release=asyncio.Event()
        original=__import__('server.model_capabilities',fromlist=['discover_endpoint_price']).discover_endpoint_price
        async def held(config):
            entered.set()
            await release.wait()
            return await original(config)
        self.server.resources['/v1/models/research-demo']=(200,tariff('research-demo'))
        config=AgentConfig(harness='uni_robot_agent',harness_mode='autonomous',provider='openai',
            base_url='https://api.openai.com/v1',model='parent',api_key=SecretStr('private-parent-fixture'),
            router={'enabled':True,'targets':[{'id':'selected','weight':1,**self.use}]})
        log=Recorder()
        with patch('server.pricing_discovery.discover_endpoint_price',held):
            async with ProviderGateway(config,log=log) as gateway:
                client_config=gateway.client_config(config)
                async with httpx.AsyncClient(trust_env=False) as client:
                    reply=await client.post(client_config.base_url+'/responses',
                        headers={'Authorization':'Bearer '+gateway.token},json={'input':'hello','model':'parent'})
                self.assertEqual(reply.status_code,200)
                self.assertTrue(entered.is_set())
                self.assertEqual([n for n,_ in log.events],['inference_start','inference'])
                release.set()
                await self.wait_fetches()
        self.assertEqual(self.server.posts,[('/v1/chat/completions','Bearer private-price-fixture-a','research-demo')])
        self.assertEqual(self.server.gets,[('/v1/models/research-demo','Bearer private-price-fixture-a',None)])
        self.assertEqual([n for n,_ in log.events].count('inference_price'),1)
        original_end=next(data for name,data in log.events if name=='inference')
        correction=next(data for name,data in log.events if name=='inference_price')
        self.assertEqual(correction['call_id'],original_end['call_id'])
        self.assertAlmostEqual(correction['cost']['amount_usd'],.00026)
        self.assertEqual(original_end['cost']['status'],'unavailable')
        for events in (log.events, [('inference_price',correction),*log.events[:2]]):
            index=UsageIndex()
            for name,data in events:
                index.consume({'event':name,'data':data},lambda *args:None)
            self.assertEqual(list(index.calls),[correction['call_id']])
            self.assertEqual(index.calls[correction['call_id']]['cost']['amount_usd'],correction['cost']['amount_usd'])
        self.assertNotIn('private-',json.dumps(log.events))

    async def test_messages_disjoint_cache_and_unreported_discounted_hits_stay_unknown(self):
        cfg={**self.use,'provider':'anthropic'}
        self.server.resources['/v1/models/research-demo']=(200,tariff('research-demo'))
        await pricing.quote_for_call(cfg)
        await self.wait_fetches()
        cost=calculate_call_cost({'usage':{'input_tokens':100,'output_tokens':20,'cache_read_input_tokens':50,
                                           'cache_creation_input_tokens':0}},pricing.catalog.quote(cfg))
        self.assertAlmostEqual(cost['amount_usd'],.00033)
        self.assertEqual(self.server.gets,[('/v1/models/research-demo',None,'private-price-fixture-a')])
        standard={**self.use,'provider':'compatible'}
        pricing_metadata.observe(standard,tariff('research-demo'),response_url=self.base+'/models/research-demo')
        incomplete=calculate_call_cost({'usage':{'prompt_tokens':100,'completion_tokens':20}},pricing.catalog.quote(standard))
        self.assertIsNone(incomplete['amount_usd'])
        self.assertEqual(incomplete['status'],'partial')
        flat=tariff('research-demo')
        flat['pricing'].update(cached_input=2,no_cache_discount=True)
        pricing_metadata.observe(standard,flat,response_url=self.base+'/models/research-demo')
        whole=calculate_call_cost({'usage':{'prompt_tokens':100,'completion_tokens':20}},pricing.catalog.quote(standard))
        self.assertAlmostEqual(whole['amount_usd'],.00028)

    def test_late_price_reaches_archived_and_live_readers_without_double_counting(self):
        from server.analysis import analyze_run
        cfg=self.use
        snapshot=pricing_metadata.observe(cfg,tariff('research-demo'),response_url=self.base+'/models/research-demo')
        raw={'call_id':'first','model':'research-demo','provider':'compatible','status':'complete','round':1,
             'usage':{'input_tokens':100,'output_tokens':20,'input_tokens_details':{'cached_tokens':20}}}
        unpriced={'status':'unavailable','billing_kind':'unpriced','currency':'USD'}
        raw['pricing']=unpriced
        raw['cost']=calculate_call_cost(raw,unpriced)
        settled=calculate_call_cost(raw,snapshot)
        with TemporaryDirectory() as folder, patch('server.runlog.RUNS',Path(folder)):
            for correction_after_archive in (False, True):
                log=RunLog('agent',{'task':'fixture'})
                log.begin_inference({**raw,'status':'running'},monotonic())
                log.end_inference(raw)
                if correction_after_archive:
                    log.finish({'status':'completed'})
                    initial=(log.folder/'summary.json').read_bytes()
                log.record_inference_price('first',snapshot,settled)
                log.record_inference_price('first',snapshot,settled)
                if correction_after_archive:
                    self.assertEqual((log.folder/'summary.json').read_bytes(),initial)
                else:
                    log.finish({'status':'completed'})
                    final=json.loads((log.folder/'summary.json').read_text())
                    self.assertAlmostEqual(final['cost']['amount_usd'],.00026)
                result=analyze_run(log.id)
                self.assertAlmostEqual(result['cost']['amount_usd'],.00026)
                self.assertEqual(result['cost']['total_calls'],1)
                events=[json.loads(line) for line in log.path.read_text().splitlines()]
                self.assertEqual(sum(e['event']=='inference_price' for e in events),1)
                self.assertEqual(next(e['data'] for e in events if e['event']=='inference')['pricing'],unpriced)
