"""JSON-lines entry point for allowlisted native engines in isolated environments."""
from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
from pathlib import Path
import sys
import traceback


def image_png(rgb):
    from PIL import Image
    import numpy as np
    value = np.asarray(rgb)
    if value.dtype != np.uint8 or value.ndim != 3 or value.shape[2] != 3 or not all(value.shape[:2]):
        raise ValueError('视频帧必须为非空 uint8 RGB 图像。')
    output = io.BytesIO()
    Image.fromarray(value).save(output, 'PNG')
    return base64.b64encode(output.getvalue()).decode('ascii')


def video_view_packet(simulation, names):
    from PIL import Image
    from server.video_views import render_video_views
    import numpy as np

    frames, errors = {}, {}
    for name, value in render_video_views(simulation, names).items():
        try:
            if isinstance(value, Exception):
                raise value
            rgb = np.asarray(value)
            if rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[2] != 3 or not all(rgb.shape[:2]):
                raise ValueError('视频帧必须为非空 uint8 RGB 图像。')
            image = Image.fromarray(rgb)
            image.thumbnail((640, 480))
            out = io.BytesIO()
            image.save(out, 'JPEG', quality=88)
            frames[name] = base64.b64encode(out.getvalue()).decode('ascii')
        except Exception as exc:
            errors[name] = f'{type(exc).__name__}: {exc}'[:1500]
    return {'video_jpeg': frames, 'video_errors': errors}


def native_state(simulation):
    from server.video_views import video_camera_names
    state = {**simulation.state(), 'render_suspended': simulation.render_suspended, 'ready': True}
    if names := video_camera_names(getattr(simulation, 'video_camera_names', ())):
        state['video_camera_names'] = list(names)
    return state


class Samples:
    """Collect physics samples only while the parent is recording an episode."""
    def __init__(self, simulation, recording):
        if recording is not None and not isinstance(recording, dict):
            raise ValueError('录制采样配置必须为对象。')
        self.simulation = simulation
        self.enabled = recording is not None
        self.values = []
        from server.video_views import video_camera_names
        config = recording or {}
        self.video_names = video_camera_names(config.get('video_view_names', ()))
        self.video_view_fps = config.get('video_view_fps', 15.)
        self.next_video_view_time = config.get('next_video_view_time')
        if self.video_names:
            self._validate_schedule(self.video_view_fps, self.next_video_view_time)
        self.video_enabled = bool(config.get('video_enabled', False))
        self.fps = config.get('video_fps', 20.)
        self.next_time = config.get('next_video_time')
        if self.video_enabled:
            self._validate_schedule(self.fps, self.next_time)

    @staticmethod
    def _validate_schedule(fps, next_time):
        if type(fps) not in (float, int) or not math.isfinite(fps) or not 1 <= fps <= 60:
            raise ValueError('视频帧率须为 1–60 fps。')
        if next_time is not None and (type(next_time) not in (float, int) or not math.isfinite(next_time)):
            raise ValueError('视频采样时间须为有限数值。')

    @staticmethod
    def _next_tick(current, next_time, fps):
        if next_time is None:
            return current + 1. / fps
        ticks = math.floor((current - next_time) * fps + 1e-7) + 1
        return next_time + max(1, ticks) / fps

    def capture(self):
        if not self.enabled:
            return
        trajectory = self.simulation.trajectory_frame()
        sample = {'trajectory': trajectory}
        current = trajectory['time']
        if self.video_enabled and (self.next_time is None or current >= self.next_time - 1e-9):
            try:
                render = getattr(self.simulation, 'render_video_rgb', None) or self.simulation.render_rgb
                sample['png_base64'] = image_png(render())
                self.next_time = self._next_tick(current, self.next_time, self.fps)
            except Exception as exc:
                # A video encoder/render failure must not discard the trajectory.
                sample['rgb_error'] = f'{type(exc).__name__}: {exc}'
                self.video_enabled = False
        if self.video_names and (self.next_video_view_time is None or current >= self.next_video_view_time - 1e-9):
            packet = video_view_packet(self.simulation, self.video_names)
            sample.update(packet)
            self.video_names = tuple(name for name in self.video_names if name not in packet['video_errors'])
            self.next_video_view_time = self._next_tick(current, self.next_video_view_time, self.video_view_fps)
        self.values.append(sample)


