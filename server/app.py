"""Local MuJoCo service: native rendering, state and serialized controls."""
from __future__ import annotations

import asyncio
import base64
from collections import deque
import csv
import hashlib
import importlib.util
import io
import json
import math
import os
import tempfile
import zipfile
from itertools import islice
from concurrent.futures import Future
from contextlib import asynccontextmanager
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Lock, Thread
import time
import traceback
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.background import BackgroundTask

from .simulation import Simulation, MODELS, VENDOR, ROOT
from .simulators import catalog as simulator_catalog, supported_catalog, EVALUATORS, RUNTIMES
from .runtime_health import record as record_runtime_health
from .state_timing import StateRequestTimingMiddleware
from .loading import LoadingState, wait_for_loading
from .resource_admission import ResourceAdmissionError
from .agent import AgentController, AgentConfig, AgentStart, retain_agent_credentials
from .model_router import RouterConfig, public_router
from .actions import NativeAction
from .policy import PolicyController, PolicyConfig, PolicyStart, release_local_service
from .comparison import ComparisonController, ComparisonStart
from .scenes import SCENES, TASKS
from .runlog import list_runs, run_folder
from .video_views import render_video_views
from .analysis import analyze_run, analyze_run_robotics, analyze_experiments
from .rounds import timeline
from .training_data import export_transitions
from .experiment_costs import Expense, append_expense, void_expense
from .robodojo import RoboDojoController, EvaluationPlan, ResultImport, plan as benchmark_plan, import_result
from .lab_reference_discovery import ReferenceDiscovery
from .robodojo_plan_export import export_plan as export_benchmark_plan
from .behavior_benchmark import (BehaviorBenchmarkController, BehaviorBenchmarkSpec,
    ResultImport as BehaviorResultImport, plan as behavior_plan, import_result as import_behavior_result)
from .run_management import rename_run, delete_run, restore_run, batch_delete_runs, RunInUseError
from .model_capabilities import discover_model_capabilities
from .connection_probe import probe_agent_connection
from .pricing import catalog as price_catalog
from .repair import RepairController, RepairConfig, RepairStart, secret_values
from .recovery import RecoveryCoordinator
from .artifacts import MethodRecipe, register_method, list_methods, get_method, verify_method
from .composition import CompositionController, CompositionStart
from .research import (ResearchProtocol, ResearchExperiment, ResearchController, register_protocol,
                       list_protocols, experiment_summaries, read_registry, promote, rollback)


