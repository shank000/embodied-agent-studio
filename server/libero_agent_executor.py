"""TierAct bridge for an administrator-provisioned, isolated LIBERO-Agent launcher.

The backend never runs a copied upstream launcher outside that boundary. The
privileged provisioning program is intentionally separate from the workspace.
The sandbox receives a per-attempt broker credential, never the model API key.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from hashlib import sha256
import hmac
import json
import math
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import signal
import socket
import stat
import subprocess
from tempfile import TemporaryDirectory
from threading import RLock
import time
from uuid import uuid4

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route
import uvicorn

from .autonomy_mcp import TaskServer
from .lab_evaluation import plan_methods
from .lab_methods import agent_config
from .lab_store import digest
from .qwen_code_harness import QWEN_CODE_VERSION, validate_qwen_provider
from .runlog import RunLog
from .runtime_temporary import runtime_temporary_directory
from .video import find_ffmpeg


SOURCE_COMMIT = '4126630c04b8732f4f9f0a84ca201a4a60ffbc18'
PROFILE = 'libero-agent-task11'
RUNTIME_ABI = 'tieract.libero-agent.sandbox.v1'
RUNTIME_ENV = 'TIERACT_LIBERO_AGENT_RUNTIME'
TASK = {'suite': 'libero_object', 'task_id': 0, 'init_state_id': 0, 'seed': 100, 'max_steps': 1_000_000,
        'max_wall_time_s': 1800, 'record_video': True}
TOOLS = {'mcp__libero__' + tool for tool in ('start_episode', 'osc_sequence', 'finish_episode')}
PROBE_REQUIREMENTS = {
    'abi': RUNTIME_ABI, 'source_commit': SOURCE_COMMIT, 'qwen_code': QWEN_CODE_VERSION,
    'mujoco': '3.2.3', 'robosuite': '1.4.0', 'pid_namespace': True, 'mount_namespace': True,
    'cleanup_verified': True, 'credentials_isolated': True, 'tools_isolated': True,
    'evaluator_private': True, 'public_observation_reads_only': True,
    'closed_loop_validated': True, 'validated_task': 11,
}
_MAX_REQUEST_BYTES = 32 * 1024 * 1024
_MAX_CONTROL_JSON = 128 * 1024
_MAX_VIDEO_BYTES = 2 * 1024 ** 3
_MAX_ERROR_EXCERPT_BYTES = 4096
_MAX_ERROR_EXCERPT_CHARS = 1000
_MAX_CAPTURE_JSON_BYTES = 2 * 1024 * 1024
_UPSTREAM_TIMEOUT = 'episode_wall_time_budget_exhausted'
_READINESS_TTL_READY_S = 30.0
_READINESS_TTL_FAIL_S = 10.0
_READINESS_LOCK = RLock()
_READINESS_CACHE: tuple[tuple, float, dict] | None = None
UNREPORTED_COST = {
    'status': 'unavailable', 'total_calls': 0, 'missing_calls': 1,
    'call_count_incomplete': True,
    'warnings': ['LIBERO-Agent 未记录逐调用计费信息；缺失费用不按零费用计算。'],
}


def _runtime_error():
    return 'LIBERO-Agent #11 的隔离运行器或同配置闭环验收尚未就绪。'


def _trusted_file(path, *, executable=False):
    """Accept only root-owned, non-link files reachable via root-owned parents."""
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError(_runtime_error())
    for entry in (path, *path.parents):
        mode = entry.lstat()
        if mode.st_uid != 0 or mode.st_mode & 0o022:
            raise ValueError(_runtime_error())
        if entry == path:
            if not stat.S_ISREG(mode.st_mode) or (executable and not mode.st_mode & 0o111):
                raise ValueError(_runtime_error())
        elif not stat.S_ISDIR(mode.st_mode):
            raise ValueError(_runtime_error())
    return path


def _read_object(path, limit=_MAX_CONTROL_JSON):
    # Never follow a symlink supplied by a child or read an unbounded artifact.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError('LIBERO-Agent 记录格式或长度无效。')
        data = file.read(limit + 1)
    if len(data) > limit or not isinstance(value := json.loads(data), dict):
        raise ValueError('LIBERO-Agent 记录格式或长度无效。')
    return value


def _runtime_environment():
    return {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8'}


def _verified_runtime():
    if os.name != 'posix' or not hasattr(os, 'O_NOFOLLOW'):
        raise ValueError(_runtime_error())
    value = os.getenv(RUNTIME_ENV)
    app_root = os.getenv('TIERACT_APP_ROOT') if os.getenv('TIERACT_WORKSPACE') == '1' else None
    if not value and app_root:
        value = str(Path(app_root) / 'tools/workspaces/libero-agent-runtime.json')
    if not value:
        raise ValueError(_runtime_error())
    try:
        manifest = _read_object(_trusted_file(Path(value)))
        runner = _trusted_file(Path(manifest['runner']), executable=True)
        revision = manifest['runtime_sha256']
        if not isinstance(revision, str) or not re.fullmatch('[0-9a-f]{64}', revision):
            raise ValueError(_runtime_error())
        with runner.open('rb') as file:
            if sha256(file.read(4 * 1024 * 1024 + 1)).hexdigest() != manifest['runner_sha256']:
                raise ValueError(_runtime_error())
        probe = subprocess.run([str(runner), 'probe'], cwd='/', env=_runtime_environment(),
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=4, check=True)
        proof = json.loads(probe.stdout)
        required = {**PROBE_REQUIREMENTS, 'runtime_sha256': revision, 'architecture': platform.machine()}
        if not isinstance(proof, dict) or any(type(proof.get(k)) is not type(v) or proof[k] != v for k, v in required.items()):
            raise ValueError(_runtime_error())
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        raise ValueError(_runtime_error()) from exc
    return runner, revision


def _stat_token(path):
    try:
        info = os.lstat(path)
        return (info.st_ino, info.st_mtime_ns, info.st_size, info.st_uid, info.st_mode)
    except OSError:
        return None


def _runtime_manifest_path():
    value = os.getenv(RUNTIME_ENV)
    app_root = os.getenv('TIERACT_APP_ROOT') if os.getenv('TIERACT_WORKSPACE') == '1' else None
    if not value and app_root:
        value = str(Path(app_root) / 'tools/workspaces/libero-agent-runtime.json')
    return value


def _readiness_cache_key():
    manifest_value = _runtime_manifest_path()
    manifest_stat = _stat_token(manifest_value) if manifest_value else None
    runner_stat = None
    if manifest_value and manifest_stat is not None:
        try:
            manifest = _read_object(_trusted_file(Path(manifest_value)))
            runner = manifest.get('runner')
            if isinstance(runner, str):
                runner_stat = (runner, _stat_token(runner))
        except (OSError, ValueError, TypeError, KeyError):
            runner_stat = None
    return (manifest_value, manifest_stat, runner_stat, platform.machine(), QWEN_CODE_VERSION)


def libero_agent_readiness(*, use_cache=True):
    """Read-only readiness. Never load a simulator or call a paid model."""
    global _READINESS_CACHE
    cache_key = _readiness_cache_key() if use_cache else None
    if use_cache:
        with _READINESS_LOCK:
            if _READINESS_CACHE is not None and _READINESS_CACHE[0] == cache_key:
                ttl = _READINESS_TTL_READY_S if _READINESS_CACHE[2].get('ready') else _READINESS_TTL_FAIL_S
                if time.monotonic() - _READINESS_CACHE[1] < ttl:
                    return dict(_READINESS_CACHE[2])
    try:
        _, runtime_revision = _verified_runtime()
    except ValueError:
        result = {'ready': False, 'profile': PROFILE, 'source_commit': SOURCE_COMMIT,
                  'fingerprint': None, 'reason': _runtime_error()}
    else:
        identity = _runtime_identity(runtime_revision)
        result = {'ready': True, **identity, 'fingerprint': digest(identity), 'reason': None}
    if use_cache:
        with _READINESS_LOCK:
            _READINESS_CACHE = (cache_key, time.monotonic(), dict(result))
    return result


def _runtime_identity(runtime_revision):
    return {'profile': PROFILE, 'source_commit': SOURCE_COMMIT, 'runtime_sha256': runtime_revision,
            'qwen_code_version': QWEN_CODE_VERSION}


def _validate_attempt(request):
    if not isinstance(request, dict) or set(request) != set(TASK):
        raise ValueError('LIBERO-Agent #11 冻结配置不完整。')
    if any(type(request[k]) is not type(value) or request[k] != value for k, value in TASK.items()):
        raise ValueError('LIBERO-Agent #11 的任务、种子、初始状态、预算或记录设置与冻结协议不符。')


def _normalize_result(request, run_id, manifest, record, harness, *, cancelled=False, returncode=0):
    if cancelled:
        return {'status': 'cancelled', 'success': None, 'evaluation_valid': False, 'error': '测评已停止。'}
    expected = {**{k: request[k] for k in ('suite', 'task_id', 'init_state_id', 'seed')},
                'run_id': run_id, 'control_transport': 'mcp', 'action_interface': 'native_osc_sequence',
                'server_ready_verified': True, 'profile': 'level3', 'resolution': 256, 'max_resets': 0,
                'icl_condition': 'none', 'max_agent_steps': request['max_steps'],
                'max_wall_time_seconds': request['max_wall_time_s']}
    contract = (manifest.get('schema_version') == 'libero.agent_run_manifest.v1'
                and all(manifest.get(k) == v for k, v in expected.items())
                and manifest.get('source_commit') in (None, SOURCE_COMMIT))
    version = harness.get('harness_version') or {}
    authenticated_runner = (harness.get('harness') == 'qwen_code' and harness.get('run_id') == run_id
                            and isinstance(version, dict) and version.get('observed') == QWEN_CODE_VERSION)
    steps, elapsed = record.get('accepted_agent_steps'), record.get('wall_time_seconds')
    valid = (contract and authenticated_runner and record.get('schema_version') == 'libero.agent_run_result.v1'
             and record.get('ok') is True and record.get('status') == 'finished'
             and type(record.get('success')) is bool and type(steps) is int and 0 <= steps <= request['max_steps']
             and type(elapsed) in (int, float) and math.isfinite(elapsed) and elapsed >= 0
             and record.get('reset_count') == 0)
    failed = {'status': 'failed', 'success': None, 'evaluation_valid': False,
              'error': 'LIBERO-Agent 未保存可确认的原生验收结果。'}
    if not valid:
        return failed
    metrics = {'accepted_agent_steps': steps, 'wall_time_s': elapsed, 'reset_count': 0}
    if record.get('termination_reason') == _UPSTREAM_TIMEOUT:
        if record['success'] is not False or elapsed < request['max_wall_time_s']:
            return failed
        return {'status': 'timed_out', 'success': False, 'evaluation_valid': True, 'native_metrics': metrics,
                'limit_reached': 'max_wall_time', 'limit_s': request['max_wall_time_s'],
                'error': '已达到 LIBERO-Agent 原生墙钟预算。'}
    if returncode or record.get('infrastructure_error') or harness.get('infrastructure_error'):
        return failed
    return {'status': 'completed', 'success': record['success'], 'evaluation_valid': True,
            'native_metrics': metrics, 'error': None}


def _allowed_tool_schema(body):
    tools = body.get('tools')
    if tools in (None, []):
        return True  # Qwen's auxiliary requests may contain no tools.
    if not isinstance(tools, list) or len(tools) not in (len(TOOLS), len(TOOLS) + 1):
        return False
    names = set()
    for tool in tools:
        if not isinstance(tool, dict) or tool.get('type') != 'function' or not isinstance(tool.get('function'), dict):
            return False
        name = tool['function'].get('name')
        if not isinstance(name, str):
            return False
        names.add(name)
    return len(names) == len(tools) and names in (TOOLS, TOOLS | {'read_file'})


def _redact_excerpt(raw_bytes, secrets_to_hide):
    text = raw_bytes.decode('utf-8', errors='replace')
    for secret in secrets_to_hide:
        if secret:
            text = text.replace(secret, '[已隐藏密钥]')
    # Strip Bearer tokens that might be echoed back by an upstream proxy.
    text = re.sub(r'(?i)bearer\s+[A-Za-z0-9._~+/-]{8,}', 'Bearer [已隐藏密钥]', text)
    text = ' '.join(text.split())
    return text[:_MAX_ERROR_EXCERPT_CHARS]


@asynccontextmanager
async def _broker(config, closed, *, unix_path=None, log=None):
    """Give the isolated runner a one-attempt, one-model loopback relay."""
    from .costing import calculate_call_cost
    from .pricing import catalog as price_catalog, needs_service_quote, quote_for_call, record_pending_price
    from .telemetry import usage_tokens, utc_now

    token = secrets.token_urlsafe(32)
    endpoint = config.base_url.rstrip('/') + '/chat/completions'
    key = config.api_key.get_secret_value()
    timeout = httpx.Timeout(config.timeout_s, connect=min(config.timeout_s, 15))
    base_price_settings = (
        config.model_dump(exclude={'api_key', 'harness_api_key'})
        if hasattr(config, 'model_dump') else
        {'provider': config.provider, 'model': config.model, 'base_url': config.base_url, 'harness': 'qwen_code'}
    )
    base_price_settings['api_key'] = key

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=True) as client:
        async def chat(request: Request):
            supplied = request.headers.get('authorization', '')
            if closed.is_set() or not hmac.compare_digest(supplied.encode(), ('Bearer ' + token).encode()):
                return JSONResponse({'error': {'message': 'Called outside the active episode.'}}, status_code=401)
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > _MAX_REQUEST_BYTES:
                    return JSONResponse({'error': {'message': 'Model input exceeds the episode relay limit.'}}, status_code=413)
                body.extend(chunk)
            try:
                value = json.loads(body)
            except ValueError:
                value = None
            if (not isinstance(value, dict) or value.get('model') != config.model or not _allowed_tool_schema(value)
                    or not isinstance(value.get('messages'), list)):
                return JSONResponse({'error': {'message': 'Model or tools do not match the frozen method.'}}, status_code=400)
            caps = [value[name] for name in ('max_tokens', 'max_completion_tokens') if name in value]
            if not caps or any(type(cap) is not int or not 1 <= cap <= config.max_output_tokens for cap in caps):
                return JSONResponse({'error': {'message': 'Output size exceeds the frozen method budget.'}}, status_code=400)
            if closed.is_set():
                return JSONResponse({'error': {'message': 'Episode has ended.'}}, status_code=401)

            call_record = None
            pricing = None
            started_clock = time.monotonic()
            if log is not None:
                pricing = await quote_for_call(base_price_settings)
                call_id = uuid4().hex
                call_record = {
                    'call_id': call_id, 'round': log.current_round, 'phase': 'libero_agent_broker',
                    'trace_schema_version': 'robot-routing-trace-v1', 'trace_id': log.id,
                    'decision_id': f'{log.id}:broker:{call_id[:8]}', 'parent_call_id': None,
                    'billing_scope': 'self', 'provider': config.provider, 'model': config.model,
                    'requested_model': config.model, 'harness': 'qwen_code',
                    'harness_mode': 'autonomous', 'usage_scope': 'request',
                    'protocol': 'chat_completions', 'upstream_protocol': 'chat_completions',
                    'usage_source': 'upstream', 'started_at': utc_now(), 'status': 'running',
                    'response_returned': False, 'usage': None, 'pricing': pricing, 'error': None,
                }
                log.begin_inference(call_record, started_clock)

            def finish_call(status, *, usage=None, model_name=None, error=None, http_status=None, response_returned=False):
                if log is None or call_record is None:
                    return
                call_record['status'] = status
                call_record['ended_at'] = utc_now()
                call_record['inference_s'] = max(0., time.monotonic() - started_clock)
                call_record['response_returned'] = bool(response_returned)
                if error is not None:
                    call_record['error'] = error
                if http_status is not None:
                    call_record['http_status'] = http_status
                if isinstance(model_name, str) and model_name.strip():
                    call_record['model'] = model_name.strip()
                if isinstance(usage, dict):
                    call_record['usage'] = usage
                call_record.update(usage_tokens(call_record.get('usage')))
                eff_settings = base_price_settings
                eff_pricing = pricing
                if call_record.get('model') and (call_record['model'] != config.model or needs_service_quote(eff_pricing)):
                    eff_settings = {**base_price_settings, 'model': call_record['model']}
                    if call_record['model'] != config.model:
                        eff_settings.pop('price', None)
                    eff_pricing = price_catalog.quote(eff_settings)
                    call_record['pricing'] = eff_pricing
                call_record['cost'] = calculate_call_cost(call_record, eff_pricing)
                log.end_inference(call_record)
                record_pending_price(log, eff_settings, call_record, eff_pricing)

            deadline = asyncio.get_running_loop().time() + config.timeout_s
            try:
                async with asyncio.timeout_at(deadline):
                    upstream = await client.send(client.build_request('POST', endpoint, content=bytes(body),
                        headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'}), stream=True)
            except (TimeoutError, httpx.TimeoutException):
                finish_call('error', error='Configured model request reached its time limit.', http_status=504)
                return JSONResponse({'error': {'message': 'Configured model request reached its time limit.'}}, status_code=504)
            except httpx.HTTPError as exc:
                finish_call('error', error=f'Configured model service could not be reached ({type(exc).__name__}).', http_status=502)
                return JSONResponse({'error': {'message': 'Configured model service could not be reached.'}}, status_code=502)
            if not (200 <= upstream.status_code < 300):
                excerpt_raw = bytearray()
                try:
                    async with asyncio.timeout(min(5., max(.5, deadline - asyncio.get_running_loop().time()))):
                        async for chunk in upstream.aiter_bytes():
                            need = _MAX_ERROR_EXCERPT_BYTES - len(excerpt_raw)
                            if need <= 0:
                                break
                            excerpt_raw.extend(chunk[:need])
                            if len(excerpt_raw) >= _MAX_ERROR_EXCERPT_BYTES:
                                break
                except (TimeoutError, httpx.HTTPError):
                    pass
                finally:
                    await upstream.aclose()
                code = upstream.status_code if 400 <= upstream.status_code <= 599 else 502
                excerpt = _redact_excerpt(bytes(excerpt_raw), (key, token))
                detail = f'Upstream HTTP {code}: {excerpt}' if excerpt else f'Upstream HTTP {code}'
                finish_call('error', error=detail, http_status=code, response_returned=bool(excerpt_raw))
                return JSONResponse({'error': {'message': 'Configured model service did not accept the request.'}}, status_code=code)

            media = upstream.headers.get('content-type', '').split(';', 1)[0]

            async def relay():
                is_sse = media == 'text/event-stream'
                json_capture = bytearray()
                json_overflow = False
                sse_pending = bytearray()
                captured_usage = None
                captured_model = None
                saw_bytes = False
                final_status = 'complete'
                stream_error = None
                try:
                    async with asyncio.timeout_at(deadline):
                        async for chunk in upstream.aiter_bytes():
                            if closed.is_set():
                                final_status = 'cancelled'
                                break
                            if chunk:
                                saw_bytes = True
                                if is_sse:
                                    sse_pending.extend(chunk)
                                    while b'\n' in sse_pending:
                                        raw_line, _, rest = sse_pending.partition(b'\n')
                                        sse_pending = bytearray(rest)
                                        if len(raw_line) > 256 * 1024:
                                            continue
                                        line = raw_line.strip()
                                        if not line.startswith(b'data:'):
                                            continue
                                        payload_bytes = line[5:].strip()
                                        if not payload_bytes or payload_bytes == b'[DONE]':
                                            continue
                                        try:
                                            parsed = json.loads(payload_bytes)
                                        except ValueError:
                                            continue
                                        if isinstance(parsed, dict):
                                            if isinstance(parsed.get('model'), str):
                                                captured_model = parsed['model']
                                            if isinstance(parsed.get('usage'), dict):
                                                captured_usage = parsed['usage']
                                    if len(sse_pending) > 512 * 1024:
                                        sse_pending.clear()
                                elif not json_overflow:
                                    if len(json_capture) + len(chunk) <= _MAX_CAPTURE_JSON_BYTES:
                                        json_capture.extend(chunk)
                                    else:
                                        json_overflow = True
                                        json_capture.clear()
                            yield chunk
                except (TimeoutError, httpx.TimeoutException):
                    final_status = 'error'
                    stream_error = 'Model request reached its time limit.'
                    if is_sse and not closed.is_set():
                        yield b'\n\ndata: {"error":{"message":"Model request reached its time limit."}}\n\n'
                except httpx.HTTPError as exc:
                    final_status = 'error'
                    stream_error = f'Upstream stream failed ({type(exc).__name__}).'
                finally:
                    await upstream.aclose()
                    if not is_sse and json_capture and not json_overflow:
                        try:
                            parsed = json.loads(json_capture)
                        except ValueError:
                            parsed = None
                        if isinstance(parsed, dict):
                            if isinstance(parsed.get('model'), str):
                                captured_model = parsed['model']
                            if isinstance(parsed.get('usage'), dict):
                                captured_usage = parsed['usage']
                    finish_call(
                        final_status, usage=captured_usage, model_name=captured_model,
                        error=stream_error, http_status=upstream.status_code, response_returned=saw_bytes,
                    )

            return StreamingResponse(relay(), media_type=media if media in ('application/json', 'text/event-stream') else 'application/json')

        app = Starlette(routes=[Route('/v1/chat/completions', chat, methods=['POST'])])
        family = socket.AF_UNIX if unix_path else socket.AF_INET
        with socket.socket(family) as listener:
            if unix_path:
                listener.bind(os.fspath(unix_path))
                unix_path.chmod(0o600)
            else:
                listener.bind(('127.0.0.1', 0))
            server_config = uvicorn.Config(app, log_level='critical', access_log=False, timeout_graceful_shutdown=2,
                                           server_header=False, proxy_headers=False)
            server = TaskServer(server_config)
            task = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(5):
                    while not server.started:
                        if task.done():
                            await task
                            raise RuntimeError('LIBERO-Agent 模型中转启动失败。')
                        await asyncio.sleep(.01)
                base = None if unix_path else f'http://127.0.0.1:{listener.getsockname()[1]}/v1'
                yield base, token
            finally:
                closed.set()
                server.should_exit = True
                try:
                    await asyncio.wait_for(task, 4)
                except TimeoutError:
                    pass
                finally:
                    if unix_path:
                        unix_path.unlink(missing_ok=True)


def _private_input(path, contents):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as handle:
        handle.write(contents + '\n')


def _video_stream(ffprobe, path):
    probe = subprocess.run([ffprobe, '-v', 'error', '-protocol_whitelist', 'file',
        '-f', 'mov', '-select_streams', 'v:0', '-show_entries',
        'stream=width,height,nb_frames,avg_frame_rate', '-of', 'json', str(path)],
        capture_output=True, text=True, timeout=8, check=True)
    stream, = json.loads(probe.stdout)['streams']
    return stream


def _split_recorded_views(log, combined):
    """Archive both real images from the pinned LIBERO-Agent recorder's frame."""
    ffmpeg, ffprobe = find_ffmpeg(), shutil.which('ffprobe')
    if not ffmpeg or not ffprobe:
        raise RuntimeError('缺少拆分录像所需的 FFmpeg 或 FFprobe。')
    source = _video_stream(ffprobe, combined)
    width, height = source['width'], source['height']
    frame_count, rate = int(source['nb_frames']), source['avg_frame_rate']
    # This revision renders equal-sized, square head and wrist images,
    # concatenated left to right before encoding at one frame per policy tick.
    if width != height * 2 or height < 32 or height > 2048 or height % 2 or rate != '20/1' or frame_count < 1:
        raise ValueError('隔离运行器返回的双视角录像格式与已验证布局不一致。')
    tracks = (('head', '场景视角', 0), ('wrist', '腕部视角', height))
    output_limit = min(_MAX_VIDEO_BYTES, combined.stat().st_size + 32 * 1024**2)
    if shutil.disk_usage(log.folder).free < len(tracks) * output_limit + 256 * 1024**2:
        raise OSError('磁盘空间不足，无法拆分双视角录像。')
    with TemporaryDirectory(dir=combined.parent, prefix='views-') as temp:
        outputs = [(camera, label, Path(temp) / f'{camera}.mp4') for camera, label, _ in tracks]
        args = [ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-filter_complex_threads', '1',
                '-protocol_whitelist', 'file', '-threads', '1', '-f', 'mov', '-i', str(combined)]
        filters = f'[0:v]split=2[a][b];[a]crop={height}:{height}:0:0[head];[b]crop={height}:{height}:{height}:0[wrist]'
        args += ['-filter_complex', filters]
        for camera, _, path in outputs:
            args += ['-map', f'[{camera}]', '-an', '-sn', '-dn', '-map_metadata', '-1',
                     '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '22',
                     '-threads', '1', '-pix_fmt', 'yuv420p', '-movflags', '+faststart',
                     '-fs', str(output_limit), str(path)]
        subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=90, check=True)
        for _, _, path in outputs:
            stream = _video_stream(ffprobe, path)
            if stream != {**source, 'width': height} or not 0 < path.stat().st_size <= output_limit:
                raise ValueError('视角拆分后的帧数、帧率或分辨率与原始录像不一致。')
        views = []
        for camera, label, path in outputs:
            destination = combined.with_name(f'video-{camera}.mp4')
            os.link(path, destination)
            views.append({'camera_id': camera, 'label': label, 'status': 'saved', 'capture_mode': 'native',
                'primary': camera == 'head', 'path': destination.relative_to(log.folder).as_posix(),
                'fps': 20., 'frame_count': frame_count, 'width': height, 'height': height,
                'start_sim_time': 0., 'end_sim_time': (frame_count-1)/20., 'dropped_intervals': 0})
        log.artifacts['video_views'] = views


