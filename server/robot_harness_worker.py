"""Child runtime: official uni scheduling or Strands planning; TierAct owns physics."""
import asyncio
import base64
from contextlib import asynccontextmanager, redirect_stdout
import json
from importlib.metadata import version
import re
import sys
import threading
import time
from uuid import uuid4

from .uni_libero_profile import UNI_HARNESSES, UNI_LIBERO_HARNESS

OUTPUT = sys.stdout
OUTPUT_LOCK = threading.Lock()
SKILL_GUIDANCE = re.compile(
    r"\nUse the declared skill-path listing tool without arguments.*?"
    r"A skill is guidance, not present scene state or evidence of physical success\.\n",
    re.DOTALL)
CONTROL_TOOLS = frozenset({
    'get_tool_result', 'wait_for_tool', 'wait_for_tools', 'list_tool_jobs',
    'cancel_tool', 'queue_status', 'flush_queue',
})


def planner_prompt(prompt, tool_names):
    """Drop official skill guidance when this adapter exposes no skill tools."""
    if {'list_skills', 'read_skill'} & set(tool_names):
        return prompt
    return SKILL_GUIDANCE.sub('\n', prompt)


def task_from_prompt(prompt):
    """Recover the user task from the workbench-owned autonomous prompt."""
    marker = 'User task:\n'
    value = prompt.split(marker, 1)[1] if marker in prompt else prompt
    return value.split('\nBudgets:', 1)[0].strip()


def robodojo_task_id(task):
    """Match a human-readable workbench task to one pinned RoboDojo task."""
    try:
        from server.robodojo_catalog import catalog
        text = task.lower()
        matches = []
        for item in catalog()['tasks']:
            candidates = (item['id'].lower(), item['id'].replace('_', ' ').lower(),
                          item.get('name', '').lower())
            matched = [candidate for candidate in candidates if candidate and candidate in text]
            if matched:
                matches.append((max(map(len, matched)), item['id']))
        if matches:
            return max(matches)[1]
    except Exception:
        # Prompt construction must not make a robot session fail when the
        # catalog is unavailable; the task instruction remains authoritative.
        return None
    return None


def official_prompt(prompt, tool_names):
    """Build the official RoboDojo system/user prompt for this TierAct task."""
    from uni_robot_agent.context.prompt import Prompt, PromptContext, assemble_prompt, get_prompts_dir
    from uni_robot_agent.integrations.robodojo.prompt import load_task_requirements

    task = task_from_prompt(prompt)
    system = (get_prompts_dir() / 'robodojo/system.md').read_text(encoding='utf-8')
    base = Prompt(user=f"Task: {task}\nInstruction: {task}\n", system=system)
    task_id = robodojo_task_id(task)
    if task_id:
        try:
            requirements = load_task_requirements(task_id)
        except ValueError:
            requirements = ''
        if requirements:
            base = base.append(user=requirements)
    return assemble_prompt(base, PromptContext(
        integration_name='robodojo', task=task, tool_names=tuple(tool_names),
        tool_return_mode='background', resource_scheduling='per-resource'))


def emit(event):
    with OUTPUT_LOCK:
        OUTPUT.write(json.dumps(event, ensure_ascii=False, default=str)+'\n')
        OUTPUT.flush()


@asynccontextmanager
async def parent_client(payload):
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    timeout = payload['config']['autonomy_timeout_s']
    async with httpx2.AsyncClient(headers={'Authorization': 'Bearer '+payload['mcp_token']}, timeout=timeout) as http:
        async with streamable_http_client(payload['mcp_url'], http_client=http) as streams:
            async with ClientSession(streams[0], streams[1], read_timeout_seconds=timeout) as session:
                await session.initialize()
                yield session


def uni_output(result):
    from uni_robot_agent.tools.toolkit import ImageAttachment, ToolOutput
    text, images = [], []
    data = result.model_dump(by_alias=True)
    for block in data.get('content', []):
        if block['type'] == 'text': text.append(block['text'])
        elif block['type'] == 'image':
            images.append(ImageAttachment(base64.b64decode(block['data']), block['mimeType']))
    return ToolOutput(success=not data.get('isError'), error='\n'.join(text) if data.get('isError') else None,
                      extra={'feedback': text}, images=images)


