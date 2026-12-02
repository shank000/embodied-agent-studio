from datetime import date
from unittest import TestCase
from unittest.mock import patch

from server.costing import calculate_call_cost
from server.pricing import catalog
from server import pricing_global_publishers as docs
from server.pricing_publishers import publisher_for_endpoint
from server.run_usage import _compact


def price(url,name):
    return catalog.quote({'provider':'compatible','base_url':url,'model':name})


def cost(quote, n=1000, cache=100, out=50, **usage):
    return calculate_call_cost({'usage':{'prompt_tokens':n,'completion_tokens':out,'total_tokens':n+out,
        'prompt_tokens_details':{'cached_tokens':cache},**usage},'text_image_only':True},quote)


class GlobalPublishers(TestCase):
    def test_hosts_and_custom_proxies(self):
        self.assertEqual(publisher_for_endpoint('https://generativelanguage.googleapis.com/v1beta/openai/'),'gemini')
        self.assertEqual(publisher_for_endpoint('https://us.api.x.ai/v1'),'xai')
        for url in ('https://proxy.example/v1','https://api.x.ai/custom','http://api.x.ai/v1','https://api.x.ai/v1?token=x',
                    'https://api.mistral.ai:6443/v1','https://generativelanguage.googleapis.com/v1'):
            self.assertIsNone(publisher_for_endpoint(url))
        fake=cost(price('https://custom.example/v1','grok-4.7'),cost_in_usd_ticks=500000000)
        self.assertNotEqual(fake['evidence_type'],'provider_reported_charge')
        self.assertIsNone(fake['amount_usd'])

    def test_xai_actual_receipt_covers_unknown_model_and_compact_round(self):
        q=price('https://api.x.ai/v1','unpublished-xai-model')
        for ticks,expected in ((37756000,.0037756),('500000000',.05),(0,0)):
            self.assertEqual(docs.xai_receipt({'cost_in_usd_ticks':ticks}),expected)
            r=cost(q,cost_in_usd_ticks=ticks)
            self.assertEqual((r['evidence_type'],r['amount_usd']),('provider_reported_charge',expected))
        for bad in (5.2,False,-1,'-2','9e7'):
            self.assertIsNone(docs.xai_receipt({'cost_in_usd_ticks':bad}))
        self.assertEqual(_compact({'usage':{'cost_in_usd_ticks':'37756000'}})['usage']['cost_in_usd_ticks'],'37756000')

    def test_xai_global_and_us_threshold_including_reasoning_and_cached_input(self):
        q=price('https://api.x.ai/v1','grok-4.7')
        self.assertAlmostEqual(cost(q,n=199999)['amount_usd'],((199999-100)*2+100*.5+50*6)/1e6)
        high=cost(q,n=200000,total_tokens=200100,completion_tokens_details={'reasoning_tokens':50})
        self.assertAlmostEqual(high['amount_usd'],(199900*4+100+100*12)/1e6)
        us=price('https://us.api.x.ai/v1','grok-4.7')
        self.assertAlmostEqual(cost(us,n=200000)['amount_usd'],cost(q,n=200000)['amount_usd']*1.1)
        self.assertIsNone(cost(price('https://us.api.x.ai/v1','grok-4.3'))['amount_usd'])
        self.assertIsNone(cost(q,n=200000,total_tokens=999999)['amount_usd'])

    def test_mistral_alias_and_model_specific_cache_tariff(self):
        latest=price('https://api.mistral.ai/v1','mistral-large-latest')
        self.assertEqual(latest['catalog_model'],'mistral-large-4')
        self.assertAlmostEqual(cost(latest)['amount_usd'],(900*.7+100*.07+50*2.1)/1e6)
        small=price('https://api.mistral.ai/v1','mistral-small-latest')
        self.assertAlmostEqual(small['cached_input_per_million'],.015)
        self.assertAlmostEqual(cost(small,prompt_tokens_details={})['amount_usd'],(1000*.15+50*.6)/1e6)
        third=price('https://api.mistral.ai/v1','deepseek-v4-1-flash-1017')
        self.assertEqual(third['cached_input_per_million'],.007)

    def test_gemini_standard_free_comparison_and_context_boundary(self):
        base='https://generativelanguage.googleapis.com/v1beta/openai'
        with patch('server.pricing.utc_now',return_value='2026-11-19T12:00:00Z'):
            q=price(base,'gemini-3.1-pro-preview')
            for n,expected in ((200000,(199900*2+100*.2+50*12)/1e6),
                               (200001,(199901*4+100*.4+50*18)/1e6)):
                r=cost(q,n=n)
                self.assertAlmostEqual(r['amount_usd'] if q['billing_kind']=='api' else r['reference_amount_usd'],expected)
            free=price(base,'gemini-3.8-flash')
            r=cost(free)
            self.assertIsNone(r['amount_usd'])
            self.assertAlmostEqual(r['reference_amount_usd'],(900*.75+100*.075+50*3.75)/1e6)
            q=price(base,'gemini-robotics-er-2-preview')
            self.assertIn(q['status'],('ready','stale'))

    def test_gemini_promotion_chosen_by_date_and_old_model_quotation_expires(self):
        sample='$0.75 through December 31, 2026.\n $1.50 starting January 1, 2027.'
        a=docs._google_rate(sample,date(2026,12,31))
        b=docs._google_rate(sample,date(2027,1,1))
        self.assertEqual((a[0][('text',None,None)],a[2],b[0][('text',None,None)],b[1]),
                         (.75,date(2026,12,31),1.5,date(2027,1,1)))
        self.assertIsNone(docs._google_rate('$1 or $4 at night',date(2026,11,19)))
        with patch('server.pricing.utc_now',return_value='2026-12-01T12:00:00Z'):
            self.assertEqual(price('https://generativelanguage.googleapis.com/v1beta/openai','gemini-2.5-pro')['status'],'unavailable')
        later={'provider':'gemini','currency':'USD','billing_kind':'api','status':'ready',
               'valid_from':'2027-01-01','input_per_million':2,'output_per_million':4,'cached_input_per_million':1}
        older=calculate_call_cost({'started_at':'2026-11-19T00:00:00Z','usage':{
            'prompt_tokens':10,'completion_tokens':5,'prompt_tokens_details':{'cached_tokens':0}}},later)
        self.assertIsNone(older['amount_usd'])

    def test_gemini_audio_split_requires_real_input_evidence(self):
        with patch('server.pricing.utc_now',return_value='2026-11-19T12:00:00Z'):
            q=price('https://generativelanguage.googleapis.com/v1beta/openai','gemini-3-flash-preview')
        self.assertTrue(docs.text_image_request({'messages':[{'role':'user','content':[{'type':'image_url'},{'type':'text'}]}]}))
        self.assertIsNone(docs.text_image_request({'messages':[{'content':[{'type':'input_audio'}]}]}))
        r=calculate_call_cost({'usage':{'prompt_tokens':100,'completion_tokens':5,'prompt_tokens_details':{'cached_tokens':0}}},q)
        self.assertIsNone(r['amount_usd'])
        self.assertIsNone(r['reference_amount_usd'])
        allowed=cost(q,cache=0)
        self.assertGreater(allowed['amount_usd'] or allowed['reference_amount_usd'],0)
