import json
import unittest

from server.pricing_publishers import (
    INPUT, OUTPUT, READ, SHORT, LONG, WRITE, PUBLISHER_SOURCES, bundled_publisher_prices,
    parse_publisher_prices, publisher_components, publisher_for_endpoint, select_publisher_rates,
)


def model(provider, body):
    source = parse_publisher_prices(provider, body)
    return {**source['models'][0], 'currency': source['currency'], 'provider': provider}


def call(inp, out=10, **fields):
    return {'usage': {'prompt_tokens': inp, 'completion_tokens': out, **fields}}


def amounts(parts):
    return {name: (count, key) for name, count, key in parts}


class PublisherTests(unittest.TestCase):
    def test_billing_route_requires_known_https_payg_endpoint(self):
        for base, expected in {
            'https://api.moonshot.cn/v1': 'kimi',
            'https://api.moonshot.ai/anthropic/v1/messages': 'kimi-intl',
            'https://open.bigmodel.cn/api/paas/v4/chat/completions': 'zhipu',
            'https://api.z.ai/api/paas/v4': 'zhipu-intl',
            'https://api.siliconflow.cn/v1': 'siliconflow',
            'https://openrouter.ai/api/v1/responses': 'openrouter',
            'https://api.z.ai/api/coding/paas/v4': None,
            'https://api.siliconflow.cn.evil.test/v1': None,
            'https://proxy.example/openrouter.ai/api/v1': None,
            'https://openrouter.ai@somewhere.example': None,
            'https://x@openrouter.ai/api/v1': None,
            'https://openrouter.ai:990/api/v1': None,
            'http://api.moonshot.cn/v1': None,
        }.items():
            with self.subTest(base=base):
                self.assertEqual(publisher_for_endpoint(base), expected)

    def test_kimi_reads_ordered_official_headings_and_currency(self):
        body = 'columns:[{title:`模型`},{title:`输出`},{title:`输入`},{title:`缓存命中`}],' + (
            'rows:[[_jsx(a,{children:`kimi-next`}),`¥9 / MTok`,`¥2 / MTok`,`¥0.1 / MTok`]]}'
        )
        row = model('kimi', body)
        self.assertEqual((row['model'], row[INPUT], row[OUTPUT], row[READ], row['currency']),
                         ('kimi-next', 2, 9, 0.1, 'CNY'))
        with self.assertRaises(ValueError): model('kimi', body.replace('¥2', '$2'))
        with self.assertRaises(ValueError): model('kimi', body.replace('¥2 / MTok', '¥2 / 1K'))

    def test_glm_domestic_dual_axis_and_ambiguous_k_boundary(self):
        body = """| 模型名称 | 上下文 | 输入单价（元/百万 Tokens） | 输出单价（元/百万 Tokens） | 缓存命中（元/百万 Tokens） |
| - | - | - | - | - |
| GLM-X | 输入 [0, 32K)，输出 [0, 0.2K) | 2 | 8 | 0.4 |
| GLM-X | 输入 [0, 32K)，输出 ≥0.2K | 3 | 14 | 0.6 |
| GLM-X | 输入 [32K, 200K) | 4 | 16 | 0.8 |
"""
        q = model('zhipu', body)
        self.assertEqual(select_publisher_rates(q, call(100, 100))[OUTPUT], 8)
        self.assertEqual(select_publisher_rates(q, call(100, 300))[OUTPUT], 14)
        self.assertEqual(select_publisher_rates(q, call(40000, 300))[OUTPUT], 16)
        self.assertEqual(select_publisher_rates(q, call(32020, 300))['status'], 'unavailable')
        self.assertEqual(select_publisher_rates(q, call(40, 201))['status'], 'unavailable')
        self.assertEqual(select_publisher_rates(q, call(250000))['status'], 'unavailable')

    def test_glm_free_and_unpublished_storage(self):
        md = """All prices are in USD. Prices per 1M tokens.
| Model | Input | Cached Input | Cached Input Storage | Output |
| - | - | - | - | - |
| GLM-X | Free | - | Limited-time Free | Free |
"""
        q = model('zhipu-intl', md)
        parts, n = publisher_components(call(20, 10), q)
        self.assertEqual(n, 20)
        self.assertEqual(amounts(parts)['input'], (20, INPUT))
        self.assertEqual(q['currency'], 'USD')
        q = model('zhipu-intl', md.replace('Limited-time Free', '$0.01 per hour'))
        self.assertIn('附加费用', amounts(publisher_components(call(20, 10), q)[0]))

    def test_siliconflow_filters_market_skus_and_prices_overnight_in_utc(self):
        skus = []
        for condition, factor in [('费用发生时段: 2点～8点', 1), ('费用发生时段: 0点～2点/8点～24点', 2)]:
            for component, value in [('input-tokens', .001), ('output-tokens', .005)]:
                skus.append({'playgroundName':'vendor/M', 'componentCode':component, 'coordinateDesc':condition,
                             'payloadBizText':'online', 'unitZhCnName':'K tokens', 'realTimePriceCnyUnit':value*factor})
        skus += [{**sku, 'playgroundName':'private/LoRA'} for sku in skus[:2]]
        data = json.dumps({'data':{'chats':[{'modelName':'vendor/M','status':'normal','subType':'chat'}],
                                  'pricingApiItems':skus}}, ensure_ascii=False)
        payload = '<script>self.__next_f.push(' + json.dumps([1, '4:'+data]) + ')</script>'
        source = parse_publisher_prices('siliconflow', payload)
        self.assertEqual([r['model'] for r in source['models']], ['vendor/M'])
        q = {**source['models'][0],'provider':'siliconflow'}
        self.assertEqual(select_publisher_rates(q, {'started_at':'2026-11-18T18:00:00Z'})[INPUT], 1)
        self.assertEqual(select_publisher_rates(q, {'started_at':'2026-11-19T00:00:00Z'})[OUTPUT], 10)
        self.assertEqual(select_publisher_rates(q, {})['status'], 'unavailable')

    def test_openrouter_usd_strict_threshold_and_later_overrides_win_per_key(self):
        body = json.dumps({'data':[{'id':'vendor/x','architecture':{'output_modalities':['text']},'pricing':{
            'prompt':'.000001','completion':'.000002',
            'overrides':[{'min_prompt_tokens':100,'prompt':'.000003'}, {'min_prompt_tokens':200,'completion':'.000006'}]}},
            {'id':'openrouter/auto','architecture':{'output_modalities':['text']}, 'pricing':{'prompt':'-1','completion':'-1'}}]})
        q = model('openrouter', body)
        self.assertEqual(q['currency'], 'USD')
        self.assertEqual(select_publisher_rates(q, call(100))[INPUT], 1)
        self.assertEqual(select_publisher_rates(q, call(101))[INPUT], 3)
        merged = select_publisher_rates(q, call(210))
        self.assertEqual((merged[INPUT], merged[OUTPUT]), (3, 6))
        self.assertEqual(len(parse_publisher_prices('openrouter', body)['models']), 1)

    def test_kimi_chat_cache_does_not_double_charge_and_respects_ttl(self):
        q = {'provider':'kimi', INPUT:13, OUTPUT:68, READ:1.3, SHORT:13, LONG:26}
        c = call(100, 10, prompt_tokens_details={'cached_tokens':40, 'cache_write_tokens':30})
        parts, total = publisher_components(c, q)
        self.assertEqual(total, 100)
        self.assertEqual(amounts(parts), {'input':(30, INPUT), 'cached_input':(40, READ), 'output':(10, OUTPUT), 'cache_write':(30, SHORT)})
        self.assertEqual(amounts(publisher_components({**c,'prompt_cache_options':{'ttl':'1h'}}, q)[0])['cache_write'], (30,LONG))
        with self.assertRaises(ValueError):
            publisher_components(call(100, 1, prompt_tokens_details={'cached_tokens':99,'cache_write_tokens':5}), q)

    def test_kimi_messages_counts_nonoverlapping_usage_and_ttl(self):
        q = {'provider':'kimi-intl', INPUT:2, OUTPUT:10, READ:.2, SHORT:2, LONG:4}
        u = {'input_tokens':30, 'output_tokens':10, 'cache_read_input_tokens':40, 'cache_creation_input_tokens':30,
             'cache_creation':{'ephemeral_1h_input_tokens':10,'ephemeral_5m_input_tokens':20}}
        parts, total = publisher_components({'usage':u}, q)
        self.assertEqual(total,100)
        self.assertEqual(amounts(parts)['cache_write_1h'],(10,LONG))
        self.assertEqual(amounts(parts)['cache_write_5m'],(20,SHORT))
        with self.assertRaises(ValueError):
            publisher_components({'usage':{**u,'cache_creation_input_tokens':31}},q)

    def test_unreported_cache_is_not_assumed_zero_for_discounted_model(self):
        q = {'provider':'zhipu', INPUT:2, OUTPUT:8, READ:.4}
        parts, _ = publisher_components(call(100, 8), q)
        self.assertEqual(amounts(parts)['input'],(None, INPUT))
        self.assertEqual(amounts(parts)['output'],(8, OUTPUT))
        no_discount = {'provider':'zhipu',INPUT:2,OUTPUT:8,'no_cache_discount':True}
        self.assertEqual(amounts(publisher_components(call(100,8),no_discount)[0])['input'],(100,INPUT))

    def test_openrouter_media_receipt_cannot_be_inferred_from_image_tokens(self):
        q = {'provider':'openrouter', INPUT:1, OUTPUT:2, 'image_price':.002,'no_cache_discount':True}
        parts,_ = publisher_components(call(100,8, prompt_tokens_details={'image_tokens':32}), q)
        self.assertIn('image_tokens_费用', amounts(parts))
        self.assertNotIn('image_tokens_费用', amounts(publisher_components(call(100,8,prompt_tokens_details={'image_tokens':0}),q)[0]))

    def test_offline_snapshots_have_exact_regions_currency_origin_and_date(self):
        for p,url in PUBLISHER_SOURCES.items():
            with self.subTest(provider=p):
                saved = bundled_publisher_prices(p)
                self.assertTrue(saved['fetched_at'])
                self.assertEqual(saved['source_url'],url)
                self.assertEqual(saved['currency'],'CNY' if saved['region']=='china' else 'USD')
                self.assertTrue(saved['models'])
