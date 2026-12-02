"""Verified CLI releases selected independently inside each workspace."""
import asyncio
from dataclasses import dataclass
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import sys
import tempfile

from fastapi import HTTPException, Request

from .data_paths import data_path, SOURCE_ROOT
from .uni_libero_profile import UNI_LIBERO_HARNESS


@dataclass(frozen=True)
class Runtime:
    label: str
    package: str
    target: str
    override: str
    flags: tuple[str, ...] = ()


RUNTIMES = {
    'codex_cli': Runtime('Codex CLI', '@openai/codex', '0.172.0', 'CODEX_CLI_PATH',
                         ('--ignore-user-config', '--sandbox', '--ephemeral', '--json')),
    'claude_code': Runtime('Claude Code', '@anthropic-ai/claude-code', '2.1.325', 'CLAUDE_CLI_PATH',
                          ('--bare', '--restricted', '--tools', '--strict-mcp-config',
                           '--input-format', '--output-format', '--json-schema')),
    'dsh': Runtime('DeepSeek Harness', '@deepseek-ai/dsh', '0.2.1-rc.5', 'DSH_CLI_PATH'),
    'kimi_code': Runtime('Kimi Code', '@moonshot-ai/kimi-code', '2.7.3', 'KIMI_CODE_CLI_PATH',
                         ('--agent-file', '--output-format', '--prompt')),
    'qwen_code': Runtime('Qwen Code', '@qwen-code/qwen-code', '0.24.0', 'QWEN_CODE_CLI_PATH',
                         ('--mcp-config', '--output-format', '--exclude-tools')),
}
BUILTINS = {
    'workbench': ('工作台视觉闭环', '随平台版本更新。'),
    'uni_robot_agent': ('uni-robot-agent', 'Python 运行环境随平台发布，底层 Codex 或 Claude CLI 可单独更新。'),
    UNI_LIBERO_HARNESS: ('uni-robot-agent · LIBERO', '使用标准 LIBERO Panda 的平台适配，随平台发布。'),
    'strands': ('Strands Agents', 'Python SDK 随平台发布。'),
    'http': ('自定义 HTTP Harness', '版本由所配置的服务管理。'),
}
REGISTRY = 'https://registry.npmjs.org'
VERSION = re.compile(r'^\d+\.\d+\.\d+(?:-rc\.\d+)?$')
SLOT = re.compile(r'^release-[A-Za-z0-9_-]+$')
PROXY_VARIABLES = {
    'HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY', 'http_proxy', 'https_proxy', 'no_proxy',
    'SSL_CERT_FILE', 'SSL_CERT_DIR', 'NODE_EXTRA_CA_CERTS',
}
DSH_OVERRIDES = {
    'zod@4.4.3': '4.6.7',
    '@deepseek-ai/dsh@0.2.1-rc.5': {
        'zod': '4.6.7', 'undici': '8.12.2', '@modelcontextprotocol/client': '2.3.0', 'fflate': '0.8.3',
    },
}


class UpdateError(Exception):
    """An expected update failure whose message is safe to display."""


def _read_json(path):
    try:
        result = json.loads(path.read_text(encoding='utf-8'))
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError):
        return {}


def _workspace_runtime_root():
    if os.environ.get('TIERACT_WORKSPACE') != '1':
        return None
    return data_path('harness-runtimes')


def _manifest(folder, spec):
    data = _read_json(folder / 'node_modules' / spec.package / 'package.json')
    version = data.get('version')
    return version if data.get('name') == spec.package and isinstance(version, str) and VERSION.fullmatch(version) else None


def _active(root, runtime_id):
    directory = root / runtime_id
    record = _read_json(directory / 'active.json')
    slot, version, entry = (record.get(key) for key in ('slot', 'version', 'entry'))
    if not all(isinstance(value, str) for value in (slot, version, entry)):
        return None
    if not SLOT.fullmatch(slot) or not VERSION.fullmatch(version) or Path(entry).is_absolute():
        return None
    try:
        release = (directory / slot).resolve()
        path = (release / entry).resolve()
        if (release.parent != directory or not path.is_relative_to(release) or not path.is_file()
                or _manifest(release, RUNTIMES[runtime_id]) != version):
            return None
    except (OSError, RuntimeError, ValueError):
        return None
    return str(path), version


def managed_entry(runtime_id):
    root = _workspace_runtime_root()
    active = _active(root, runtime_id) if root is not None else None
    return active[0] if active else None


def _supported_platform():
    return sys.platform == 'linux' and platform.machine().lower() in ('x86_64', 'amd64', 'aarch64', 'arm64')


def _version_numbers(version):
    return tuple(map(int, version.split('-', 1)[0].split('.')))