class Command(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    action: Literal['load', 'scene', 'reset', 'pause', 'step', 'control', 'home', 'demo', 'stop', 'instruction', 'environment_action', 'native_action', 'view', 'camera', 'speed', 'flags', 'gravity', 'drop', 'select_robot']
    model: str | None = Field(default=None, min_length=1, max_length=64)
    robot_id: str | None = Field(default=None, min_length=1, max_length=40)
    scene_id: str | None = None
    task_id: str | None = None
    seed: int | None = Field(default=None, ge=0, le=4294967295)
    value: float | bool | None = None
    index: int | None = Field(default=None, ge=0, le=63)
    text: str | None = Field(default=None, max_length=160)
    environment_action: str | None = Field(default=None, min_length=1, max_length=1000)
    native_action: NativeAction | None = None
    generation: int | None = Field(default=None, ge=0)
    view: str | None = Field(default=None, pattern=r'^[A-Za-z0-9_-]{1,64}$')
    dx: float = Field(default=0, ge=-180, le=180)
    dy: float = Field(default=0, ge=-180, le=180)
    zoom: float = Field(default=0, ge=-1, le=1)
    pan_dx: float = Field(default=0, ge=-2, le=2)
    pan_dy: float = Field(default=0, ge=-2, le=2)
    flags: dict[Literal['contacts', 'joints', 'collision'], bool] | None = None

    @model_validator(mode='after')
    def required_fields(self):
        if (self.action == 'load' and self.model is not None
                and not any(self.model in supported_catalog(engine)[0] for engine in EVALUATORS)):
            raise ValueError('未知机器人型号。')
        required = {'select_robot':['robot_id'], 'load': ['model'], 'scene': ['scene_id'], 'pause': ['value'], 'control': ['index', 'value'], 'instruction': ['text'], 'environment_action': ['environment_action','generation'],
                    'native_action': ['native_action', 'generation'], 'view': ['view'], 'speed': ['value'], 'flags': ['flags'], 'gravity': ['value']}
        for name in required.get(self.action, []):
            if getattr(self, name) is None:
                raise ValueError(f'{self.action} 缺少 {name}')
        if self.action in ('pause', 'gravity') and not isinstance(self.value, bool):
            raise ValueError('value 必须是布尔值')
        if self.action in ('control', 'speed') and isinstance(self.value, bool):
            raise ValueError('value 必须是数值')
        return self


class Worker:
    def __init__(self):
        self.queue = Queue()
        self.lock = Lock()
        self._viewer_lock = Lock()
        self._backends_lock = Lock()
        self._active_backends = set()
        self.ready, self.shutdown = Event(), Event()
        self.wake = Event()
        self._render_requested, self._render_done = Event(), Event()
        self.snapshot, self.jpeg, self.frame = {}, b'', 0
        self.stream_viewers = 0
        self._frame_stale = False
        self.initial_pause = None
        self.idle_pause_s = 0.0
        self.failure = None
        self.recorder = None
        self.record_frames = 0
        self.engine_id = 'mujoco'
        self.initial_engine_id = 'mujoco'
        self.initial_selection = None
        self.session_id = uuid4().hex
        self.switching = False
        self._active_switch_future = None
        self._restarting = False
        self.loading = LoadingState()
        self.load_requests = {}
        self.generation_base = 0
        self.thread = Thread(target=self.run, name='simulation', daemon=True)

    def add_stream_viewer(self):
        with self._viewer_lock:
            self.stream_viewers += 1
            first = self.stream_viewers == 1
        if first and self._frame_stale:
            self.wake.set()

    def remove_stream_viewer(self):
        with self._viewer_lock:
            self.stream_viewers = max(0, self.stream_viewers - 1)

    def active_stream_viewers(self):
        with self._viewer_lock:
            return self.stream_viewers

    async def refresh_frame(self, timeout=2.0):
        if not self._frame_stale or self.failure or not self.thread.is_alive():
            return
        self._render_done.clear()
        self._render_requested.set()
        self.wake.set()
        await asyncio.to_thread(self._render_done.wait, timeout)

    def has_active_switch(self):
        if not self.thread.is_alive():
            return False
        future = getattr(self, '_active_switch_future', None)
        if future is not None and not future.done():
            return True
        return bool(getattr(self, '_restarting', False) and not self.ready.is_set())

    def force_abort_backend(self):
        self.shutdown.set()
        self.wake.set()
        lock = getattr(self, '_backends_lock', None)
        backends = getattr(self, '_active_backends', None)
        if lock is None or backends is None:
            return
        with lock:
            active = list(backends)
        for backend in active:
            try:
                backend._abort()
            except Exception:
                traceback.print_exc()

    @staticmethod
    def create_backend(engine_id, generation_base, *, initial_selection=None):
        if engine_id == 'mujoco':
            kwargs = {}
            if isinstance(initial_selection, dict):
                for key in ('model_id', 'scene_id', 'task_id', 'seed'):
                    if key in initial_selection:
                        kwargs[key] = initial_selection[key]
            simulation = Simulation(**kwargs)
            simulation.generation += generation_base
            return simulation
        if engine_id in RUNTIMES:
            from .backends.process_backend import ProcessBackend
            extra = {'initial_selection': initial_selection} if initial_selection is not None else {}
            return ProcessBackend(engine_id=engine_id, generation_base=generation_base, **extra)
        raise ValueError('该仿真后端尚未完成适配。')

    @staticmethod
    def validate_backend(simulation, state, engine_id):
        discrete = engine_id in ('alfworld', 'alfworld_thor', 'ai2thor')
        return (state.get('ready') is True
                and (isinstance(state.get('environment'), dict) if discrete else bool(state.get('actuators')))
                and state.get('backend', {}).get('engine_id') == engine_id
                and math.isfinite(simulation.timestep) and simulation.timestep > 0)

    @staticmethod
    def requires_native_rebuild(engine_id, state, command):
        return (engine_id in ('robodojo', 'omnigibson')
                and state.get('backend', {}).get('profile') == 'isaacsim62-research'
                and command.get('action') in ('load', 'scene', 'reset'))

    @staticmethod
    def native_selection(engine_id, current, payload):
        scene = payload.get('scene_id', current['scene_id'])
        # BEHAVIOR activities and scene names are independent identifiers.
        if engine_id == 'omnigibson':
            if payload.get('task_id'):
                task = payload['task_id']
            elif scene == current['scene_id']:
                task = current['evaluation']['task_id']
            else:
                from server.backends.omnigibson_catalog import DEFAULT_TASK, catalog
                _, scenes, _ = catalog()
                task = (scenes.get(scene, {}).get('tasks') or [DEFAULT_TASK])[0]
        else:
            task = payload.get('task_id') or scene
        return {'model_id': payload.get('model', current['model']), 'scene_id': scene,
                'task_id': task,
                'seed': payload.get('seed', current['seed'])}

    def run(self):
        import contextlib
        import os as _os
        try:
            from server.backends.process_backend import bind_process_lifecycle
            lifecycle = bind_process_lifecycle(self.shutdown, (self._backends_lock, self._active_backends))
        except Exception:
            lifecycle = contextlib.nullcontext()
        simulation = None
        processed = []
        self.loading.bind()
        if not (self.loading.snapshot() or {}).get('status') == 'running':
            self.loading.begin('startup', {'engine_id': self.initial_engine_id})
        with lifecycle:
            try:
                self.loading.stage('scene')
                selection, self.initial_selection = self.initial_selection, None
                extra = {'initial_selection': selection} if selection is not None else {}
                simulation = self.create_backend(self.initial_engine_id, self.generation_base, **extra)
                self.engine_id = self.initial_engine_id
                if self.engine_id == 'mujoco' and hasattr(simulation, 'paused'):
                    pause_startup = self.initial_pause
                    if pause_startup is None:
                        env_pause = _os.environ.get('EMBODI_INITIAL_PAUSE', '').strip().lower()
                        pause_startup = env_pause in ('1', 'true', 'yes', 'on')
                    if pause_startup:
                        simulation.paused = True
                initial_state = simulation.state()
                if not self.validate_backend(simulation, initial_state, self.engine_id):
                    raise ValueError('仿真后端未能提供有效模型状态。')
                self.loading.stage('frame')
                self.jpeg = simulation.render()
                if not self.jpeg:
                    raise ValueError('仿真后端未能提供有效画面。')
                self.loading.stage('validation')
                record_runtime_health(self.engine_id, 'succeeded')
                self.frame += 1
                self._frame_stale = False
                initializing = True
                accumulator = 0.
                previous = time.perf_counter()
                last_activity = time.monotonic()
                fps_start, frame_count, fps = previous, 0, 0.
                while not self.shutdown.is_set():
                    start = time.perf_counter()
                    elapsed = min(start - previous, .1)
                    previous = start
                    self.wake.clear()
                    processed = []
                    for _ in range(40):
                        try:
                            payload, future = self.queue.get_nowait()
                        except Empty:
                            break
                        if not future.set_running_or_notify_cancel():
                            continue
                        try:
                            if payload['action'] in ('backend_select', 'load', 'scene', 'reset'):
                                # Keep the loading flag until the resulting snapshot
                                # and frame have actually been published below.
                                self.switching = True
                                initializing = True
                                self.loading.stage('scene')
                            rebuild = self.requires_native_rebuild(self.engine_id, simulation.state(), payload)
                            if payload['action'] == 'backend_select' or rebuild:
                                candidate = None
                                engine_id = self.engine_id if rebuild else payload['engine_id']
                                try:
                                    self.switching = True
                                    if self.recorder is not None: raise ValueError('请先结束正在录制的实验。')
                                    if engine_id == self.engine_id and not rebuild:
                                        result = {'backend': simulation.state()['backend'], 'session_id': self.session_id}
                                    else:
                                        next_base = max(self.generation_base + 1000000, simulation.generation + 1)
                                        extra = {}
                                        if rebuild:
                                            extra['initial_selection'] = self.native_selection(
                                                engine_id, simulation.state(), payload)
                                        candidate = self.create_backend(engine_id, next_base, **extra)
                                        self.loading.stage('frame')
                                        first_state, first_jpeg = candidate.state(), candidate.render()
                                        self.loading.stage('validation')
                                        if (not first_jpeg or not self.validate_backend(candidate, first_state, engine_id)
                                                or first_state.get('generation', -1) <= simulation.generation):
                                            raise ValueError('新后端未能提供有效模型与画面。')
                                        record_runtime_health(engine_id, 'succeeded')
                                        self.loading.stage('commit')
                                        old, simulation = simulation, candidate
                                        candidate = None
                                        self.engine_id, self.generation_base = engine_id, next_base
                                        self.session_id = uuid4().hex
                                        self.jpeg = first_jpeg
                                        self._frame_stale = False
                                        try: old.close()
                                        except Exception: traceback.print_exc()
                                        result = {'backend': first_state['backend'], 'session_id': self.session_id,
                                                  'native_process_rebuilt': rebuild}
                                        accumulator = elapsed = 0.
                                except Exception as exc:
                                    if not isinstance(exc, ResourceAdmissionError):
                                        record_runtime_health(engine_id, 'failed', error=f'{type(exc).__name__}: {exc}')
                                    cleanup = ''
                                    if candidate is not None:
                                        try: candidate.close()
                                        except Exception as cleanup_exc: cleanup = f'；候选资源清理失败：{cleanup_exc}'
                                    raise ValueError(f'切换失败，当前仿真保持不变：{exc}{cleanup}') from exc
                            elif payload['action'] == 'record_start':
                                if self.recorder is not None:
                                    raise ValueError('已有任务正在记录轨迹。')
                                self.recorder = payload['log']
                                self.recorder.configure_video_views(getattr(simulation, 'video_camera_names', ()))
                                self.record_frames = 0
                                existing = self.recorder.artifacts.get('checkpoints', {}).get('initial')
                                reference = existing['path'] if existing else self.recorder.save_checkpoint(simulation.checkpoint())
                                self.recorder.write('recording_started', {'initial_checkpoint': reference,
                                    'timestep': float(simulation.timestep), 'model': simulation.model_id,
                                    'backend': simulation.state().get('backend'), 'session_id': self.session_id})
                                self.record_frame(simulation)
                                result = {'initial_checkpoint': reference}
                            elif payload['action'] == 'record_stop':
                                recorder = self.recorder
                                try:
                                    if recorder is not None:
                                        recorder.flush_trajectory()
                                        if recorder.has_native_video_views():
                                            try:
                                                sim_time = simulation.trajectory_frame()['time']
                                                if names := recorder.video_views_due(sim_time, final=True):
                                                    frames = render_video_views(simulation, names)
                                                    recorder.capture_video_views(frames, sim_time, force=True)
                                            except Exception as exc:
                                                recorder.write('video_final_capture_failed', {'message': str(exc)[:1500]})
                                finally:
                                    try:
                                        if recorder is not None: recorder.finalize_video()
                                    finally:
                                        self.recorder = None
                                result = {'trajectory_frames': self.record_frames,
                                          'video': recorder.artifacts.get('video') if recorder else None}
                            elif payload['action'] == 'verify_task':
                                extra = {'recording': self.recorder.video_sampling() if self.recorder else None} if hasattr(simulation, 'advance') else {}
                                result = simulation.verify_task(payload['generation'],
                                    on_step=lambda: self.record_frame(simulation), **extra)
                            else:
                                result = simulation.command(payload)
                                if (payload['action'] in ('environment_action','instruction')
                                        and simulation.state().get('backend', {}).get('action_mode') in ('text','discrete')):
                                    self.record_frame(simulation)
                            processed.append((future, result))
                            if payload['action'] in ('reset', 'load', 'scene', 'restore', 'settle', 'pause', 'step', 'verify_task'):
                                accumulator = 0.
                                elapsed = 0.
                        except ValueError as exc:
                            if initializing:
                                with self.lock:
                                    self.snapshot = {**self.snapshot, **simulation.state(), 'session_id': self.session_id}
                                self.switching = False
                                self._restarting = False
                                initializing = False
                                self.loading.finish(exc)
                            future.set_exception(exc)
                        except Exception as exc:
                            # Publish the failed state before waking the command caller.
                            # Otherwise an immediate status read can still see ready=True.
                            self.failure = f'{type(exc).__name__}: {exc}'
                            with self.lock:
                                self.snapshot = {**self.snapshot, 'ready': False, 'error': self.failure}
                            self.switching = False
                            self._restarting = False
                            self.loading.finish(exc)
                            future.set_exception(exc)
                            raise
                    physics_advanced = False
                    if simulation.paused:
                        accumulator = 0.
                    else:
                        accumulator += elapsed * simulation.speed
                        if hasattr(simulation, 'advance'):
                            steps = int(accumulator / simulation.timestep)
                            if steps:
                                advanced = simulation.advance(steps, on_step=lambda: self.record_frame(simulation),
                                    recording=self.recorder.video_sampling() if self.recorder else None)
                                physics_advanced = advanced > 0
                                accumulator = max(0., accumulator - advanced * simulation.timestep)
                        else:
                            while accumulator >= simulation.timestep and not simulation.paused:
                                simulation.step()
                                self.record_frame(simulation)
                                physics_advanced = True
                                accumulator -= simulation.timestep
                    viewers = self.active_stream_viewers()
                    render_requested = self._render_requested.is_set()
                    if physics_advanced and (simulation.render_suspended or (viewers == 0 and self.recorder is None)):
                        self._frame_stale = True
                    # A paused or unviewed scene already has a valid frame. Skip
                    # rendering when no stream viewer or recorder consumes it, and
                    # render on-demand for commands, first stream viewer, or /api/frame.jpg.
                    has_consumer = viewers > 0 or self.recorder is not None or render_requested
                    redraw = (not self.jpeg
                              or (not simulation.render_suspended
                                  and (initializing or bool(processed)
                                       or (has_consumer and (physics_advanced or self._frame_stale or render_requested)))))
                    if initializing:
                        self.loading.stage('frame')
                    jpeg = simulation.render() if redraw else self.jpeg
                    if redraw:
                        frame_count += 1
                        self._frame_stale = False
                    if start - fps_start >= 1:
                        fps = frame_count / (start - fps_start)
                        frame_count, fps_start = 0, start
                    state = simulation.state()
                    if state.get('ready') is not True:
                        raise RuntimeError(state.get('error') or '仿真后端当前未就绪。')
                    now_mono = time.monotonic()
                    task_status = (state.get('task') or {}).get('status')
                    if processed or viewers > 0 or self.recorder is not None or task_status in ('running', 'settling'):
                        last_activity = now_mono
                    elif (self.idle_pause_s > 0 and not simulation.paused
                          and (now_mono - last_activity) >= self.idle_pause_s):
                        if hasattr(simulation, 'advance'):
                            simulation.command({'action': 'pause', 'value': True})
                        else:
                            simulation.paused = True
                        state = simulation.state()
                        accumulator = 0.
                    state.update({'fps': round(fps, 1), 'render_ms': round((time.perf_counter()-start)*1000, 1),
                                  'ready': True, 'session_id': self.session_id})
                    with self.lock:
                        self.snapshot, self.jpeg = state, jpeg
                        if redraw: self.frame += 1
                    if render_requested:
                        self._render_requested.clear()
                        self._render_done.set()
                    if initializing:
                        self.switching = False
                        self._restarting = False
                        initializing = False
                        self.loading.stage('commit')
                        self.loading.finish()
                    self.ready.set()
                    for future, result in processed:
                        if not future.done(): future.set_result(result)
                    if simulation.paused and not processed and not self._render_requested.is_set():
                        # No physics or rendering work exists while paused. Wake on
                        # the next command, with a bounded fallback for shutdown.
                        self.wake.wait(.25)
                    else:
                        self.shutdown.wait(max(0, 1/30 - (time.perf_counter() - start)))
            except Exception as exc:
                self.failure = f'{type(exc).__name__}: {exc}'
                self.loading.finish(self.failure)
                if not isinstance(exc, ResourceAdmissionError):
                    record_runtime_health(self.engine_id if simulation is not None else self.initial_engine_id,
                                          'failed', error=self.failure)
                traceback.print_exc()
                with self.lock:
                    self.snapshot = {**self.snapshot, 'ready': False, 'error': self.failure}
                self.switching = False
                self._restarting = False
                self.ready.set()
                for future, _ in processed:
                    if not future.done(): future.set_exception(RuntimeError(self.failure))
                while not self.queue.empty():
                    _, future = self.queue.get_nowait()
                    if not future.done(): future.set_exception(RuntimeError(self.failure))
            finally:
                self.switching = False
                self._restarting = False
                self._render_requested.clear()
                self._render_done.set()
                while True:
                    try:
                        _, pending = self.queue.get_nowait()
                    except Empty:
                        break
                    if not pending.done():
                        pending.set_exception(RuntimeError(self.failure or '仿真会话已结束，命令未执行。'))
                try:
                    if self.recorder is not None:
                        try: self.recorder.flush_trajectory()
                        finally: self.recorder.finalize_video()
                finally:
                    self.recorder = None
                    if simulation: simulation.close()

    async def restart(self, engine_id, request_id=None):
        """Explicitly reload a failed worker; the caller holds the idle-controller lock."""
        from .simulators import backend_identity
        if engine_id not in EVALUATORS:
            self.switching = False
            raise HTTPException(400, '该仿真后端尚未完成适配。')
        if self.thread.is_alive() and not self.failure:
            self.switching = False
            raise HTTPException(409, '仿真服务仍在运行，请使用正常环境切换。')
        if self.thread.ident is not None:
            await asyncio.to_thread(self.thread.join, 5)
        if self.thread.is_alive():
            self.switching = False
            raise HTTPException(409, '故障后端仍在清理资源，请稍后再重新加载。')
        if self.recorder is not None:
            self.switching = False
            raise HTTPException(409, '故障实验的轨迹和视频尚未完成归档，请等待清理结束。')
        with self.lock:
            self.generation_base = max(self.generation_base, self.snapshot.get('generation', 0)) + 1000000
            self.session_id = uuid4().hex
            self.snapshot = {**self.snapshot, 'ready': False, 'error': None,
                             'generation': self.generation_base, 'session_id': self.session_id,
                             'backend': backend_identity(engine_id)}
            self.jpeg = b''
        # Resolve any commands abandoned by a normal shutdown before replacing
        # the queue. A failed run already resolves its pending commands.
        while True:
            try:
                _, pending = self.queue.get_nowait()
            except Empty:
                break
            if not pending.done(): pending.set_exception(RuntimeError('旧仿真会话已结束，命令未执行。'))
        self.queue = Queue()
        self.load_requests.clear()
        self._active_switch_future = None
        self.ready, self.shutdown, self.wake = Event(), Event(), Event()
        self._render_requested, self._render_done = Event(), Event()
        self._frame_stale = False
        self.failure = None
        self.record_frames = 0
        self.initial_engine_id = self.engine_id = engine_id
        self.loading.begin('backend_select', {'engine_id': engine_id}, request_id)
        self.switching = True
        self._restarting = True
        self.thread = Thread(target=self.run, name='simulation', daemon=True)
        try:
            self.thread.start()
        except RuntimeError as exc:
            self.failure = str(exc)
            self.switching = False
            self._restarting = False
            with self.lock: self.snapshot.update(ready=False, error=self.failure)
            raise HTTPException(503, self.failure) from exc
        wait_task = asyncio.create_task(asyncio.to_thread(self.ready.wait))
        try:
            await wait_for_loading(wait_task, self.loading, 660)
        except TimeoutError:
            raise HTTPException(504, '重新加载超过 660 秒；原生初始化仍在处理中，请等待状态更新后再操作。') from None
        if self.failure:
            raise HTTPException(503, f'重新加载失败：{self.failure}')
        with self.lock:
            return {'backend': self.snapshot['backend'], 'session_id': self.session_id,
                    'restarted': True}

    def record_frame(self, simulation):
        if self.recorder is not None:
            frame = simulation.trajectory_frame()
            frame['index'] = self.record_frames
            self.recorder.write_trajectory(frame)
            self.record_frames += 1
            if names := self.recorder.video_views_due(frame['time']):
                self.recorder.capture_video_views(render_video_views(simulation, names), frame['time'])
            elif self.recorder.video_due(frame['time']):
                try:
                    self.recorder.capture_video_frame(simulation.render_rgb(), frame['time'])
                except Exception as exc:
                    self.recorder.fail_video(exc)

    async def execute(self, command):
        if self.failure or not self.thread.is_alive():
            raise HTTPException(503, self.failure or '仿真服务未运行。')
        command = command.copy()
        request_id = command.pop('_load_request_id', None)
        is_load = command['action'] in ('backend_select', 'load', 'scene', 'reset')
        fingerprint = json.dumps(command, sort_keys=True, ensure_ascii=False) if is_load else None
        previous_request = self.load_requests.get(request_id) if request_id else None
        if previous_request:
            if previous_request[0] != fingerprint:
                raise HTTPException(409, '此加载请求编号已用于不同参数。')
            future = previous_request[1]
        else:
            future = Future()
            if is_load:
                request_id = self.loading.begin(command['action'], command, request_id)
                self.load_requests[request_id] = (fingerprint, future)
                # Keep bounded, completed deduplication evidence; never evict an active operation.
                for key in list(self.load_requests):
                    if len(self.load_requests) <= 128: break
                    if self.load_requests[key][1].done(): del self.load_requests[key]
            if command['action'] == 'backend_select':
                self._active_switch_future = future
            self.queue.put((command, future))
            self.wake.set()
        if command['action'] == 'backend_select' and not future.done():
            self._active_switch_future = future
        try:
            lock = getattr(self, 'lock', None)
            if lock is not None:
                with lock:
                    current_snapshot = self.snapshot
            else:
                current_snapshot = self.snapshot
            native_load = (is_load or
                           (self.engine_id == 'omnigibson' and command['action'] in ('load', 'scene', 'reset')) or
                           self.requires_native_rebuild(self.engine_id, current_snapshot, command))
            timeout = 660 if native_load else 60
            # A backend load owns native resources. Let it finish its transactional
            # commit or rollback even if the requesting browser disconnects.
            wrapped = asyncio.wrap_future(future)
            if native_load:
                return await wait_for_loading(wrapped,self.loading,timeout)
            return await asyncio.wait_for(wrapped, timeout=timeout)
        except ValueError as exc:
            # Keep cancellation distinguishable in the original POST response,
            # including another tab cancelling and later idempotent replay.
            # Derive it from the actual failure, never a newer loading snapshot.
            from .resource_admission import ResourceWaitCancelled
            cause = exc
            for _ in range(8):
                if is_load and isinstance(cause, ResourceWaitCancelled):
                    raise HTTPException(400, {'message':str(exc),'request_id':request_id,
                                              'cancelled':True}) from exc
                cause = getattr(cause, '__cause__', None)
                if cause is None: break
            raise HTTPException(400, str(exc)) from exc
        except TimeoutError as exc:
            if not native_load: future.cancel()
            raise HTTPException(504, '操作耗时过长；请查看当前模型状态后再操作。') from exc
        except Exception as exc:
            raise HTTPException(500, f'{type(exc).__name__}: {exc}') from exc
        finally:
            if getattr(self, '_active_switch_future', None) is future and future.done():
                self._active_switch_future = None


worker = Worker()
agent = AgentController(worker)
policy = PolicyController(worker)
agent.policy_config_resolver = lambda kind: policy.configs[kind]
comparison = ComparisonController(worker, agent, policy)


def resolve_research_method(method_id):
    manifest = verify_method(method_id)
    recipe = manifest['recipe']
    credentials = composition.runtime_credentials.get(method_id, {}).copy()
    declared_agent = AgentConfig.model_validate(recipe['agent']) if recipe.get('agent') else None
    if (declared_agent is not None and declared_agent.provider == agent.config.provider and
            declared_agent.base_url == agent.config.base_url):
        key = agent.config.api_key.get_secret_value()
        if key: credentials.setdefault('agent_api_key', key)
    if (declared_agent is not None and declared_agent.harness == agent.config.harness == 'http' and
            declared_agent.harness_url == agent.config.harness_url):
        key = agent.config.harness_api_key.get_secret_value()
        if key: credentials.setdefault('agent_harness_api_key', key)
    declared_policy = recipe.get('policy') or {}
    live_policy = policy.configs.get(declared_policy.get('kind'))
    if live_policy is not None and declared_policy.get('endpoint') == live_policy.endpoint:
        key = live_policy.api_key.get_secret_value()
        if key: credentials.setdefault('policy_api_key', key)
    composition.configure_runtime(method_id, credentials)
    return manifest


composition = CompositionController(worker, method_resolver=resolve_research_method)
research = ResearchController(worker, composition)
repair = RepairController()
benchmark = RoboDojoController()
behavior_benchmark = BehaviorBenchmarkController()
reference_discovery = ReferenceDiscovery()
from .harnesspai import HarnessPAIController, ProgramValidation
harnesspai = HarnessPAIController()


def repair_secrets():
    return [agent.config.api_key.get_secret_value(),
            agent.config.harness_api_key.get_secret_value(),
            *(tool.api_key.get_secret_value() for tool in agent.config.autonomy_tools),
            *(config.api_key.get_secret_value() for config in policy.configs.values()),
            *secret_values(composition.runtime_credentials)]


recovery = RecoveryCoordinator(repair, secrets=repair_secrets)
for controller in (agent, policy, composition): controller.recovery = recovery


def research_active():
    # Lab evaluations own a separate Worker/controller and frozen credentials.
    # Only controllers that own this interactive worker may lock its actions.
    return composition.snapshot().get('active') or research.state.get('active') or benchmark.state.get('active') or behavior_benchmark.state.get('active') or harnesspai.state.get('active')


async def stop_research():
    await harnesspai.stop()
    await behavior_benchmark.stop()
    await benchmark.stop()
    await research.stop()
    await composition.stop()


@asynccontextmanager
async def lifespan(app):
    from .workspace_settings import restore
    restore(agent, policy, repair, composition)
    worker.initial_pause = os.environ.get('EMBODI_INITIAL_PAUSE', '1').strip().lower() not in ('0', 'false', 'no', 'off')
    try:
        idle_pause = float(os.environ.get('EMBODI_IDLE_PAUSE_S', '30'))
        worker.idle_pause_s = idle_pause if math.isfinite(idle_pause) and idle_pause > 0 else 0.0
    except ValueError:
        worker.idle_pause_s = 30.0
    worker.thread.start()
    ready = await asyncio.to_thread(worker.ready.wait, 60)
    if not ready or worker.failure:
        worker.force_abort_backend()
        await asyncio.to_thread(worker.thread.join, 5)
        raise RuntimeError(worker.failure or '仿真初始化超时。')
    try:
        lab.recover()
        await price_catalog.start()
        await reference_discovery.start()
        yield
    finally:
        for step in (
            stop_research,
            comparison.stop,
            policy.stop,
            release_local_service,
            agent.stop,
            repair.stop,
            lab.close,
            reference_discovery.close,
            price_catalog.close,
        ):
            try:
                await step()
            except Exception:
                traceback.print_exc()
        try:
            worker.shutdown.set()
            worker.wake.set()
            await asyncio.to_thread(worker.thread.join, 10)
            if worker.thread.is_alive():
                worker.force_abort_backend()
                await asyncio.to_thread(worker.thread.join, 3)
        except Exception:
            traceback.print_exc()


class StateETagMiddleware:
    """Lightweight ETag / If-None-Match (304) wrapper for GET /api/state."""
    def __init__(self, asgi_app):
        self.app = asgi_app

    @staticmethod
    def _etag_matches(header_value: str, etag: str) -> bool:
        target = etag.removeprefix('W/').strip()
        for raw in header_value.split(','):
            token = raw.strip()
            if token == '*' or token.removeprefix('W/').strip() == target:
                return True
        return False

    async def __call__(self, scope, receive, send):
        if (scope.get('type') != 'http' or scope.get('method') != 'GET'
                or scope.get('path') != '/api/state'):
            return await self.app(scope, receive, send)
        inm = None
        for key, value in scope.get('headers', ()):
            if key.lower() == b'if-none-match':
                inm = value.decode('latin1')
                break
        start_message = None
        chunks = []

        async def capture(message):
            nonlocal start_message
            if message['type'] == 'http.response.start':
                start_message = message
            elif message['type'] == 'http.response.body':
                if message.get('body'):
                    chunks.append(message['body'])

        await self.app(scope, receive, capture)
        if start_message is None:
            return
        body = b''.join(chunks)
        if start_message['status'] != 200:
            await send(start_message)
            await send({'type': 'http.response.body', 'body': body})
            return
        etag = f'"{hashlib.blake2b(body, digest_size=16).hexdigest()}"'
        headers = [(k, v) for k, v in start_message.get('headers', ())
                   if k.lower() not in (b'etag', b'cache-control')]
        if inm and self._etag_matches(inm, etag):
            not_modified_headers = [(k, v) for k, v in headers
                                    if k.lower() not in (b'content-length', b'content-type')]
            not_modified_headers.append((b'etag', etag.encode('ascii')))
            not_modified_headers.append((b'cache-control', b'no-cache'))
            await send({'type': 'http.response.start', 'status': 304, 'headers': not_modified_headers})
            await send({'type': 'http.response.body', 'body': b''})
            return
        headers.append((b'etag', etag.encode('ascii')))
        headers.append((b'cache-control', b'no-cache'))
        await send({'type': 'http.response.start', 'status': 200, 'headers': headers})
        await send({'type': 'http.response.body', 'body': body})


app = FastAPI(title='EmbodiWorks · 具身工坊', lifespan=lifespan)
app.add_middleware(StateETagMiddleware)
app.add_middleware(StateRequestTimingMiddleware, stage='backend')


@app.exception_handler(RequestValidationError)
async def request_validation_error(request: Request, error: RequestValidationError):
    # Pydantic model validators can attach the complete input dictionary, which
    # includes credentials. The UI only needs field locations and messages.
    return JSONResponse(status_code=422, content={'detail': [
        {name: item[name] for name in ('loc', 'msg', 'type') if name in item}
        for item in error.errors()]})


def local_request(request):
    origin = request.headers.get('origin')
    allowed = {'http://127.0.0.1:5173', 'http://localhost:5173', 'http://127.0.0.1:8000', 'http://localhost:8000'}
    if request.url.hostname in ('127.0.0.1', 'localhost'):
        allowed.add(f'{request.url.scheme}://{request.url.netloc}')
    allowed.update(value.strip().rstrip('/') for value in os.environ.get('EMBODI_ALLOWED_ORIGINS', '').split(',') if value.strip())
    if origin and origin not in allowed:
        raise HTTPException(403, '控制接口仅允许来自本地或已配置的工作台页面。')


def reject_product_local_execution():
    # Research-line sandbox is not attached to the product path. Do not fall
    # back to executing generated code as the host-machine user.
    if os.environ.get('TIERACT_RESEARCH_SANDBOX')=='1':
        return
    raise HTTPException(403, '产品路径不执行本机生成代码。')



from .lab_api import LabService
from .workspace_settings import save as save_lab_settings
def lab_busy():
    with worker.lock:
        manual_active = worker.snapshot.get('task', {}).get('status') in ('running', 'settling')
    return bool(agent.state.get('active') or policy.state.get('active') or comparison.state.get('active')
                or research_active() or repair.snapshot().get('active') or manual_active
                or worker.switching or worker.recorder is not None)


def lab_official_guard(backend):
    with worker.lock:
        if backend == 'omnigibson' and worker.snapshot.get('backend', {}).get('engine_id', 'mujoco') != 'mujoco':
            raise ValueError('官方评估器会启动独立仿真；请先切回 MuJoCo，释放当前重型仿真环境。')


lab = LabService(Worker, agent, composition, lab_busy, local_request,
    persist=lambda:save_lab_settings(agent, policy, repair, composition), policy=policy,
    official_guard=lab_official_guard)
app.include_router(lab.mount())


def loading_request_id(request):
    value = request.headers.get('idempotency-key')
    if value is not None and (not 8 <= len(value) <= 80 or
                              any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in value)):
        raise HTTPException(400, '加载请求编号无效。')
    return value


