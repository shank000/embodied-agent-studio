"""Fast, deterministic offline regression suite for Wave 1–2 platform optimizations."""
from __future__ import annotations

import asyncio
import base64
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import importlib
import inspect
import io
import json
import os
from pathlib import Path
import pickle
import sqlite3
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
import zipfile

from fastapi import FastAPI, HTTPException
from fastapi.requests import Request
import httpx
import numpy as np
from PIL import Image
from pydantic import SecretStr

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _tiny_jpeg_data_url(rgb: tuple[int, int, int], size: tuple[int, int] = (8, 8)) -> str:
    buf = io.BytesIO()
    Image.new('RGB', size, color=rgb).save(buf, format='JPEG', quality=85)
    return 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')


def _tiny_png_data_url(rgb: tuple[int, int, int], size: tuple[int, int] = (8, 8)) -> str:
    buf = io.BytesIO()
    Image.new('RGB', size, color=rgb).save(buf, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')


def _asgi_request(app, method: str, path: str, **kwargs) -> httpx.Response:
    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1:8000') as client:
            return await client.request(method, path, **kwargs)
    return asyncio.run(_run())


class AppCoreOptimizationTests(unittest.TestCase):
    def test_reject_product_local_execution_blocks_endpoints_without_sandbox(self):
        import server.app as server_app

        headers = {'origin': 'http://127.0.0.1:8000'}
        env_without_sandbox = {k: v for k, v in os.environ.items() if k != 'TIERACT_RESEARCH_SANDBOX'}
        with patch.dict(os.environ, env_without_sandbox, clear=True):
            r_val = _asgi_request(
                server_app.app, 'POST', '/api/repair/validate',
                json={'allow_local_code_execution': True}, headers=headers,
            )
            r_apply = _asgi_request(
                server_app.app, 'POST', '/api/repair/apply', headers=headers,
            )
            r_hp = _asgi_request(
                server_app.app, 'POST', '/api/harnesspai/start',
                json={'source': 'def run(ctx):\n    return None\n'}, headers=headers,
            )
            self.assertEqual(r_val.status_code, 403)
            self.assertEqual(r_apply.status_code, 403)
            self.assertEqual(r_hp.status_code, 403)

        with patch.dict(os.environ, {'TIERACT_RESEARCH_SANDBOX': '1'}, clear=False):
            # Guard itself allows execution when explicitly opted in.
            server_app.reject_product_local_execution()

    def test_worker_switching_resets_on_400_409_and_prespawn_failure(self):
        import server.app as server_app

        class FakeThread:
            def __init__(self, alive=True):
                self._alive = alive

            def is_alive(self):
                return self._alive

        class FakeWorker:
            def __init__(self, *, alive=True, failure=None, execute_exc=None, restart_exc=None):
                self.lock = threading.Lock()
                self.snapshot = {'ready': True, 'task': {'status': 'idle'}}
                self.switching = False
                self.failure = failure
                self.thread = FakeThread(alive)
                self._execute_exc = execute_exc
                self._restart_exc = restart_exc

            def has_active_switch(self):
                return False

            async def execute(self, payload):
                if self._execute_exc is not None:
                    raise self._execute_exc
                return {'ok': True}

            async def restart(self, engine_id):
                if self._restart_exc is not None:
                    raise self._restart_exc
                return {'ok': True}

        headers = {'origin': 'http://127.0.0.1:8000'}

        # 1) 400 invalid Idempotency-Key
        fw400 = FakeWorker()
        with patch.object(server_app, 'worker', fw400), \
             patch.object(server_app, 'ensure_research_idle'), \
             patch.object(server_app.repair, 'snapshot', return_value={'active': False}):
            r = _asgi_request(
                server_app.app, 'POST', '/api/simulators/select',
                json={'engine_id': 'mujoco'},
                headers={**headers, 'Idempotency-Key': 'invalid key with spaces!'},
            )
            self.assertEqual(r.status_code, 400)
            self.assertFalse(fw400.switching)

        # 2) 409 idempotency payload mismatch
        fw409 = FakeWorker(execute_exc=HTTPException(409, 'mismatch'))
        with patch.object(server_app, 'worker', fw409), \
             patch.object(server_app, 'ensure_research_idle'), \
             patch.object(server_app.repair, 'snapshot', return_value={'active': False}):
            r = _asgi_request(
                server_app.app, 'POST', '/api/simulators/select',
                json={'engine_id': 'mujoco'},
                headers={**headers, 'Idempotency-Key': ('valid-' 'key-12345678')},
            )
            self.assertEqual(r.status_code, 409)
            self.assertFalse(fw409.switching)

        # 3) Pre-spawn worker.restart() failure during recovery
        fw_spawn = FakeWorker(alive=False, failure='crashed', restart_exc=HTTPException(500, 'pre-spawn failure'))
        with patch.object(server_app, 'worker', fw_spawn), \
             patch.object(server_app, 'ensure_research_idle'), \
             patch.object(server_app.repair, 'snapshot', return_value={'active': False}):
            r = _asgi_request(
                server_app.app, 'POST', '/api/simulators/select',
                json={'engine_id': 'mujoco'},
                headers=headers,
            )
            self.assertEqual(r.status_code, 500)
            self.assertFalse(fw_spawn.switching)

    def test_api_state_etag_304_preserves_backend_timing_header(self):
        import server.app as server_app

        r1 = _asgi_request(server_app.app, 'GET', '/api/state')
        self.assertEqual(r1.status_code, 200)
        etag = r1.headers.get('etag')
        self.assertTrue(etag, 'GET /api/state must return ETag header')
        self.assertIn('x-tieract-backend-ms', r1.headers)

        r2 = _asgi_request(server_app.app, 'GET', '/api/state', headers={'If-None-Match': etag})
        self.assertEqual(r2.status_code, 304)
        self.assertEqual(r2.content, b'')
        self.assertEqual(r2.headers.get('etag'), etag)
        self.assertIn('x-tieract-backend-ms', r2.headers)

    def test_api_capabilities_advertises_platform_features(self):
        import server.app as server_app

        r = _asgi_request(server_app.app, 'GET', '/api/capabilities')
        self.assertEqual(r.status_code, 200)
        data = r.json()
        for key in (
            'model_api', 'model_api_adoption', 'lab_preflight', 'lab_retest',
            'libero_agent', 'state_etag', 'libero_pro', 'qwen_code', 'kimi_code',
        ):
            self.assertTrue(data.get(key), f'/api/capabilities expected {key}=True, got {data.get(key)!r}')
        self.assertTrue(data.get('video_views', {}).get('enabled'))
        self.assertTrue(data.get('preview_delivery', {}).get('fps'))
        self.assertIn('libero_pro', data.get('engines', []))


class ProcessAndLiberoBackendOptimizationTests(unittest.TestCase):
    @unittest.skipIf(os.name != 'posix', 'POSIX process-group isolation check')
    def test_process_backend_new_session_killpg_and_fast_cancel(self):
        import server.backends.process_backend as pb

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            child_pid_file = tmp / 'child.pid'
            grandchild_pid_file = tmp / 'grandchild.pid'
            worker_script = tmp / 'dummy_worker.py'
            worker_script.write_text(
                'import os, subprocess, sys, time\n'
                f'open({str(child_pid_file)!r}, "w").write(str(os.getpid()))\n'
                'gc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])\n'
                f'open({str(grandchild_pid_file)!r}, "w").write(str(gc.pid))\n'
                'time.sleep(60)\n',
                encoding='utf-8',
            )
            cancel = threading.Event()

            def _trigger_cancel():
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and not grandchild_pid_file.is_file():
                    time.sleep(0.02)
                time.sleep(0.05)
                cancel.set()

            trigger = threading.Thread(target=_trigger_cancel, daemon=True)
            trigger.start()
            started = time.monotonic()
            with patch.object(pb, 'runtime_command', return_value=[sys.executable, str(worker_script)]), \
                 patch.object(pb, 'guarded_command', side_effect=lambda cmd, **kw: cmd), \
                 pb.bind_process_lifecycle(cancel_event=cancel):
                with self.assertRaises(pb.BackendProcessError):
                    pb.ProcessBackend('libero', startup_timeout_s=30.0, command_timeout_s=5.0)
            elapsed = time.monotonic() - started
            trigger.join(timeout=2.0)

            self.assertLess(elapsed, 2.0, f'cancel_event should abort startup in <2s, took {elapsed:.2f}s')
            self.assertTrue(child_pid_file.is_file() and grandchild_pid_file.is_file())
            child_pid = int(child_pid_file.read_text(encoding='utf-8').strip())
            gc_pid = int(grandchild_pid_file.read_text(encoding='utf-8').strip())
            # Give kernel a brief moment to reap the SIGKILLed process group.
            deadline = time.monotonic() + 1.5
            for pid in (child_pid, gc_pid):
                alive = True
                while time.monotonic() < deadline:
                    try:
                        os.kill(pid, 0)
                        time.sleep(0.02)
                    except ProcessLookupError:
                        alive = False
                        break
                self.assertFalse(alive, f'Process {pid} in killed session should be dead')

    def test_load_safe_initial_states_rejects_malicious_pickle_and_prefers_npy(self):
        from server.backends.libero_backend import load_safe_initial_states

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            pwn_marker = tmp / 'pwned.txt'

            class Exploit:
                def __reduce__(self):
                    return (Path.write_text, (pwn_marker, 'hacked'))

            malicious = tmp / 'evil.pruned_init'
            with zipfile.ZipFile(malicious, 'w') as zf:
                zf.writestr('archive/data.pkl', pickle.dumps(Exploit(), protocol=2))

            with self.assertRaises((pickle.UnpicklingError, ValueError)):
                load_safe_initial_states(malicious)
            self.assertFalse(pwn_marker.exists(), 'malicious pickle payload must never execute')

            # Valid PyTorch ZIP ndarray payload loads safely without torch.load.
            valid = tmp / 'task.pruned_init'
            arr_pkl = np.array([[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]], dtype=np.float64)
            with zipfile.ZipFile(valid, 'w') as zf:
                zf.writestr('archive/data.pkl', pickle.dumps(arr_pkl, protocol=2))
            loaded = load_safe_initial_states(valid)
            np.testing.assert_allclose(loaded, arr_pkl)

            # Sibling .npy file takes precedence over .pruned_init.
            arr_npy = np.array([[9.0, 8.0, 7.0], [6.0, 5.0, 4.0]], dtype=np.float64)
            np.save(valid.with_suffix('.npy'), arr_npy)
            preferred = load_safe_initial_states(valid)
            np.testing.assert_allclose(preferred, arr_npy)


class TaskGraphAndVideoOptimizationTests(unittest.TestCase):
    def test_task_graph_events_bounded_retaining_critical_events(self):
        from server.task_graph import TaskGraph

        graph = TaskGraph('order_fulfillment')
        self.assertEqual(graph.MAX_EVENTS, 200)
        # Trigger first_achievement on red_delivered (hold_s=0.3).
        graph.update(0.0, {'red_delivered': True, 'blue_delivered': False, 'withdrawn': False})
        graph.update(0.4, {'red_delivered': True, 'blue_delivered': False, 'withdrawn': False})
        # Record a violation event.
        graph.update(0.5, {'red_delivered': True, 'blue_delivered': False, 'withdrawn': False}, violation='test_violation')
        # Generate >300 non-critical regression/re-satisfaction transitions.
        t = 1.0
        for i in range(160):
            graph.update(t, {'red_delivered': False, 'blue_delivered': False, 'withdrawn': False})
            t += 0.1
            graph.update(t, {'red_delivered': True, 'blue_delivered': False, 'withdrawn': False})
            t += 0.1

        self.assertLessEqual(len(graph.events), TaskGraph.MAX_EVENTS)
        self.assertTrue(any(e.get('first_achievement') is True for e in graph.events))
        self.assertTrue(any(e.get('type') == 'violation' for e in graph.events))
        ids = [e['id'] for e in graph.events]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(len(ids), len(set(ids)))

    def test_simulation_video_shuts_down_writer_before_stdin_and_unlinks_empty_log(self):
        from server.video import SimulationVideo

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            order = []

            class FakeWriter:
                def shutdown(self, wait=True, cancel_futures=False):
                    order.append('writer.shutdown')

            class FakeStdin:
                def close(self):
                    order.append('stdin.close')

            class FakeProcess:
                def __init__(self):
                    self.stdin = FakeStdin()

                def poll(self):
                    return 0

                def wait(self, timeout=None):
                    order.append('process.wait')
                    return 0

            vid = SimulationVideo(tmp / 'traj.mp4', enabled=True)
            vid._writer = FakeWriter()
            vid.process = FakeProcess()
            code = vid._close_process(abort=False)
            self.assertEqual(code, 0)
            self.assertIn('writer.shutdown', order)
            self.assertIn('stdin.close', order)
            self.assertLess(order.index('writer.shutdown'), order.index('stdin.close'))

            # Empty encoder log unlinked on clean finalize().
            vid2 = SimulationVideo(tmp / 'clean.mp4', enabled=True)
            vid2.metadata['frame_count'] = 2
            vid2.partial.write_bytes(b'fake-mp4-bytes')
            vid2.stderr_path.write_bytes(b'')
            with patch.object(vid2, '_close_process', return_value=0):
                meta = vid2.finalize()
            self.assertEqual(meta['status'], 'saved')
            self.assertFalse(vid2.stderr_path.exists(), '0-byte encoder log must be unlinked')

            # Non-empty encoder log preserved on clean finalize().
            vid3 = SimulationVideo(tmp / 'warn.mp4', enabled=True)
            vid3.metadata['frame_count'] = 2
            vid3.partial.write_bytes(b'fake-mp4-bytes')
            vid3.stderr_path.write_text('ffmpeg warning line\n', encoding='utf-8')
            with patch.object(vid3, '_close_process', return_value=0):
                meta3 = vid3.finalize()
            self.assertEqual(meta3['status'], 'saved')
            self.assertTrue(vid3.stderr_path.exists(), 'non-empty encoder log must be kept')


class HarnessPolicyGatewayOptimizationTests(unittest.TestCase):
    def test_execution_watchdog_in_policy_and_composition(self):
        from server.composition import CompositionController
        from server.execution import ExecutionFailure
        from server.policy import wait_for_policy_motion

        class FakeWorker:
            def __init__(self, states):
                self.lock = threading.Lock()
                self._states = list(states)
                self._idx = 0
                self.commands = []

            @property
            def snapshot(self):
                s = self._states[min(self._idx, len(self._states) - 1)]
                self._idx += 1
                return s

            async def execute(self, cmd):
                self.commands.append(cmd)
                return {'ok': True}

        # 1) Policy progressing past 60s wall time succeeds without false 60s cutoff.
        clock_ticks = iter([0.0, 25.0, 50.0, 75.0, 90.0])
        prog_states = [
            {'ready': True, 'generation': 1, 'time': 0.0, 'steps': 0, 'task': {'status': 'running', 'progress': 0.0}},
            {'ready': True, 'generation': 1, 'time': 0.5, 'steps': 10, 'task': {'status': 'running', 'progress': 0.3}},
            {'ready': True, 'generation': 1, 'time': 1.0, 'steps': 20, 'task': {'status': 'running', 'progress': 0.6}},
            {'ready': True, 'generation': 1, 'time': 1.5, 'steps': 30, 'task': {'status': 'succeeded', 'progress': 1.0}},
        ]
        w_ok = FakeWorker(prog_states)
        with patch('server.policy.asyncio.sleep', new=AsyncMock(return_value=None)):
            final = asyncio.run(wait_for_policy_motion(
                w_ok, generation=1, sim_deadline=30.0,
                timeout_s=600, stall_timeout_s=60, clock=lambda: next(clock_ticks, 95.0),
            ))
        self.assertEqual(final['task']['status'], 'succeeded')

        # 2) Stalled policy aborts with ExecutionFailure and stops worker.
        stall_clock = iter([0.0, 30.0, 65.0])
        stall_state = {'ready': True, 'generation': 1, 'time': 0.1, 'steps': 2, 'task': {'status': 'running', 'progress': 0.1}}
        w_stall = FakeWorker([stall_state, stall_state, stall_state, stall_state])
        with patch('server.policy.asyncio.sleep', new=AsyncMock(return_value=None)):
            with self.assertRaises(ExecutionFailure):
                asyncio.run(wait_for_policy_motion(
                    w_stall, generation=1, sim_deadline=30.0,
                    timeout_s=600, stall_timeout_s=60, clock=lambda: next(stall_clock, 70.0),
                ))
        self.assertIn({'action': 'stop'}, w_stall.commands)

        # 3) CompositionController._execute stalls cleanly via ExecutionWatchdog.
        comp_worker = FakeWorker([stall_state, stall_state, stall_state, stall_state, stall_state])
        ctrl = CompositionController(comp_worker)
        ctrl.log = MagicMock()
        ctrl._accepting = True
        ctrl._generation = 1
        ctrl.observation_id = 'obs-1'
        ctrl.state.update(active=True, episode_id='ep-1', step=1, action_stall_timeout_s=0.02, action_timeout_s=5.0)
        obs = {
            'episode_id': 'ep-1', 'observation_id': 'obs-1',
            'generation': 1, 'time': 0.1, 'steps': 2,
            'task': {'status': 'running', 'progress': 0.1},
        }
        cand = {'action_type': 'tcp_pose', 'pose': {'position': [0.0, 0.0, 0.2], 'quaternion': [1.0, 0.0, 0.0, 0.0]}}
        comp_result = asyncio.run(ctrl._execute(cand, obs))
        self.assertEqual(comp_result['status'], 'failed')
        self.assertEqual(comp_result['reason'], 'action_stalled')
        actions_sent = [c['action'] for c in comp_worker.commands]
        self.assertIn('stop', actions_sent)
        self.assertIn('pause', actions_sent)
        ctrl.log.write.assert_called()

    def test_uni_context_emergency_image_eviction_vs_text_overflow(self):
        from server.uni_context import ContextBudgetExceeded, UniContextOptions, select_context

        img = _tiny_jpeg_data_url((10, 20, 30), size=(640, 480))
        items = [{'type': 'message', 'role': 'user', 'content': 'Pick up the red cube.'}]
        for idx in range(18):
            cid = f'call_{idx}'
            items.append({'type': 'function_call', 'call_id': cid, 'name': 'observe', 'arguments': '{}'})
            items.append({
                'type': 'function_call_output',
                'call_id': cid,
                'output': [
                    {'type': 'input_text', 'text': f'obs {idx}'},
                    {'type': 'input_image', 'image_url': img},
                ],
            })

        opts = UniContextOptions(
            max_estimated_input_tokens=16000,
            target_estimated_input_tokens=12000,
            image_eviction_batch_size=20,
            min_recent_tool_images=2,
        )
        selected, meta = select_context({'input': items}, 'responses', options=opts)
        self.assertTrue(meta.get('emergency_image_eviction', {}).get('triggered'))
        self.assertIn('emergency_image_eviction', meta.get('reason', ''))
        kept_imgs = sum(
            1
            for it in selected['input']
            if it.get('type') == 'function_call_output' and isinstance(it.get('output'), list)
            for part in it['output']
            if isinstance(part, dict) and part.get('type') == 'input_image'
        )
        self.assertGreaterEqual(kept_imgs, 2)
        self.assertLess(kept_imgs, 18)

        # Text-only overflow must still fail closed with ContextBudgetExceeded.
        huge_text_body = {
            'input': [{'type': 'message', 'role': 'user', 'content': 'word ' * 30000}],
        }
        with self.assertRaises(ContextBudgetExceeded):
            select_context(huge_text_body, 'responses', options=opts)

    def test_provider_gateway_retry_budgets_502_504_and_code_mode_followups(self):
        import server.provider_gateway as pg
        from server.uni_context import select_context

        # Separate retry budget constants & 502/504 transient status support.
        self.assertEqual(pg.MAX_CONNECT_ATTEMPTS, 3)
        self.assertEqual(pg.MAX_HTTP_RETRIES, 2)
        self.assertEqual(pg.MAX_EMPTY_RETRIES, 1)
        self.assertEqual(pg.MAX_ZERO_BYTE_RETRIES, 1)
        self.assertIn(502, pg._HTTP_TRANSIENT_STATUSES)
        self.assertIn(504, pg._HTTP_TRANSIENT_STATUSES)

        self.assertEqual(pg._transient_rejection(502, b'<html>502 Bad Gateway</html>'), 'provider_temporarily_unavailable')
        self.assertEqual(pg._transient_rejection(504, b''), 'provider_temporarily_unavailable')
        self.assertIsNone(pg._transient_rejection(502, b'{"choices":[{"text":"partial"}]}'))
        self.assertIsNone(pg._transient_rejection(429, b'{"error":{"code":"insufficient_quota"}}'))

        # Gateway enables allow_code_mode_followups for both chat_completions and responses.
        src = inspect.getsource(pg.ProviderGateway)
        self.assertIn("allow_code_mode_followups=target_protocol in ('chat_completions', 'responses')", src)

        # Delayed code-mode tool followup succeeds when allow_code_mode_followups=True on responses.
        delayed_body = {
            'input': [
                {'type': 'message', 'role': 'user', 'content': 'Run task'},
                {'type': 'function_call', 'call_id': 'c1', 'name': 'functions__exec', 'arguments': '{"cmd":"ls"}'},
                {'type': 'message', 'role': 'assistant', 'content': 'Working...'},
                {'type': 'function_call_output', 'call_id': 'c1', 'output': 'done'},
            ]
        }
        selected, _meta = select_context(delayed_body, 'responses', allow_code_mode_followups=True)
        self.assertTrue(selected.get('input'))

    def test_lossless_image_url_bounded_lru_32(self):
        import server.provider_chat_codec as codec

        self.assertEqual(codec.LOSSLESS_IMAGE_CACHE_MAXSIZE, 32)
        codec.lossless_image_url.cache_clear()
        urls = [_tiny_png_data_url((i * 5 % 256, i * 3 % 256, i)) for i in range(40)]
        for url in urls:
            out = codec.lossless_image_url(url)
            self.assertTrue(out.startswith('data:image/webp;base64,'))
        self.assertEqual(len(codec._LOSSLESS_IMAGE_CACHE), 32)
        codec.lossless_image_url.cache_clear()

    def test_model_api_adoption_disables_router_override_on_single_model_method(self):
        from server.model_api_adoption import mount_model_api_adoption

        saved = {}

        class FakeCatalog:
            def model_connection(self, model_id):
                return (
                    {'id': model_id, 'name': 'SingleModel', 'model': 'gpt-5.2', 'revision': 3,
                     'connection_ref': {'managed': True, 'model_id': model_id, 'provider_id': 'prov-1', 'model_revision': 3, 'provider_revision': 2},
                     'max_output_tokens': 4096, 'timeout_s': 90, 'reasoning': 'medium',
                     'deepseek_thinking': 'disabled', 'reasoning_native': False},
                    {'id': 'prov-1', 'provider': 'openai', 'base_url': 'https://api.openai.com/v1', 'revision': 2},
                    SecretStr('sk-test-secret-key'),
                )

        class FakeLab:
            def __init__(self):
                self.lock = asyncio.Lock()

            def evaluation_method(self, method_id):
                return {
                    'id': method_id,
                    'recipe': {
                        'name': 'Routed Method',
                        'mode': 'agent',
                        'agent': {
                            'provider': 'openai',
                            'model': 'gpt-4.1',
                            'base_url': 'https://api.openai.com/v1',
                            'harness': 'workbench',
                            'router': {'enabled': True, 'targets': []},
                        },
                    },
                }

            def save_method(self, payload, source):
                saved['recipe'] = payload.recipe
                saved['summary'] = payload.change_summary
                return {'id': 'method-fedcba9876543210', 'recipe': payload.recipe}

        class FakeAgent:
            def __init__(self):
                self.lock = asyncio.Lock()

        subapp = FastAPI()
        mount_model_api_adoption(subapp, FakeCatalog(), lambda req: None, FakeAgent(), FakeLab(), lambda cfg: None)
        r = _asgi_request(
            subapp, 'POST', '/api/model-api/models/model-single/adopt',
            json={'destination': 'method', 'method_id': 'method-0123456789abcdef'},
        )
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertFalse(body['router_enabled'])
        self.assertFalse(saved['recipe']['agent']['router']['enabled'])

    def test_repair_default_dir_under_data_path_and_autonomy_native_router_prop(self):
        from server import autonomy_native, repair
        from server.data_paths import data_path

        self.assertEqual(repair.REPAIRS, data_path('artifacts', 'repairs'))
        ctrl = repair.RepairController()
        self.assertEqual(ctrl.repairs_dir, repair.REPAIRS)

        sig = inspect.signature(autonomy_native.run_native_session)
        self.assertIn('router', sig.parameters)
        src = inspect.getsource(autonomy_native.run_native_session)
        self.assertIn("gateway_kwargs['router'] = router", src)
        self.assertIn('ProviderGateway(config, **gateway_kwargs)', src)


class LabPricingTelemetryCommunityOptimizationTests(unittest.TestCase):
    def test_pricing_2026_12_01_soft_stale_vs_hard_valid_through(self):
        import server.pricing as pricing_mod

        with tempfile.TemporaryDirectory() as td:
            cat = pricing_mod.PriceCatalog(Path(td) / 'catalog.json')
            with patch.object(cat, 'refresh_missing'), \
                 patch.object(pricing_mod, 'utc_now', return_value='2026-12-02T00:00:00+00:00'):
                # Bundled snapshot_valid_through='2026-11-30' -> soft-stale fallback, NOT unavailable.
                soft = cat.quote({
                    'provider': 'compatible',
                    'base_url': 'https://generativelanguage.googleapis.com/v1beta/openai',
                    'model': 'gemini-4-carbon',
                })
                self.assertEqual(soft['status'], 'stale')
                self.assertTrue(soft.get('snapshot_stale'))

                # Explicit hard valid_through in the past -> unavailable.
                hard = cat.quote({
                    'provider': 'compatible',
                    'base_url': 'https://generativelanguage.googleapis.com/v1beta/openai',
                    'model': 'gemini-2.5-pro',
                })
                self.assertEqual(hard['status'], 'unavailable')

    def test_holiday_calendar_2027_registration_and_45_day_warning(self):
        from server import holiday_calendar as hc

        with tempfile.TemporaryDirectory() as td:
            empty_cache = Path(td) / 'holiday_calendars.json'
            with patch.dict(os.environ, {'TIERACT_HOLIDAY_CALENDARS': str(empty_cache)}, clear=False):
                hc.unregister_calendar('CN', 2027)
                st_before = hc.calendar_status('CN', reference_date=date(2026, 12, 1))
                self.assertTrue(st_before['warning'], 'within 45 days of year-end without 2027 must warn')
                self.assertFalse(st_before['next_year_covered'])

                jan1_2027 = datetime(2027, 1, 1, 12, 0, tzinfo=hc.CHINA_TIME)
                self.assertFalse(hc.resolve_public_holiday(jan1_2027, 'CN')['known'])

                try:
                    hc.register_calendar({
                        'region': 'CN',
                        'year': 2027,
                        'calendar_id': 'cn-national-2027-test-v1',
                        'source_url': 'https://www.gov.cn/zhengce/2027-holidays.htm',
                        'periods': [('2027-01-01', '2027-01-03')],
                    })
                    res = hc.resolve_public_holiday(jan1_2027, 'CN')
                    self.assertTrue(res['known'])
                    self.assertTrue(res['is_holiday'])
                    st_after = hc.calendar_status('CN', reference_date=date(2026, 12, 1))
                    self.assertTrue(st_after['next_year_covered'])
                    self.assertIsNone(st_after['warning'])
                finally:
                    hc.unregister_calendar('CN', 2027)

    def test_runlog_external_telemetry_empty_costs_is_unavailable_not_zero(self):
        from server.runlog import RunLog

        with tempfile.TemporaryDirectory() as td:
            log = RunLog('lab', {'external_telemetry': True}, directory=Path(td))
            log.finish({'status': 'completed'})
            summary = json.loads((log.folder / 'summary.json').read_text(encoding='utf-8'))
            self.assertEqual(summary['cost']['status'], 'unavailable')
            self.assertIsNone(summary['cost'].get('amount_usd'))

    @unittest.skipIf(os.name != 'posix', 'POSIX O_NOFOLLOW/fcntl monitor check')
    def test_monitor_lab_errors_security_counters_repeats_classify_and_skip_rewrite(self):
        from tools import monitor_lab_errors as mle

        # 1) Expanded classify() coverage.
        self.assertEqual(mle.classify('failed', 'No usable temporary directory found', {}), 'tempdir_exhaustion')
        self.assertEqual(mle.classify('failed', 'BackendProcessError: exit 137', {}), 'simulator_crash')
        self.assertEqual(mle.classify('failed', 'policy_action_timeout after 60s', {}), 'policy_action_timeout')
        self.assertEqual(mle.classify('failed', 'ValidationError for PoseAction', {}), 'schema_validation')
        self.assertEqual(mle.classify('failed', 'HTTP 504 Gateway Timeout', {}), 'model_gateway')
        self.assertEqual(mle.classify('failed', 'codex_cli session failed', {}), 'harness_session')

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            vol_root = tmp / 'volumes'
            state_dir = tmp / 'state'
            wid = 'a' * 32
            jobs_dir = vol_root / f'tieract-data-{wid}' / '_data' / 'data' / 'lab' / 'jobs'
            jobs_dir.mkdir(parents=True)

            # 2) Symlink escape blocked via O_NOFOLLOW.
            secret_target = tmp / 'host_secret.json'
            secret_target.write_text('{"id":"job-1","attempts":[{"status":"failed","error":"leak"}]}', encoding='utf-8')
            symlink_job = jobs_dir / ('job-' + 'b' * 32 + '.json')
            symlink_job.symlink_to(secret_target)

            # Real job with repeat 1, repeat 2 (identical error), and an archived previous_attempt.
            real_job = jobs_dir / ('job-' + 'c' * 32 + '.json')
            real_job.write_text(json.dumps({
                'id': 'job-' + 'c' * 32,
                'status': 'failed',
                'kind': 'benchmark',
                'attempts': [
                    {
                        'method_id': 'm1', 'task_id': 't1', 'seed': 42, 'repeat_index': 1,
                        'status': 'failed', 'error': 'HTTP 504 Gateway Timeout',
                        'previous_attempts': [
                            {'status': 'failed', 'error': 'BackendProcessError: crash', 'archived_at': '2026-11-30T00:00:00Z', 'run_id': 'r0'}
                        ],
                    },
                    {
                        'method_id': 'm1', 'task_id': 't1', 'seed': 42, 'repeat_index': 2,
                        'status': 'failed', 'error': 'HTTP 504 Gateway Timeout',
                    },
                ],
            }), encoding='utf-8')

            orig_cache = dict(mle._FILE_CACHE)
            orig_log_cache = mle._LOG_CACHE
            orig_sum_key = mle._LAST_SUMMARY_KEY
            orig_sum_written = mle._LAST_SUMMARY_WRITTEN
            try:
                mle._FILE_CACHE.clear()
                mle._LOG_CACHE = (None, {}, {}, 0)
                mle._LAST_SUMMARY_KEY = None
                mle._LAST_SUMMARY_WRITTEN = 0.0
                with patch.object(mle, 'VOLUME_ROOT', vol_root), \
                     patch.object(mle, 'STATE_DIR', state_dir), \
                     patch.object(mle, 'EVENT_LOG', state_dir / 'lab-errors.jsonl'), \
                     patch.object(mle, 'SUMMARY', state_dir / 'lab-errors-summary.json'), \
                     patch.object(mle, 'SEEN', state_dir / 'lab-errors-seen.json'), \
                     patch.object(mle, 'LOCK', state_dir / 'lab-errors-monitor.lock'), \
                     patch.object(mle, 'EXPECTED_UID', os.getuid()):
                    # collect_job directly refuses symlink.
                    s_scan, s_add = mle.collect_job(wid, symlink_job, {}, [])
                    self.assertEqual((s_scan, s_add), (0, 0))

                    first = mle.scan()
                    self.assertEqual(first['workspaces'], 1)
                    self.assertEqual(first['jobs'], 1)
                    self.assertEqual(first['attempts'], 3)  # 2 active attempts + 1 previous_attempt
                    self.assertEqual(first['new_events'], 3)  # repeat 1, repeat 2, archived prev all distinct; symlink skipped

                    # Second scan with 0 new events must NOT rewrite SEEN.
                    seen_writes = []
                    real_save_json = mle.save_json

                    def tracking_save(path, value):
                        seen_writes.append(Path(path).name)
                        return real_save_json(path, value)

                    with patch.object(mle, 'save_json', side_effect=tracking_save):
                        second = mle.scan()
                    self.assertEqual(second['new_events'], 0)
                    self.assertNotIn('lab-errors-seen.json', seen_writes)
            finally:
                mle._FILE_CACHE.clear()
                mle._FILE_CACHE.update(orig_cache)
                mle._LOG_CACHE = orig_log_cache
                mle._LAST_SUMMARY_KEY = orig_sum_key
                mle._LAST_SUMMARY_WRITTEN = orig_sum_written

    def test_lab_jobs_secrets_cleared_on_completion_and_cancel(self):
        from server.lab_jobs import LabJobs
        from server.lab_store import Store

        async def _run():
            with tempfile.TemporaryDirectory() as td:
                jobs = LabJobs(Store(Path(td)))
                # 1) Completion releases job secrets.
                done_evt = asyncio.Event()

                async def quick_op():
                    self.assertIn('sk-complete-secret', jobs.secrets)
                    done_evt.set()
                    return {'status': 'completed'}

                jobs.launch('benchmark', {}, quick_op, job_secrets=['sk-complete-secret'])
                await asyncio.wait_for(done_evt.wait(), timeout=2.0)
                await asyncio.wait_for(jobs.task, timeout=2.0)
                self.assertNotIn('sk-complete-secret', jobs.secrets)

                # 2) Cancellation releases job secrets.
                started_evt = asyncio.Event()

                async def slow_op():
                    started_evt.set()
                    while not jobs.cancelled.is_set():
                        await asyncio.sleep(0.01)

                j2 = jobs.launch('benchmark', {}, slow_op, job_secrets=['sk-cancel-secret'])
                await asyncio.wait_for(started_evt.wait(), timeout=2.0)
                self.assertIn('sk-cancel-secret', jobs.secrets)
                await jobs.stop(j2['id'])
                await asyncio.wait_for(jobs.task, timeout=2.0)
                self.assertNotIn('sk-cancel-secret', jobs.secrets)
                await jobs.close()

        asyncio.run(_run())

    def test_community_store_wal_and_single_connection_listing(self):
        from server.community import CommunityStore

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / 'community.db'
            store = CommunityStore(db_path)
            with closing(sqlite3.connect(db_path)) as con:
                mode = con.execute('PRAGMA journal_mode').fetchone()[0]
            self.assertEqual(mode.lower(), 'wal')

            for i in range(5):
                owner = f'owner-{i % 3}'
                created = store.save(owner, {
                    'title': f'Skill {i}',
                    'summary': f'Summary {i}',
                    'kind': 'prompt',
                    'license': 'MIT',
                    'content': f'Body content {i}',
                })
                store.change(owner, created['id'], 'publish', created['revision'])

            orig_db = store.db
            calls = 0

            def counting_db():
                nonlocal calls
                calls += 1
                return orig_db()

            with patch.object(store, 'db', side_effect=counting_db):
                result = store.listing('viewer-key', 'community')
            self.assertEqual(len(result['items']), 5)
            self.assertEqual(calls, 1, f'listing() should use 1 SQLite connection, used {calls}')

    def test_run_usage_reprice_updates_without_byte0_reread(self):
        from server.run_usage import UsageIndex

        with tempfile.TemporaryDirectory() as td:
            events_path = Path(td) / 'events.jsonl'
            events = [
                {'event': 'start', 'timestamp': '2026-11-30T00:00:00Z', 'data': {'provider': 'openai', 'model': 'gpt-5.2'}},
                {'event': 'inference', 'timestamp': '2026-11-30T00:00:01Z', 'data': {
                    'call_id': 'c1', 'round': 1, 'provider': 'openai', 'model': 'gpt-5.2',
                    'usage': {'input_tokens': 1000, 'output_tokens': 500},
                }},
            ]
            events_path.write_text('\n'.join(json.dumps(e) for e in events) + '\n', encoding='utf-8')

            idx = UsageIndex()

            def unpriced_call(data, row, cfg, routes):
                row['cost'] = {'status': 'unavailable'}
                row['pricing'] = {'status': 'unavailable'}

            idx.read(events_path, active=False, price_call=unpriced_call)
            offset_after_initial = idx.offset
            self.assertGreater(offset_after_initial, 0)
            self.assertEqual(idx.reprice(('gen1',), price_call=unpriced_call), 0)

            def priced_call(data, row, cfg, routes):
                row['cost'] = {'status': 'complete', 'amount_usd': 0.0123}
                row['pricing'] = {'status': 'ready', 'provider': 'openai', 'model': 'gpt-5.2'}

            # Generation bump reprices previously unpriced calls without re-reading from byte 0.
            repriced = idx.reprice(('gen2',), price_call=priced_call)
            self.assertEqual(repriced, 1)
            self.assertEqual(idx.offset, offset_after_initial)
            self.assertEqual(idx.calls['c1']['cost']['status'], 'complete')
            self.assertEqual(idx.calls['c1']['cost']['amount_usd'], 0.0123)

            # Subsequent read() keeps offset at EOF without resetting.
            with patch.object(idx, 'reset', wraps=idx.reset) as spy_reset:
                idx.read(events_path, active=False, price_call=priced_call)
                spy_reset.assert_not_called()
            self.assertEqual(idx.offset, offset_after_initial)

    def test_research_evaluation_contract_libero_without_mujoco(self):
        from server.research import evaluation_contract

        with patch.dict(sys.modules, {'mujoco': None}):
            contract = evaluation_contract('libero')
        self.assertEqual(contract['backend']['engine_id'], 'libero')
        self.assertEqual(contract['input_condition'], 'three_rgb_proprioception')


class GatewayAuthMaintenanceLedgerReleaseOptimizationTests(unittest.TestCase):
    def test_trusted_client_peer_with_x_tieract_peer_ignores_spoofed_cf_ip(self):
        from server.workspace_gateway import trusted_client_peer

        def make_req(client_ip: str, headers: dict[str, str]):
            scope = {
                'type': 'http',
                'method': 'GET',
                'path': '/',
                'headers': [(k.lower().encode(), v.encode()) for k, v in headers.items()],
                'client': (client_ip, 54321),
            }
            return Request(scope)

        # LAN mode: prefers X-TierAct-Peer and ignores spoofed CF-Connecting-IP.
        req_lan_peer = make_req('127.0.0.1', {'X-TierAct-Peer': '192.168.56.42', 'CF-Connecting-IP': '1.2.3.4'})
        self.assertEqual(trusted_client_peer(req_lan_peer, lan_origin=True), '192.168.56.42')

        req_lan_spoof = make_req('127.0.0.1', {'CF-Connecting-IP': '1.2.3.4'})
        self.assertEqual(trusted_client_peer(req_lan_spoof, lan_origin=True), '127.0.0.1')

        # Non-LAN mode: X-TierAct-Peer still wins over CF-Connecting-IP if present.
        req_pub_peer = make_req('127.0.0.1', {'X-TierAct-Peer': '10.1.2.3', 'CF-Connecting-IP': '5.6.7.8'})
        self.assertEqual(trusted_client_peer(req_pub_peer, lan_origin=False), '10.1.2.3')

    def test_workspace_gateway_csp_blob_studio_boot_css_and_immutable_assets(self):
        from server.access_gateway import AccessSettings
        from server.workspace_gateway import create_app

        class FakeManager:
            def touch(self, wid):
                return None

            def start(self, wid):
                return {'url': 'http://127.0.0.1:19000', 'status': 'running', 'error': None}

            def public_state(self, wid):
                return {'status': 'running', 'load_operation': None}

            def stop(self, wid):
                return None

            def maintain_once(self):
                return None

            def close(self):
                return None

        def upstream_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == '/studio-boot.css':
                return httpx.Response(200, text='html[data-studio-loading]{}', headers={'Content-Type': 'text/css'})
            if request.url.path == '/assets/index-12345678.js':
                return httpx.Response(200, text='export {};', headers={'Content-Type': 'application/javascript'})
            return httpx.Response(200, text='<!doctype html>', headers={'Content-Type': 'text/html'})

        with tempfile.TemporaryDirectory() as td:
            settings = AccessSettings(
                username='admin',
                password='secret-password-12345',
                origin='https://192.168.56.10:8443',
                expires_at=datetime.now(timezone.utc) + timedelta(hours=2),
                session_key='k' * 64,
            )
            gw = create_app(
                settings, directory=Path(td),
                manager=FakeManager(),
                transport=httpx.MockTransport(upstream_handler),
            )

            async def _exercise():
                transport = httpx.ASGITransport(app=gw)
                async with httpx.AsyncClient(transport=transport, base_url='https://192.168.56.10:8443') as client:
                    # Enter as guest to obtain a valid session cookie.
                    r_login = await client.post(
                        '/login/guest',
                        headers={'Origin': 'https://192.168.56.10:8443'},
                    )
                    self.assertIn(r_login.status_code, (200, 303))
                    r_css = await client.get('/studio-boot.css')
                    r_asset = await client.get('/assets/index-12345678.js')
                    r_login_js = await client.get('/login/assets/login.js')
                    r_html = await client.get('/index.html')
                    return r_css, r_asset, r_login_js, r_html

            r_css, r_asset, r_login_js, r_html = asyncio.run(_exercise())
            self.assertEqual(r_css.status_code, 200)
            csp = r_css.headers.get('content-security-policy', '')
            self.assertIn("img-src 'self' blob:", csp)
            self.assertIn("media-src 'self'", csp)
            self.assertEqual(r_asset.status_code, 200)
            self.assertEqual(r_asset.headers.get('cache-control'), 'public, max-age=31536000, immutable')
            self.assertEqual(r_login_js.status_code, 200)
            self.assertEqual(r_login_js.headers.get('cache-control'), 'public, max-age=0, must-revalidate')
            self.assertEqual(r_html.status_code, 200)
            self.assertEqual(r_html.headers.get('cache-control'), 'no-store')

    def test_workspace_auth_wal_and_atomic_visitor_quota(self):
        from server.access_gateway import AccessSettings
        from server.workspace_auth import IdentityStore

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / 'auth.db'
            settings = AccessSettings(
                username='admin',
                password='secret-password-12345',
                origin='https://192.168.56.10:8443',
                expires_at=datetime.now(timezone.utc) + timedelta(hours=2),
                session_key='s' * 64,
            )
            store = IdentityStore(db_path, settings)
            with closing(sqlite3.connect(db_path)) as con:
                mode = con.execute('PRAGMA journal_mode').fetchone()[0]
            self.assertEqual(mode.lower(), 'wal')

            store.create_guest_with_device(max_visitors=2)
            store.create_guest_with_device(max_visitors=2)
            with self.assertRaises(OverflowError):
                store.create_guest_with_device(max_visitors=2)

    def test_maintenance_allowed_pages_and_bounded_lab_errors(self):
        from server.maintenance import ALLOWED_PAGES, Presence, read_lab_errors

        self.assertIn('lab', ALLOWED_PAGES)
        self.assertIn('model-api', ALLOWED_PAGES)
        presence = Presence()
        ident = SimpleNamespace(workspace_id='ws-1', role='guest')
        presence.touch(ident, 'tab-00000001', 'lab')
        presence.touch(ident, 'tab-00000002', 'model-api')
        snap = presence.snapshot()
        ws_row = next(row for row in snap['workspaces'] if row['id'] == 'ws-1')
        self.assertIn('lab', ws_row['pages'])
        self.assertIn('model-api', ws_row['pages'])

        with tempfile.TemporaryDirectory() as td:
            log_dir = Path(td)
            (log_dir / 'lab-errors-summary.json').write_text(json.dumps({
                'scanned_at': '2026-11-30T12:00:00Z',
                'total_events': 30,
                'by_category': {'model_gateway': 30},
            }), encoding='utf-8')
            lines = [
                json.dumps({'recorded_at': f'2026-11-30T12:00:{i:02d}Z', 'category': 'model_gateway', 'error': f'err {i}'})
                for i in range(30)
            ]
            (log_dir / 'lab-errors.jsonl').write_text('\n'.join(lines) + '\n', encoding='utf-8')
            res = read_lab_errors(log_dir, max_events=20)
            self.assertIsNotNone(res)
            self.assertEqual(len(res['recent']), 20)
            self.assertEqual(res['recent'][-1]['error'], 'err 29')

    def test_resource_ledger_cpu_rollback_and_reclaim_breaks_deadlock(self):
        from tools.workspaces import resource_ledger as rl

        GIB = rl.GIB
        with tempfile.TemporaryDirectory() as td:
            # 1) CPU limit rolls back to base_cpus when set_limit raises ResourcePolicyError.
            ledger1 = rl.NativeLedger(Path(td) / 'l1.json', maximum=2, heavy_bytes=48 * GIB, base_bytes=4 * GIB,
                                      heavy_cpus=8, base_cpus=4, reserve_bytes=16 * GIB)
            cpu_calls = []

            def set_cpu(wid, cpus):
                cpu_calls.append((wid, cpus))

            def fail_mem(wid, mem_bytes):
                raise rl.ResourcePolicyError('cgroup memory raise denied')

            apps1 = {
                'ws1': {
                    'container_id': 'c1', 'limit': 4 * GIB, 'used': 1 * GIB, 'cpus': 4,
                    'processes': {101: {'pid': 101, 'ppid': 1, 'start': 100, 'cmd': 'python -m server.backends.runtime'}},
                }
            }
            res1 = ledger1.acquire(
                101, {'kind': 'native', 'engine': 'robodojo'}, apps1,
                [{'container_id': 'c1', 'limit': 4 * GIB, 'used': 1 * GIB}],
                available=90 * GIB, set_limit=fail_mem, total=121 * GIB, set_cpu_limit=set_cpu,
            )
            self.assertEqual(res1['status'], 'waiting')
            self.assertEqual(cpu_calls, [('ws1', 8), ('ws1', 4)], 'CPU must roll back to base_cpus after memory raise fails')

            # 2) reclaim_idle_limits() downsizes quiescent idle promoted workspace (48 -> 4 GiB),
            #    breaking the 96 + 4 + 44 > 121 GiB deadlock so wsC can acquire heavy memory.
            ledger2 = rl.NativeLedger(Path(td) / 'l2.json', maximum=2, heavy_bytes=48 * GIB, base_bytes=4 * GIB,
                                      heavy_cpus=8, base_cpus=4, reserve_bytes=16 * GIB)
            mem_limits = {'wsA': 48 * GIB, 'wsB': 48 * GIB, 'wsC': 4 * GIB}
            cpu_limits = {'wsA': 8, 'wsB': 8, 'wsC': 4}

            apps2 = {
                'wsA': {
                    'container_id': 'cA', 'limit': 48 * GIB, 'used': 1 * GIB, 'cpus': 8,
                    'processes': {201: {'pid': 201, 'ppid': 1, 'start': 10, 'cmd': 'uvicorn server.app:app'}},
                },
                'wsB': {
                    'container_id': 'cB', 'limit': 48 * GIB, 'used': 20 * GIB, 'cpus': 8,
                    'processes': {301: {'pid': 301, 'ppid': 1, 'start': 20, 'cmd': 'python -m server.backends.runtime robodojo'}},
                },
                'wsC': {
                    'container_id': 'cC', 'limit': 4 * GIB, 'used': 1 * GIB, 'cpus': 4,
                    'processes': {401: {'pid': 401, 'ppid': 1, 'start': 30, 'cmd': 'python -m server.backends.runtime robodojo'}},
                },
            }
            containers2 = [
                {'container_id': 'cA', 'limit': 48 * GIB, 'used': 1 * GIB},
                {'container_id': 'cB', 'limit': 48 * GIB, 'used': 20 * GIB},
                {'container_id': 'cC', 'limit': 4 * GIB, 'used': 1 * GIB},
            ]
            # wsB holds an existing active grant; wsA has NO grant and is quiescent (used 1 GiB <= 75% of 4 GiB).
            ledger2.entries['existing-b'] = {
                'id': 'existing-b', 'workspace': 'wsB', 'kind': 'native', 'engine': 'robodojo',
                'status': 'granted', 'root': '301:20', 'pid': 301, 'start': 20, 'created': 1.0, 'updated': 1.0,
            }

            def update_mem(wid, target):
                mem_limits[wid] = target
                apps2[wid]['limit'] = target
                for row in containers2:
                    if row['container_id'] == apps2[wid]['container_id']:
                        row['limit'] = target

            def update_cpu(wid, target):
                cpu_limits[wid] = target
                apps2[wid]['cpus'] = target

            res_c = ledger2.acquire(
                401, {'kind': 'native', 'engine': 'robodojo'}, apps2, containers2,
                available=95 * GIB, set_limit=update_mem, total=121 * GIB, set_cpu_limit=update_cpu,
            )
            self.assertEqual(mem_limits['wsA'], 4 * GIB, 'quiescent idle wsA must be reclaimed from 48 GiB to 4 GiB')
            self.assertEqual(cpu_limits['wsA'], 4, 'idle wsA CPU must be reclaimed to base_cpus')
            self.assertEqual(res_c['status'], 'granted', 'wsC must succeed once wsA idle commitment is reclaimed')
            self.assertEqual(mem_limits['wsC'], 48 * GIB)

    def test_prepare_release_strips_backup_and_recover_files(self):
        from tools.workspaces import prepare_release

        for excluded in (
            'app.py.bak', 'app.py.bak-20261130', 'foo.bak.1',
            '.app.recover', '.app.recover.20261130', 'file.orig', 'temp.tmp',
        ):
            self.assertTrue(prepare_release._is_excluded_staging_file(Path(excluded)), excluded)
        for kept in ('app.py', 'studio-boot.css', 'pricing_core_snapshot.json', 'backup_notes.md'):
            self.assertFalse(prepare_release._is_excluded_staging_file(Path(kept)), kept)


if __name__ == '__main__':
    unittest.main()
