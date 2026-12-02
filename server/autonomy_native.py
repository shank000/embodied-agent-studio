"""Optional official robot harness runtimes in an isolated Python environment."""
import asyncio
from contextlib import asynccontextmanager
import inspect
import json
import os
from pathlib import Path
import subprocess

from .autonomy_cli import _stop_process, _validate_mcp, ROBOT_TOOLS
from .runtime_temporary import runtime_temporary_directory, use_temporary_directory
from .uni_libero_profile import UNI_HARNESSES

ROOT = Path(__file__).resolve().parents[1]


def runtime_python():
    configured = os.environ.get('EMBODIWORKS_HARNESS_PYTHON')
    path = Path(configured) if configured else ROOT / '.venv-robot-harness' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if not path.is_file():
        raise ValueError('原生 Harness 运行环境未安装。请按 docs/NATIVE_ROBOT_HARNESSES.md 安装 requirements-robot-harness.txt，或设置 EMBODIWORKS_HARNESS_PYTHON。')
    return str(path)


def validate_adapter_contract(config):
    """Fail before a simulation starts when the local harness API is out of sync."""
    if config.harness not in UNI_HARNESSES:
        return
    runtime_python()
    from .autonomy_cli import run_claude_session, run_codex_session
    from .provider_gateway import validate_provider_gateway
    protocol = validate_provider_gateway(config)
    adapter = run_claude_session if protocol == 'messages' else run_codex_session
    parameters = inspect.signature(adapter).parameters
    missing = {'tool_names', 'system_prompt', 'on_turn_end'} - set(parameters)
    if missing:
        raise ValueError(
            'uni-robot-agent 与本地 CLI 适配器版本不一致：run_*_session 缺少 '
            + '、'.join(sorted(missing)) + '；未启动仿真。请同步工作区代码后重试。')


@asynccontextmanager
async def runtime_session(config, prompt, url, token, on_event):
    _validate_mcp(url, token)
    # The parent outlives the worker and waits for it before removing scratch.
    # Worker-side shutdown alone cannot clean up after SIGKILL or cancellation.
    with runtime_temporary_directory('robot-harness-') as folder:
        async with _runtime_session(config, prompt, url, token, on_event, folder) as session:
            yield session


@asynccontextmanager
async def _runtime_session(config, prompt, url, token, on_event, temporary_folder):
    # Keys travel through stdin, never process arguments or an on-disk recipe.
    payload = {'config': config.model_dump(exclude={'api_key', 'harness_api_key', 'router', 'autonomy_tools'}),
               'api_key': config.api_key.get_secret_value(), 'prompt': prompt,
               'mcp_url': url, 'mcp_token': token}
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('OPENAI_', 'ANTHROPIC_', 'AWS_', 'OTEL_'))}
    env.update(PYTHONUTF8='1', OTEL_SDK_DISABLED='true')
    use_temporary_directory(env, temporary_folder)
    process = await asyncio.create_subprocess_exec(runtime_python(), '-u', '-m', 'server.robot_harness_worker',
        cwd=str(ROOT), env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, limit=8*1024*1024,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
        start_new_session=os.name != 'nt')
    ready = asyncio.get_running_loop().create_future()
    result, errors = {}, bytearray()

    async def stderr():
        while chunk := await process.stderr.read(8192):
            errors.extend(chunk)
            if len(errors) > 16000: del errors[:-16000]

    async def stdout():
        try:
            while line := await process.stdout.readline():
                event = json.loads(line)
                if event.get('type') == 'ready':
                    if not ready.done(): ready.set_result(event)
                elif event.get('type') == 'result': result.update(event)
                elif event.get('type') == 'fatal': raise RuntimeError(event['error'])
                else: on_event(event)
            code = await process.wait()
            if code or not ready.done():
                raise RuntimeError(f"{config.harness} 运行时退出 ({code}): " + errors.decode('utf-8', errors='replace')[-3000:])
            return result
        except BaseException as exc:
            if not ready.done(): ready.set_exception(exc)
            raise

    error_task, task = asyncio.create_task(stderr()), asyncio.create_task(stdout())
    try:
        process.stdin.write((json.dumps(payload, ensure_ascii=False)+'\n').encode())
        await process.stdin.drain()
        metadata = await asyncio.wait_for(asyncio.shield(ready), 45)
        yield metadata, task
    finally:
        await _stop_process(process)
        await asyncio.gather(task, error_task, return_exceptions=True)
        if ready.done() and not ready.cancelled(): ready.exception()