@app.get('/api/state')
async def state():
    with worker.lock:
        snapshot = worker.snapshot.copy()
        snapshot['recording'] = getattr(worker, 'recorder', None) is not None
    # Explicit protocol support; older pinned backends intentionally omit this.
    snapshot['preview_delivery'] = {'version': 1, 'fps': True, 'max_kbps': True}
    snapshot['agent'] = agent.snapshot()
    snapshot['policy'] = policy.snapshot()
    snapshot['comparison'] = comparison.snapshot()
    snapshot['research'] = composition.snapshot()
    snapshot['experiment'] = research.snapshot()
    snapshot['repair'] = repair.snapshot()
    snapshot['behavior_benchmark'] = behavior_benchmark.snapshot()
    snapshot['benchmark'] = snapshot['behavior_benchmark'] if behavior_benchmark.state.get('active') else benchmark.snapshot()
    snapshot['harnesspai'] = harnesspai.snapshot()
    snapshot['lab'] = lab.snapshot()
    snapshot['registry'] = read_registry()
    snapshot['backend_switching'] = worker.switching
    snapshot['load_operation'] = worker.loading.snapshot()
    operation = snapshot['load_operation']
    snapshot['resource_wait'] = operation.get('resource_wait') if operation else None
    if snapshot['resource_wait']:
        # Internally switching remains true, guarding against a second mutation.
        # Public loading state must not claim that the SDK has started.
        snapshot['backend_switching'] = False
        snapshot['load_operation'] = None
    from .resource_admission import pending_resources
    snapshot['resource_requests'] = pending_resources()
    return snapshot


class SimulatorSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    engine_id: Literal['mujoco', 'mujoco4', 'genesis', 'maniskill', 'libero', 'libero_pro', 'alfworld', 'alfworld_thor', 'ai2thor', 'isaac', 'isaacsim', 'robocasa365', 'robodojo', 'omnigibson']


class ResourceWaitCancellation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: str = Field(min_length=1,max_length=128)


@app.post('/api/simulators/cancel-wait')
async def cancel_resource_wait(body: ResourceWaitCancellation, request: Request):
    local_request(request)
    # No agent.lock: the pending select owns it. Only its matching pre-SDK
    # wait can be cancelled, never a physical action or another workspace.
    try: worker.loading.cancel_resource(body.request_id)
    except ValueError as exc: raise HTTPException(409,str(exc)) from exc
    return {'request_id':body.request_id,'cancel_requested':True}


def _collect_route_paths(routes, prefix=''):
    paths = set()
    for route in routes:
        path = getattr(route, 'path', '')
        if path:
            paths.add(prefix + path)
        nested = getattr(route, 'routes', None)
        if nested:
            paths.update(_collect_route_paths(nested, prefix=prefix + path))
        included = getattr(route, 'original_router', None)
        if included is not None:
            ctx = getattr(route, 'include_context', None)
            inc_prefix = getattr(ctx, 'prefix', '') if ctx is not None else ''
            paths.update(_collect_route_paths(getattr(included, 'routes', ()), prefix=prefix + inc_prefix))
    return paths


