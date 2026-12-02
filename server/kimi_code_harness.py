"""Run the official Kimi Code CLI with only task-scoped robot MCP tools."""
from __future__ import annotations

from functools import lru_cache
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import urlsplit

from .autonomy_cli import _run, _SessionEvents, _validate_mcp
from .provider_gateway import with_loopback_no_proxy
from .runtime_temporary import runtime_temporary_directory, use_temporary_directory


KIMI_CODE_VERSION = '2.7.3'
KIMI_CODE_ENTRY = Path('dist/main.mjs')
KIMI_ROBOT_TOOLS = ('observe', 'execute_action', 'update_plan', 'verify_task', 'finish')
_TOOL_PREFIX = 'mcp__robot__'
_KEY_ENV = 'TIERACT_KIMI_MODEL_KEY'
_NODE_MINIMUM = (22, 19, 0)
_ENV_NAMES = frozenset({
    'PATH', 'SYSTEMROOT', 'WINDIR', 'PATHEXT', 'COMSPEC', 'LANG', 'LC_ALL', 'LC_CTYPE',
    'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY',
    'SSL_CERT_FILE', 'SSL_CERT_DIR', 'NODE_EXTRA_CA_CERTS',
})
_IDENTIFY_SESSION = re.compile(r'^session_[0-9a-f-]{36}$')
_PROMPT = """You control the simulated robot for this task. Use only the provided robot MCP tools.
Call observe first and inspect its camera images before deciding a physical action.
Use execute_action only with the action schema supplied by observe. After an action,
inspect the result and get a new observation before committing to your next move.
Use verify_task to read the environment's evaluation. Call finish only after
the environment confirms success or if you cannot proceed within the task budget.
Do not access files, shell, network, plugins, skills, or other agents.
"""