async def _run_native_session(config, prompt, mcp_url, mcp_token, on_event):
    async with runtime_session(config, prompt, mcp_url, mcp_token, on_event) as (metadata, runtime):
        on_event({'type': 'runtime', 'harness': config.harness, 'version': metadata['version'],
                  'implementation': metadata['implementation']})
        if config.harness == 'strands':
            return await runtime
        from .autonomy_cli import run_claude_session, run_codex_session
        adapter = run_claude_session if config.provider == 'anthropic' else run_codex_session
        tools = metadata['tools']
        controls = {'get_tool_result', 'wait_for_tool', 'wait_for_tools', 'list_tool_jobs',
                    'cancel_tool', 'queue_status', 'flush_queue'}
        unexpected = set(tools) - (set(ROBOT_TOOLS) | controls | {
                'list_skills', 'read_skill', 'view_env_state', 'capture_scene',
                'move', 'grasp', 'release', 'hold', 'actor_act'})
        if unexpected:
            raise RuntimeError(
                'uni-robot-agent 暴露了机器人契约外的工具：'
                + '、'.join(sorted(unexpected)))
        prompt = metadata.get('task_prompt', metadata['prompt'])
        system_prompt = metadata.get('system_prompt')
        from .uni_session_lifecycle import UniSessionLifecycle
        lifecycle = UniSessionLifecycle(metadata['url'], mcp_token, on_event)
        adapter_options = {'tool_names': tools, 'on_turn_end': lifecycle.after_turn}
        if system_prompt is not None:
            if 'system_prompt' not in inspect.signature(adapter).parameters:
                raise RuntimeError('uni-robot-agent 要求 system_prompt，但当前 CLI 适配器不支持；拒绝静默丢弃官方提示。')
            adapter_options['system_prompt'] = system_prompt
        cli = asyncio.create_task(adapter(config, prompt, metadata['url'], mcp_token, on_event,
                                          **adapter_options))
        try:
            done, _ = await asyncio.wait([cli, runtime], return_when=asyncio.FIRST_COMPLETED)
            if runtime in done:
                await runtime
                raise RuntimeError('uni-robot-agent 工具运行时意外关闭。')
            return await cli
        except asyncio.CancelledError as exc:
            if not cli.done():
                cli.cancel(*exc.args[:1])
            raise
        finally:
            if not cli.done(): cli.cancel()
            await asyncio.gather(cli, return_exceptions=True)


async def run_native_session(config, prompt, mcp_url, mcp_token, on_event, *, router=None):
    validate_adapter_contract(config)
    if config.harness in UNI_HARNESSES and config.harness_mode == 'autonomous':
        from .provider_gateway import ProviderGateway
        from .runlog import CURRENT_LOG
        gateway_kwargs = {'log': CURRENT_LOG.get()}
        if router is not None:
            gateway_kwargs['router'] = router
        async with ProviderGateway(config, **gateway_kwargs) as gateway:
            if config.router.enabled:
                on_event({'type': 'router_gateway', 'protocol': gateway.protocol,
                          'targets': [target.id for target in config.router.targets if target.weight > 0],
                          'implementation': 'TierAct loopback provider gateway / official uni-robot-agent CLI planner'})
            return await _run_native_session(gateway.client_config(config), prompt, mcp_url, mcp_token, on_event)
    return await _run_native_session(config, prompt, mcp_url, mcp_token, on_event)