@app.get('/api/capabilities')
async def capabilities():
    from .video_views import MAX_VIDEO_VIEWS
    route_paths = _collect_route_paths(app.routes)
    has_module = lambda name: importlib.util.find_spec(f'{__package__}.{name}') is not None
    harness_runtimes = []
    if has_module('harness_runtimes'):
        from .harness_runtimes import RUNTIMES as HARNESS_RUNTIMES
        harness_runtimes = list(HARNESS_RUNTIMES)
    return {
        'model_api': '/api/model-api/catalog' in route_paths,
        'model_api_adoption': '/api/model-api/models/{model_id}/adopt' in route_paths,
        'lab_preflight': has_module('lab_preflight'),
        'lab_retest': has_module('lab_retest'),
        'libero_agent': has_module('lab_libero_agent'),
        'harness_runtimes': harness_runtimes,
        'video_views': {'enabled': True, 'max_views': MAX_VIDEO_VIEWS},
        'preview_delivery': {'version': 1, 'fps': True, 'max_kbps': True},
        'state_etag': True,
        'libero_pro': 'libero_pro' in EVALUATORS and 'libero_pro' in RUNTIMES,
        'qwen_code': has_module('qwen_code_harness'),
        'kimi_code': has_module('kimi_code_harness'),
        'engines': list(EVALUATORS),
        'workspace_mode': os.environ.get('TIERACT_WORKSPACE') == '1',
        'local_code_execution_allowed': os.environ.get('TIERACT_RESEARCH_SANDBOX') == '1',
    }


@app.get('/api/simulators')
async def simulators():
    return await asyncio.to_thread(simulator_catalog, worker.engine_id, worker.session_id)


@app.post('/api/simulators/select')
async def select_simulator(body: SimulatorSelection, request: Request):
    local_request(request)
    async with agent.lock:
        ensure_research_idle()
        if worker.switching or repair.snapshot().get('active'):
            raise HTTPException(409, '请等待当前切换或故障修复结束。')
        recovering = bool(getattr(worker, 'failure', None) or not worker.thread.is_alive())
        with worker.lock:
            if not recovering and worker.snapshot.get('task', {}).get('status') in ('running', 'settling'):
                raise HTTPException(409, '请先停止当前机械臂动作。')
        request_id = loading_request_id(request)
        worker.switching = True
        try:
            if recovering:
                coro = worker.restart(body.engine_id, request_id=request_id) if request_id else worker.restart(body.engine_id)
                result = await asyncio.shield(coro)
            else:
                payload = {'action': 'backend_select', 'engine_id': body.engine_id}
                if request_id: payload['_load_request_id'] = request_id
                result = await worker.execute(payload)
            agent.reset_observation()
            policy.reset_observation()
            from .runtime_health import read as runtime_evidence
            evidence = await asyncio.to_thread(runtime_evidence, body.engine_id)
            return {**result, 'runtime_validation': evidence}
        finally:
            # Keep switching=True ONLY when an actual unfinished backend switch
            # or restart thread is still running in Worker.run. Pre-enqueue
            # errors, key mismatches, completed replays, and finished loads
            # must always restore switching=False.
            active_switch = worker.has_active_switch() if hasattr(worker, 'has_active_switch') else False
            if not active_switch:
                worker.switching = False


@app.get('/api/models')
async def models():
    model_catalog, _, _ = supported_catalog(worker.engine_id)
    return [{'id': key, 'name': item['name'], 'arm_dof': item['arm_dof'],
             'robot_count': item.get('robot_count', 1),
             'hand_dof': item.get('hand_dof',1), 'note': item.get('model_note',''),
             'image': f'/api/models/{key}/image' if key in MODELS else '/brand/embodiworks-mark.svg',
             'source': item.get('source') or f"{item.get('folder','')}/{item.get('file','')}"} for key, item in model_catalog.items()]


@app.get('/api/scenes')
async def scenes():
    _, scene_catalog, task_catalog = supported_catalog(worker.engine_id)
    return {'scenes':[{'id':key,**value} for key,value in scene_catalog.items()], 'tasks':task_catalog,
            'engine_id': worker.engine_id}


@app.get('/api/models/{model_id}/image')
async def model_image(model_id: str):
    if model_id not in MODELS: raise HTTPException(404)
    item = MODELS[model_id]
    if model_id == 'rm65_gaia': return FileResponse(ROOT/'assets'/'rm65_gaia.png')
    return FileResponse(VENDOR / item['folder'] / item['image'])


@app.post('/api/command')
async def command(body: Command, request: Request):
    local_request(request)
    async with agent.lock:
        if worker.switching: raise HTTPException(409, '正在切换仿真后端，请等待加载完成。')
        if body.action in ('stop', 'reset', 'load', 'scene', 'pause'):
            await stop_research()
            await comparison.stop()
            await policy.stop()
            await agent.stop()
        elif (agent.state['active'] or policy.state['active'] or comparison.state['active'] or research_active()) and body.action not in ('view', 'camera', 'flags'):
            raise HTTPException(409, '自动控制正在运行，请先停止后再手动操作。')
        payload = body.model_dump(exclude_none=True)
        if body.action in ('load', 'scene', 'reset'):
            if request_id := loading_request_id(request): payload['_load_request_id'] = request_id
        message = await worker.execute(payload)
        if body.action in ('reset', 'load', 'scene', 'select_robot'): agent.reset_observation(); policy.reset_observation()
    return {'ok': True, 'message': message}


@app.get('/api/agent/config')
async def agent_config():
    return {**agent.public_config(), 'model_router_strategies': ['weighted', 'decision_model', 'priority']}


@app.get('/api/repair/config')
async def repair_config():
    return repair.public_config()


@app.post('/api/repair/config')
async def configure_repair(body: RepairConfig, request: Request):
    local_request(request)
    async with repair.lock:
        try:
            result = repair.configure(body)
            from .workspace_settings import save
            save(agent, policy, repair, composition)
            return result
        except ValueError as exc: raise HTTPException(400, str(exc)) from exc


@app.get('/api/repair/state')
async def repair_state():
    return repair.snapshot()


@app.post('/api/repair/model-capabilities')
async def repair_model_capabilities(body: RepairConfig, request: Request):
    local_request(request)
    try:
        config = repair.runtime_model_config(retain_agent_credentials(body, repair.config))
        return await discover_model_capabilities(config)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get('/api/repair/sources')
async def repair_sources():
    all_runs = await asyncio.to_thread(list_runs, limit=None)
    rows = [row for row in all_runs if row.get('kind') != 'repair' and row.get('status') in ('error', 'interrupted', 'blocked')]
    if recovery.current:
        owner = recovery.current['owner']
        rows.insert(0, {'run_id':owner.state['run_id'], 'model':owner.state.get('model'),
                       'status':'repair_paused','display_name':'当前故障暂停实验'})
    return rows[:100]


@app.post('/api/repair/start')
async def start_repair(body: RepairStart, request: Request):
    local_request(request)
    async with repair.lock:
        if recovery.current:
            if body.source_run_id == recovery.current['run_id']: return repair.snapshot()
            raise HTTPException(409, '已有实验处于故障恢复流程，请先继续或停止该实验。')
        try: return await repair.start(body, secrets=repair_secrets())
        except (ValueError, FileNotFoundError) as exc: raise HTTPException(400, str(exc)) from exc


class RecoveryResume(BaseModel):
    model_config = ConfigDict(extra='forbid')
    failure_id: str = Field(min_length=1,max_length=64)


@app.post('/api/repair/resume')
async def resume_repair(body: RecoveryResume, request: Request):
    local_request(request)
    async with repair.lock:
        try: return recovery.resume(body.failure_id)
        except (ValueError, RuntimeError, asyncio.CancelledError) as exc:
            raise HTTPException(409, str(exc) or '当前运行状态已变化，无法恢复重试。') from exc


@app.post('/api/repair/stop')
async def stop_repair(request: Request):
    local_request(request)
    async with repair.lock: return await repair.stop()


def ensure_idle_for_repair():
    if worker.switching: raise HTTPException(409, '正在切换仿真后端，请等待加载完成。')
    if lab.snapshot().get('active'):
        raise HTTPException(409, '测评正在运行，暂不能应用共享代码修复；工作台操作仍可独立进行。')
    if agent.state['active'] or policy.state['active'] or comparison.state['active'] or research_active():
        raise HTTPException(409, '请先停止正在运行的机械臂实验，再验证或应用代码修复。')


def ensure_no_repair_validation():
    if worker.switching: raise HTTPException(409, '正在切换仿真后端，请等待加载完成。')
    if repair.state.get('status') == 'validating' and repair.state.get('active'):
        raise HTTPException(409, '正在验证模型接入代码，请等待验证完成或停止验证后再运行实验。')


class RepairValidation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    allow_local_code_execution: Literal[True]


@app.post('/api/repair/validate')
async def validate_repair(body: RepairValidation, request: Request):
    local_request(request)
    reject_product_local_execution()
    async with agent.lock, repair.lock:
        ensure_idle_for_repair()
        try: return await repair.validate(allow_local_code_execution=body.allow_local_code_execution)
        except (ValueError, OSError) as exc: raise HTTPException(400, str(exc)) from exc


@app.post('/api/repair/apply')
async def apply_repair(request: Request):
    local_request(request)
    reject_product_local_execution()
    async with agent.lock, repair.lock:
        ensure_idle_for_repair()
        try: return repair.apply()
        except (ValueError, OSError) as exc: raise HTTPException(400, str(exc)) from exc


