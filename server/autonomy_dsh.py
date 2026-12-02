"""One official dsh session with the workbench's authenticated robot MCP tools.

The SDK owns the planning/tool loop. The workbench owns tool execution, budgets,
termination, and task verification. No coding tools or personal dsh config load.
"""
from __future__ import annotations

import asyncio
import json
import signal
import subprocess
import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from .dsh_harness import dsh_command, _route, _profile_patch, _environment, _usage
from .runtime_temporary import runtime_temporary_directory, use_temporary_directory


def _patch_text(route, mcp_url, timeout_s):
    parsed = urlsplit(mcp_url)
    if (parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', '::1', 'localhost')
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError('自主 dsh 的机器人 MCP 地址必须是工作台提供的本机 HTTP 地址。')
    marker = 'MCP_AUTH_' + uuid4().hex
    rows = _profile_patch(route)
    rows.append({'id': 'mcp-resources', 'disabled': True})
    rows.append({'insert': [{
        # connection is an official app-boot required row ID. A failed MCP
        # activation must abort startup, not silently run with zero robot tools.
        'id': 'connection', 'name': '@deepseek-ai/dsh-mcp-client',
        'config': {'serverName': 'robot', 'transport': 'streamable-http',
                   'url': mcp_url, 'headers': {'Authorization': marker},
                   'toolCallTimeoutMs': int(timeout_s * 1000),
                   'failOnStartupError': True, 'reconnect': {'enabled': False}}
    }]})
    # JSON flow collections are valid YAML. Only this program-owned scalar is
    # an official !!js expression; secrets stay in the child environment.
    return json.dumps(rows, ensure_ascii=False).replace(
        json.dumps(marker), '!!js process.env.EMBODIWORKS_MCP_AUTHORIZATION')


class _SessionEvents:
    def __init__(self, session_id, provider, configured_model, on_event):
        self.session_id = session_id
        self.provider = provider
        self.configured_model = configured_model
        self.on_event = on_event
        self.seen = set()
        self.steps = {}
        self.content = None
        self.usage = None
        self.messages = 0
        self.finish = None

    def notification(self, message):
        params = message.get('params') or {}
        if message.get('method') != 'session.event' or params.get('sessionId') != self.session_id:
            return
        event = params.get('event') or {}
        seq = event.get('seq')
        if seq is not None:
            if seq in self.seen: return
            self.seen.add(seq)
        data = event.get('data') or {}
        kind = event.get('type')
        step = (data.get('turn'), data.get('step'))
        call_id = f'dsh:{self.session_id}:{step[0]}:{step[1]}'
        common = {'step': data.get('step'), 'turn': data.get('turn'),
                  'time_ms': event.get('time'), 'source': 'dsh'}
        if kind == 'step/start':
            self.steps[step] = event.get('time')
            self.on_event({**common, 'type': 'model_start', 'call_id': call_id,
                           'started_at_ms': event.get('time')})
        elif kind == 'assistant/message':
            response = data.get('message') or {}
            blocks = response.get('content') or []
            self.content = ''.join(block['text'] for block in blocks
                                   if block.get('type') == 'text' and isinstance(block.get('text'), str)) or None
            reasoning = '\n'.join(block['text'] for block in blocks
                                  if block.get('type') == 'reasoning' and isinstance(block.get('text'), str)) or None
            usage = _usage(data.get('usage'), self.provider)
            if self.messages == 0:
                self.usage = usage
            elif self.usage is not None and usage is not None:
                self.usage = {key: self.usage[key] + usage[key]
                              for key in self.usage.keys() & usage.keys()} or None
            else:
                self.usage = None
            self.messages += 1
            started, ended = self.steps.pop(step, None), event.get('time')
            elapsed = max(0., (ended-started)/1000) if isinstance(started, (int, float)) and isinstance(ended, (int, float)) else None
            self.on_event({**common, 'type': 'model_output', 'call_id': call_id,
                           'model': (response.get('source') or {}).get('model') or self.configured_model,
                           'content': self.content, 'reasoning': reasoning,
                           'usage': usage, 'inference_s': elapsed,
                           'tool_calls': [block for block in blocks if block.get('type') == 'tool-call']})
        elif kind == 'tool/call':
            self.on_event({**common, 'type': 'tool_call', 'tool_call_id': data.get('callId'),
                           'name': data.get('name'), 'arguments': data.get('arguments')})
        elif kind == 'tool/result':
            response = data.get('message') or {}
            self.on_event({**common, 'type': 'tool_result', 'tool_call_id': response.get('toolCallId'),
                           'is_error': bool(response.get('isError')), 'result': response.get('content')})
        elif kind == 'turn/end':
            self.finish = data.get('reason')
            self.on_event({**common, 'type': 'session_end', 'status': (self.finish or {}).get('kind'),
                           'reason': self.finish})


async def run_dsh_session(config, prompt, mcp_url, mcp_token, on_event):
    """Run one continuous SDK task; caller owns overall timeout and cancellation.

    on_event is a synchronous callback for model_start/model_output, tool_call,
    tool_result and session_end. A completed session never asserts task success.
    """
    if not mcp_token:
        raise ValueError('自主 dsh 需要当前实验的机器人 MCP 鉴权令牌。')
    route, effort, key = _route(config, True)
    patch_text = _patch_text(route, mcp_url, config.autonomy_timeout_s)
    provider = ('deepseek' if config.provider == 'compatible' and
                urlsplit(config.base_url).hostname == 'api.deepseek.com' else config.provider)
    events = _SessionEvents('robot-' + uuid4().hex, provider, config.model, on_event)
    diagnostics = bytearray()
    with runtime_temporary_directory('robot-dsh-session-') as folder:
        directory = Path(folder)
        workspace = directory / 'workspace'
        workspace.mkdir()
        patch = directory / 'robot.patch.yml'
        patch.write_text(patch_text, encoding='utf-8')
        env = _environment(directory, key, prompt)
        use_temporary_directory(env, folder)
        env['EMBODIWORKS_MCP_AUTHORIZATION'] = 'Bearer ' + mcp_token
        process = await asyncio.create_subprocess_exec(*dsh_command(), '--profile', 'sdk-minimal', '--patch', str(patch),
            cwd=str(workspace), env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            limit=16 * 1024 * 1024, creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
            start_new_session=os.name != 'nt')

        async def read_stderr():
            while chunk := await process.stderr.read(8192):
                diagnostics.extend(chunk)
                if len(diagnostics) > 16000: del diagnostics[:-16000]

        errors = asyncio.create_task(read_stderr())
        request_id = 0

        async def request(method, params=None):
            nonlocal request_id
            request_id += 1
            ident = request_id
            message = {'jsonrpc': '2.0', 'id': ident, 'method': method}
            if params is not None: message['params'] = params
            process.stdin.write((json.dumps(message, ensure_ascii=False) + '\n').encode('utf-8'))
            await process.stdin.drain()
            while True:
                line = await process.stdout.readline()
                if not line:
                    raise RuntimeError('dsh 自主会话连接提前关闭；请检查机器人 MCP 与模型服务。')
                try: message = json.loads(line)
                except (UnicodeDecodeError, json.JSONDecodeError): continue
                if not isinstance(message, dict): continue
                if message.get('method') and 'id' in message:
                    # Robot actions use the explicit MCP server, never arbitrary
                    # interactive SDK approvals or host-shell capabilities.
                    denial = {'jsonrpc': '2.0', 'id': message['id'], 'error': {
                        'code': -32601, 'message': 'Only the authenticated robot MCP tools are available'}}
                    process.stdin.write((json.dumps(denial) + '\n').encode('utf-8'))
                    await process.stdin.drain()
                    continue
                events.notification(message)
                if message.get('id') == ident:
                    if message.get('error'):
                        raise RuntimeError('dsh SDK: ' + str(message['error'].get('message', message['error'])))
                    return message.get('result')

        failure = None
        try:
            initialization = {'cwd': str(workspace), 'provider': 'workbench',
                              'model': config.model, 'maxTokens': config.max_output_tokens}
            if effort is not None: initialization['reasoningEffort'] = effort
            handshake = await asyncio.wait_for(request('initialize', initialization), timeout=config.timeout_s)
            if not isinstance(handshake, dict) or (handshake.get('serverInfo') or {}).get('name') != 'deepseek-harness-sdk-runtime':
                raise RuntimeError('dsh 未返回官方 SDK 握手，请检查工作台固定的 dsh 版本。')
            await request('session/prompt', {'sessionId': events.session_id,
                'contentBlocks': [{'type': 'text', 'text': prompt}]})
            # Each HTTP model request already has config.timeout_s. A continuous
            # tool episode can exceed that; the caller enforces its task budget.
            await request('session/wait', {'sessionId': events.session_id})
            if not isinstance(events.finish, dict) or events.finish.get('kind') != 'completed':
                raise RuntimeError('dsh 自主会话未正常结束：' + str(events.finish or '缺少 turn/end 事件'))
        except BaseException as exc:
            failure = exc
        finally:
            if process.returncode is None:
                if failure is None:
                    try:
                        await asyncio.wait_for(request('shutdown'), timeout=3)
                        await asyncio.wait_for(process.wait(), timeout=3)
                    except asyncio.CancelledError as exc:
                        failure = exc
                    except Exception:
                        pass  # An already complete task is not undone by cleanup.
                if process.returncode is None:
                    if os.name != 'nt':
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except (ProcessLookupError, PermissionError, OSError):
                            process.kill()
                    else:
                        process.kill()
            await process.wait()
            await errors
        if isinstance(failure, asyncio.CancelledError): raise failure
        if failure is not None:
            detail = diagnostics.decode('utf-8', 'replace')[-3500:]
            message = str(failure) + (('\n' + detail) if detail else '')
            for secret in (key, mcp_token): message = message.replace(secret, '[REDACTED]')
            raise RuntimeError(message) from failure
    return {'content': events.content, 'usage': events.usage,
            'dsh_assistant_messages': events.messages, 'status': 'completed'}
