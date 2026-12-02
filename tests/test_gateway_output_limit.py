"""Finished output limits are recoverable; ambiguous delivery never is."""
import asyncio
import json
import os
import unittest
from types import SimpleNamespace

import httpx

from server.agent import AgentConfig
from server.autonomy_cli import _session_failure_detail
from server.provider_gateway import ProviderGateway
from server.provider_output_limit import recovery_payload
from tests.test_provider_gateway import Recorder


def chat(reason='stop', *, partial_tool=False, model='qwen3.8-flash'):
    message = {'role': 'assistant', 'content': 'Ready' if reason == 'stop' else None,
               'reasoning_content': 'fixture private deliberation'}
    if partial_tool:
        message['tool_calls'] = [{'id': 'unsafe-partial', 'type': 'function',
            'function': {'name': 'move', 'arguments': '{"x":'}}]
    return {'id': 'chat-fixture', 'model': model, 'choices': [{'index': 0,
        'finish_reason': reason, 'message': message}],
        'usage': {'prompt_tokens': 47048, 'completion_tokens': 16382 if reason == 'length' else 50,
                  'prompt_tokens_details': {'cached_tokens': 0},
                  'completion_tokens_details': {'reasoning_tokens': 16382 if reason == 'length' else 20}}}


class OutputLimitTests(unittest.IsolatedAsyncioTestCase):
    def config(self, *, routed=False, **overrides):
        value = dict(provider='compatible', model='qwen3.8-flash',
            base_url='http://127.0.0.1:1/v1', api_key='fixture-secret',
            max_output_tokens=16384, timeout_s=30)
        value.update(overrides)
        config = AgentConfig(harness='uni_robot_agent', harness_mode='autonomous', **value)
        if routed:
            config.router = type(config.router)(enabled=True, seed=9, targets=[
                {**value, 'id': 'qwen', 'weight': 80, 'price': {'input': 1, 'output': 2, 'source': 'fixture'}},
                {**value, 'id': 'other', 'model': 'deepseek-flash', 'weight': 20}])
        return config

    async def request(self, responses, *, config=None, request_body=None, short_timeout=None):
        config = config or self.config()
        calls, log = [], Recorder()
        async def handle(request):
            calls.append(json.loads(request.content))
            response = responses[min(len(calls)-1, len(responses)-1)]
            if callable(response):
                return await response(request)
            if isinstance(response, bytes):
                class Bytes(httpx.AsyncByteStream):
                    async def __aiter__(self):
                        yield response
                return httpx.Response(200, stream=Bytes(), headers={'content-type': 'text/event-stream'})
            return httpx.Response(200, json=response)
        async with ProviderGateway(config, log=log) as gateway:
            if short_timeout is not None:
                # Accelerate the existing deadline in the fixture only.
                gateway.direct_target = gateway.direct_target.model_copy(update={'timeout_s': short_timeout})
            await gateway._client.aclose()
            gateway._client = httpx.AsyncClient(transport=httpx.MockTransport(handle), trust_env=False)
            c = gateway.client_config(config)
            async with httpx.AsyncClient(trust_env=False, timeout=10) as client:
                result = await client.post(c.base_url + '/responses',
                    headers={'Authorization': 'Bearer ' + gateway.token},
                    json=request_body or {'model': 'planner', 'input': 'Unchanged task',
                        'tools': [{'type': 'function', 'name': 'move', 'parameters': {'type': 'object'}}]})
        return result, calls, log

    async def test_default_qwen_recovers_inside_same_limit_and_route_with_both_costs(self):
        config = self.config(routed=True)
        before = config.model_dump()
        result, calls, log = await self.request([chat('length'), chat()], config=config)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]['model'], 'qwen3.8-flash')
        self.assertEqual(calls[1], {**calls[0], 'thinking_budget': 8192})
        self.assertEqual(calls[1]['max_completion_tokens'], 16384)
        self.assertEqual(config.model_dump(), before)
        self.assertEqual([row['probability_router']['index'] for row in log.ends], [1, 1])
        self.assertEqual([row['status'] for row in log.ends], ['error', 'complete'])
        self.assertFalse(log.ends[0]['response_complete'])
        self.assertFalse(log.ends[0]['response_returned'])
        self.assertEqual(log.ends[0]['incomplete_details'], {'reason': 'max_output_tokens'})
        self.assertEqual(log.ends[0]['output_capture']['status'], 'partial')
        self.assertEqual(log.ends[1]['parent_call_id'], log.ends[0]['call_id'])
        self.assertEqual(log.ends[1]['retry_index'], 1)
        self.assertEqual(sum(row['output_tokens'] for row in log.ends), 16432)
        self.assertTrue(all(row['cost']['amount_usd'] > 0 for row in log.ends))
        self.assertIsNone(log.ends[0]['reasoning']['text'])
        self.assertNotIn('fixture private deliberation', json.dumps(log.ends))
        self.assertNotIn('fixture-secret', json.dumps(log.ends))

    async def test_partial_tool_is_quarantined_until_a_complete_generation(self):
        result, calls, log = await self.request([chat('length', partial_tool=True), chat()],
            request_body={'model': 'planner', 'input': 'Unchanged task', 'stream': True})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(len(calls), 2)
        self.assertNotIn('unsafe-partial', result.text)
        self.assertNotIn('response.incomplete', result.text)
        self.assertIn('response.completed', result.text)
        self.assertEqual(log.ends[0]['public_tool_calls'][0]['id'], 'unsafe-partial')
        self.assertFalse(log.ends[0]['response_returned'])

    async def test_persistent_limit_is_bounded_and_never_claims_complete(self):
        result, calls, log = await self.request([chat('length', partial_tool=True)])
        self.assertEqual(result.status_code, 400)
        self.assertEqual(result.json()['error']['type'], 'output_limit_exceeded')
        self.assertIn('一次恢复后', result.json()['error']['message'])
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(log.starts), len(log.ends))
        self.assertTrue(all(not row['response_complete'] and not row['response_returned'] for row in log.ends))
        self.assertNotIn('unsafe-partial', result.text)

    async def test_explicit_effort_and_other_vendors_are_not_silently_changed(self):
        for model, effort in [('qwen3.8-flash', 'xhigh'), ('deepseek-flash', None)]:
            result, calls, _ = await self.request([chat('length'), chat()],
                config=self.config(model=model, reasoning=effort))
            self.assertEqual(result.status_code, 200)
            self.assertEqual(calls[0], calls[1])
            self.assertNotIn('thinking_budget', calls[1])

    async def test_complete_sse_length_is_recoverable_with_usage(self):
        chunk = chat('length')
        chunk['choices'][0]['delta'] = chunk['choices'][0].pop('message')
        raw = b'data: ' + json.dumps(chunk).encode() + b'\n\ndata: [DONE]\n\n'
        result, calls, log = await self.request([raw, chat()])
        self.assertEqual(result.status_code, 200)
        self.assertEqual(len(calls), 2)
        self.assertEqual(log.ends[0]['output_tokens'], 16382)

    async def test_broken_stream_and_content_filter_are_never_retried(self):
        raw = b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
        for response in (raw, chat('content_filter')):
            result, calls, log = await self.request([response, chat()])
            self.assertEqual(len(calls), 1)
            self.assertFalse(log.ends[0]['response_returned'])
            self.assertNotIn('response.completed', result.text)

    async def test_no_retry_when_remaining_request_budget_is_too_short(self):
        result, calls, log = await self.request([chat('length'), chat()], short_timeout=.5)
        self.assertEqual(result.status_code, 400)
        self.assertEqual(len(calls), 1)
        self.assertIn('剩余时间不足', result.json()['error']['message'])
        self.assertFalse(log.ends[0]['response_complete'])

    async def test_http_error_is_not_retried_as_output_limit(self):
        async def rejected(request):
            return httpx.Response(502, json=chat('length'))
        result, calls, _ = await self.request([rejected, chat()])
        self.assertEqual(result.status_code, 502)
        self.assertEqual(len(calls), 1)

    async def test_body_deadline_is_not_reset_by_recovery(self):
        class Slow(httpx.AsyncByteStream):
            async def __aiter__(self):
                await asyncio.sleep(.3)
                yield json.dumps(chat('length')).encode()
        async def slow(request):
            return httpx.Response(200, stream=Slow(), headers={'content-type': 'application/json'})
        result, calls, log = await self.request([slow, chat()], short_timeout=.05)
        self.assertEqual(result.status_code, 504)
        self.assertEqual(len(calls), 1)
        self.assertFalse(log.ends[0]['response_complete'])
        self.assertEqual(log.ends[0]['error_type'], 'model_response_timeout')

    async def test_cancellation_during_recovery_does_not_leave_an_upstream_request(self):
        calls, log, pending, cancelled = [], Recorder(), asyncio.Event(), asyncio.Event()
        async def handler(request):
            calls.append(json.loads(request.content))
            if len(calls) == 1:
                return httpx.Response(200, json=chat('length'))
            pending.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise
        config = self.config()
        async with ProviderGateway(config, log=log) as gateway:
            await gateway._client.aclose()
            gateway._client = httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False)
            c = gateway.client_config(config)
            async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
                request = asyncio.create_task(client.post(c.base_url + '/responses',
                    headers={'Authorization': 'Bearer ' + gateway.token}, json={'input': 'fixture'}))
                await asyncio.wait_for(pending.wait(), 2)
                await gateway.close(reason='test_user_stop')
                await asyncio.gather(request, return_exceptions=True)
        self.assertTrue(cancelled.is_set())
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(log.starts), len(log.ends))
        self.assertEqual(log.ends[-1]['status'], 'cancelled')
        self.assertFalse(log.ends[-1]['response_returned'])

    async def test_provider_owned_tools_disable_replay(self):
        # Kimi native search is a service-executed tool; not a robot MCP tool.
        result, calls, _ = await self.request([chat('length')],
            config=self.config(model='kimi-k2.6'), request_body={
                'input': 'fixture', 'tools': [{'type': 'web_search'}]})
        self.assertEqual(result.status_code, 400)
        self.assertEqual(len(calls), 1)
        self.assertIn('内置工具', result.json()['error']['message'])

    async def test_native_responses_incomplete_is_not_logged_as_success(self):
        raw = b'data: ' + json.dumps({'type': 'response.incomplete', 'response': {
            'id': 'native', 'status': 'incomplete', 'output': [],
            'incomplete_details': {'reason': 'max_output_tokens'},
            'usage': {'input_tokens': 12, 'output_tokens': 512}}}).encode() + b'\n\n'
        result, calls, log = await self.request([raw], config=self.config(provider='openai', model='gpt-fixture'),
            request_body={'input': 'fixture', 'stream': True})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(len(calls), 1)  # Native stream may already have dispatched tools.
        self.assertEqual(log.ends[0]['error_type'], 'output_limit_exceeded')
        self.assertFalse(log.ends[0]['response_complete'])
        self.assertFalse(log.ends[0]['response_returned'])

    def test_recovery_policy_never_overwrites_explicit_thinking_or_tools(self):
        target = SimpleNamespace(model='qwen3.8-flash', reasoning=None, max_output_tokens=16384)
        for payload in ({'max_completion_tokens': 16384, 'thinking_budget': 1000},
                        {'max_completion_tokens': 16384, 'enable_thinking': False}):
            self.assertEqual(recovery_payload(payload, target)[0], payload)
        self.assertIsNone(recovery_payload({'tools': [{'type': 'builtin_function'}]}, target))

    def test_terminal_error_is_clear_and_deduplicated_without_hiding_other_errors(self):
        error = 'stream disconnected before completion: Incomplete response returned, reason: max_output_tokens'
        self.assertEqual(_session_failure_detail([error, error]).count('模型输出达到'), 1)
        self.assertNotIn('stream disconnected', _session_failure_detail([error, error]))
        self.assertEqual(_session_failure_detail(['access denied', 'access denied']), 'access denied')
        self.assertEqual(_session_failure_detail(['ReadTimeout']), 'ReadTimeout')