@app.post('/api/repair/rollback')
async def rollback_repair(request: Request):
    local_request(request)
    async with agent.lock, repair.lock:
        ensure_idle_for_repair()
        try: return repair.rollback()
        except (ValueError, OSError) as exc: raise HTTPException(400, str(exc)) from exc


def configure_agent_locked(body: AgentConfig):
    if comparison.state['active'] or research_active():
        raise HTTPException(409, '实验运行中不能修改配置。')
    try:
        result = agent.configure(body)
        save_lab_settings(agent, policy, repair, composition)
        return result
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post('/api/agent/config')
async def configure_agent(body: AgentConfig, request: Request):
    local_request(request)
    async with agent.lock:
        return configure_agent_locked(body)


class WorkbenchRouterUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    router: RouterConfig
    expected: dict


@app.post('/api/agent/router')
async def configure_workbench_router(body: WorkbenchRouterUpdate, request: Request):
    local_request(request)
    async with agent.lock:
        try:
            current = agent.runtime_model_config().router
        except ValueError:
            current = agent.config.router
        if body.expected != public_router(current):
            raise HTTPException(409, '路由表已更新，请重新读取后再保存。')
        existing = {target.id: target for target in agent.config.router.targets}
        for target in body.router.targets:
            if target.api_key.get_secret_value():
                raise HTTPException(400, '模型凭据请在「模型 API」中管理。')
            if not (target.catalog_ref and target.catalog_ref.managed):
                previous = existing.get(target.id)
                fields = {'provider', 'model', 'base_url', 'catalog_ref'}
                if not previous or target.model_dump(include=fields) != previous.model_dump(include=fields):
                    raise HTTPException(400, '新增或替换路由目标请从「模型 API」选择。')
        try:
            draft_data = {**agent.config.model_dump(), 'router': body.router}
            if body.router.enabled and not draft_data.get('harness'):
                draft_data['harness'] = 'workbench'
                draft_data['harness_mode'] = 'action'
            draft = AgentConfig.model_validate(draft_data)
            if draft.router.enabled:
                from .provider_gateway import validate_router_pool
                validate_router_pool(draft)
            agent.runtime_model_config(draft)
        except ValueError as exc:
            raise HTTPException(400, exc.errors(include_input=False)[0]['msg'] if hasattr(exc, 'errors') else str(exc)) from exc
        return {**configure_agent_locked(draft),
                'model_router_strategies': ['weighted', 'decision_model', 'priority']}


@app.post('/api/agent/model-capabilities')
async def agent_model_capabilities(body: AgentConfig, request: Request):
    local_request(request)
    try:
        config = agent.runtime_model_config(retain_agent_credentials(body, agent.config))
        return await discover_model_capabilities(config)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post('/api/agent/test-connection')
async def test_agent_connection(body: AgentConfig, request: Request):
    local_request(request)
    try:
        config = agent.runtime_model_config(retain_agent_credentials(body, agent.config))
        return await probe_agent_connection(config)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


from .model_api import ModelCatalog, mount_model_api
from .model_api_adoption import mount_model_api_adoption

model_catalog = ModelCatalog()
agent.model_config_resolver = model_catalog.resolve_agent_config
repair.model_config_resolver = model_catalog.resolve_agent_config
harnesspai.model_config_resolver = model_catalog.resolve_agent_config

def resolve_composition_model(recipe, credentials):
    from .lab_methods import agent_config
    return model_catalog.resolve_agent_config(agent_config(recipe, credentials))

composition.agent_config_resolver = resolve_composition_model
mount_model_api(app, model_catalog, local_request, host_scope=os.environ.get('TIERACT_WORKSPACE') != '1')
mount_model_api_adoption(app, model_catalog, local_request, agent, lab, configure_agent_locked)
from .subtask_routing import mount_subtask_routing
mount_subtask_routing(app, lab, local_request, model_catalog)


@app.post('/api/agent/start')
async def start_agent(body: AgentStart, request: Request):
    local_request(request)
    async with agent.lock:
        ensure_no_repair_validation()
        if comparison.state['active'] or policy.state['active'] or research_active(): raise HTTPException(409, '请先停止正在运行的策略或实验任务。')
        try: return await agent.start(body)
        except ValueError as exc: raise HTTPException(400, str(exc)) from exc


@app.post('/api/agent/stop')
async def stop_agent(request: Request):
    local_request(request)
    async with agent.lock:
        await stop_research()
        if comparison.state['active']: await comparison.stop()
        await agent.stop()
        physics = await stop_physics_if_available()
        return {**agent.snapshot(), **physics}


async def stop_physics_if_available():
    """Cancelling inference remains possible after a native process has failed."""
    if worker.failure or not worker.thread.is_alive():
        return {'engine_stopped': False, 'engine_error': worker.failure or '仿真服务未运行。'}
    try:
        await worker.execute({'action': 'stop'})
        return {'engine_stopped': True}
    except HTTPException as exc:
        if not worker.failure and worker.thread.is_alive(): raise
        return {'engine_stopped': False, 'engine_error': worker.failure or str(exc.detail)}


@app.post('/api/agent/observe')
async def observe_agent(request: Request):
    local_request(request)
    async with agent.lock:
        if agent.state['active'] or policy.state['active'] or comparison.state['active'] or research_active(): raise HTTPException(409, '自动控制中将自动更新观察。')
        return await agent.capture()


@app.get('/api/agent/camera/{name}')
async def agent_camera(name: str):
    if not agent.observation: raise HTTPException(404, '请先采集一次当前环境观察。')
    camera = next((c for c in agent.observation['cameras'] if c['name'] == name), None)
    if camera is None: raise HTTPException(404, '当前环境观察没有提供该相机。')
    return Response(base64.b64decode(camera['image_base64']), media_type=camera.get('mime_type', 'image/jpeg'), headers={'Cache-Control': 'no-store'})


@app.get('/api/policy/config')
async def policy_config():
    return {kind:policy.public_config(kind) for kind in policy.configs}


@app.post('/api/policy/config')
async def configure_policy(body: PolicyConfig, request: Request):
    local_request(request)
    async with agent.lock:
        if comparison.state['active'] or research_active(): raise HTTPException(409, '实验运行中不能修改策略。')
        try:
            result = policy.configure(body)
            from .workspace_settings import save
            save(agent, policy, repair, composition)
            return result
        except ValueError as exc: raise HTTPException(400,str(exc)) from exc


@app.post('/api/policy/start')
async def start_policy(body: PolicyStart, request: Request):
    local_request(request)
    async with agent.lock:
        ensure_no_repair_validation()
        if agent.state['active'] or comparison.state['active'] or research_active(): raise HTTPException(409,'请先停止 Agent 或实验任务。')
        try: return await policy.start(body)
        except ValueError as exc: raise HTTPException(400,str(exc)) from exc


@app.post('/api/policy/stop')
async def stop_policy(request: Request):
    local_request(request)
    async with agent.lock:
        await stop_research()
        if comparison.state['active']: await comparison.stop()
        await policy.stop()
        physics = await stop_physics_if_available()
        return {**policy.snapshot(), **physics}


@app.get('/api/policy/camera/{name}')
async def policy_camera(name: str):
    if not policy.observation: raise HTTPException(404,'尚未采集策略观察。')
    camera = next((c for c in policy.observation['cameras'] if c['name']==name), None)
    if camera is None: raise HTTPException(404, '当前环境观察没有提供该相机。')
    return Response(base64.b64decode(camera['image_base64']),media_type=camera.get('mime_type','image/jpeg'),headers={'Cache-Control':'no-store'})


@app.post('/api/comparison/start')
async def start_comparison(body: ComparisonStart, request: Request):
    local_request(request)
    async with agent.lock:
        ensure_no_repair_validation()
        if agent.state['active'] or policy.state['active'] or research_active(): raise HTTPException(409,'请先停止当前自动控制。')
        try: return await comparison.start(body)
        except ValueError as exc: raise HTTPException(400,str(exc)) from exc


@app.post('/api/comparison/stop')
async def stop_comparison(request: Request):
    local_request(request)
    async with agent.lock: await comparison.stop()
    return comparison.state


@app.get('/api/comparison/export.csv')
async def comparison_csv():
    out=io.StringIO(); writer=csv.writer(out)
    writer.writerow(['method','seed','initial_state_id','status','success','wall_time_s','sim_time_s','inference_count','mean_inference_s','run_id'])
    for row in comparison.state['rows']:
        metrics=row.get('metrics') or {}
        writer.writerow([row.get(k,'') for k in ('method','seed','initial_state_id','status')]+[metrics.get(k,'') for k in ('success','wall_time_s','sim_time_s','inference_count','mean_inference_s')]+[row.get('run_id','')])
    return Response(out.getvalue().encode('utf-8-sig'),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="comparison.csv"'})


@app.get('/api/runs')
async def runs(limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0), deleted: bool = False):
    return await asyncio.to_thread(list_runs, limit=limit, offset=offset, deleted=deleted)


@app.get('/api/pricing')
async def pricing_status():
    return price_catalog.status()


@app.post('/api/pricing/refresh')
async def refresh_pricing(request: Request):
    local_request(request)
    return await price_catalog.refresh(force=True)


