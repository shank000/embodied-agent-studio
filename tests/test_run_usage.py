import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from server.run_usage import UsageIndex


class RunUsageTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'events.jsonl'
        self.index = UsageIndex()
        self.priced = []

    def emit(self, kind, **data):
        with self.path.open('ab') as stream:
            stream.write(self.line(kind, **data))

    @staticmethod
    def line(kind, **data):
        return (json.dumps({'timestamp':'2026-11-18T18:00:00Z','event':kind,'data':data})+'\n').encode()

    def price(self, _data, row, _config, _routes):
        self.priced.append(row['call_id'])

    def snapshot(self, active=True):
        self.index.read(self.path, active=active, price_call=self.price)
        return self.index.snapshot('fixture', active=active, price_call=self.price)

    def test_all_call_scopes_complete_while_the_file_grows(self):
        self.emit('inference', call_id='setup', round=0, model='A', cost={'status':'complete','amount_usd':.03})
        self.emit('inference_start', call_id='move', round=0, started_at='T', status='running')
        self.emit('inference_start', call_id='session', usage_scope='harness_session', round=0)
        first = self.snapshot()
        self.assertEqual([r['call_id'] for r in first['preparation_calls']], ['setup','move'])
        self.assertEqual(first['session_calls'][0]['status'], 'running')
        self.emit('round_start', round=4)
        self.emit('inference', call_id='move', round=4, usage={'prompt_tokens':15,'completion_tokens':3})
        self.emit('inference_start', call_id='move', round=0, status='running')
        self.emit('inference', call_id='session', round=4, usage_scope='harness_session', total_tokens=18)
        page = self.snapshot()
        self.assertEqual(page['total'], 1)
        self.assertEqual([r['call_id'] for r in page['preparation_calls']], ['setup'])
        self.assertEqual([r['call_id'] for r in page['session_calls']], ['session'])
        self.assertEqual([(r['call_id'],r['status'],r['started_at']) for r in page['rounds'][0]['calls']],
                         [('move','complete','T')])
        self.assertEqual(page, self.snapshot())
        self.assertEqual(self.priced, ['setup','move','session'])

    def test_projection_omits_raw_payloads_and_private_data(self):
        self.emit('start', settings={'router':{'enabled':True,'targets':[{'id':'svc','model':'A',
            'base_url':'https://example.com/v1','api_key':'private-marker'}]}})
        self.emit('tool_output', raw_response='private-marker', image='very-large-camera-payload')
        self.emit('round_start', round=2, before={'objects':['very-large-camera-payload']})
        self.emit('inference', call_id='m', public_text='private-marker', reasoning={'text':'private-marker'},
                  images=['very-large-camera-payload'], upstream_endpoint='https://host.example/v1?key=private-marker',
                  probability_router={'target_id':'svc', 'api_key':'private-marker'},
                  pricing={'source_url':'https://docs.example.com/price?key=private-marker'},
                  usage={'total_tokens':12, 'raw':'private-marker',
                         'prompt_tokens_details':{'cached_tokens':5,'internal':'private-marker'}},
                  cost={'status':'complete','source_amount_cny':2.5,'breakdown':['private-marker']})
        data = self.snapshot()
        self.assertTrue(data['compact'])
        self.assertEqual(data['view'], 'usage')
        serialized = json.dumps(data)
        self.assertNotIn('private-marker', serialized)
        self.assertNotIn('very-large-camera-payload', serialized)
        row = data['rounds'][0]['calls'][0]
        self.assertEqual(row['cost']['source_amount_cny'], 2.5)
        self.assertEqual(row['pricing']['source_url'], 'https://docs.example.com/price')
        self.assertEqual(row['usage']['prompt_tokens_details'], {'cached_tokens':5})

    def test_partial_tail_rotation_interruption_and_large_run(self):
        with self.path.open('wb') as stream:
            for i in range(1, 2302):
                stream.write(self.line('inference', call_id=str(i), round=i, total_tokens=i))
            last = self.line('inference_start', call_id='partial', round=2302)
            stream.write(last[:20])
        self.assertEqual(self.snapshot()['total'], 2301)
        with self.path.open('ab') as stream: stream.write(last[20:])
        self.assertEqual(self.snapshot()['total'], 2302)
        self.assertEqual(self.snapshot(False)['rounds'][0]['calls'][0]['status'], 'interrupted')
        replacement = self.path.with_suffix('.new')
        replacement.write_bytes(self.line('inference', call_id='new', round=1))
        replacement.replace(self.path)
        page = self.snapshot()
        self.assertEqual(page['total'], 1)
        self.assertEqual(page['rounds'][0]['calls'][0]['call_id'], 'new')

    def test_legacy_detailed_copy_prefers_reported_action_usage(self):
        self.emit('observation', round=1)
        self.emit('model_output', model='legacy', internal='private-marker')
        self.emit('model_output', round=1, model='legacy', latency_s=2, public_text='private-marker')
        self.emit('action', round=1, usage={'prompt_tokens':9,'completion_tokens':3})
        calls = self.snapshot()['rounds'][0]['calls']
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]['usage'], {'prompt_tokens':9,'completion_tokens':3})
        self.emit('inference', round=1, call_id='modern', model='A')
        self.assertEqual([r['call_id'] for r in self.snapshot()['rounds'][0]['calls']], ['modern'])
