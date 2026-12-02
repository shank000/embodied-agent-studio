"""Regressions for real-size camera history, bounded text, and native wire data."""
import base64
from copy import deepcopy
import io
import json
import random
import unittest

from PIL import Image

from server.autonomy_cli import _public
from server.uni_context import UniContextOptions, select_context, context_error_detail
from server.uni_context_vendor.policies.sliding_window import ContextBudgetExceeded


def picture():
    data = random.Random(7).randbytes(640 * 480 * 3)
    stream = io.BytesIO()
    Image.frombytes('RGB', (640, 480), data).save(stream, format='PNG')
    return base64.b64encode(stream.getvalue()).decode()


def request(output):
    return {'model': 'fixture', 'instructions': 'Robot instructions', 'input': [
        {'type': 'message', 'role': 'user', 'content': 'Arrange the objects.'},
        {'type': 'function_call', 'call_id': 'camera', 'name': 'capture_scene', 'arguments': '{}'},
        {'type': 'function_call_output', 'call_id': 'camera', 'output': output}]}


class ContextMediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = picture()

    def parts(self):
        return [{'type': 'input_image', 'image_url': 'data:image/png;base64,' + self.image}] * 3 + [
            {'type': 'input_text', 'text': 'Camera calibration and object observation.'}]

    def test_large_real_camera_images_do_not_become_base64_text_tokens(self):
        body = request(self.parts()); original = deepcopy(body)
        selected, note = select_context(body, 'responses')
        self.assertEqual(selected, original)
        self.assertEqual(body, original)
        self.assertLess(note['estimated_tokens_after'], 15000)
        self.assertEqual(note['estimated_image_count'], 3)
        self.assertEqual(note['reason'], 'under_budget')

    def test_legacy_mcp_envelope_restores_actual_images_and_keeps_text(self):
        envelope = json.dumps({'content': [
            {'type': 'image', 'data': self.image, 'mimeType': 'image/png'},
            {'type': 'text', 'text': 'step 4: calibrated observation'}], 'isError': False})
        body = request([{'type': 'input_text', 'text': envelope}])
        selected, note = select_context(body, 'responses')
        output = selected['input'][-1]['output']
        self.assertEqual(output[0]['type'], 'input_image')
        self.assertEqual(output[0]['image_url'], 'data:image/png;base64,' + self.image)
        self.assertEqual(output[1]['text'], 'step 4: calibrated observation')
        self.assertEqual(note['normalized_tool_images'], 1)
        self.assertNotIn(self.image, json.dumps(_public({'result': {'content': [{'type': 'text', 'text': envelope}]}}, ())))
        # This is tool-result normalization, not reinterpretation of user prose.
        user = {'input': [{'type': 'message', 'role': 'user', 'content': envelope}]}
        with self.assertRaises(ContextBudgetExceeded):
            select_context(user, 'responses')

    def test_image_window_still_evicts_upstream_batch_and_preserves_call_pairs(self):
        body = request([]);body['input'] = body['input'][:1]
        for i in range(24):
            body['input'].extend([
                {'type': 'function_call', 'call_id': str(i), 'name': 'capture_scene', 'arguments': '{}'},
                {'type': 'function_call_output', 'call_id': str(i), 'output': [self.parts()[0], {'type': 'input_text', 'text': f'receipt {i}'}]}])
        selected, note = select_context(body, 'responses')
        self.assertEqual(len(selected['input']), len(body['input']))
        self.assertEqual(note['reason'], 'image_window')
        for i in range(24):
            output = selected['input'][2 + i * 2]['output']
            self.assertEqual(output[1]['text'], f'receipt {i}')
            self.assertEqual(output[0]['type'], 'input_text' if i < 20 else 'input_image')
        self.assertNotIn('_tieract_image_budget_id', json.dumps(selected))

    def test_messages_round_trip_preserves_signed_thinking_and_native_images(self):
        image = {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': self.image}}
        body = {'system': 'robot', 'messages': [
            {'role': 'user', 'content': 'task'},
            {'role': 'assistant', 'content': [{'type': 'thinking', 'thinking': 'public test summary', 'signature': 'unchanged'},
                {'type': 'tool_use', 'id': 'one', 'name': 'capture_scene', 'input': {}}]},
            {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 'one', 'content': [image, {'type': 'text', 'text': 'receipt'}]}]}]}
        self.assertEqual(select_context(body, 'messages')[0], body)

    def test_real_text_overflow_and_provider_owned_history_still_fail_closed(self):
        with self.assertRaises(ContextBudgetExceeded) as caught:
            select_context(request('x' * 600000), 'responses')
        text, diagnostic = context_error_detail(caught.exception, UniContextOptions())
        self.assertEqual(diagnostic['reason'], 'protected_context_exceeds_budget')
        self.assertGreater(diagnostic['estimated_protected_tokens'], diagnostic['target_tokens'])
        self.assertNotIn('x' * 20, text)
        for field in ('conversation', 'previous_response_id'):
            with self.assertRaises(ValueError):
                select_context({**request('result'), field: 'provider-owned'}, 'responses')

    def test_malformed_messages_are_rejected_as_validation_errors(self):
        for block in ({'type': 'tool_use', 'name': 'camera'}, {'type': 'tool_result'}, 42):
            with self.assertRaises(ValueError):
                select_context({'messages': [{'role': 'assistant', 'content': [block]}]}, 'messages')
        with self.assertRaises(ValueError):
            select_context({'input': None}, 'responses')

    def test_non_image_payloads_never_gain_replacement_semantics(self):
        body = request([{'type': 'input_text', 'text': 'unchanged', '_tieract_image_budget_id': []}])
        self.assertEqual(select_context(body, 'responses')[0], body)


if __name__ == '__main__':
    unittest.main()