def _dependencies(runtime_id, spec):
    chosen = {spec.package: spec.target}
    arch = 'arm64' if platform.machine().lower() in ('arm64', 'aarch64') else 'x64'
    # npm treats downloads of platform-native optional dependencies as
    # best effort. Make the current system's executable a hard requirement.
    if runtime_id == 'codex_cli':
        chosen[f'@openai/codex-linux-{arch}'] = f'npm:@openai/codex@{spec.target}-linux-{arch}'
    if runtime_id == 'claude_code':
        libc = '' if platform.libc_ver()[0] == 'glibc' else '-musl'
        chosen[f'@anthropic-ai/claude-code-linux-{arch}{libc}'] = spec.target
    return chosen


def _entry(folder, runtime_id, spec):
    package = folder / 'node_modules' / spec.package
    if runtime_id == 'codex_cli':
        from .agent import _codex_npm_binary
        arm = platform.machine().lower() in ('arm64', 'aarch64')
        arch = 'aarch64' if arm else 'x86_64'
        package_name = 'codex-linux-arm64' if arm else 'codex-linux-x64'
        binary = _codex_npm_binary(package, arch + '-unknown-linux-musl', package_name, 'codex')
        command = [str(binary)] if binary else []
    elif runtime_id == 'claude_code':
        from .claude_code_harness import _native_package_binary
        binary = _native_package_binary(package)
        command = [str(binary)] if binary else []
    else:
        entries = {'kimi_code': 'dist/main.mjs', 'qwen_code': 'cli-entry.js'}
        binary = package / entries.get(runtime_id, 'lib/bin.js')
        node = shutil.which('node')
        command = [node, str(binary)] if node else []
    if not command or binary is None or not binary.is_file() or not binary.resolve().is_relative_to(folder):
        raise UpdateError('软件包缺少适用于当前系统的运行程序。')
    return binary.resolve(), command