class UniBridge:
    def __init__(self, parent, definitions, loop):
        self.active = True
        self.parent = parent
        self.loop = loop
        self.definitions = definitions
        self.latest_observation = None
        self.latest_observation_id = None
        self.latest_images = {}
        self.finished = False
        self.domain = None
        self.executor = None

    def attach(self, domain):
        from uni_robot_agent.tools.toolkit import Toolkit, ToolDef
        from uni_robot_agent.execution import ParallelToolExecutor
        from uni_robot_agent.execution.scheduler import ToolExecutionPolicy
        self.domain = domain
        toolkit = Toolkit()
        def binding(name):
            def handler(**arguments):
                return self.parent_call(name, arguments)
            return handler
        visible_definitions = [item for item in self.definitions if item.name in CONTROL_TOOLS]
        toolkit.register_tools([ToolDef(item.name, {'name': item.name, 'description': item.description or '',
            'input_schema': item.input_schema}, binding(item.name), provider_id='tieract')
            for item in visible_definitions]
            + domain.tool_defs)
        toolkit.set_solved_fn(lambda: domain.episode.task_success)
        policies = {item.name: ToolExecutionPolicy(resource_key='episode', concurrency='exclusive',
            return_mode='background', mutates_world=False) for item in visible_definitions}
        policies.update(domain.policies)
        listeners = []
        if getattr(domain, 'hybrid', None) is not None:
            from .pi_actor_events import ActorEvents
            observer = ActorEvents(domain.hybrid.client, emit)
            domain.hybrid.provider.runner.actor = observer
            listeners.append(observer)
        self.executor = ParallelToolExecutor(toolkit, policies=policies, listeners=listeners)
        self.executor.add_queue_listener(lambda snapshot: emit({'type': 'tool_queue', 'snapshot': snapshot}))

    def parent_call(self, name, arguments):
        if not self.active:
            raise RuntimeError('This task has stopped.')
        result = asyncio.run_coroutine_threadsafe(
            self.parent.call_tool(name, arguments), self.loop).result()
        return self._remember(result)

    def _remember(self, result):
        output = uni_output(result)
        data = result.model_dump(by_alias=True)
        observation = None
        observation_id = None
        camera = None
        images = {}
        for block in data.get('content', []):
            if block.get('type') == 'text' and isinstance(block.get('text'), str):
                text = block['text']
                if text.startswith('Camera: '):
                    camera = text.removeprefix('Camera: ').strip()
                    continue
                try:
                    value = json.loads(text)
                except (TypeError, ValueError):
                    continue
                observation = value.get('observation') if isinstance(value, dict) else None
                if not isinstance(observation, dict):
                    continue
                observation_id = value.get('observation_id') or observation.get('observation_id')
            elif block.get('type') == 'image' and isinstance(block.get('data'), str):
                try:
                    payload = base64.b64decode(block['data'])
                except (ValueError, TypeError):
                    continue
                if camera is not None:
                    images[camera] = payload
                    camera = None
        if observation is not None and type(observation_id) is int:
            self.latest_observation = observation
            self.latest_observation_id = observation_id
            self.latest_images = images
            if not images:
                names = [item.get('name') for item in observation.get('cameras') or []
                         if isinstance(item, dict)]
                raw = [base64.b64decode(block['data']) for block in data.get('content', [])
                       if block.get('type') == 'image' and isinstance(block.get('data'), str)]
                self.latest_images = dict(zip(names, raw)) if len(names) == len(raw) else {}
            output.extra['snapshot_id'] = f'observation-{observation_id}'
        return output

    def tools(self):
        return [{'name': s['name'], 'description': s.get('description', ''), 'inputSchema': s['input_schema']}
                for s in self.executor.get_tool_schemas()]

    async def call(self, name, arguments):
        from uni_robot_agent.services.mcp.results import encode_call_result
        if not self.active: return {'isError': True, 'content': [{'type': 'text', 'text': 'This task has stopped.'}]}
        result = await asyncio.to_thread(self.executor.call, name, arguments)
        return encode_call_result(result)

    async def close(self):
        self.active = False
        # The parent revokes its robot session before terminating this process.
        # Running physical work belongs to the parent, never the queue worker.

    def turn_status(self):
        # This authenticated controller endpoint is not an extra planner tool.
        # Queue summaries contain no action arguments, outputs or evaluator state.
        result = self.executor.call('list_tool_jobs', {}).output
        if result is None:
            raise RuntimeError('Uni scheduler did not return its job state')
        jobs = result.extra.get('jobs')
        if not result.success or not isinstance(jobs, list):
            raise RuntimeError('Uni scheduler did not return its job state')
        return {'schema': 'uni-session-lifecycle-v1', 'active': self.active,
                'finish_submitted': self.domain._outcome is not None,
                'jobs': [{k: j.get(k) for k in ('job_id', 'tool_name', 'status')} for j in jobs]}