def _archive_video(log, evidence, requested):
    source = evidence / 'continuous_video.mp4'
    if not requested or not source.is_file():
        return
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as existing:
        info = os.fstat(existing.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= _MAX_VIDEO_BYTES:
            return
        if shutil.disk_usage(log.folder).free < info.st_size + 256 * 1024 ** 2:
            return
        target = log.folder / 'libero-agent' / 'continuous_video.mp4'
        target.parent.mkdir(exist_ok=True)
        with target.open('xb') as output:
            shutil.copyfileobj(existing, output)
    relative = target.relative_to(log.folder).as_posix()
    log.artifacts['native_videos'] = [{'name': target.name, 'camera': 'combined', 'path': relative,
        'url': f'/api/runs/{log.id}/artifact/{relative}'}]
    try:
        _split_recorded_views(log, target)
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError):
        log.write('video_views_failed', {'message': '独立视角生成失败，已保留原始双视角录像。'})


def _read_session_usage(evidence):
    path = evidence / 'qwen_code_stdout.jsonl'
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode):
            return None
        file.seek(max(0, info.st_size - _MAX_CONTROL_JSON))
        for line in reversed(file.read(_MAX_CONTROL_JSON).splitlines()):
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict) or event.get('type') != 'result':
                continue
            usage = event.get('usage')
            if not isinstance(usage, dict):
                return None
            fields = ('input_tokens', 'output_tokens', 'total_tokens', 'cache_read_input_tokens')
            counts = {key: usage[key] for key in fields if type(usage.get(key)) is int and usage[key] >= 0}
            if 'input_tokens' in counts or 'output_tokens' in counts:
                return counts
            return None
    return None