@unittest.skipUnless(os.getenv('TIERACT_STRICT_CLI_TESTS') == '1', 'opt-in real CLI with local fake provider')
class OutputLimitCliTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_codex_keeps_history_and_executes_each_robot_tool_once(self):
        from tests.test_autonomy_cli import NativeAutonomousCliTests
        from server.autonomy_cli import run_codex_session
        fixture = NativeAutonomousCliTests('test_real_codex_continues_after_camera_and_action_feedback')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        calls, log = [], Recorder()
        config = AgentConfig(provider='compatible', harness='uni_robot_agent', harness_mode='autonomous',
            model='qwen3.8-flash', api_key='fixture-model', base_url=fixture.base + '/v1', timeout_s=30)

        async def handler(request):
            body = json.loads(request.content)
            calls.append(body)
            # Truncate the request AFTER observe, BEFORE the first motion.
            if len(calls) == 2:
                return httpx.Response(200, json=chat('length', partial_tool=True))
            step = len(calls) - (1 if len(calls) > 2 else 0)
            result = chat('stop' if step >= 5 else 'tool_calls')
            if step < 5:
                name = ('observe', 'execute_action', 'verify_task', 'finish')[step - 1]
                wire = next(tool['function']['name'] for tool in body['tools']
                            if tool['function']['name'].endswith('exec'))
                code = (f'const r = await tools.mcp__robot__{name}({{}}); for (const c of r.content) {{'
                        'if(c.type==="image") image(c); else if(c.type==="text") text(c.text); }')
                result['choices'][0]['message']['tool_calls'] = [{'id': f'call-{step}', 'type': 'function',
                    'function': {'name': wire, 'arguments': json.dumps({'input': code})}}]
            return httpx.Response(200, json=result)

        async with ProviderGateway(config, log=log) as gateway:
            await gateway._client.aclose()
            gateway._client = httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False)
            result = await asyncio.wait_for(run_codex_session(gateway.client_config(config),
                'Observe, execute_action, verify_task, then finish the robot task.',
                fixture.base + '/mcp', 'fixture-mcp', fixture.events.append,
                system_prompt='Use only the supplied robot tools, preserving feedback.'), 60)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(fixture.calls, ['observe', 'execute_action', 'verify_task', 'finish'])
        self.assertEqual(len(calls), 6)
        self.assertEqual(calls[2], {**calls[1], 'thinking_budget': 8192})
        self.assertIn('physical feedback returned', json.dumps(calls[2]))
        self.assertEqual([row['status'] for row in log.ends],
                         ['complete', 'error', 'complete', 'complete', 'complete', 'complete'])
        self.assertTrue(all(row['max_output_tokens'] == 16384 for row in log.ends))
        print('Output limit recovery: 6 model requests, 4 robot tools, no repeated actions')


if __name__ == '__main__':
    unittest.main()
