import json
import unittest

from server.provider_chat_codec import parse_response, response_json, response_shape, ResponseConversionError
from tests import test_gateway_output_limit as limits
chat = limits.chat


class EmptyResponseTests(unittest.IsolatedAsyncioTestCase):
    config = limits.OutputLimitTests.config
    request = limits.OutputLimitTests.request
    async def test_empty_reply_retries_same_route_history_and_retains_both_usage_records(self):
        empty = chat()
        empty['choices'][0]['message']['content'] = None
        result, calls, log = await self.request([empty, chat()], config=self.config(routed=True))
        self.assertEqual(result.status_code, 200)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])
        self.assertEqual([r['probability_router']['index'] for r in log.ends], [1, 1])
        self.assertEqual(log.ends[0]['error_type'], 'empty_model_response')
        self.assertEqual(log.ends[0]['response_shape']['content_chars'], 0)
        self.assertGreater(log.ends[0]['response_shape']['reasoning_chars'], 0)
        self.assertFalse(log.ends[0]['response_shape']['converted_has_output'])
        self.assertTrue(log.ends[1]['response_shape']['converted_has_output'])
        self.assertFalse(log.ends[0]['response_returned'])
        self.assertEqual(sum(r['output_tokens'] for r in log.ends), 100)
        self.assertEqual(log.ends[1]['parent_call_id'], log.ends[0]['call_id'])
        self.assertNotIn('fixture public summary', json.dumps(log.ends[0]['response_shape']))

    async def test_persistent_empty_is_bounded_and_not_reported_as_success(self):
        empty = chat()
        empty['choices'][0]['message']['content'] = '  '
        result, calls, log = await self.request([empty])
        self.assertEqual(result.status_code, 400)
        self.assertEqual(result.json()['error']['type'], 'empty_model_response')
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(log.starts), len(log.ends))
        self.assertTrue(all(not r['response_returned'] for r in log.ends))

    async def test_empty_response_respects_original_request_deadline(self):
        empty = chat()
        empty['choices'][0]['message']['content'] = None
        result, calls, log = await self.request([empty, chat()], short_timeout=.5)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result.status_code, 400)

    async def test_valid_tools_and_refusals_are_not_retried(self):
        for message in ({'content': None, 'tool_calls': [{'id': 'one', 'function': {'name': 'move', 'arguments': '{}'}}]},
                        {'content': None, 'refusal': 'Cannot comply.'}):
            body = chat()
            body['choices'][0]['message'] = message
            result, calls, _ = await self.request([body])
            self.assertEqual(result.status_code, 200)
            self.assertEqual(len(calls), 1)


class CodecCompletionTests(unittest.TestCase):
    def test_fragmented_legacy_sse_function_call_is_preserved(self):
        chunks = [{'choices': [{'delta': {'function_call': {'name': 'move', 'arguments': '{"x":'}}}]},
                  {'choices': [{'delta': {'function_call': {'arguments': '1}'}}, 'finish_reason': 'function_call'}]}]
        raw = b''.join(b'data: ' + json.dumps(c).encode() + b'\n\n' for c in chunks) + b'data: [DONE]\n\n'
        parsed = parse_response(raw)
        result = response_json(parsed)
        self.assertEqual(result['output'][0]['name'], 'move')
        self.assertEqual(result['output'][0]['arguments'], '{"x":1}')
        self.assertTrue(response_shape(parsed)['legacy_function_call'])

    def test_malformed_tools_never_silently_become_empty_completion(self):
        for call in ({'function': {'arguments': '{}'}}, 'bad', {'function': 'bad'}):
            body = chat()
            body['choices'][0]['message'] = {'tool_calls': [call]}
            with self.assertRaises(ResponseConversionError):
                response_json(body)