class LiberoAgentExecutor:
    """One LabJobs attempt, using a sandbox runner whose probe was verified."""

    def __init__(self, credentials, cancelled=lambda: False):
        self.credentials = credentials
        self.cancelled = cancelled
        self.controller = self  # LabJobs calls controller.stop on cooperative cancellation.
        self._process = None
        self._stop_requested = asyncio.Event()
        self._stop_lock = asyncio.Lock()

    async def stop(self):
        self._stop_requested.set()
        async with self._stop_lock:
            process = self._process
            if process is None or process.returncode is not None:
                return
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(process.wait(), 22)
            except TimeoutError:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                await process.wait()

    async def close(self):
        await self.stop()

    async def run(self, plan, item, update):
        request = item['official_request']
        _validate_attempt(request)
        if self.cancelled() or self._stop_requested.is_set():
            raise InterruptedError('测评已停止。')
        runner, runtime_revision = await asyncio.to_thread(_verified_runtime)
        if (plan.get('runtime_identity') or {}).get('fingerprint') != digest(_runtime_identity(runtime_revision)):
            raise ValueError('LIBERO-Agent 的隔离运行时和冻结计划不一致，请重新生成。')
        method_id = item.get('method_id') or plan['spec']['method_id']
        selected = plan_methods(plan)[method_id]['recipe']
        config = agent_config(selected['agent'], self.credentials.get(method_id, {}))
        if (selected.get('mode') != 'agent' or config.harness != 'qwen_code' or config.harness_mode != 'autonomous'
                or config.router.enabled or config.autonomy_actor_enabled):
            raise ValueError('LIBERO-Agent #11 需要 Qwen Code 单模型自主方法。')
        validate_qwen_provider(config)
        if self.cancelled() or self._stop_requested.is_set():
            raise InterruptedError('测评已停止。')
        log = RunLog('benchmark', {'task': item['task_id'], 'model': config.model, 'provider': config.provider,
                     'harness': 'qwen_code', 'protocol': PROFILE, 'source_commit': SOURCE_COMMIT,
                     'runtime_sha256': runtime_revision, 'external_telemetry': True},
                     secrets=[config.api_key.get_secret_value()])
        result = {'status': 'failed', 'success': None, 'evaluation_valid': False,
                  'error': 'LIBERO-Agent 隔离运行器未完成执行。'}
        usage = None
        started = time.monotonic()
        try:
            with runtime_temporary_directory('libero-agent-') as directory:
                root = Path(directory)
                run_id = 'tieract-' + log.id
                evidence = root / 'results' / run_id
                (root / 'results').mkdir()
                sockets = Path('/workspace/private/run/la')
                sockets.mkdir(mode=0o700, exist_ok=True)
                async with _broker(config, self._stop_requested, unix_path=sockets / (run_id + '.sock'), log=log) as (_, token):
                    log.secrets.append(token)
                    _private_input(root / 'broker-key', token)
                    # Only fixed, typed arguments reach the administrator's sandbox launcher.
                    specification = {'abi': RUNTIME_ABI, 'run_id': run_id, 'runtime_sha256': runtime_revision,
                                     'method': {'model': config.model, 'max_output_tokens': config.max_output_tokens,
                                                'request_timeout_s': config.timeout_s}, 'episode': request}
                    _private_input(root / 'request.json', json.dumps(specification, ensure_ascii=False))
                    if self.cancelled() or self._stop_requested.is_set():
                        raise InterruptedError('测评已停止。')
                    launch = asyncio.create_task(asyncio.create_subprocess_exec(str(runner), 'run', str(root),
                        cwd='/', env=_runtime_environment(), start_new_session=True,
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
                    try:
                        self._process = await asyncio.shield(launch)
                    except asyncio.CancelledError:
                        self._process = await launch
                        await self.stop()
                        raise
                    deadline_exceeded = False
                    try:
                        deadline = time.monotonic() + request['max_wall_time_s'] + 210
                        while self._process.returncode is None:
                            update('running', {'phase': 'libero_agent', 'run_id': log.id,
                                               'elapsed_s': time.monotonic() - started})
                            if self.cancelled():
                                break
                            if time.monotonic() >= deadline:
                                deadline_exceeded = True
                                break
                            try:
                                await asyncio.wait_for(self._process.wait(), .25)
                            except TimeoutError:
                                pass
                    finally:
                        # Stop the private PID domain before the episode files
                        # become unavailable or are archived by the parent.
                        await self.stop()
                if (evidence.is_dir() and evidence.resolve().is_relative_to(root.resolve())
                        and not evidence.is_symlink()):
                    try:
                        cancelled = self.cancelled()
                        result = _normalize_result(request, run_id, _read_object(evidence / 'run_manifest.json'),
                                                   _read_object(evidence / 'result.json'), _read_object(evidence / 'harness_manifest.json'),
                                                   cancelled=cancelled, returncode=self._process.returncode)
                        await asyncio.to_thread(_archive_video, log, evidence, request['record_video'])
                    except (OSError, ValueError):
                        pass
                    try:
                        usage = await asyncio.to_thread(_read_session_usage, evidence)
                    except OSError:
                        pass
                if self.cancelled():
                    result = {'status': 'cancelled', 'evaluation_valid': False, 'success': None, 'error': '测评已停止。'}
                elif deadline_exceeded and result.get('status') == 'failed':
                    result = {
                        'status': 'timed_out', 'success': False, 'evaluation_valid': False,
                        'limit_reached': 'max_wall_time', 'limit_s': request['max_wall_time_s'],
                        'error': '已达到 LIBERO-Agent 隔离运行墙钟时限。',
                    }
        except InterruptedError:
            result = {'status': 'cancelled', 'evaluation_valid': False, 'success': None, 'error': '测评已停止。'}
        finally:
            await self.stop()
            if usage:
                log.write('harness_event', {'type': 'model_output', 'usage_scope': 'harness_session', 'usage': usage})
            if not log._call_costs:
                log._call_costs.append(UNREPORTED_COST.copy())
            log.write('benchmark_result', result)
            log.finish({'status': result['status'], 'message': result.get('error'),
                        'metrics': {'success': result.get('success')}})
        final_cost = {}
        try:
            saved_summary = json.loads((log.folder / 'summary.json').read_text(encoding='utf-8'))
            if isinstance(saved_summary.get('cost'), dict):
                final_cost = saved_summary['cost']
        except (OSError, ValueError):
            pass
        return {**result, 'run_id': log.id, 'usage': usage, 'cost': final_cost, 'protocol_identity': digest(request)}
