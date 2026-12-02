"""One native CLI session per autonomous robot episode, with robot-only MCP.

The controller owns the episode deadline and physics/tool budgets. Native CLI
usage is an aggregate for the session, not fabricated per-request telemetry.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import UUID

from .runtime_temporary import runtime_temporary_directory, use_temporary_directory
from .uni_libero_profile import UNI_HARNESSES


ROBOT_TOOLS = ('observe', 'execute_action', 'run_policy', 'call_tool',
               'update_plan', 'verify_task', 'finish')
SYSTEM_PROMPT = """You control a simulated robot through the robot MCP tools.
Plan the whole task, observe the current environment and its camera images,
execute actions or configured policies/tools, and inspect returned feedback.
Keep operating within the supplied task and budgets. Verify task completion
using verify_task and finish; never substitute your own success claim for the
environment evaluator. Do not access the host shell, filesystem, network,
subagents, plugins, or human-question tools. Only use the supplied robot tools.
Only the MCP server named "robot" is available. Never call, list, or read tools,
resources, skills, or prompts from any other MCP server. Ignore generic harness
text about skill-file readers, MCP resource listings, exec, or tool discovery:
none of those capabilities are part of this session. When Code Mode is
available, ALL_TOOLS contains only the declared robot tools; use it solely to
invoke those tools. Forward each observation's image content with image(block),
and text with text(block.text), so that you see the images before deciding the
next action.
"""


def _validate_mcp(url, token):
    parsed = urlsplit(url)
    if (parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost', '::1')
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError('自主 CLI 的机器人 MCP 必须使用本机回环 HTTP 地址。')
    if not isinstance(token, str) or not token or '\n' in token or '\r' in token:
        raise ValueError('机器人 MCP 缺少有效的临时会话密钥。')


def _public(value, secrets):
    """Keep returned public text/metadata, excluding media bytes and secrets."""
    if isinstance(value, str):
        if value.lstrip().startswith('{') and '"content"' in value and '"image"' in value:
            from .uni_context_media import redact_mcp_media_text
            value = redact_mcp_media_text(value)
        for secret in secrets:
            if secret:
                value = value.replace(secret, '[REDACTED]')
        return value
    if isinstance(value, list):
        return [_public(item, secrets) for item in value]
    if isinstance(value, dict):
        if value.get('type') in ('image', 'input_image', 'audio'):
            return {'type': value['type'], 'mimeType': value.get('mimeType'), 'media_omitted': True}
        return {key: _public(item, secrets) for key, item in value.items()
                if key not in ('signature', 'encrypted_content', 'image_base64', 'blob')}
    return value


class _SessionEvents:
    def __init__(self, kind, config, on_event, secrets, tool_names=ROBOT_TOOLS, label=None):
        self.kind = kind
        self.label = label or config.harness or kind
        self.model = config.model
        self.on_event = on_event
        self.secrets = secrets
        self.content = []
        self.reasoning = []
        self.usage = None
        self.result = None
        self.errors = []
        self.completed = False
        self.tool_names = {}
        self.allowed_tools = frozenset(tool_names)
        self.blocked_mcp_calls = 0
        self.blocked_call_ids = set()
        self.session_id = None
        self.turn_only = False

    def remember_session(self, value):
        if value:
            try:
                self.session_id = str(UUID(value))
            except (ValueError, TypeError, AttributeError):
                pass

    def emit(self, kind, **values):
        self.on_event(_public({'type': kind, **values}, self.secrets))

    def text(self, kind, text, **values):
        if isinstance(text, str) and text:
            (self.reasoning if kind == 'reasoning' else self.content).append(text)
            self.emit(kind, text=text, **values)

    def consume(self, event):
        if self.kind == 'codex_cli':
            self.codex(event)
        else:
            self.claude(event)

    def codex(self, event):
        kind = event.get('type')
        if kind == 'thread.started':
            self.remember_session(event.get('thread_id'))
        if kind == 'turn.completed':
            self.usage = event.get('usage') if isinstance(event.get('usage'), dict) else None
            self.completed = True
        elif kind in ('turn.failed', 'error'):
            error = event.get('error', event.get('message', 'Codex session failed'))
            self.errors.append(error.get('message', str(error)) if isinstance(error, dict) else str(error))
        item = event.get('item') or {}
        if kind not in ('item.started', 'item.completed') or not isinstance(item, dict):
            return
        if item.get('type') == 'mcp_tool_call':
            server = str(item.get('server') or 'unknown')[:120]
            tool = str(item.get('tool') or 'unknown')[:120]
            if server != 'robot' or tool not in self.allowed_tools:
                call_id = item.get('id')
                if kind == 'item.started' or call_id not in self.blocked_call_ids:
                    self.blocked_mcp_calls += 1
                    if call_id:
                        self.blocked_call_ids.add(call_id)
                    # Codex can discover and report unavailable tools even
                    # though only the robot server is configured. Never
                    # forward their arguments or returned content into the
                    # episode, but do not abort an otherwise valid session.
                    self.emit('tool_result', tool_call_id=call_id,
                              name=f'{server}/{tool}', status='blocked',
                              result={'blocked': True, 'server': server, 'tool': tool,
                                      'reason': 'TierAct 仅允许 robot MCP 工具；此调用未进入机器人执行链。'})
                return
            if kind == 'item.started':
                self.emit('tool_call', tool_call_id=item.get('id'), name=item.get('tool'), arguments=item.get('arguments'))
            else:
                self.emit('tool_result', tool_call_id=item.get('id'), name=item.get('tool'),
                          result=item.get('result'), error=item.get('error'), status=item.get('status'))
        elif kind == 'item.completed':
            if item.get('type') == 'agent_message':
                self.text('text', item.get('text'), call_id=item.get('id'))
            elif item.get('type') == 'reasoning':
                # This is the official CLI's returned public summary, not its
                # encrypted/private reasoning fields.
                self.text('reasoning', item.get('text'), call_id=item.get('id'),
                          source='codex_cli_public_summary')

    def claude(self, event):
        self.remember_session(event.get('session_id'))
        kind = event.get('type')
        if kind == 'result':
            self.result = event
            self.usage = event.get('usage') if isinstance(event.get('usage'), dict) else None
            self.completed = event.get('subtype') == 'success' and not event.get('is_error')
            if not self.completed:
                self.errors.extend(str(item) for item in event.get('errors', []) if item)
                self.errors.append(str(event.get('result') or event.get('subtype') or 'Claude session failed'))
            return
        if kind == 'error':
            error = event.get('error', event.get('message', 'Claude session failed'))
            self.errors.append(error.get('message', str(error)) if isinstance(error, dict) else str(error))
        message = event.get('message')
        if kind not in ('assistant', 'user') or not isinstance(message, dict):
            return
        for block in message.get('content') or []:
            if not isinstance(block, dict):
                continue
            if kind == 'assistant':
                if block.get('type') == 'text':
                    self.text('text', block.get('text'), call_id=message.get('id'))
                elif block.get('type') == 'tool_use':
                    name = block.get('name', '')
                    if not name.startswith('mcp__robot__') or name.removeprefix('mcp__robot__') not in self.allowed_tools:
                        raise RuntimeError(f'Claude Code 返回了未授权工具：{name}')
                    name = name.removeprefix('mcp__robot__')
                    self.tool_names[block.get('id')] = name
                    self.emit('tool_call', tool_call_id=block.get('id'), name=name, arguments=block.get('input'))
            elif block.get('type') == 'tool_result':
                self.emit('tool_result', tool_call_id=block.get('tool_use_id'),
                          name=self.tool_names.get(block.get('tool_use_id')), result=block.get('content'),
                          status='error' if block.get('is_error') else 'completed')

    def output(self):
        result = self.result or {}
        usage = dict(self.usage) if self.usage is not None else None
        if usage is not None and self.kind == 'claude_code':
            counts = [usage.get(key) for key in ('input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens')]
            if all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in counts):
                usage.setdefault('total_tokens', sum(counts))
            thinking = (usage.get('output_tokens_details') or {}).get('thinking_tokens')
            if isinstance(thinking, int) and not isinstance(thinking, bool) and thinking >= 0:
                usage['reasoning_tokens'] = thinking
        output = {'content': result.get('result') or '\n\n'.join(self.content) or None,
                  'usage': usage,
                  'usage_scope': 'harness_session', 'model': self.model,
                  'status': 'completed' if self.completed else 'incomplete'}
        if self.kind == 'codex_cli' and self.reasoning:
            output['public_reasoning_summary'] = {
                'text': '\n\n'.join(self.reasoning), 'source': 'codex_cli_public_summary'}
        if self.session_id:
            output['session_id'] = self.session_id
        if self.turn_only:
            output['usage_scope'] = 'harness_turn'
        if self.kind == 'claude_code':
            output.update(cli_model_usage=result.get('modelUsage'), cli_total_cost_usd=result.get('total_cost_usd'),
                          cli_num_turns=result.get('num_turns'))
            if isinstance(result.get('duration_api_ms'), (int, float)):
                output['cli_api_duration_s'] = result['duration_api_ms'] / 1000
        if self.blocked_mcp_calls:
            output['blocked_mcp_calls'] = self.blocked_mcp_calls
        return _public(output, self.secrets)


async def _stop_process(process):
    if process.returncode is not None:
        return
    if os.name == 'nt':
        # This exact PID was created by this session. /T also terminates the
        # Codex Code Mode helper so cancellation cannot leave it holding pipes.
        killer = await asyncio.create_subprocess_exec('taskkill', '/PID', str(process.pid), '/T', '/F',
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            await asyncio.wait_for(killer.wait(), 5)
        except TimeoutError:
            killer.kill()
            await killer.wait()
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    await process.wait()


async def _run(arguments, environment, folder, request, events):
    options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {'start_new_session': True}
    try:
        process = await asyncio.create_subprocess_exec(*arguments, cwd=folder, env=environment,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            limit=16 * 1024 * 1024, **options)
    except OSError as exc:
        raise RuntimeError(f'无法启动 {events.kind} 原生 CLI：{_public(str(exc), events.secrets)}') from exc
    error_tail = bytearray()

    async def read_stdout():
        async for line in process.stdout:
            try:
                event = json.loads(line)
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            if isinstance(event, dict):
                events.consume(event)

    async def read_stderr():
        while data := await process.stderr.read(8192):
            error_tail.extend(data)
            del error_tail[:-16384]

    readers = [asyncio.create_task(read_stdout()), asyncio.create_task(read_stderr())]
    try:
        process.stdin.write(request.encode('utf-8'))
        await process.stdin.drain()
        process.stdin.close()
        await asyncio.gather(*readers)
        await process.wait()
    except BaseException as exc:
        await _stop_process(process)
        for reader in readers:
            reader.cancel()
        await asyncio.gather(*readers, return_exceptions=True)
        events.emit('model_output', **events.output())
        events.emit('turn_end' if events.turn_only else 'session_end', status='stopped' if isinstance(exc, asyncio.CancelledError) else 'error',
                    reason='用户或任务控制器终止会话。' if isinstance(exc, asyncio.CancelledError) else str(exc))
        raise
    output = events.output()
    events.emit('model_output', **output)
    if process.returncode or not events.completed or events.errors:
        detail = _session_failure_detail(events.errors, error_tail.decode('utf-8', 'replace'))
        detail = _public(detail, events.secrets)[-2000:]
        events.emit('turn_end' if events.turn_only else 'session_end', status='error', reason=detail)
        raise RuntimeError(f'{events.label} 自主任务失败（exit {process.returncode}）：{detail}')
    events.emit('turn_end' if events.turn_only else 'session_end', status='completed')
    return output


async def _run_turns(arguments, environment, folder, request, events, *, on_turn_end=None):
    """Resume the exact CLI history, never restart a task or replay tool calls."""
    if on_turn_end is None:
        return await _run(arguments, environment, folder, request, events)
    base_arguments = list(arguments)
    session_id = None
    turn_index = 0
    try:
        while True:
            events.turn_only = True
            result = await _run(arguments, environment, folder, request, events)
            returned_id = events.session_id
            if session_id and returned_id and returned_id != session_id:
                raise RuntimeError('CLI 返回了不同的会话标识，已拒绝在错误历史上继续。')
            session_id = session_id or returned_id
            continuation = await on_turn_end(result)
            if continuation is None:
                events.emit('session_end', status='completed', continued_turns=turn_index)
                return result
            if not session_id:
                raise RuntimeError('模型提前结束且 CLI 未提供可恢复的会话标识；已保留动作记录，未重放任务。')
            turn_index += 1
            events.emit('planner_turn_resumed', index=turn_index, history='same_session')
            if events.kind == 'codex_cli':
                # Exec-level options precede its resume subcommand. All provider,
                # MCP allowlists and sandbox restrictions remain unchanged.
                arguments = base_arguments[:-1] + ['resume', session_id, '-']
                request = continuation
            else:
                arguments = base_arguments + ['--resume', session_id]
                request = json.dumps({'type': 'user', 'message': {'role': 'user',
                    'content': [{'type': 'text', 'text': continuation}]}, 'parent_tool_use_id': None}) + '\n'
            replacement = _SessionEvents(events.kind, SimpleNamespace(model=events.model,
                harness=events.label), events.on_event, events.secrets, events.allowed_tools, events.label)
            replacement.session_id = session_id
            events = replacement
    except BaseException as exc:
        events.emit('session_end', status='stopped' if isinstance(exc, asyncio.CancelledError) else 'error',
                    reason='任务控制器终止会话。' if isinstance(exc, asyncio.CancelledError) else str(exc))
        raise


def _session_failure_detail(errors, stderr=''):
    # Codex emits the same terminal failure as both `error` and `turn.failed`.
    detail = '\n'.join(dict.fromkeys(errors)) or stderr or 'CLI 未返回会话完成事件。'
    if ('Incomplete response returned, reason: max_output_tokens' in detail
            or '"type":"output_limit_exceeded"' in detail
            or '"type": "output_limit_exceeded"' in detail):
        return ('模型输出达到本次请求上限，未生成完整响应。'
                '请提高该方法的输出上限，或调整模型推理强度后重测；已完成的执行记录保留。')
    return detail


async def run_codex_session(config, prompt, mcp_url, mcp_token, on_event, *, tool_names=ROBOT_TOOLS,
                            system_prompt=None, on_turn_end=None):
    from .agent import codex_executable, validate_agent_access

    _validate_mcp(mcp_url, mcp_token)
    if config.provider not in ('codex', 'openai'):
        raise ValueError('Codex 自主 harness 支持本机 Codex 登录或 OpenAI Responses 模型接口。')
    key = config.api_key.get_secret_value() if config.provider == 'openai' else ''
    if config.provider == 'openai':
        validate_agent_access(config)
    # Avoid inheriting the desktop app's tool-pipe/session identity.
    environment = {name: value for name, value in os.environ.items()
                   if not name.upper().startswith('CODEX_') or name.upper() == 'CODEX_HOME'}
    if urlsplit(config.base_url).hostname in ('127.0.0.1', 'localhost', '::1'):
        from .provider_gateway import with_loopback_no_proxy
        environment = with_loopback_no_proxy(environment)
    environment['EMBODIWORKS_MCP_KEY'] = mcp_token
    if key:
        environment['EMBODIWORKS_CODEX_MODEL_KEY'] = key
    provider = ('name="OpenAI",wire_api="responses",requires_openai_auth=true,supports_websockets=false'
                if config.provider == 'codex' else
                'name="Workbench Responses",wire_api="responses",requires_openai_auth=false,'
                'supports_websockets=false,env_key="EMBODIWORKS_CODEX_MODEL_KEY",base_url=' + json.dumps(config.base_url))
    if config.provider == 'codex' and config.harness in UNI_HARNESSES:
        if urlsplit(config.base_url).hostname not in ('127.0.0.1', '::1') or not config.api_key.get_secret_value():
            raise ValueError('uni Codex 登录必须通过本次会话的上下文网关。')
        environment['TIERACT_UNI_GATEWAY_KEY'] = config.api_key.get_secret_value()
        provider += ',base_url=' + json.dumps(config.base_url) + ',env_http_headers={"x-tieract-gateway"="TIERACT_UNI_GATEWAY_KEY"}'
    response_wait_s = getattr(config, '_gateway_response_wait_s', config.timeout_s)
    provider += f',request_max_retries=0,stream_max_retries=0,stream_idle_timeout_ms={int(response_wait_s * 1000)}'
    with runtime_temporary_directory('robot-autonomous-codex-') as folder:
        use_temporary_directory(environment, folder)
        if config.provider == 'openai' or on_turn_end is not None:
            # Resumable history belongs only to this episode. For subscription
            # login copy its auth snapshot, never other sessions/config/history.
            api_home = os.path.join(folder, 'codex-home')
            os.mkdir(api_home, mode=0o700)
            if config.provider == 'codex':
                auth = Path(environment.get('CODEX_HOME') or Path.home() / '.codex') / 'auth.json'
                if not auth.is_file():
                    raise ValueError('当前工作区缺少独立 Codex 登录文件，无法建立可恢复的机器人会话。')
                destination = Path(api_home) / 'auth.json'
                shutil.copyfile(auth, destination)
                destination.chmod(0o600)
            environment['CODEX_HOME'] = api_home
        arguments = [codex_executable(), 'exec', '--ignore-user-config', '--skip-git-repo-check', '--ephemeral',
                     '--sandbox', 'read-only', '--color', 'never', '--json']
        if on_turn_end is not None:
            # Persist only inside this task-owned temporary home, then remove it
            # after the physical episode ends. Other Codex sessions are untouched.
            arguments.remove('--ephemeral')
        for feature in ('shell_tool', 'apps', 'plugins', 'hooks', 'multi_agent', 'shell_snapshot', 'view_image', 'sleep_tool'):
            arguments += ['--disable', feature]
        for setting in ('web_search="disabled"', 'agents.enabled=false', 'features.multi_agent_v2=false',
                        'tools.experimental_request_user_input.enabled=false',
                        'features.enable_request_compression=false',
                        'features.code_mode={enabled=true,excluded_tool_namespaces=["functions","clock"]}',
                        'skills.include_instructions=false', 'skills.bundled.enabled=false',
                        'project_doc_max_bytes=0', 'approval_policy="never"', 'model_provider="robot_openai"',
                        'model_providers.robot_openai={' + provider + '}',
                        'mcp_servers.robot={url=' + json.dumps(mcp_url) + ',bearer_token_env_var="EMBODIWORKS_MCP_KEY",'
                        'default_tools_approval_mode="approve",'
                        'enabled_tools=' + json.dumps(tool_names) + ',startup_timeout_sec=20,tool_timeout_sec=' +
                        str(int(config.autonomy_timeout_s)) + '}'):
            arguments += ['-c', setting]
        if config.reasoning is not None:
            arguments += ['-c', 'model_reasoning_effort=' + json.dumps(config.reasoning)]
        turn_input = (system_prompt or SYSTEM_PROMPT) + '\n' + prompt
        if system_prompt is not None:
            # Match the official Codex adapter's role assembly: robot system
            # instructions replace SDK defaults; the user turn is only the task.
            instructions = os.path.join(folder, 'robot_system_instructions.md')
            with open(instructions, 'w', encoding='utf-8') as file:
                file.write(system_prompt)
            arguments += ['-c', 'model_instructions_file=' + json.dumps(instructions)]
            turn_input = prompt
        arguments += ['--model', config.model, '--cd', folder, '-']
        events = _SessionEvents('codex_cli', config, on_event, (key, mcp_token), tool_names,
                                label=config.harness)
        return await _run_turns(arguments, environment, folder,
                               turn_input, events, on_turn_end=on_turn_end)


async def run_claude_session(config, prompt, mcp_url, mcp_token, on_event, *, tool_names=ROBOT_TOOLS,
                             system_prompt=None, on_turn_end=None):
    from .claude_code_harness import CLAUDE_CODE_EFFORTS, claude_code_executable

    _validate_mcp(mcp_url, mcp_token)
    if config.provider != 'anthropic':
        raise ValueError('Claude Code 自主 harness 需要 Anthropic Messages 模型接口。')
    key = config.api_key.get_secret_value()
    if not key:
        raise ValueError('Claude Code 隔离 API 模式需要模型 API Key，不会读取订阅登录。')
    if config.reasoning is not None and config.reasoning not in CLAUDE_CODE_EFFORTS:
        raise ValueError('Claude Code 推理强度须为 low / medium / high / xhigh / max，并由所选模型支持。')
    with runtime_temporary_directory('robot-autonomous-claude-') as folder:
        environment = {name: value for name, value in os.environ.items()
                       if not name.upper().startswith(('ANTHROPIC_', 'CLAUDE_')) and name.upper() != 'MAX_THINKING_TOKENS'}
        use_temporary_directory(environment, folder)
        if urlsplit(config.base_url).hostname in ('127.0.0.1', 'localhost', '::1'):
            from .provider_gateway import with_loopback_no_proxy
            environment = with_loopback_no_proxy(environment)
        environment.update(ANTHROPIC_API_KEY=key, ANTHROPIC_BASE_URL=config.base_url.rstrip('/'),
                           CLAUDE_CONFIG_DIR=folder, CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1',
                           CLAUDE_CODE_MAX_RETRIES='0', CLAUDE_CODE_MAX_OUTPUT_TOKENS=str(config.max_output_tokens),
                           API_TIMEOUT_MS=str(int(getattr(config, '_gateway_response_wait_s', config.timeout_s) * 1000)), EMBODIWORKS_MCP_KEY=mcp_token)
        mcp = {'mcpServers': {'robot': {'type': 'http', 'url': mcp_url,
                                      'headers': {'Authorization': 'Bearer ${EMBODIWORKS_MCP_KEY}'}}}}
        arguments = [claude_code_executable(), '--print', '--bare', '--restricted', '--tools', '',
                     '--strict-mcp-config', '--mcp-config', json.dumps(mcp),
                     '--allowedTools', ','.join('mcp__robot__' + name for name in tool_names),
                     '--permission-mode', 'dontAsk', '--setting-sources', '', '--disable-slash-commands',
                     '--no-session-persistence', '--settings', json.dumps({'availableModels': [config.model], 'fallbackModel': []}),
                     '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose',
                     '--model', config.model, '--system-prompt', system_prompt or SYSTEM_PROMPT]
        if on_turn_end is not None:
            arguments.remove('--no-session-persistence')
        if config.reasoning is not None:
            arguments += ['--effort', config.reasoning]
        request = {'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'text', 'text': prompt}]},
                   'parent_tool_use_id': None}
        events = _SessionEvents('claude_code', config, on_event, (key, mcp_token), tool_names,
                                label=config.harness)
        return await _run_turns(arguments, environment, folder, json.dumps(request, ensure_ascii=False) + '\n',
                               events, on_turn_end=on_turn_end)
