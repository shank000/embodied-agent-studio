"""Run the pinned official Qwen Code CLI with episode-private robot MCP."""
from __future__ import annotations

from functools import lru_cache
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import urlsplit
from uuid import UUID

from .autonomy_cli import _run, _SessionEvents, _validate_mcp
from .provider_gateway import with_loopback_no_proxy
from .runtime_temporary import runtime_temporary_directory, use_temporary_directory


QWEN_CODE_VERSION = '0.24.0'
QWEN_ROBOT_TOOLS = ('observe', 'execute_action', 'update_plan', 'verify_task', 'finish')
QWEN_LIBERO_TOOLS = ('start_episode', 'osc_sequence', 'finish_episode')
_PACKAGE = '@qwen-code/qwen-code'
_ENTRY = 'cli-entry.js'
_KEY_ENV = 'OPENAI_API_KEY'
_PUBLIC_TEXT_LIMIT = 65536
_MODEL_DENIED_BANNER = (
    '[API Error: 403 Access to model denied. Please make sure you are eligible for using the model.]'
)
_MODEL_DENIED_MESSAGE = (
    '模型服务拒绝访问当前模型（HTTP 403）。请检查该模型在当前服务与地域的开通状态及密钥授权，再验证连接。'
)
_ENV_NAMES = frozenset({
    'PATH', 'SYSTEMROOT', 'WINDIR', 'PATHEXT', 'COMSPEC', 'LANG', 'LC_ALL', 'LC_CTYPE',
    'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY',
    'SSL_CERT_FILE', 'SSL_CERT_DIR', 'NODE_EXTRA_CA_CERTS',
})
# Pin this list to the CLI version. The init event independently verifies that
# exactly the episode's MCP tools were registered before model evidence is used.
_DISABLED_TOOLS = (
    'read_file', 'run_shell_command', 'edit', 'notebook_edit', 'get_goal', 'update_goal',
    'propose_goal', 'tool_search', 'exec', 'read_mcp_resource', 'agent', 'list_agents',
    'task_stop', 'send_message', 'skill', 'list_directory', 'zoom_image', 'grep_search',
    'glob', 'write_file', 'todo_write', 'report_findings', 'ask_user_question', 'exit_plan_mode',
    'enter_plan_mode', 'enter_worktree', 'exit_worktree', 'web_fetch', 'display_image',
    'web_search', 'artifact', 'record_artifact', 'lsp', 'cron_create', 'cron_list', 'cron_delete',
    'loop_wakeup', 'create_sub_session', 'team_create', 'team_delete', 'team_plan_approval',
    'request_shutdown', 'task_create', 'task_update', 'task_list', 'workflow', 'structured_output',
)
_ROBOT_PROMPT = """You control a simulated robot with the provided MCP tools.
Call observe first, inspect its camera images, then use execute_action with the
observation's action schema. Inspect feedback and obtain a fresh observation
before deciding again. Verify the result with verify_task. Finish after the
environment confirms success or when you cannot proceed within the task budget.
Only use the supplied episode tools. Do not use filesystem, shell or network tools.
"""
_LIBERO_PROMPT = """Use the LIBERO episode's supplied tools. Start with start_episode,
inspect the returned camera images, and submit normalized seven-component
controller commands using osc_sequence. Inspect the next observation before
choosing a new command. Finish using finish_episode. Only the environment's
evaluation determines success. Use only the supplied episode tools.
"""