async def _run(arguments, cwd, env, timeout, *, output=False, capture_stderr=False):
    async with asyncio.timeout(timeout):
        process = await asyncio.create_subprocess_exec(
            *arguments, cwd=cwd, env=env, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE if output else asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE if capture_stderr else asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            stdout, stderr = await process.communicate()
        except asyncio.CancelledError:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await process.wait()
            raise
    text = (stdout or b'').decode('utf-8', 'replace')
    if capture_stderr:
        err_text = (stderr or b'').decode('utf-8', 'replace')
        return process.returncode, text, err_text
    return process.returncode, text


def _isolated_environment(folder):
    home = folder / '.installer-home'
    home.mkdir(mode=0o700)
    env = {key: value for key, value in os.environ.items() if key in PROXY_VARIABLES}
    env.update(HOME=str(home), PATH=os.defpath + os.pathsep + '/usr/local/bin',
               TMPDIR=str(home), TERM='dumb', NO_COLOR='1', CI='true',
               NPM_CONFIG_CACHE=str(home / '.npm'),
               NPM_CONFIG_USERCONFIG=str(home / 'npm-user.conf'),
               NPM_CONFIG_GLOBALCONFIG=str(home / 'npm-global.conf'))
    for directory in dict.fromkeys(str(Path(value).parent) for name in ('npm', 'node')
                                  if (value := shutil.which(name)) is not None):
        env['PATH'] = directory + os.pathsep + env['PATH']
    return home, env


async def _install(folder, runtime_id, spec):
    npm = shutil.which('npm')
    if not npm or not shutil.which('node'):
        raise UpdateError('缺少工作区 Node.js 或 npm 运行环境。')
    home, env = _isolated_environment(folder)
    manifest = {'name': 'tieract-harness-release', 'version': '1.0.0', 'private': True,
                'dependencies': _dependencies(runtime_id, spec)}
    if runtime_id == 'dsh':
        manifest['overrides'] = DSH_OVERRIDES
    (folder / 'package.json').write_text(json.dumps(manifest), encoding='utf-8')
    try:
        code, _, stderr = await _run(
            [npm, 'install', '--registry', REGISTRY, '--ignore-scripts', '--no-audit', '--no-fund',
             '--include=optional', '--fetch-retries=1', '--fetch-timeout=120000'],
            folder, env, 300, capture_stderr=True,
        )
        if code or _manifest(folder, spec) != spec.target:
            err_lines = [line.strip() for line in stderr.splitlines() if line.strip()]
            detail = ' '.join(err_lines[-3:])[:280] if err_lines else ''
            suffix = f'（{detail}）' if detail else ''
            raise UpdateError(f'安装失败。请检查工作区网络、磁盘空间和软件源。{suffix}')
        binary, command = _entry(folder, runtime_id, spec)
        code, version = await _run([*command, '--version'], folder, env, 15, output=True)
        if code or not re.search(r'(?<![\w.])' + re.escape(spec.target) + r'(?![\w.-])', version):
            raise UpdateError('程序的实际版本未通过检查。')
        if spec.flags:
            options = ['exec', '--help'] if runtime_id == 'codex_cli' else ['--help']
            code, help_text = await _run([*command, *options], folder, env, 15, output=True)
            if code or any(flag not in help_text for flag in spec.flags):
                raise UpdateError('新版本缺少平台机器人执行所需的参数。')
        return binary.relative_to(folder).as_posix()
    finally:
        shutil.rmtree(home, ignore_errors=True)


class HarnessRuntimes:
    def __init__(self, lock, busy):
        self.lock = lock
        self.busy = busy
        self.task = None
        self.operation = None

    @property
    def updating(self):
        return self.task is not None and not self.task.done()

    def report(self):
        root = _workspace_runtime_root()
        available = root is not None and _supported_platform() and bool(shutil.which('npm') and shutil.which('node'))
        busy = self.updating or self.busy()
        rows = []
        for runtime_id, spec in RUNTIMES.items():
            override = bool(os.environ.get(spec.override))
            active = _active(root, runtime_id) if root is not None and not override else None
            installed = (active[1] if active else _manifest(SOURCE_ROOT, spec)) if not override else None
            needs_update = (installed is None or _version_numbers(installed) < _version_numbers(spec.target)
                            or (runtime_id in ('dsh', 'kimi_code', 'qwen_code') and installed != spec.target))
            if override:
                detail = '管理员指定了 CLI 路径，请使用相应的安装渠道更新。'
            elif not available:
                detail = '需要带有 Node.js 和 npm 的 Linux 工作区。'
            elif runtime_id == 'dsh':
                detail = 'DeepSeek SDK 按已验证版本固定。'
            elif runtime_id == 'qwen_code':
                detail = '固定版本与 LIBERO-Agent 论文中的 Qwen Code 一致。'
            elif needs_update:
                detail = '安装前会检查原生程序及平台所需的命令参数。'
            else:
                detail = '已达到平台支持的版本。'
            rows.append({'id': runtime_id, 'label': spec.label, 'installed_version': installed,
                         'target_version': spec.target, 'update_available': needs_update and not override,
                         'can_update': available and not override and not busy, 'detail': detail})
        rows.extend({'id': name, 'label': label, 'detail': detail,
                     'installed_version': None, 'target_version': None, 'can_update': False,
                     'update_available': False} for name, (label, detail) in BUILTINS.items())
        return {'runtimes': rows, 'busy': busy, 'operation': self.operation}

    async def update(self, runtime_id):
        async with self.lock:
            if runtime_id not in RUNTIMES:
                raise HTTPException(404, '找不到可管理的 Harness。')
            report = self.report()
            if report['busy']:
                raise HTTPException(409, '工作区正在运行任务或更新 Harness，请稍后重试。')
            row = next(item for item in report['runtimes'] if item['id'] == runtime_id)
            if not row['can_update']:
                raise HTTPException(409, row['detail'])
            if not row['update_available']:
                return report
            self.operation = {'id': runtime_id, 'status': 'running', 'message': '正在安装并检查版本。'}
            self.task = asyncio.create_task(self._update(runtime_id))
            return self.report()

    async def _update(self, runtime_id):
        spec = RUNTIMES[runtime_id]
        folder = None
        activated = False
        try:
            directory = data_path('harness-runtimes', runtime_id)
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            folder = Path(tempfile.mkdtemp(prefix='release-', dir=directory))
            entry = await _install(folder, runtime_id, spec)
            async with self.lock:
                if self.busy():
                    raise UpdateError('安装期间工作区开始运行任务，请在任务结束后重新更新。')
                temporary = folder / 'activation.json'
                temporary.write_text(json.dumps({'slot': folder.name, 'version': spec.target, 'entry': entry}),
                                     encoding='utf-8')
                temporary.replace(directory / 'active.json')
                activated = True
            def _prune_old_releases():
                for child in directory.iterdir():
                    if child.name != folder.name and SLOT.fullmatch(child.name) and child.is_dir():
                        shutil.rmtree(child, ignore_errors=True)
            await asyncio.to_thread(_prune_old_releases)
            self.operation = {'id': runtime_id, 'status': 'succeeded',
                              'message': f'{spec.label} {spec.target} 已启用。'}
        except (UpdateError, TimeoutError, OSError, ValueError, RuntimeError) as error:
            message = (str(error) if isinstance(error, UpdateError) else
                       '更新等待超时，请稍后重试。' if isinstance(error, TimeoutError) else
                       '无法写入工作区或启动安装程序。')
            self.operation = {'id': runtime_id, 'status': 'failed', 'message': message}
        finally:
            if folder is not None and not activated:
                await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)

    async def close(self):
        if self.updating:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


def mount_harness_runtimes(api, manager, authorize):
    @api.get('/runtimes')
    async def harness_runtimes(request: Request):
        authorize(request)
        return manager.report()

    @api.post('/runtimes/{runtime_id}/update', status_code=202)
    async def update_harness(runtime_id: str, request: Request):
        authorize(request)
        return await manager.update(runtime_id)