def dispatch(simulation, operation, payload):
    samples = None
    if operation == 'command':
        result = simulation.command(payload)
    elif operation == 'step':
        result = simulation.step()
    elif operation == 'advance':
        steps = payload.get('steps')
        if isinstance(steps, bool) or not isinstance(steps, int) or not 0 <= steps <= 10000:
            raise ValueError('物理批次须为 0–10000 步。')
        samples = Samples(simulation, payload.get('recording'))
        advanced = 0
        for _ in range(steps):
            if simulation.paused:
                break
            # A native backend can explicitly decline a tick while preserving
            # its task status (for example an IK rejection with no motion).
            if simulation.step() is False:
                break
            advanced += 1
            samples.capture()
        result = {'advanced': advanced}
    elif operation == 'verify_task':
        samples = Samples(simulation, payload.get('recording'))
        result = simulation.verify_task(payload['generation'], on_step=samples.capture if samples.enabled else None)
    elif operation == 'render':
        result = {'jpeg_base64': base64.b64encode(simulation.render()).decode('ascii')}
    elif operation == 'render_rgb':
        result = {'png_base64': image_png(simulation.render_rgb())}
    elif operation == 'render_video_views':
        from server.video_views import video_camera_names
        result = video_view_packet(simulation, video_camera_names(getattr(simulation, 'video_camera_names', ())))
    elif operation == 'checkpoint':
        result = simulation.checkpoint()
    elif operation == 'trajectory_frame':
        result = simulation.trajectory_frame()
    elif operation == 'replay_frame':
        result = simulation.replay_frame(payload)
    elif operation == 'close':
        simulation.close()
        return {'result': None, 'state': {'ready': False}}
    else:
        raise ValueError(f'未知仿真进程操作：{operation}')
    response = {'result': result, 'state': native_state(simulation)}
    if samples is not None and samples.enabled:
        response['samples'] = samples.values
    return response


def error_payload(error):
    """Keep the original native error plus its reproducible instance context."""
    original = str(error)
    notes = [note for note in getattr(error, '__notes__', []) if isinstance(note, str)]
    return {'type': type(error).__name__, 'message': '\n'.join([original, *notes]),
            'original_message': original, 'notes': notes}


def validate_initial_selection(engine, selection):
    """Data-only constructor selection for isolated research Kit reloads."""
    allowed = {'model_id', 'scene_id', 'task_id', 'seed'}
    if engine not in ('robodojo', 'omnigibson') or not isinstance(selection, dict) or set(selection) - allowed:
        raise ValueError('initial-selection 只接受 RoboDojo/OmniGibson 的 model_id/scene_id/task_id/seed。')
    for key, value in selection.items():
        if key == 'seed':
            if type(value) is not int or not 0 <= value <= 4294967295:
                raise ValueError('seed 必须为 0–4294967295 的整数。')
        elif not isinstance(value, str) or not 1 <= len(value) <= 128:
            raise ValueError(f'{key} 必须为非空 ID。')
    return selection.copy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine', choices=['mujoco4','genesis','maniskill','libero','libero_pro','alfworld','alfworld_thor','ai2thor','isaac','isaacsim','robocasa365','robodojo','omnigibson'], required=True)
    parser.add_argument('--generation-base', type=int, default=0)
    parser.add_argument('--initial-selection')
    arguments = parser.parse_args()
    # Native libraries may print directly to fd 1, bypassing redirect_stdout.
    # Keep a separate copy for protocol messages before importing the engine.
    sys.stdout.flush()
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), 'w', encoding='utf-8', buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())

    def send(value):
        protocol.write(json.dumps(value, ensure_ascii=False, allow_nan=False) + '\n')
        protocol.flush()

    simulation = None
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from server.backends.native_lifecycle import startup_error_boundary
    with startup_error_boundary():
        try:
            if arguments.generation_base < 0:
                raise ValueError('generation-base 必须为非负整数。')
            import importlib
            from server.simulators import RUNTIMES
            _, _, module_name, class_name, _ = RUNTIMES[arguments.engine]
            module = importlib.import_module('server.backends.'+module_name)
            selection = (validate_initial_selection(arguments.engine, json.loads(arguments.initial_selection))
                         if arguments.initial_selection is not None else {})
            simulation = getattr(module, class_name)(**selection)
            simulation.generation += arguments.generation_base
            send({'id': 0, 'ok': True, 'state': native_state(simulation)})
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            # Flush the original type/message before any native fast shutdown.
            send({'id': 0, 'ok': False, 'error': error_payload(exc)})
            if simulation is not None:
                simulation.close()
            return 1
    try:
        for line in sys.stdin.buffer:
            request_id = None
            operation = None
            try:
                request = json.loads(line)
                if not isinstance(request, dict) or type(request.get('id')) is not int or not isinstance(request.get('op'), str) or not isinstance(request.get('payload'), dict):
                    raise ValueError('请求须包含整数 id、字符串 op 和对象 payload。')
                request_id, operation = request['id'], request['op']
                response = dispatch(simulation, operation, request['payload'])
                send({'id': request_id, 'ok': True, **response})
                if operation == 'close':
                    simulation = None
                    break
            except ValueError as exc:
                send({'id': request_id, 'ok': False, 'error': {**error_payload(exc), 'type': 'ValueError'},
                      'state': native_state(simulation)})
            except Exception as exc:
                traceback.print_exc(file=sys.stderr)
                send({'id': request_id, 'ok': False, 'error': error_payload(exc)})
                return 1
    finally:
        if simulation is not None:
            simulation.close()
        protocol.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
