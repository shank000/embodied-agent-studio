"""Regional catalog inputs, exact provider evidence, and public online estimates."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from server.costing import calculate_call_cost
from server.pricing import PriceCatalog
from server.pricing_sources import parse_official_prices
from server.provider_gateway import ProviderGateway
from tests import test_provider_gateway as gateway_fixtures


def region_table(region, items, cache_model='qwen4-max'):
    header = ('<table><tr><th>Model ID</th><th>Input tokens per request</th>'
              '<th>Input unit price (per million tokens)</th><th>Output unit price (per million tokens)</th></tr>')
    rows = ''.join('<tr>'+''.join(f'<td>{v}</td>' for v in row)+'</tr>' for row in items)
    return (f'<section id="{region}">{header}{rows}</table><p>{cache_model} — Cache unit prices (per million tokens)</p>'
            '<table><tr><th>Cache creation (5m)</th><th>Cache creation (1h)</th>'
            '<th>Explicit/implicit cache hit</th></tr><tr><td>$1.767</td><td>$2.827</td><td>$0.071</td></tr></table></section>')


class QwenCatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.catalog = PriceCatalog(Path(self.tmp.name)/'catalog.json')
        self.settings = {'provider':'compatible','model':'qwen4-max',
                         'base_url':'https://dashscope.aliyuncs.com/compatible-mode/v1'}

    def test_unavailable_source_keeps_dated_exact_fallback_and_rejects_other_regions_hosts_models(self):
        self.catalog.providers.pop('qwen',None)  # Exercise the last resort if the entire catalog is absent.
        quote = self.catalog.quote(self.settings)
        self.assertEqual((quote['status'],quote['region'],quote['cached_input_per_million']),('stale','china-beijing',.071))
        self.assertTrue(quote['source_url'].endswith('/model-pricing'))
        for endpoint in ('https://cn-beijing.example.invalid/compatible-mode/v1',
                         'https://dashscope-intl.aliyuncs.com/compatible-mode/v1',
                         'http://dashscope.aliyuncs.com/compatible-mode/v1',
                         'https://dashscope.aliyuncs.com/batch'):
            self.assertEqual(self.catalog.quote({**self.settings,'base_url':endpoint})['status'],'unavailable')
        self.assertEqual(self.catalog.quote({**self.settings,'model':'qwen4-max-other'})['status'],'unavailable')

    def test_catalog_discovers_exact_sibling_models_regions_and_valid_context_tiers(self):
        doc=region_table('china-beijing',[('qwen4-max','0&lt;Token≤1M','$1.413','$4.24'),
                         ('another-exact-id','0&lt;Token≤4K','$2','$7'),
                         ('another-exact-id','4K&lt;Token≤8K','$4','$9')])
        doc+=region_table('singapore',[('qwen4-max','0&lt;Token≤1M','$1.50','$4.50')], 'other-model')
        self.catalog.providers['qwen']=parse_official_prices('qwen',doc)
        quote=self.catalog.quote(self.settings)
        self.assertEqual(quote['status'],'ready')
        self.assertEqual(quote['cached_input_per_million'],.071)
        singapore=self.catalog.quote({**self.settings,'base_url':'https://dashscope-intl.aliyuncs.com/compatible-mode/v1'})
        self.assertEqual(singapore['input_per_million'],1.5)
        self.assertNotIn('cached_input_per_million',singapore)
        different=self.catalog.quote({**self.settings,'model':'another-exact-id'})
        for input_tokens,expected in [(4000,.008007),(4001,.016013),(8000,.032009),(8001,None)]:
            usage={'input_tokens':input_tokens,'output_tokens':1,'input_tokens_details':{'cached_tokens':0}}
            cost=calculate_call_cost({'usage':usage,'usage_source':'upstream'},different)
            if expected is None: self.assertIsNone(cost['amount_usd'])
            else: self.assertAlmostEqual(cost['amount_usd'],expected)

    def test_read_and_ttl_cache_components_price_only_available_evidence(self):
        quote=self.catalog.quote(self.settings)
        call={'status':'complete','protocol':'responses','upstream_protocol':'chat_completions','usage_source':'upstream',
              'usage':{'prompt_tokens':100000,'completion_tokens':1000,'prompt_tokens_details':{
                  'cached_tokens':5000,'cache_write_tokens':2000,
                  'cache_creation':{'ephemeral_5m_input_tokens':1000,'ephemeral_1h_input_tokens':1000}}}}
        result=calculate_call_cost(call,quote)
        self.assertEqual(result['status'],'complete')
        self.assertAlmostEqual(result['amount_usd'],(93000*1.413+5000*.071+1000*1.767+1000*2.827+1000*4.24)/1e6)
        call['usage']['prompt_tokens_details']={'cached_tokens':0}
        self.assertEqual(calculate_call_cost(call,quote)['status'],'complete')
        del call['usage_source']
        self.assertIsNone(calculate_call_cost(call,quote)['amount_usd'])
        call['usage']['prompt_tokens_details']={'cached_tokens':0,'cache_write_tokens':150000}
        self.assertIsNone(calculate_call_cost(call,quote)['amount_usd'])


class QwenGatewayEvidenceTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        gateway_fixtures.ProviderGatewayTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        gateway_fixtures.ProviderGatewayTests.tearDownClass()

    async def test_chat_conversion_keeps_provider_usage_and_prices_the_resolved_model(self):
        config=gateway_fixtures.ProviderGatewayTests().chat_config()
        log=gateway_fixtures.Recorder()
        with patch('server.provider_gateway.estimate_quote',return_value={'status':'unavailable'}) as selected:
            async with ProviderGateway(config,log=log) as gateway:
                async with httpx.AsyncClient() as client:
                    reply=await client.post(gateway.client_config(config).base_url+'/responses',
                        headers={'Authorization':'Bearer '+gateway.token},json={'model':'planner-fixture','input':'fixture'})
        self.assertEqual(reply.status_code,200)
        evidence=log.ends[0]
        self.assertEqual(evidence['usage_source'],'upstream')
        self.assertEqual(evidence['usage']['prompt_tokens_details'],{'cached_tokens':2})
        self.assertEqual(evidence['usage']['prompt_tokens'],13)
        self.assertEqual(selected.call_args_list[0].args[0]['model'],evidence['model'])
