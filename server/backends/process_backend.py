"""Synchronous, isolated simulation bridge owned by the physics worker thread."""
from __future__ import annotations

import base64
from collections import deque
from concurrent.futures import Future, TimeoutError as FutureTimeout
from contextlib import contextmanager
from contextvars import ContextVar
import io
import json
import os
from pathlib import Path
import re
from queue import Empty, Full, Queue
import signal
import subprocess
from threading import Event, Lock, RLock, Thread
import time
from uuid import uuid4

import numpy as np
from PIL import Image


ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPT = Path(__file__).with_name('runtime.py')
from ..simulators import RUNTIMES, runtime_command
from ..loading import report as report_loading
from ..native_environment import native_environment
from ..resource_admission import guarded_command, ResourceAdmissionError, ResourceWaitCancelled
from ..loading import resource_admission as report_admission
from ..loading import resource_cancelled, commit_resource_launch, prepare_startup_retry
ENGINES = frozenset(RUNTIMES)
EXIT_GRACE_S = 1.
DIAGNOSTIC_LIMIT = 256 * 1024
_CANCEL_EVENT: ContextVar[Event | None] = ContextVar('process_backend_cancel_event', default=None)
_ACTIVE_BACKENDS: ContextVar[tuple[Lock, set] | None] = ContextVar('process_backend_active', default=None)


@contextmanager
def bind_process_lifecycle(cancel_event=None, active_backends=None):
    """Bind a worker shutdown event and active backend registry to this thread."""
    cancel_token = _CANCEL_EVENT.set(cancel_event)
    active_token = _ACTIVE_BACKENDS.set(active_backends)
    try:
        yield
    finally:
        _ACTIVE_BACKENDS.reset(active_token)
        _CANCEL_EVENT.reset(cancel_token)


class BackendProcessError(RuntimeError):
    """The child cannot safely accept more physical commands."""


def _decode_image(value, image_format, *, decode_rgb=True):
    try:
        raw = base64.b64decode(value, validate=True)
        with Image.open(io.BytesIO(raw)) as image:
            if image.format != image_format:
                raise ValueError(f'Expected {image_format}, received {image.format}')
            image.load()
            # The browser preview consumes the original JPEG bytes. Only video
            # samples need an owned RGB array; avoid allocating one to discard it.
            rgb = np.array(image if image.mode == 'RGB' else image.convert('RGB'), copy=True) if decode_rgb else None
        return raw, rgb
    except MemoryError as exc:
        raise BackendProcessError(f'解析仿真子进程的 {image_format} 图像时内存不足（MemoryError）。'
                                  '请关闭其他仿真进程或降低相机分辨率，再重新加载环境。') from exc
    except Exception as exc:
        raise BackendProcessError(f'仿真子进程返回无效的 {image_format} 图像：{exc}') from exc