@lru_cache(maxsize=8)
def _supported_node(node):
    try:
        check = subprocess.run([node, '--version'], check=True, capture_output=True, timeout=3,
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    except (OSError, subprocess.SubprocessError):
        return False
    version = re.fullmatch(rb'v(\d+)\.\d+\.\d+', check.stdout.strip())
    return version is not None and int(version[1]) >= 22


def qwen_code_executable():
    """Return the Node and package entry for the supported official release."""
    entry_override = os.getenv('QWEN_CODE_CLI_PATH')
    if not entry_override:
        from .harness_runtimes import managed_entry
        entry_override = managed_entry('qwen_code')
    default = Path(__file__).resolve().parents[1] / 'node_modules' / _PACKAGE / _ENTRY
    entry = (Path(entry_override).expanduser() if entry_override else default).resolve()
    try:
        package = json.loads((entry.parent / 'package.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        package = {}
    if (entry.name != _ENTRY or not entry.is_file() or not isinstance(package, dict)
            or package.get('name') != _PACKAGE or package.get('version') != QWEN_CODE_VERSION):
        raise ValueError(f'缺少已验证的 Qwen Code {QWEN_CODE_VERSION}，请在「更新 Harness」中安装。')
    node = os.getenv('QWEN_CODE_NODE_PATH') or shutil.which('node')
    if not node or not _supported_node(node):
        raise ValueError('Qwen Code 需要 Node.js 22 或更新版本。')
    return [node, str(entry)]


def validate_qwen_router_targets(config):
    from .provider_chat_codec import chat_vendor

    for target in config.router.targets:
        if target.weight <= 0:
            continue
        address = urlsplit(target.base_url)
        if target.provider != 'compatible':
            raise ValueError(f'Qwen Code 的 Router 目标 {target.id} 须使用 Chat Completions 协议。')
        if (address.scheme != 'https' or not address.hostname or address.username is not None
                or address.password is not None or address.query or address.fragment):
            raise ValueError(f'Qwen Code 的 Router 目标 {target.id} 须使用不含鉴权信息、查询或片段的 HTTPS 地址。')
        if (chat_vendor(target) == 'deepseek' and target.deepseek_thinking != 'disabled'
                and (target.reasoning or '').lower() != 'none'):
            # DeepSeek thinking requires replaying the reasoning of every
            # prior turn when tools are present. Mixed-model history is public.
            raise ValueError(f'Qwen Code 的 Router 目标 {target.id} 需关闭 DeepSeek thinking，才能共享工具上下文。')


def validate_qwen_provider(config, *, gateway=False):
    if config.provider != 'compatible':
        raise ValueError('Qwen Code 需要兼容 OpenAI Chat Completions 的图像与工具调用接口。')
    url = urlsplit(config.base_url or '')
    if gateway:
        if (url.scheme != 'http' or url.hostname != '127.0.0.1' or not url.port
                or url.path != '/r/chat_completions/v1' or url.username is not None
                or url.password is not None or url.query or url.fragment):
            raise ValueError('Qwen Code Router 须连接本次会话的本机模型网关。')
    elif (url.scheme != 'https' or not url.hostname or url.username is not None or url.password is not None
            or url.query or url.fragment):
        raise ValueError('Qwen Code 需要不含鉴权信息、查询参数或片段的 HTTPS 模型地址。')
    if not config.model or not config.api_key.get_secret_value().strip():
        raise ValueError('请填写 Qwen Code 使用的模型名称与 API Key。')


def _private_json(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as file:
        json.dump(data, file, ensure_ascii=False)


def _settings(config):
    from .provider_chat_codec import chat_vendor

    model = {'name': config.model}
    response_wait_s = getattr(config, '_gateway_response_wait_s', config.timeout_s)
    generation_config = {
        'modalities': {'image': True},
        'samplingParams': {'max_tokens': config.max_output_tokens},
        'timeout': response_wait_s * 1000, 'streamIdleTimeoutMs': response_wait_s * 1000,
        'maxRetries': 0,
    }
    if config.reasoning in ('low', 'medium', 'high', 'xhigh', 'max'):
        model['reasoningEffort'] = config.reasoning
    elif config.reasoning == 'none':
        vendor = chat_vendor(config)
        if vendor == 'qwen':
            generation_config['extra_body'] = {'enable_thinking': False}
        elif vendor in ('deepseek', 'kimi'):
            generation_config['extra_body'] = {'thinking': {'type': 'disabled'}}
        else:
            model['reasoningEffort'] = 'none'
    return {
        'security': {'auth': {'selectedType': 'openai'}},
        'model': model,
        'modelProviders': {'openai': [{
            'id': config.model, 'envKey': _KEY_ENV, 'baseUrl': config.base_url.rstrip('/'),
            'generationConfig': generation_config,
        }]},
        'disableAllHooks': True,
        'privacy': {'usageStatisticsEnabled': False},
        'telemetry': {'enabled': False, 'logPrompts': False, 'includeSensitiveSpanAttributes': False},
    }


class _QwenEvents(_SessionEvents):
    def __init__(self, config, on_event, secrets, server_name, tools):
        super().__init__('qwen_code', config, on_event, secrets, tools, 'Qwen Code')
        self.server_name = server_name
        self.tool_prefix = f'mcp__{server_name}__'
        self.expected_tools = {self.tool_prefix + tool for tool in tools}
        self.verified = False
        self.request_ids = set()
        self.assistant_ids = set()
        self.wire_session = None
        self.request = None
        self.closed_request = None
        self.unscoped_after_retry = False

    @staticmethod
    def _assistant_id(event, message):
        if (message.get('role') != 'assistant' or message.get('type') != 'message'
                or event.get('parent_tool_use_id') is not None):
            return
        raw_id = message.get('id')
        if not isinstance(raw_id, str) or raw_id != event.get('uuid'):
            return
        try:
            return 'qwen-code:' + str(UUID(raw_id))
        except ValueError:
            return

    @staticmethod
    def _request_usage(message):
        raw = message.get('usage')
        if not isinstance(raw, dict):
            return
        counters = ('input_tokens', 'output_tokens', 'total_tokens')
        incoming, outgoing, total = (raw.get(key) for key in counters)
        if (any(type(value) is not int or value < 0 for value in (incoming, outgoing, total))
                or not total or incoming + outgoing != total):
            return
        # The pinned CLI attaches usage to the final block of each provider
        # request. Earlier content blocks have placeholder zero counters. It
        # also fills absent cache reads with zero and omits cache writes.
        usage = {key: raw[key] for key in counters}
        read = raw.get('cache_read_input_tokens')
        if type(read) is int and 0 < read <= incoming:
            usage['prompt_tokens_details'] = {'cached_tokens': read}
        return usage

    def _finish_request(self, request, status, error=None):
        if request is None:
            return
        usage_blocks = request['usage_blocks']
        if len(usage_blocks) > 1:
            # In 0.24.0 a single boundary can have at most one positive usage
            # block. Preserve independently identified counters after a wire
            # mismatch, without guessing which block owns the public output.
            for call_id, usage in usage_blocks.items():
                if call_id not in self.request_ids:
                    self.request_ids.add(call_id)
                    self.emit('model_usage', call_id=call_id, usage=usage)
            return
        call_id = request['id']
        if call_id in self.request_ids:
            return
        self.request_ids.add(call_id)
        content = ''.join(request['text']) + request['partial']
        if error and content.endswith(error):
            # The CLI may append its own formatted error to the last text
            # block. Keep previously delivered model prose after removing it.
            content = content[:-len(error)]
        content = content or None
        if content:
            self.text('text', content, call_id=call_id)
        # The shipped Chat Completions adapter merges all reasoning into
        # `thinking`; the wire carries no verifiable public summary channel.
        self.emit('model_output', call_id=call_id, usage_scope='request', status=status,
                  usage=next(iter(usage_blocks.values()), None), content=content,
                  public_tool_calls=request['tools'], error=error)

    def _flush_requests(self, status, error=None):
        self._finish_request(self.closed_request, status, error)
        self._finish_request(self.request, status, error)
        self.closed_request = self.request = None

    def _main_wire(self, event):
        return (self.wire_session is not None and event.get('session_id') == self.wire_session
                and 'parent_tool_use_id' in event and event['parent_tool_use_id'] is None)

    def _stream(self, event):
        if not self._main_wire(event) or not isinstance(data := event.get('event'), dict):
            return
        kind = data.get('type')
        if kind == 'message_start':
            message = data.get('message')
            if not isinstance(message, dict) or message.get('role') != 'assistant':
                return
            raw_id = message.get('id')
            if not isinstance(raw_id, str):
                return
            try:
                call_id = 'qwen-code:' + str(UUID(raw_id))
            except ValueError:
                return
            if (call_id in self.request_ids or (self.request or {}).get('id') == call_id
                    or (self.closed_request or {}).get('id') == call_id):
                return
            self._finish_request(self.closed_request, 'complete')
            self.closed_request = None
            self._finish_request(self.request, 'incomplete')
            self.request = {'id': call_id, 'text': [], 'partial': '', 'size': 0, 'tools': [], 'usage_blocks': {}}
            self.unscoped_after_retry = False
            self.emit('qwen_request_start', call_id=call_id)
        elif kind == 'message_stop' and self.request is not None:
            request, self.request = self.request, None
            if request['usage_blocks']:
                self._finish_request(request, 'complete')
            else:
                self.closed_request = request
        elif kind == 'content_block_delta' and self.request is not None:
            delta = data.get('delta')
            if isinstance(delta, dict) and delta.get('type') == 'text_delta' and isinstance(delta.get('text'), str):
                request = self.request
                remaining = _PUBLIC_TEXT_LIMIT - request['size'] - len(request['partial'])
                request['partial'] += delta['text'][:remaining]

    def _assistant(self, event, message, texts, tools):
        call_id = self._assistant_id(event, message)
        if not call_id or call_id in self.assistant_ids:
            return
        if self.wire_session is not None and not self._main_wire(event):
            return
        self.assistant_ids.add(call_id)
        usage = self._request_usage(message)
        if self.request is not None:
            request = self.request
            if texts:
                text = ''.join(texts)[:_PUBLIC_TEXT_LIMIT - request['size']]
                request['text'].append(text)
                request['size'] += len(text)
                request['partial'] = ''
            request['tools'].extend(tools)
            if usage is not None:
                request['usage_blocks'][call_id] = usage
        else:
            # On a continuation retry, the CLI may preserve text from a
            # previous provider request without emitting a new message_start.
            # Only the individual envelope's counters remain attributable.
            text = ''.join(texts)[:_PUBLIC_TEXT_LIMIT] if not self.unscoped_after_retry else None
            if usage is not None and call_id not in self.request_ids:
                self.request_ids.add(call_id)
                self.emit('model_usage', call_id=call_id, usage=usage, content=text or None,
                          public_tool_calls=[] if self.unscoped_after_retry else tools)
            if text:
                self.text('text', text, call_id=message['id'])

    def consume(self, event):
        self.remember_session(event.get('session_id'))
        kind = event.get('type')
        if kind == 'system' and event.get('subtype') == 'init':
            tools = event.get('tools') or []
            servers = event.get('mcp_servers') or []
            if (event.get('qwen_code_version') != QWEN_CODE_VERSION
                    or not isinstance(tools, list) or any(not isinstance(tool, str) for tool in tools)
                    or set(tools) != self.expected_tools
                    or servers != [{'name': self.server_name, 'status': 'connected'}]):
                raise RuntimeError('Qwen Code 未加载预期版本和完整的仿真工具白名单。')
            self.verified = True
            self.wire_session = self.session_id
            self.emit('runtime', harness='qwen_code', version=QWEN_CODE_VERSION,
                      implementation='Official Qwen Code CLI / episode MCP')
        if kind == 'stream_event' and self.verified:
            self._stream(event)
            return
        if kind == 'system' and event.get('subtype') == 'retry' and self._main_wire(event):
            self._flush_requests('error', 'Qwen Code 重试了模型请求。')
            self.unscoped_after_retry = True
            return
        if kind == 'result':
            if self.wire_session is not None and event.get('session_id') != self.wire_session:
                return
            self.result = event
            self.usage = event.get('usage') if isinstance(event.get('usage'), dict) else None
            self.completed = self.verified and event.get('subtype') == 'success' and not event.get('is_error')
            error = event.get('error')
            detail = error.get('message') if isinstance(error, dict) else None
            detail = detail if isinstance(detail, str) else None
            denied = (self.verified and not self.completed and event.get('is_error') is True
                      and event.get('subtype') == 'error_during_execution'
                      and detail == _MODEL_DENIED_BANNER)
            self._flush_requests('complete' if self.completed else 'error', detail)
            if not self.completed:
                self.errors.append(_MODEL_DENIED_MESSAGE if denied else
                                   detail or event.get('subtype') or 'Qwen Code 会话未完成。')
        if kind == 'error':
            error = event.get('error', event.get('message'))
            self.errors.append(str(error.get('message')) if isinstance(error, dict) else str(error))
        message = event.get('message')
        if kind not in ('assistant', 'user') or not isinstance(message, dict):
            return
        if not self.verified:
            raise RuntimeError('Qwen Code 尚未确认仿真工具白名单。')
        texts, tools = [], []
        for block in message.get('content') or ():
            if not isinstance(block, dict):
                continue
            if kind == 'assistant' and block.get('type') == 'text':
                if isinstance(block.get('text'), str):
                    texts.append(block['text'])
            elif kind == 'assistant' and block.get('type') == 'tool_use':
                name = block.get('name')
                if not isinstance(name, str) or name not in self.expected_tools:
                    raise RuntimeError('Qwen Code 请求调用仿真工具白名单之外的工具。')
                call_id = block.get('id')
                if not isinstance(call_id, str) or not call_id:
                    raise RuntimeError('Qwen Code 工具调用缺少有效的调用标识。')
                name = name.removeprefix(self.tool_prefix)
                tool = {'id': call_id, 'name': name, 'arguments': block.get('input')}
                tools.append(tool)
                if call_id not in self.tool_names:
                    self.tool_names[call_id] = name
                    self.emit('tool_call', tool_call_id=call_id, name=name, arguments=tool['arguments'])
            elif kind == 'user' and block.get('type') == 'tool_result':
                call_id = block.get('tool_use_id')
                if name := self.tool_names.get(call_id):
                    self.emit('tool_result', tool_call_id=call_id, name=name, result=block.get('content'),
                              status='error' if block.get('is_error') else 'completed')
        if kind == 'assistant':
            self._assistant(event, message, texts, tools)

    def output(self):
        self._flush_requests('incomplete')
        raw = super().output()
        result = self.result or {}
        if isinstance(result.get('duration_api_ms'), (int, float)):
            raw['cli_api_duration_s'] = result['duration_api_ms'] / 1000
        if isinstance(result.get('num_turns'), int):
            raw['cli_num_turns'] = result['num_turns']
        return raw


async def run_routed_qwen_session(config, prompt, url, token, on_event, *, log,
                                  router=None, tool_names=QWEN_ROBOT_TOOLS):
    from .provider_gateway import ProviderGateway

    if config.harness != 'qwen_code' or not config.router.enabled:
        raise ValueError('Qwen Code 模型网关需要已配置的路由。')
    async with ProviderGateway(config, log=log, router=router) as gateway:
        log.secrets.append(gateway.token)
        on_event({'type': 'router_gateway', 'protocol': gateway.protocol,
                  'targets': [target.id for target in config.router.targets if target.weight > 0]})
        client = gateway.client_config(config)
        client.model = client.model or next(target.model for target in config.router.targets if target.weight > 0)
        client.router.targets = []
        result = await _run_qwen_session(client, prompt, url, token, on_event, tool_names=tool_names, gateway=True)
        # Keep the CLI session summary, with metering owned by the gateway.
        for key in ('usage', 'usage_scope', 'model'):
            result.pop(key, None)
        return result


async def run_qwen_session(config, prompt, url, token, on_event, *, tool_names=QWEN_ROBOT_TOOLS):
    if config.router.enabled:
        raise ValueError('启用路由的 Qwen Code 会话需要通过平台模型网关。')
    return await _run_qwen_session(config, prompt, url, token, on_event, tool_names=tool_names)


async def _run_qwen_session(config, prompt, url, token, on_event, *, tool_names, gateway=False):
    """Run an episode over TierAct's authenticated loopback Streamable HTTP MCP."""
    _validate_mcp(url, token)
    validate_qwen_provider(config, gateway=gateway)
    command = qwen_code_executable()
    tools = tuple(tool_names)
    if tools not in (QWEN_ROBOT_TOOLS, QWEN_LIBERO_TOOLS):
        raise ValueError('Qwen Code 仿真工具白名单与已验证的接口不匹配。')
    server_name, system_prompt = (('libero', _LIBERO_PROMPT) if tools == QWEN_LIBERO_TOOLS
                                  else ('robot', _ROBOT_PROMPT))
    key = config.api_key.get_secret_value()
    with runtime_temporary_directory('robot-autonomous-qwen-') as directory:
        root = Path(directory)
        home, qwen, work = (root / name for name in ('home', 'qwen', 'work'))
        for child in (home, qwen, work):
            child.mkdir(mode=0o700)
        environment = with_loopback_no_proxy({name: value for name, value in os.environ.items()
                                             if name.upper() in _ENV_NAMES})
        use_temporary_directory(environment, directory)
        environment.update({
            'HOME': str(home), 'USERPROFILE': str(home), 'APPDATA': str(home), 'LOCALAPPDATA': str(home),
            'XDG_CONFIG_HOME': str(home), 'QWEN_HOME': str(qwen), 'QWEN_RUNTIME_DIR': str(qwen),
            'QWEN_DISABLE_TELEMETRY': '1', 'QWEN_DISABLE_USAGE_STATISTICS': '1',
            'OPENAI_BASE_URL': config.base_url.rstrip('/'), 'OPENAI_MODEL': config.model,
            'CI': 'true', 'TERM': 'dumb', 'NO_COLOR': '1', _KEY_ENV: key,
        })
        _private_json(qwen / 'settings.json', _settings(config))
        mcp = root / 'mcp.json'
        _private_json(mcp, {'mcpServers': {server_name: {
            'httpUrl': url, 'headers': {'Authorization': 'Bearer ' + token},
            'includeTools': tools, 'trust': True, 'timeout': config.autonomy_timeout_s * 1000,
        }}})
        arguments = [*command, '--auth-type', 'openai', '--model', config.model, '--mcp-config', str(mcp),
                     '--allowed-mcp-server-names', server_name, '--approval-mode', 'default', '--no-chat-recording',
                     '--output-format', 'stream-json', '--include-partial-messages', '--system-prompt', system_prompt,
                     '--exclude-tools', *_DISABLED_TOOLS]
        events = _QwenEvents(config, on_event, (key, token), server_name, tools)
        return await _run(arguments, environment, work, prompt, events)