async def uni(payload):
    from .autonomy_mcp import robot_endpoint
    from .uni_environment_protocol import TierActProtocolEnvironment, episode_prompt
    async with parent_client(payload) as parent:
        definitions = (await parent.list_tools()).tools
        bridge = UniBridge(parent, definitions, asyncio.get_running_loop())
        observation = bridge._remember(await parent.call_tool('observe', {'calibrated': True}))
        if not observation.success:
            raise RuntimeError(observation.error or 'The robot environment did not return its initial observation')
        task = task_from_prompt(payload['prompt'])
        # The prepared environment owns task identity; language instructions can
        # mention other tasks and must not select the wrong official skill.
        task_id = (bridge.latest_observation or {}).get('task_id')
        libero = payload['config']['harness'] == UNI_LIBERO_HARNESS
        if libero:
            from .uni_libero_environment import TierActLiberoProtocolEnvironment, libero_episode_prompt
            domain = TierActLiberoProtocolEnvironment(bridge, task=task, task_id=task_id)
        else:
            task_id = task_id or robodojo_task_id(task)
            hybrid_config = payload['config'] if payload['config'].get('autonomy_actor_enabled') else None
            domain = TierActProtocolEnvironment(
                bridge, task=task, task_id=task_id, hybrid_config=hybrid_config,
                api_key=payload.get('api_key', ''),
            )
        try:
            domain.start()
            if task_id and not libero:
                from uni_robot_agent.integrations.robodojo.prompt import load_task_requirements
                try:
                    domain.episode.task_requirements = load_task_requirements(task_id)
                except ValueError:
                    domain.episode.task_requirements = ''
            bridge.attach(domain)
            async with robot_endpoint(bridge, token=payload['mcp_token']) as (url, _):
                names = tuple(item['name'] for item in bridge.tools())
                if domain.hybrid is not None:
                    emit({'type': 'hybrid_actor', **domain.hybrid.summary})
                if libero:
                    assembled = libero_episode_prompt(domain.episode, task, names, domain.prompt_contributions)
                    implementation = 'uni-robot-agent protocol 4 / standard LIBERO Panda adapter'
                else:
                    assembled = episode_prompt(
                        domain.episode, task, names, domain.prompt_contributions,
                        tool_profile='hybrid' if domain.hybrid is not None else 'direct',
                        action_model_name=(domain.hybrid.client.info.model if domain.hybrid is not None else None))
                    implementation = (
                        'official protocol 4 + EnvironmentClient + actor.v3/HybridTools/ChunkReviewer '
                        '/ TierAct research backend' if domain.hybrid is not None else
                        'official protocol 4 + EnvironmentClient + SceneTools/GripperTools/EpisodeTools '
                        '/ TierAct research backend'
                    )
                emit({'type': 'ready', 'url': url, 'tools': names,
                      'prompt': planner_prompt(assembled.flatten(), names),
                      'system_prompt': planner_prompt(assembled.system or '', names),
                      'task_prompt': assembled.user,
                      'version': version('uni-robot-agent-runtime'),
                      'implementation': implementation})
                await asyncio.Event().wait()
        finally:
            await asyncio.to_thread(domain.shutdown)


def make_strands_model(config, key):
    args = {'api_key': key, 'base_url': config['base_url'], 'max_retries': 0, 'timeout': config['timeout_s']}
    effort, limit = config.get('reasoning'), config['max_output_tokens']
    if config['provider'] == 'anthropic':
        from strands.models.anthropic import AnthropicModel
        options = {'model_id': config['model'], 'max_tokens': limit}
        if effort: options['params'] = {'output_config': {'effort': effort}}
        return AnthropicModel(client_args=args, **options)
    if config['provider'] == 'openai':
        from strands.models.openai_responses import OpenAIResponsesModel
        params = {'max_output_tokens': limit}
        if effort: params['reasoning'] = {'effort': effort}
        return OpenAIResponsesModel(client_args=args, model_id=config['model'], params=params,
                                    use_native_token_count=False)
    from strands.models.openai import OpenAIModel
    params = {'max_tokens': limit}
    if effort: params['reasoning_effort'] = effort
    from urllib.parse import urlsplit
    if urlsplit(config['base_url']).hostname == 'api.deepseek.com':
        params['extra_body'] = {'thinking': {'type': config.get('deepseek_thinking', 'enabled')}}
        if config.get('deepseek_thinking') == 'disabled': params.pop('reasoning_effort', None)
    return OpenAIModel(client_args=args, model_id=config['model'], params=params)


