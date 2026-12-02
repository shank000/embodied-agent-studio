import tempfile
import unittest
from pathlib import Path
from server.costing import calculate_call_cost
from server.pricing import PriceCatalog, supplement_verified_terms


class BillingResolutionTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.catalog=PriceCatalog(Path(directory.name)/'catalog.json')

    def quote(self,url,model):
        return self.catalog.quote({'provider':'compatible','model':model,'base_url':url})

    def test_mainland_native_amount_and_usd_display_estimate(self):
        quote=self.quote('https://api.moonshot.cn/v1','kimi-k3.1-pro')
        self.assertEqual((quote['provider'],quote['currency']),('kimi','CNY'))
        result=calculate_call_cost({'model':'kimi-k3.1-pro','usage':{
            'prompt_tokens':10000,'completion_tokens':1000,'prompt_tokens_details':{
                'cached_tokens':2000,'cache_write_tokens':0}}},quote)
        self.assertEqual(result['status'],'complete',result['warnings'])
        expected=(8000*quote['input_per_million']+2000*quote['cached_input_per_million']+
                  1000*quote['output_per_million'])/1e6
        self.assertAlmostEqual(result['source_amount_cny'],expected)
        self.assertAlmostEqual(result['amount_usd'],expected/quote['display_fx']['cny_per_usd'])

    def test_proxy_reference_is_separate_from_reported_spend(self):
        self.catalog.providers['openai']={'models':[{'model':'unique-upstream','input_per_million':2,
            'output_per_million':4,'cached_input_per_million':1}],'currency':'USD','fetched_at':'2026-11-19T00:00:00+00:00'}
        q=self.quote('https://models.example/v1','unique-upstream')
        self.assertEqual(q['billing_kind'],'reference')
        c=calculate_call_cost({'usage':{'prompt_tokens':20,'completion_tokens':1,
                             'prompt_tokens_details':{'cached_tokens':0}}},q)
        self.assertEqual(c['evidence_type'],'public_model_reference')
        self.assertIsNone(c['amount_usd']);self.assertGreater(c['reference_amount_usd'],0)
        self.assertEqual(self.quote('https://models.example/v1','undisclosed-alias')['status'],'unavailable')

    def test_openrouter_charged_amount_requires_actual_openrouter_billing(self):
        call={'model':'private-route','usage_scope':'request','usage':{'cost':0.0}}
        q=self.quote('https://openrouter.ai/api/v1','private-route')
        c=calculate_call_cost(call,q)
        self.assertEqual((c['amount_usd'],c['evidence_type']),(0.,'provider_reported_charge'))
        self.assertIsNone(calculate_call_cost(call,self.quote('https://example.org/v1','private-route'))['amount_usd'])

    def test_fresh_rates_win_over_offline_terms(self):
        old={'models':[{'model':'m','output_per_million':2,'long_context_threshold':99,'aliases':['m-latest']}]}
        current={'provider':'openai','models':[{'model':'m','output_per_million':3}]}
        updated=supplement_verified_terms(current,old)['models'][0]
        self.assertEqual(updated['output_per_million'],3);self.assertNotIn('long_context_threshold',updated)