class ProcessBackend:
    """A real engine in its own Python environment; no shell or arbitrary command.

    Only the owning worker calls this object. The child advances a batch locally.
    During recording callbacks, trajectory_frame/render_rgb expose the recorded
    sample rather than the final state of the batch.
    """
    def __init__(self, engine_id='genesis', generation_base=0, python_path=None,
                 *, startup_timeout_s=600., command_timeout_s=60., initial_selection=None,
                 cancel_event=None):
        if engine_id not in ENGINES:
            raise ValueError(f'不支持的隔离仿真引擎：{engine_id}')
        if isinstance(generation_base, bool) or not isinstance(generation_base, int) or generation_base < 0:
            raise ValueError('generation_base 必须为非负整数。')
        report_loading('dependencies')
        command = runtime_command(engine_id, generation_base, python_path, RUNTIME_SCRIPT)
        if initial_selection is not None:
            from .runtime import validate_initial_selection
            selection = validate_initial_selection(engine_id, initial_selection)
            command += ['--initial-selection', json.dumps(selection, ensure_ascii=False, allow_nan=False)]
        self.engine_id = engine_id
        self.command_timeout_s = command_timeout_s
        self.startup_timeout_s = startup_timeout_s
        self._cancel_event = cancel_event if cancel_event is not None else _CANCEL_EVENT.get()
        self._active_registry = _ACTIVE_BACKENDS.get()
        self._abort_lock = Lock()
        self._started_new_session = False
        self._close_requested = False
        self._rpc_lock = RLock()
        self._startup_recoveries = []
        remaining = startup_timeout_s
        for attempt in range(2):
            self._launch_budget_s = remaining
            try:
                self._start(command)
                return
            except BackendProcessError as exc:
                # A fresh renderer is safe only before the first ready packet,
                # before any user RPC, and after the exact owned PID is reaped.
                # Never repeat actions, resets, arbitrary crashes or admission.
                remaining = self._startup_deadline - time.monotonic()
                retry = (attempt == 0 and engine_id == 'robodojo'
                         and getattr(exc, 'startup_rtx_crash', False)
                         and self.process.poll() is not None and remaining > 1
                         and not resource_cancelled()
                         and not self._close_requested
                         and not (self._cancel_event is not None and self._cancel_event.is_set()))
                if not retry or not prepare_startup_retry():
                    raise
                self._startup_recoveries.append({
                    'reason': 'rtx_startup_crash', 'exit_code': exc.exit_code,
                    'diagnostic_file': exc.diagnostic_file})

    def _is_cancelled(self):
        return bool(
            self._closing.is_set()
            or getattr(self, '_close_requested', False)
            or (self._cancel_event is not None and self._cancel_event.is_set())
        )

    def _register_active(self):
        if self._active_registry is not None:
            lock, registry = self._active_registry
            with lock:
                registry.add(self)

    def _unregister_active(self):
        if self._active_registry is not None:
            lock, registry = self._active_registry
            with lock:
                registry.discard(self)

    def _start(self, command):
        engine_id = self.engine_id
        self._state = {}
        self._preview = None
        self._sample = None
        self._closed = False
        self._failure = None
        self._sequence = 0
        self._responses = Queue()
        self._writes = Queue(maxsize=1)
        self._closing = Event()
        self._stderr = deque(maxlen=DIAGNOSTIC_LIMIT // 1024)
        self._stderr_lock = Lock()
        self._startup_deadline = time.monotonic() + self._launch_budget_s
        self._initial_frame_pending = True
        self._started_new_session = False
        if self._is_cancelled():
            raise BackendProcessError(f'{self.engine_id} 仿真会话已关闭，候选进程未启动。')
        environment = native_environment(engine_id, {**os.environ, 'PYTHONUNBUFFERED': '1', 'PYTHONIOENCODING': 'utf-8'})
        original_command = command
        command = guarded_command(command, engine=engine_id, kind='native', protocol=True)
        self._admission_pending = command != original_command
        wrapper_args = command[:command.index('--')] if '--' in command else command
        if self._admission_pending and '--parent-ack' not in wrapper_args:
            raise ResourceAdmissionError('原生启动保护缺少父进程确认协议，请成组更新运行文件；候选进程未启动。')
        if not self._admission_pending:
            report_admission({'status': 'granted'})
            report_loading('runtime')
        new_session = os.name == 'posix'
        self.process = subprocess.Popen(
            command, cwd=ROOT, env=environment,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=new_session,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self._started_new_session = new_session
        self._register_active()
        self._output_thread = Thread(target=self._read_stdout, name=f'{engine_id}-protocol', daemon=True)
        self._error_thread = Thread(target=self._read_stderr, name=f'{engine_id}-diagnostics', daemon=True)
        self._input_thread = Thread(target=self._write_stdin, name=f'{engine_id}-input', daemon=True)
        self._output_thread.start()
        self._error_thread.start()
        self._input_thread.start()
        try:
            if not self._admission_pending: report_loading('scene')
            self._receive(0, self._launch_budget_s)
            if self._state.get('ready') is not True:
                raise BackendProcessError(self._state.get('error') or '仿真子进程初始化后未就绪。')
        except Exception:
            self._abort()
            raise

    def _read_stdout(self):
        try:
            for line in self.process.stdout:
                self._responses.put(('line', line))
        except (OSError, ValueError) as exc:
            self._responses.put(('error', str(exc)))
        finally:
            self._responses.put(('eof', None))

    def _write_stdin(self):
        while not self._closing.is_set():
            packet = self._writes.get()
            if packet is None or self._closing.is_set():
                return
            raw, completed = packet
            try:
                remaining = memoryview(raw)
                while remaining:
                    count = self.process.stdin.write(remaining)
                    if not count:
                        raise BrokenPipeError('仿真输入管道已关闭。')
                    remaining = remaining[count:]
                self.process.stdin.flush()
            except (BrokenPipeError, OSError, ValueError) as exc:
                completed.set_exception(exc)
            else:
                completed.set_result(None)

    def _read_stderr(self):
        try:
            while chunk := self.process.stderr.read1(1024):
                with self._stderr_lock:
                    self._stderr.append(chunk.decode('utf-8', errors='replace'))
        except (OSError, ValueError):
            pass

    def _diagnostics(self, limit=12000):
        with self._stderr_lock:
            detail = ''.join(self._stderr).strip()
        if len(detail) > limit:
            # Keep the first fatal frame as well as the exit tail.
            fatal = detail.find('[Fatal]')
            head = detail[fatal:fatal+min(3000, limit//2)] if fatal >= 0 else ''
            detail = (head + '\n…\n' + detail[-(limit-len(head)-3):]) if head else detail[-limit:]
        return f'\n{detail}' if detail else ''

    def _save_diagnostics(self, message, exit_code):
        from ..data_paths import data_path
        try:
            folder = data_path('.runtime', 'native-diagnostics')
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            name = f'{self.engine_id}-{time.time_ns()}-{uuid4().hex[:8]}.json'
            path = folder / name
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump({'engine': self.engine_id, 'pid': self.process.pid,
                    'exit_code': exit_code, 'phase': 'startup' if self._sequence == 0 else 'command',
                    'message': message, 'stderr': self._diagnostics(DIAGNOSTIC_LIMIT),
                    'previous_startup_failures': self._startup_recoveries}, stream, ensure_ascii=False)
            # Workspace-local bounded evidence; do not accumulate crash dumps.
            records = sorted(folder.glob(f'{self.engine_id}-*.json'), key=lambda p: p.name)
            for old in records[:-16]:
                if not old.is_symlink(): old.unlink(missing_ok=True)
            return str(path.relative_to(data_path()))
        except (OSError, ValueError):
            return None

    def _abort(self):
        with self._abort_lock:
            self._closing.set()
            try:
                self._writes.put_nowait(None)
            except Full:
                pass
            process = getattr(self, 'process', None)
            if process is not None and not self._closed:
                killed_group = False
                if self._started_new_session and os.name == 'posix' and process.pid and process.pid > 0:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                        killed_group = True
                    except ProcessLookupError:
                        killed_group = True
                    except (PermissionError, OSError):
                        killed_group = False
                if not killed_group and process.poll() is None:
                    try:
                        process.kill()
                    except OSError:
                        pass
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            # Killing the child releases a blocked pipe write before its buffered
            # stream is closed. One owned writer serves all requests and exits here.
            for attr in ('_input_thread', '_output_thread', '_error_thread'):
                thread = getattr(self, attr, None)
                if thread is not None and thread.is_alive():
                    thread.join(timeout=1)
            if process is not None:
                for stream in (process.stdin, process.stdout, process.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except (OSError, ValueError):
                            pass
            self._closed = True
            self._unregister_active()

    def _broken(self, message, cause=None, *, cancelled=False):
        self._failure = message
        self._abort()
        error_type = ResourceWaitCancelled if cancelled else ResourceAdmissionError if self._admission_pending else BackendProcessError
        error = error_type(message + self._diagnostics())
        error.exit_code = self.process.poll()
        error.diagnostic_file = self._save_diagnostics(message, error.exit_code)
        detail = self._diagnostics(DIAGNOSTIC_LIMIT)
        error.startup_rtx_crash = (
            error_type is BackendProcessError and self._sequence == 0
            and not self._state.get('ready') and error.exit_code in (-11, 139)
            and '[Fatal]' in detail and any(marker in detail for marker in (
                'librtx.scenedb.plugin.so', 'libcarb.scenerenderer-rtx.plugin.so',
                'libomni.hydra.rtx.plugin.so')))
        if cause is not None:
            raise error from cause
        raise error

    def _receive(self, request_id, timeout, *, timeout_budget=None, closing=False):
        deadline = time.monotonic() + timeout
        admission_deadline = time.monotonic()+30
        # The wrapper emits admission heartbeats before importing the SDK. Only
        # initialization accepts them; command deadlines remain unchanged.
        while True:
            if not closing and self._is_cancelled():
                self._broken(f'{self.engine_id} 仿真会话已关闭，子进程已终止。')
            admission = request_id == 0 and self._admission_pending
            if admission and resource_cancelled():
                self._broken('重型资源申请已取消，原场景保留。',cancelled=True)
            remaining = max(0., deadline - time.monotonic())
            if admission:
                wait_s = .25
            elif not closing and self._cancel_event is not None:
                wait_s = min(.25, remaining)
            else:
                wait_s = remaining
            try:
                kind, value = self._responses.get(timeout=wait_s)
            except Empty as exc:
                if not closing and self._is_cancelled():
                    self._broken(f'{self.engine_id} 仿真会话已关闭，子进程已终止。')
                if admission and time.monotonic() < admission_deadline: continue
                if not admission and not closing and self._cancel_event is not None and time.monotonic() < deadline:
                    continue
                self._broken(f'{self.engine_id} 仿真操作超过 {timeout if timeout_budget is None else timeout_budget:g} 秒，子进程已终止；物理命令不会自动重试。', exc)
            if kind == 'line' and request_id == 0 and self._admission_pending:
                try: packet = json.loads(value)
                except (ValueError,UnicodeError): packet = None
                if isinstance(packet,dict) and set(packet)=={'resource_admission'}:
                    admission = packet['resource_admission']
                    if not isinstance(admission,dict) or admission.get('status') not in ('waiting','granted'):
                        self._broken('资源调度返回无效状态。')
                    admission_deadline = time.monotonic()+30
                    if admission['status']=='granted':
                        launch_id = admission.get('launch_id')
                        if (admission.get('ack_required') is not True or not isinstance(launch_id,str)
                                or not re.fullmatch('[0-9a-f]{32}', launch_id)):
                            self._broken('原生包装器缺少有效的父进程启动确认协议，未授权启动。')
                        # Shares one lock with cancel-wait. A cancellation that
                        # wins here gets no ACK; a committed launch makes later
                        # cancel requests conflict before SDK execution begins.
                        if not commit_resource_launch():
                            self._broken('重型资源申请已取消，原场景保留。',cancelled=resource_cancelled())
                        ack = json.dumps({'resource_launch_ack':launch_id}).encode()+b'\n'
                        sent = Future()
                        ack_deadline = time.monotonic()+10
                        try:
                            self._writes.put((ack,sent),timeout=max(0.,ack_deadline-time.monotonic()))
                            sent.result(timeout=max(0.,ack_deadline-time.monotonic()))
                        except (Full,FutureTimeout,BrokenPipeError,OSError,ValueError) as exc:
                            self._broken('父进程无法确认原生启动，候选进程已终止。',exc)
                        self._admission_pending = False
                        self._startup_deadline = deadline = time.monotonic()+self._launch_budget_s
                        report_loading('runtime')
                        report_loading('scene')
                    else:
                        report_admission(admission)
                    continue
            break
        if kind != 'line':
            # stdout EOF can precede waitpid and crash reporter shutdown. Allow
            # a bounded natural exit so we do not report None or replace 139
            # with the SIGKILL used by cleanup. A hung child is still terminated.
            try: exit_code = self.process.wait(timeout=EXIT_GRACE_S)
            except subprocess.TimeoutExpired: exit_code = None
            self._error_thread.join(timeout=.25)
            if closing and kind == 'eof' and exit_code == 0:
                # Kit fast shutdown may exit from simulation.close() before
                # the explicit close command's acknowledgement can be sent.
                return {'id': request_id, 'ok': True, 'result': None, 'state': {'ready': False}}
            code = str(exit_code) if exit_code is not None else '未返回，已终止无响应进程'
            self._broken(f'{self.engine_id} 仿真子进程中断（退出码 {code}）：{value or "协议输出已关闭"}')
        try:
            response = json.loads(value)
            if not isinstance(response, dict) or response.get('id') != request_id or type(response.get('ok')) is not bool:
                raise ValueError('响应编号或状态字段不符合协议')
        except (ValueError, UnicodeError) as exc:
            self._broken(f'{self.engine_id} 仿真子进程返回无效 JSON 协议：{exc}', exc)
        if isinstance(response.get('state'), dict):
            self._state = response['state']
        if not response['ok']:
            error = response.get('error') or {}
            message = f'{error.get("type", "RuntimeError")}: {error.get("message", "仿真操作失败")}'
            if error.get('type') == 'ValueError':
                raise ValueError(message)
            self._broken(f'{self.engine_id} {message}')
        if not isinstance(response.get('state'), dict):
            self._broken(f'{self.engine_id} 仿真子进程响应缺少状态。')
        return response

    def _request(self, operation, payload=None, *, timeout=None, mutation=False):
        with self._rpc_lock:
            if self._closed or self._failure:
                raise BackendProcessError(self._failure or '仿真子进程已关闭。')
            budget = self.command_timeout_s if timeout is None else timeout
            deadline = time.monotonic() + budget
            self._sequence += 1
            # Serialize before writing: invalid input must not corrupt the stream.
            line = json.dumps({'id': self._sequence, 'op': operation, 'payload': payload or {}},
                              ensure_ascii=False, allow_nan=False).encode('utf-8') + b'\n'
            sent = Future()
            closing = operation == 'close'
            try:
                while True:
                    if not closing and self._is_cancelled():
                        self._broken(f'{self.engine_id} 仿真会话已关闭，子进程已终止。')
                    remaining = max(0., deadline - time.monotonic())
                    slice_s = min(.25, remaining) if (not closing and self._cancel_event is not None) else remaining
                    try:
                        self._writes.put((line, sent), timeout=slice_s)
                        break
                    except Full:
                        if not closing and self._cancel_event is not None and time.monotonic() < deadline:
                            continue
                        raise
                while True:
                    if not closing and self._is_cancelled():
                        self._broken(f'{self.engine_id} 仿真会话已关闭，子进程已终止。')
                    remaining = max(0., deadline - time.monotonic())
                    slice_s = min(.25, remaining) if (not closing and self._cancel_event is not None) else remaining
                    try:
                        sent.result(timeout=slice_s)
                        break
                    except FutureTimeout:
                        if not closing and self._cancel_event is not None and time.monotonic() < deadline:
                            continue
                        raise
            except (Full, FutureTimeout) as exc:
                self._broken(f'{self.engine_id} 仿真操作超过 {budget:g} 秒（发送命令），子进程已终止；物理命令不会自动重试。', exc)
            except (BrokenPipeError, OSError, ValueError) as exc:
                self._broken(f'{self.engine_id} 仿真子进程无法接收命令：{exc}', exc)
            if mutation:
                self._preview = None
            return self._receive(self._sequence, max(0., deadline-time.monotonic()),
                                 timeout_budget=budget, closing=closing)

    @property
    def paused(self): return self._state['paused']

    @property
    def speed(self): return self._state['speed']

    @property
    def render_suspended(self): return self._state.get('render_suspended', False)

    @property
    def timestep(self): return float(self._state['timestep'])

    @property
    def model_id(self): return self._state['model']

    @property
    def generation(self): return self._state['generation']

    def state(self):
        state = self._state.copy()
        if self._startup_recoveries:
            state['startup_recovery'] = {'count': len(self._startup_recoveries),
                'failures': [dict(item) for item in self._startup_recoveries], 'recovered': not self._failure}
        if self._closed or self._failure:
            state.update(ready=False, error=self._failure or f'{self.engine_id} 仿真子进程已关闭。')
        elif self.process.poll() is not None:
            state.update(ready=False, error=f'{self.engine_id} 仿真子进程已退出（退出码 {self.process.returncode}）。'+self._diagnostics())
        return state

    def command(self, payload):
        # This Kit profile cannot safely rebuild scenes inside a live process.
        # The owning Worker creates and validates a fresh child transactionally.
        if (self.engine_id in ('robodojo', 'omnigibson')
                and self._state.get('backend', {}).get('profile') == 'isaacsim62-research'
                and payload.get('action') in ('load', 'scene', 'reset')):
            raise ValueError(f'{self.engine_id} 6.2 初始化变更必须由工作台创建新的原生进程。')
        initialization = self.engine_id == 'omnigibson' and payload.get('action') in ('load', 'scene', 'reset')
        return self._request('command', payload, mutation=True,
                             timeout=self.startup_timeout_s if initialization else None).get('result')

    def step(self):
        return self._request('step', mutation=True).get('result')

    def render(self):
        if self._preview is None:
            # The first real frame is part of initialization, sharing its
            # existing deadline rather than falling back to the action budget.
            budget = max(0., self._startup_deadline-time.monotonic()) if self._initial_frame_pending else None
            result = self._request('render', timeout=budget)['result']
            self._preview, _ = _decode_image(result['jpeg_base64'], 'JPEG', decode_rgb=False)
            self._initial_frame_pending = False
        return self._preview

    def render_rgb(self):
        if self._sample is not None:
            if self._sample.get('rgb_error'):
                raise RuntimeError(self._sample['rgb_error'])
            if 'rgb' not in self._sample:
                raise RuntimeError('该轨迹样本没有视频帧；请使用视频采样配置推进仿真。')
            return self._sample['rgb']
        result = self._request('render_rgb')['result']
        return _decode_image(result['png_base64'], 'PNG')[1]

    @property
    def video_camera_names(self):
        return self._state.get('video_camera_names', ())

    @staticmethod
    def _decode_video_views(packet):
        views = {name: RuntimeError(error) for name, error in packet.get('video_errors', {}).items()}
        for name, encoded in packet.get('video_jpeg', {}).items():
            try:
                views[name] = _decode_image(encoded, 'JPEG')[1]
            except BackendProcessError as exc:
                views[name] = exc
        return views

    def render_video_views(self):
        if self._sample is not None:
            return self._sample.get('video_views', {})
        result = self._request('render_video_views')['result']
        return self._decode_video_views(result)

    def checkpoint(self):
        return self._request('checkpoint')['result']

    def trajectory_frame(self):
        if self._sample is not None:
            return self._sample['trajectory'].copy()
        return self._request('trajectory_frame')['result']

    def replay_frame(self, frame):
        return self._request('replay_frame', frame, mutation=True).get('result')

    def _consume_samples(self, samples, on_step):
        try:
            for sample in samples:
                self._sample = {'trajectory': sample['trajectory']}
                if sample.get('png_base64') is not None:
                    self._sample['rgb'] = _decode_image(sample['png_base64'], 'PNG')[1]
                if sample.get('rgb_error'):
                    self._sample['rgb_error'] = sample['rgb_error']
                if 'video_jpeg' in sample:
                    self._sample['video_views'] = self._decode_video_views(sample)
                if on_step is not None:
                    on_step()
        finally:
            self._sample = None

    def advance(self, steps, on_step=None, recording=None):
        response = self._request('advance', {'steps': steps, 'recording': recording}, mutation=True)
        self._consume_samples(response.get('samples', []), on_step)
        return response['result']['advanced']

    def verify_task(self, generation, on_step=None, recording=None):
        response = self._request('verify_task', {'generation': generation, 'recording': recording}, mutation=True)
        self._consume_samples(response.get('samples', []), on_step)
        return response['result']

    def close(self):
        self._close_requested = True
        if self._closed:
            return
        last_state = self._state.copy()
        try:
            self._request('close', timeout=5.)
        except (BackendProcessError, ValueError):
            pass
        finally:
            self._state = {**last_state, **self._state}
            self._abort()