def record_model(model, config):
    original = model.stream
    async def stream(*args, **kwargs):
        call_id, started = 'strands:'+uuid4().hex, time.monotonic()
        usage, texts, reasoning, error = None, [], [], None
        emit({'type': 'model_start', 'call_id': call_id})
        try:
            async for event in original(*args, **kwargs):
                raw = (event.get('metadata') or {}).get('usage')
                if raw is not None: usage = raw
                delta = (event.get('contentBlockDelta') or {}).get('delta') or {}
                if delta.get('text'): texts.append(delta['text'])
                if (delta.get('reasoningContent') or {}).get('text'): reasoning.append(delta['reasoningContent']['text'])
                yield event
        except BaseException as exc:
            error = str(exc) or type(exc).__name__
            raise
        finally:
            # SDK usage is retained, with only reported fields mapped. No zero
            # fill for missing/cancelled requests or invented cache detail.
            normalized = None
            if usage is not None:
                normalized = {new: usage[old] for old, new in (
                    ('inputTokens', 'input_tokens'), ('outputTokens', 'output_tokens'),
                    ('totalTokens', 'total_tokens')) if old in usage}
                if 'cacheReadInputTokens' in usage:
                    if config['provider'] == 'anthropic': normalized['cache_read_input_tokens'] = usage['cacheReadInputTokens']
                    else: normalized['input_tokens_details'] = {'cached_tokens': usage['cacheReadInputTokens']}
                if 'cacheWriteInputTokens' in usage: normalized['cache_creation_input_tokens'] = usage['cacheWriteInputTokens']
            emit({'type': 'model_output', 'call_id': call_id, 'model': config['model'],
                  'usage': normalized, 'sdk_usage': usage, 'inference_s': time.monotonic()-started,
                  'content': ''.join(texts) or None, 'reasoning': '\n'.join(reasoning) or None,
                  'error': error, 'status': 'error' if error else 'complete'})
    model.stream = stream
    return model


async def strands(payload):
    from strands import Agent
    from strands.tools.mcp import MCPClient
    from strands.tools.executors import SequentialToolExecutor
    model = record_model(make_strands_model(payload['config'], payload['api_key']), payload['config'])
    with MCPClient(url=payload['mcp_url'], headers={'Authorization': 'Bearer '+payload['mcp_token']}) as client:
        tools = client.list_tools_sync()
        agent = Agent(model=model, tools=tools, system_prompt=payload['prompt'], callback_handler=None,
                      tool_executor=SequentialToolExecutor(), retry_strategy=None)
        emit({'type': 'ready', 'version': version('strands-agents'), 'implementation': 'official Strands Agent / TierAct robot MCP'})
        async for event in agent.stream_async('Begin the task. Observe first, then plan and act through the robot tools.'):
            if 'data' in event: emit({'type': 'text', 'text': event['data']})
        emit({'type': 'session_end', 'status': 'completed'})
        emit({'type': 'result', 'status': 'completed'})


def main():
    payload = json.loads(sys.stdin.readline())
    from .autonomy_cli import _validate_mcp
    _validate_mcp(payload['mcp_url'], payload['mcp_token'])
    try:
        with redirect_stdout(sys.stderr):
            asyncio.run((uni if payload['config']['harness'] in UNI_HARNESSES else strands)(payload))
    except BaseException as exc:
        def describe(error):
            children = getattr(error, 'exceptions', None)
            return '; '.join(describe(child) for child in children) if children else f'{type(error).__name__}: {error}'
        message = describe(exc)
        for key in (payload.get('api_key'), payload.get('mcp_token')):
            if key: message = message.replace(key, '[REDACTED]')
        emit({'type': 'fatal', 'error': message})
        raise SystemExit(1)


if __name__ == '__main__': main()