class RunRename(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(max_length=160)


class RunBatchDelete(BaseModel):
    model_config = ConfigDict(extra='forbid')
    run_ids: list[str] = Field(min_length=1, max_length=1000)


@app.post('/api/runs/batch-delete')
async def batch_delete_run_records(body: RunBatchDelete, request: Request):
    local_request(request)
    try: return batch_delete_runs(body.run_ids)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc


def manage_run(operation, run_id, *args):
    try: return operation(run_id, *args)
    except RunInUseError as exc: raise HTTPException(409, str(exc)) from exc
    except FileNotFoundError as exc: raise HTTPException(404, str(exc)) from exc
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc


@app.patch('/api/runs/{run_id}')
async def rename_run_record(run_id: str, body: RunRename, request: Request):
    local_request(request)
    return manage_run(rename_run, run_id, body.name)


@app.delete('/api/runs/{run_id}')
async def delete_run_record(run_id: str, request: Request):
    local_request(request)
    return manage_run(delete_run, run_id)


@app.post('/api/runs/{run_id}/restore')
async def restore_run_record(run_id: str, request: Request):
    local_request(request)
    return manage_run(restore_run, run_id)


@app.get('/api/runs/{run_id}/analysis')
async def run_analysis(run_id: str):
    try: return await asyncio.to_thread(analyze_run, run_id)
    except (ValueError, FileNotFoundError, KeyError) as exc: raise HTTPException(404, str(exc)) from exc


@app.get('/api/runs/{run_id}/robotics')
async def run_robotics(run_id: str):
    try: return await asyncio.to_thread(analyze_run_robotics, run_id)
    except (ValueError, FileNotFoundError, KeyError) as exc: raise HTTPException(404, str(exc)) from exc


@app.get('/api/runs/{run_id}/rounds')
async def run_rounds(run_id: str, limit: int = Query(20, ge=1, le=200), offset: int = Query(0, ge=0)):
    try: result = await asyncio.to_thread(timeline, run_id)
    except (ValueError, FileNotFoundError) as exc: raise HTTPException(404, str(exc)) from exc
    rows = sorted(result['rounds'], key=lambda row: row['round'], reverse=True)
    return {**result, 'total': len(rows), 'rounds': rows[offset:offset+limit],
            'session_calls': result.get('session_calls', [])}


@app.get('/api/runs/{run_id}/training')
async def training_export(run_id: str):
    def _export():
        return json.dumps(export_transitions(run_id), ensure_ascii=False, allow_nan=False)
    try: payload = await asyncio.to_thread(_export)
    except FileNotFoundError as exc: raise HTTPException(404, str(exc)) from exc
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc
    return Response(payload, media_type='application/json',
                    headers={'Content-Disposition': f'attachment; filename="{run_id}-transitions.json"'})


@app.post('/api/runs/{run_id}/expenses')
async def add_run_expense(run_id: str, body: Expense, request: Request):
    local_request(request)
    try: return append_expense(run_id, body)
    except (ValueError, FileNotFoundError) as exc: raise HTTPException(404, str(exc)) from exc


@app.post('/api/runs/{run_id}/expenses/{expense_id}/void')
async def cancel_run_expense(run_id: str, expense_id: str, request: Request):
    local_request(request)
    try: return void_expense(run_id, expense_id)
    except (ValueError, FileNotFoundError) as exc: raise HTTPException(404, str(exc)) from exc


@app.get('/api/experiments/analysis')
async def experiments_analysis(task: str | None = None, model: str | None = None,
                               reasoning: str | None = None, kind: str | None = None,
                               limit: int = Query(100, ge=1, le=1000)):
    return await asyncio.to_thread(analyze_experiments, task=task, model=model, reasoning=reasoning, kind=kind, limit=limit)


def get_run(run_id):
    try: return run_folder(run_id)
    except (ValueError,FileNotFoundError) as exc: raise HTTPException(404,str(exc)) from exc


@app.get('/api/runs/{run_id}/download')
async def run_download(run_id: str):
    return FileResponse(get_run(run_id)/'events.jsonl',media_type='application/x-ndjson',filename=run_id+'.jsonl')


@app.get('/api/runs/{run_id}/events')
async def run_events(run_id: str, limit: int = Query(50, ge=1, le=500)):
    with (get_run(run_id)/'events.jsonl').open(encoding='utf-8') as file: lines=deque(file,maxlen=limit)
    return [json.loads(line) for line in lines]


@app.get('/api/runs/{run_id}/frame')
async def run_frame(run_id: str):
    path=get_run(run_id)/'final.jpg'
    if not path.exists(): raise HTTPException(404,'本次运行没有结果截图。')
    return FileResponse(path,media_type='image/jpeg')


class MethodRegistration(BaseModel):
    model_config = ConfigDict(extra='forbid')
    recipe: dict
    credentials: dict = Field(default_factory=dict)


class PromotionRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    experiment_id: str
    candidate_id: str
    parent_id: str


class ReplayRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    run_id: str
    frame_index: int = Field(default=0, ge=0)


def research_error(exc):
    return HTTPException(400, str(getattr(exc, 'detail', exc)))


def ensure_research_idle():
    if worker.switching: raise HTTPException(409, '正在切换仿真后端，请等待加载完成。')
    if agent.state['active'] or policy.state['active'] or comparison.state['active'] or research_active():
        raise HTTPException(409, '请先停止正在运行的控制或实验任务。')


@app.get('/api/benchmarks/robodojo')
async def benchmark_info():
    return await asyncio.to_thread(benchmark.info)


@app.get('/api/benchmarks/behavior')
async def behavior_info():
    return await asyncio.to_thread(behavior_benchmark.info)


@app.post('/api/benchmarks/behavior/plan')
async def prepare_behavior(body: BehaviorBenchmarkSpec, request: Request):
    local_request(request)
    try: return await asyncio.to_thread(behavior_plan, body)
    except (ValueError, OSError) as exc: raise research_error(exc)


@app.post('/api/benchmarks/behavior/start')
async def start_behavior(body: BehaviorBenchmarkSpec, request: Request):
    local_request(request)
    async with agent.lock:
        ensure_research_idle()
        if repair.snapshot().get('active'): raise HTTPException(409, '请先等待故障修复结束。')
        with worker.lock:
            if worker.snapshot.get('task', {}).get('status') in ('running', 'settling'):
                raise HTTPException(409, '请先停止当前机器人动作。')
            if worker.snapshot.get('backend', {}).get('engine_id', 'mujoco') != 'mujoco':
                raise HTTPException(409, '官方评估器会启动独立仿真；请先切回 MuJoCo，释放当前重型仿真环境。')
        try: return await behavior_benchmark.start(body)
        except (ValueError, OSError) as exc: raise research_error(exc)


@app.post('/api/benchmarks/behavior/stop')
async def stop_behavior(request: Request):
    local_request(request)
    return await behavior_benchmark.stop()


@app.post('/api/benchmarks/behavior/import')
async def import_behavior(body: BehaviorResultImport, request: Request):
    local_request(request)
    try: return await asyncio.to_thread(import_behavior_result, body)
    except (ValueError, OSError) as exc: raise research_error(exc)


@app.get('/api/harnesspai')
async def harnesspai_info():
    return await harnesspai.info(refresh=True)


@app.post('/api/harnesspai/start')
async def start_program(body: ProgramValidation, request: Request):
    local_request(request)
    reject_product_local_execution()
    async with agent.lock:
        ensure_research_idle()
        if repair.snapshot().get('active'): raise HTTPException(409, '请先等待故障修复结束。')
        with worker.lock:
            if worker.snapshot.get('task', {}).get('status') in ('running', 'settling'):
                raise HTTPException(409, '请先停止当前机械臂动作。')
        try: return await harnesspai.start(body)
        except (ValueError, OSError) as exc: raise research_error(exc)


@app.get('/api/harnesspai/programs/{version}')
async def get_verified_program(version: str):
    from .harnesspai import LIBRARY, digest, json_file
    from .runlog import RUN_ID
    if not RUN_ID.fullmatch(version): raise HTTPException(400, '无效程序版本。')
    folder = LIBRARY / version
    try:
        manifest = json_file(folder / 'manifest.json')
        source = (folder / 'program.py').read_text(encoding='utf-8')
        if not manifest or digest(source) != manifest['source_sha256']:
            raise ValueError('已验证程序内容发生变化，请重新验证。')
        return {'manifest': manifest, 'source': source}
    except (ValueError, OSError) as exc: raise research_error(exc)


@app.post('/api/harnesspai/stop')
async def stop_program(request: Request):
    local_request(request)
    return await harnesspai.stop()


class ProgramPromotion(BaseModel):
    model_config = ConfigDict(extra='forbid')
    run_id: str


@app.post('/api/harnesspai/promote')
async def promote_program(body: ProgramPromotion, request: Request):
    local_request(request)
    async with agent.lock:
        ensure_research_idle()
        try: return await harnesspai.promote(body.run_id)
        except (ValueError, OSError) as exc: raise research_error(exc)


@app.post('/api/benchmarks/robodojo/plan')
async def prepare_benchmark(body: EvaluationPlan, request: Request):
    local_request(request)
    return await asyncio.to_thread(benchmark_plan, body)


@app.post('/api/benchmarks/robodojo/export')
async def export_benchmark(body: EvaluationPlan, request: Request):
    local_request(request)
    return await asyncio.to_thread(export_benchmark_plan, body)


@app.post('/api/benchmarks/robodojo/start')
async def start_benchmark(body: EvaluationPlan, request: Request):
    local_request(request)
    async with agent.lock:
        ensure_research_idle()
        if repair.snapshot().get('active'): raise HTTPException(409, '请先等待故障修复结束。')
        with worker.lock:
            if worker.snapshot.get('task', {}).get('status') in ('running', 'settling'):
                raise HTTPException(409, '请先停止当前机械臂动作。')
        try: return await benchmark.start(body.model_dump())
        except (ValueError, OSError) as exc: raise research_error(exc)


@app.post('/api/benchmarks/robodojo/stop')
async def stop_benchmark(request: Request):
    local_request(request)
    await benchmark.stop()
    return benchmark.snapshot()


@app.post('/api/benchmarks/robodojo/import')
async def import_benchmark(body: ResultImport, request: Request):
    local_request(request)
    try: return await asyncio.to_thread(import_result, body)
    except (ValueError, OSError) as exc: raise research_error(exc)


@app.get('/api/research/defaults')
async def research_defaults():
    return {'agent': agent.config.model_dump(exclude={'api_key', 'harness_api_key'}),
            'policy': {kind: config.model_dump(exclude={'api_key'}) for kind, config in policy.configs.items()},
            'decision': {'kind': 'typesafe', 'url': 'https://api.typesafe.ai/v1/systemone',
                         'model': 'jev-latest', 'vision': False, 'question_name': 'next_action', 'timeout_s': 30}}


@app.get('/api/research/methods')
async def research_methods():
    return list_methods()


@app.post('/api/research/methods')
async def save_method(body: MethodRegistration, request: Request):
    local_request(request)
    async with agent.lock:
        ensure_research_idle()
        recipe = body.recipe.copy()
        if recipe.get('mode') in ('agent', 'hybrid') and not recipe.get('agent'):
            recipe['agent'] = agent.config.model_dump(exclude={'api_key', 'harness_api_key'})
        if recipe.get('mode') == 'policy' and not recipe.get('policy'):
            recipe['policy'] = policy.configs['smolvla'].model_dump(exclude={'api_key'})
        try:
            # Validate runtime fields before creating any persistent version.
            allowed = {'agent_api_key', 'agent_harness_api_key', 'policy_api_key', 'decision_api_key', 'decision_api_keys'}
            if set(body.credentials) - allowed:
                raise ValueError('运行时凭据仅接受 Agent、策略和决策接口的 API Key。')
            manifest = register_method(MethodRecipe.model_validate(recipe))
            method_id = manifest.get('method_id', manifest['id'])
            credentials = composition.runtime_credentials.get(method_id, {}).copy()
            credentials.update({key: value for key, value in body.credentials.items() if value})
            composition.configure_runtime(method_id, credentials)
            from .workspace_settings import save
            save(agent, policy, repair, composition)
            return manifest
        except (ValueError, FileNotFoundError) as exc:
            raise research_error(exc) from exc


@app.post('/api/research/methods/{method_id}/credentials')
async def method_credentials(method_id: str, body: dict, request: Request):
    local_request(request)
    async with agent.lock:
        ensure_research_idle()
        try:
            get_method(method_id)
            credentials = composition.runtime_credentials.get(method_id, {}).copy()
            credentials.update({key: value for key, value in body.items() if value})
            result = composition.configure_runtime(method_id, credentials)
            from .workspace_settings import save
            save(agent, policy, repair, composition)
            return result
        except (ValueError, FileNotFoundError) as exc:
            raise research_error(exc) from exc


@app.post('/api/research/start')
async def start_research(body: CompositionStart, request: Request):
    local_request(request)
    async with agent.lock:
        ensure_no_repair_validation()
        ensure_research_idle()
        try:
            return await composition.start(body.model_dump())
        except (ValueError, FileNotFoundError) as exc:
            raise research_error(exc) from exc


@app.post('/api/research/stop')
async def end_research(request: Request):
    local_request(request)
    async with agent.lock:
        await stop_research()
        return composition.snapshot()


@app.get('/api/research/protocols')
async def research_protocols():
    return list_protocols()


@app.post('/api/research/protocols')
async def save_protocol(body: ResearchProtocol, request: Request):
    local_request(request)
    async with agent.lock:
        ensure_research_idle()
        try:
            return register_protocol(body)
        except ValueError as exc:
            raise research_error(exc) from exc


@app.get('/api/research/experiments')
async def research_experiments():
    return await asyncio.to_thread(experiment_summaries)


@app.post('/api/research/experiments')
async def start_research_experiment(body: ResearchExperiment, request: Request):
    local_request(request)
    async with agent.lock:
        ensure_no_repair_validation()
        ensure_research_idle()
        try:
            # Preflight version identity before allocating a batch.
            for method_id in body.method_ids:
                resolve_research_method(method_id)
            return await research.start(body)
        except (ValueError, FileNotFoundError) as exc:
            raise research_error(exc) from exc


@app.post('/api/research/experiments/stop')
async def stop_research_experiment(request: Request):
    local_request(request)
    async with agent.lock:
        await research.stop()
        return research.state


@app.post('/api/research/promote')
async def promote_method(body: PromotionRequest, request: Request):
    local_request(request)
    async with agent.lock:
        ensure_research_idle()
        try:
            verify_method(body.candidate_id)
            return promote(body.experiment_id, body.candidate_id, body.parent_id)
        except (ValueError, FileNotFoundError) as exc:
            raise research_error(exc) from exc


@app.post('/api/research/rollback')
async def rollback_method(request: Request):
    local_request(request)
    async with agent.lock:
        ensure_research_idle()
        try:
            return rollback()
        except (ValueError, FileNotFoundError) as exc:
            raise research_error(exc) from exc


def artifact_path(run_id, relative_path):
    folder = get_run(run_id).resolve()
    path = (folder / relative_path).resolve()
    if not path.is_relative_to(folder) or not path.is_file():
        raise HTTPException(404, '记录附件不存在。')
    return path


@app.get('/api/runs/{run_id}/artifact/{relative_path:path}')
async def run_artifact(run_id: str, relative_path: str):
    return FileResponse(artifact_path(run_id, relative_path))


@app.get('/api/runs/{run_id}/episode')
async def run_episode(run_id: str):
    folder = get_run(run_id)
    summary_path = folder / 'summary.json'
    if not summary_path.exists():
        return {'available': False, 'message': '任务尚未结束，结束后可回放已记录的状态。', 'observations': [], 'trajectory_frames': 0}
    summary = json.loads(summary_path.read_text(encoding='utf-8'))
    artifacts = summary.get('artifacts', {})
    observations = []
    manifest = folder / 'observations' / 'manifest.jsonl'
    if manifest.exists():
        observations = [json.loads(line) for line in manifest.read_text(encoding='utf-8').splitlines() if line]
    checkpoint = artifacts.get('checkpoints', {}).get('initial', {})
    capabilities = (summary.get('backend') or {}).get('capabilities')
    replay_supported = capabilities is None or {'restore', 'replay_frame'}.issubset(capabilities)
    return {'available': bool(artifacts.get('trajectory') and checkpoint and replay_supported), 'run_id': run_id,
            'message': ('记录状态回放不会重新调用模型，也不代表重新执行动力学后得到相同结果。' if replay_supported else
                        '此环境未提供完整物理状态恢复和回放；仍可查看已保存的视频、观察、动作及评价记录。'),
            'method_id': summary.get('method_id'), 'observations': observations,
            'trajectory_frames': artifacts.get('trajectory_frames', 0),
            'initial_checkpoint': checkpoint.get('path'), 'metrics': summary.get('metrics'),
            'video': artifacts.get('video'),
            'video_views': artifacts.get('video_views', []),
            'artifacts': artifacts}


@app.post('/api/research/replay')
async def replay_research(body: ReplayRequest, request: Request):
    local_request(request)
    async with agent.lock:
        ensure_research_idle()
        try:
            episode = await run_episode(body.run_id)
            if not episode['available']:
                raise ValueError('此记录没有完整状态轨迹，无法在原生视图中回放。')
            if body.frame_index >= episode['trajectory_frames']:
                raise ValueError('回放帧超出记录范围。')
            checkpoint = json.loads(artifact_path(body.run_id, episode['initial_checkpoint']).read_text(encoding='utf-8'))
            with artifact_path(body.run_id, 'trajectory.jsonl').open(encoding='utf-8') as file:
                line = next(islice(file, body.frame_index, body.frame_index + 1), None)
            if line is None:
                raise ValueError('记录轨迹不完整。')
            recorded = json.loads(line)
            await worker.execute({'action': 'stop'})
            await worker.execute({'action': 'restore', 'checkpoint': checkpoint})
            value = await worker.execute({'action': 'replay_frame', 'frame': recorded})
            agent.reset_observation()
            policy.reset_observation()
            return {'ok': True, 'run_id': body.run_id, 'playback': value}
        except (ValueError, KeyError) as exc:
            raise research_error(exc) from exc


_BUNDLE_STORED_SUFFIXES = frozenset({'.mp4', '.jpg', '.jpeg', '.png', '.webp', '.webm', '.avi', '.mkv', '.zip', '.gz'})


def _build_run_bundle(folder: Path) -> Path:
    temporary = tempfile.NamedTemporaryFile(prefix='embodied-episode-', suffix='.zip', delete=False)
    path = Path(temporary.name)
    temporary.close()
    try:
        with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for file in folder.rglob('*'):
                if file.is_file() and file.resolve().is_relative_to(folder):
                    compression = zipfile.ZIP_STORED if file.suffix.lower() in _BUNDLE_STORED_SUFFIXES else zipfile.ZIP_DEFLATED
                    archive.write(file, file.relative_to(folder).as_posix(), compress_type=compression)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


@app.get('/api/runs/{run_id}/bundle')
async def run_bundle(run_id: str):
    folder = get_run(run_id).resolve()
    if not (folder / 'summary.json').is_file():
        raise HTTPException(409, '运行尚未结束，请结束后下载完整记录。')
    path = await asyncio.to_thread(_build_run_bundle, folder)
    return FileResponse(path, media_type='application/zip', filename=run_id + '.zip',
                        background=BackgroundTask(path.unlink, missing_ok=True))


@app.get('/api/frame.jpg')
async def frame():
    if worker.failure: raise HTTPException(503, worker.failure)
    if getattr(worker, '_frame_stale', False) and hasattr(worker, 'refresh_frame'):
        await worker.refresh_frame()
    with worker.lock: jpeg = worker.jpeg
    return Response(jpeg, media_type='image/jpeg', headers={'Cache-Control': 'no-store'})


@app.get('/api/stream')
async def stream(request: Request):
    from .video_delivery import delivery_limits, stream_frames
    fps, max_kbps = delivery_limits(getattr(request, 'query_params', {}))
    return StreamingResponse(
        stream_frames(request, worker, fps=fps, max_kbps=max_kbps),
        media_type='multipart/x-mixed-replace; boundary=frame',
        headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'},
    )


if os.environ.get('EMBODI_SERVE_FRONTEND', '1') != '0' and (ROOT / 'dist').exists():
    app.mount('/', StaticFiles(directory=ROOT / 'dist', html=True), name='workspace')