@lru_cache(maxsize=8)
def _node_supported(node):
    try:
        check = subprocess.run([node, '--version'], check=True, capture_output=True, timeout=3,
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    except (OSError, subprocess.SubprocessError):
        return False
    version = re.fullmatch(rb'v(\d+)\.(\d+)\.(\d+)', check.stdout.strip())
    return version is not None and tuple(map(int, version.groups())) >= _NODE_MINIMUM


def kimi_code_executable():
    """Return the validated Node argv for the platform-supported npm release."""
    override = os.getenv('KIMI_CODE_CLI_PATH')
    if override:
        entry = Path(override).expanduser().resolve()
    else:
        from .harness_runtimes import managed_entry
        managed = managed_entry('kimi_code')
        entry = (Path(managed) if managed else Path(__file__).resolve().parents[1] /
                 'node_modules/@moonshot-ai/kimi-code' / KIMI_CODE_ENTRY).resolve()
    try:
        package = json.loads((entry.parents[1] / 'package.json').read_text(encoding='utf-8'))
    except (OSError, ValueError, IndexError):
        package = {}
    if (entry.name != KIMI_CODE_ENTRY.name or entry.parent.name != KIMI_CODE_ENTRY.parent.name
            or not entry.is_file() or not isinstance(package, dict)
            or package.get('name') != '@moonshot-ai/kimi-code' or package.get('version') != KIMI_CODE_VERSION):
        raise ValueError(f'缺少已验证的 Kimi Code {KIMI_CODE_VERSION}。请在「更新 Harness」中安装官方运行时。')
    node = shutil.which('node')
    if not node or not _node_supported(node):
        raise ValueError('Kimi Code 需要 Node.js 22.19 或更新版本。')
    return [node, str(entry)]


def validate_kimi_provider(config):
    if config.provider != 'compatible':
        raise ValueError('Kimi Code 需要兼容 OpenAI Chat Completions 的图像与工具调用接口。')
    url = urlsplit(config.base_url)
    if (url.scheme != 'https' or not url.hostname or url.username is not None or url.password is not None
            or url.query or url.fragment):
        raise ValueError('Kimi Code 需要不含鉴权信息、查询参数或片段的 HTTPS 模型地址。')
    if not config.model or not config.api_key.get_secret_value().strip():
        raise ValueError('请填写 Kimi Code 使用的模型名称与 API Key。')


def _write_private(path, body):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as handle:
        handle.write(body)


def _settings(config, tools):
    capabilities = ['image_in', 'tool_use']
    reasoning = config.reasoning
    thinking_disabled = reasoning in ('off', 'none')
    if reasoning and not thinking_disabled:
        capabilities.append('thinking')
    fields = [
        'default_model = "tieract"',
        'telemetry = false',
        'builtin_product_skills = false',
        'merge_all_available_skills = false',
        '[providers.tieract]',
        'type = "openai"',
        'base_url = ' + json.dumps(config.base_url.rstrip('/'), ensure_ascii=False),
        'api_key_env = ' + json.dumps(_KEY_ENV),
        '[models.tieract]',
        'provider = "tieract"',
        'model = ' + json.dumps(config.model, ensure_ascii=False),
        # The CLI uses this declaration for local compaction. The model's
        # advertised context capacity is deliberately not inferred from it.
        'max_context_size = 65536',
        f'max_output_size = {config.max_output_tokens}',
        'capabilities = ' + json.dumps(capabilities),
    ]
    if reasoning and not thinking_disabled:
        fields.extend(['support_efforts = ' + json.dumps([reasoning]), 'default_effort = ' + json.dumps(reasoning)])
    fields += [
        '[tools]',
        'enabled = ' + json.dumps(tools),
        '[loop_control]',
        'max_attempts_per_step = 1',
        'compaction_max_attempts = 1',
        '[task]',
        'keep_alive_on_exit = false',
        'print_background_mode = "exit"',
    ]
    if thinking_disabled:
        fields += ['[thinking]', 'enabled = false']
    return '\n'.join(fields) + '\n'


def _tool_content(raw):
    # CLI stream-json carries an array of content blocks as a serialized
    # string. Keep the receipt, never its attachment reference or image data.
    try:
        blocks = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return raw
    if not isinstance(blocks, list):
        return blocks
    visible = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        kind = block.get('type')
        if kind in ('image', 'image_url', 'input_image'):
            visible.append({'type': 'image', 'media_omitted': True})
        if kind == 'text' and isinstance(block.get('text'), str):
            if not block['text'].startswith('Original attachment saved at:'):
                visible.append({'type': 'text', 'text': block['text']})
    return visible


class _KimiEvents(_SessionEvents):
    def __init__(self, config, on_event, secrets):
        super().__init__('kimi_code', config, on_event, secrets, KIMI_ROBOT_TOOLS, 'Kimi Code')
        self.version_verified = False

    def consume(self, event):
        role = event.get('role')
        if role == 'meta':
            kind = event.get('type')
            if kind == 'system.version':
                if event.get('version') != KIMI_CODE_VERSION:
                    raise RuntimeError('Kimi Code CLI 运行版本与已验证版本不一致。')
                self.version_verified = True
                self.emit('runtime', harness='kimi_code', version=KIMI_CODE_VERSION,
                          implementation='Official Kimi Code CLI / robot MCP')
            elif kind == 'session.resume_hint':
                identifier = event.get('session_id')
                if self.version_verified and isinstance(identifier, str) and _IDENTIFY_SESSION.fullmatch(identifier):
                    self.remember_session(identifier.removeprefix('session_'))
                    self.completed = self.session_id is not None
            return
        if role == 'assistant':
            self.text('text', event.get('content'))
            for call in event.get('tool_calls') or ():
                if not isinstance(call, dict) or not isinstance(call.get('function'), dict):
                    continue
                function = call['function']
                name = function.get('name')
                if not isinstance(name, str) or not name.startswith(_TOOL_PREFIX) or name.removeprefix(_TOOL_PREFIX) not in self.allowed_tools:
                    raise RuntimeError('Kimi Code 返回了机器人白名单之外的工具调用。')
                call_id = call.get('id')
                if not isinstance(call_id, str) or not call_id:
                    continue
                name = name.removeprefix(_TOOL_PREFIX)
                self.tool_names[call_id] = name
                raw = function.get('arguments')
                try:
                    arguments = json.loads(raw) if isinstance(raw, str) else raw
                except ValueError:
                    arguments = None
                self.emit('tool_call', tool_call_id=call_id, name=name, arguments=arguments)
        if role == 'tool':
            call_id = event.get('tool_call_id')
            if name := self.tool_names.get(call_id):
                self.emit('tool_result', tool_call_id=call_id, name=name, result=_tool_content(event.get('content')),
                          status='error' if event.get('is_error') else None)
        if role == 'error' or event.get('type') == 'error':
            error = event.get('error', event.get('content'))
            if isinstance(error, dict):
                error = error.get('message')
            self.errors.append(error if isinstance(error, str) else 'Kimi Code 报告执行失败。')


async def run_kimi_session(config, prompt, url, token, on_event):
    _validate_mcp(url, token)
    validate_kimi_provider(config)
    command = kimi_code_executable()
    tools = [_TOOL_PREFIX + tool for tool in KIMI_ROBOT_TOOLS]
    key = config.api_key.get_secret_value()
    with runtime_temporary_directory('robot-autonomous-kimi-') as directory:
        home = Path(directory) / 'home'
        work = Path(directory) / 'work'
        skills = Path(directory) / 'empty-skills'
        for path in (home, work, skills):
            path.mkdir(mode=0o700)
        environment = with_loopback_no_proxy({name: value for name, value in os.environ.items()
                                             if name.upper() in _ENV_NAMES})
        use_temporary_directory(environment, directory)
        environment.update({
            'KIMI_CODE_HOME': str(home), 'HOME': str(home), 'USERPROFILE': str(home),
            'APPDATA': str(home), 'LOCALAPPDATA': str(home),
            'KIMI_DISABLE_TELEMETRY': '1', 'KIMI_CODE_NO_AUTO_UPDATE': '1',
            'KIMI_CODE_LLM_HEADERS_TIMEOUT_MS': str(config.timeout_s * 1000),
            'CI': 'true', 'TERM': 'dumb', 'NO_COLOR': '1', _KEY_ENV: key,
        })
        _write_private(home / 'config.toml', _settings(config, tools))
        _write_private(home / 'mcp.json', json.dumps({'mcpServers': {'robot': {
            'url': url, 'headers': {'Authorization': 'Bearer ' + token},
            'toolTimeoutMs': config.autonomy_timeout_s * 1000, 'deferred': False,
        }}}))
        agent = home / 'robot.md'
        _write_private(agent, '---\nname: tieract-robot\ndescription: TierAct simulated robot controller\n'
                       + 'tools: ' + json.dumps(tools) + '\nsubagents: []\n---\n' + _PROMPT)
        # In the supported CLI print mode the prompt is an argument. Keys
        # are resolved from the environment and the task-private MCP config.
        arguments = [*command, '--agent-file', str(agent), '--skills-dir', str(skills),
                     '--output-format', 'stream-json', '--prompt=' + prompt]
        return await _run(arguments, environment, work, '', _KimiEvents(config, on_event, (key, token)))

