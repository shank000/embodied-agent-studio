"""Append-only local run records. Public model outputs only; no credentials or hidden reasoning."""
from contextvars import ContextVar
from datetime import datetime, timezone
import base64
import hashlib
import io
import json
import math
import os
from pathlib import Path
from .data_paths import data_path
import re
import shutil
import tempfile
import time
from threading import RLock
from weakref import WeakValueDictionary
from uuid import uuid4

import numpy as np
from PIL import Image

from .artifacts import is_secret_key
from .video import SimulationVideo
from .video_views import video_camera_names

RUNS = data_path('runs')
CURRENT_LOG = ContextVar('robot_run_log', default=None)
RUN_ID = re.compile(r'^\d{8}T\d{6}-[0-9a-f]{10}$')
LIVE_RUNS = WeakValueDictionary()


class RunLog:
    def __init__(self, kind, metadata, secrets=(), directory=None, *, record_video=False, video_fps=20.):
        self.id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid4().hex[:10]
        self.folder = (directory or RUNS) / self.id
        self.folder.mkdir(parents=True, exist_ok=False)
        self.path = self.folder / 'events.jsonl'
        self.secrets = [value for value in secrets if value]
        self.metadata = {'run_id': self.id, 'kind': kind, **metadata}
        self.metadata['telemetry_schema_version'] = 'embodied-calls-v1'
        self.started_at = datetime.now(timezone.utc).isoformat()
        self._started_clock = time.monotonic()
        self._elapsed = None
        self.ended_at = None
        self.current_round = 0
        self._active_inference = {}
        self._inference_s = 0.
        self._inference_count = 0
        self._unknown_inference_count = 0
        self._call_costs = []
        self.metadata.setdefault('started_at', self.started_at)
        self._lock = RLock()
        self._events_file = self.path.open('a', encoding='utf-8', buffering=1)
        self._trajectory = None
        self._finished = False
        self._video = SimulationVideo(self.folder / 'trajectory.mp4', enabled=record_video, fps=video_fps)
        engine_id = (self.metadata.get('backend') or {}).get('engine_id')
        full_fps = 25. if engine_id == 'robodojo' else 20.
        self._video_full = SimulationVideo(self.folder / 'trajectory-full.mp4',
                                           enabled=record_video, fps=full_fps)
        self._video_views = {}
        self._video_view_source = None
        self._video_view_unavailable = set()
        self.artifacts = {'schema_version': 'embodied-run-artifacts-v1', 'observation_manifest': None,
                          'observation_count': 0, 'trajectory': None, 'trajectory_frames': 0,
                          'checkpoints': {}, 'video': self._video.metadata,
                          'video_full': self._video_full.metadata, 'video_native': self._video.metadata, 'video_views': []}
        self.write('start', self.metadata)
        LIVE_RUNS[self.id] = self

    def clean(self, value):
        if isinstance(value, dict):
            return {key: self.clean(item) for key, item in value.items()
                    if not is_secret_key(key) and key.lower() not in ('reasoning_content', 'encrypted_content', 'image_base64')}
        if isinstance(value, (list, tuple)): return [self.clean(item) for item in value]
        if isinstance(value, float) and not math.isfinite(value): return None
        if isinstance(value, str):
            for secret in self.secrets: value = value.replace(secret, '[已隐藏密钥]')
        return value

    def _close_events(self):
        handle = getattr(self, '_events_file', None)
        if handle is not None:
            try:
                if not handle.closed:
                    handle.flush()
                    handle.close()
            finally:
                self._events_file = None

    def __del__(self):
        try:
            self._close_events()
        except Exception:
            pass

    def write(self, event, data):
        if event == 'observation' and isinstance(data, dict): self.current_round = data.get('round', data.get('step', self.current_round))
        record = self.clean({'timestamp': datetime.now(timezone.utc).isoformat(), 'event': event, 'data': data})
        line = json.dumps(record, ensure_ascii=False, allow_nan=False) + '\n'
        with self._lock:
            handle = self._events_file
            if handle is not None and not handle.closed:
                handle.write(line)
                return
            if self._finished:
                with self.path.open('a', encoding='utf-8') as file:
                    file.write(line)
                return
            self._events_file = self.path.open('a', encoding='utf-8', buffering=1)
            self._events_file.write(line)

    def begin_inference(self, record, started_clock):
        with self._lock:
            self._active_inference[record['call_id']] = started_clock
            self._inference_count += 1
            self.write('inference_start', record)

    def end_inference(self, record):
        with self._lock:
            self._active_inference.pop(record['call_id'], None)
            # Legacy inference_s measures request wall time, not device compute.
            duration = record.get('inference_s')
            if (isinstance(duration, (int, float)) and not isinstance(duration, bool)
                    and math.isfinite(duration) and duration >= 0):
                self._inference_s += duration
            else:
                self._unknown_inference_count += 1
            if isinstance(record.get('cost'), dict): self._call_costs.append(record['cost'])
            self.write('inference', record)

    def record_inference_price(self, call_id, pricing, cost):
        """Append a late service tariff for a completed request without counting a new call."""
        with self._lock:
            for index, previous in enumerate(self._call_costs):
                if previous.get('call_id') != call_id:
                    continue
                if previous.get('evidence_type') == 'service_published_estimate':
                    return
                self.write('inference_price', {'call_id':call_id, 'pricing':pricing, 'cost':cost})
                self._call_costs[index] = cost
                return

    def timing_snapshot(self):
        with self._lock:
            elapsed = self._elapsed if self._elapsed is not None else time.monotonic() - self._started_clock
            active = [started for started in self._active_inference.values() if started is not None]
            inference = self._inference_s + sum(time.monotonic() - started for started in active)
            return {'started_at': self.started_at, 'ended_at': self.ended_at, 'elapsed_s': elapsed,
                    'timing': {'elapsed_wall_s': elapsed, 'inference_elapsed_s': inference,
                               'inference_calls': self._inference_count,
                               'inference_unknown_calls': self._unknown_inference_count,
                               'active_request_calls': len(active),
                               'active_session_calls': len(self._active_inference) - len(active),
                               'current_inference_s': max((time.monotonic() - started for started in active), default=0.),
                               'active_calls': len(self._active_inference)}}

    def save_observation(self, observation, step, *, phase='before', attempt=0):
        """Persist actual native cameras and text; return metadata and relative references."""
        if isinstance(step, bool) or not isinstance(step, int) or not 0 <= step <= 999999999:
            raise ValueError('观察步骤必须为非负整数。')
        if phase not in ('before', 'after'): raise ValueError('观察阶段须为 before 或 after。')
        step_name = f'{step:06d}' + ('-after' if phase == 'after' else '')
        if type(attempt) is not int or attempt < 0: raise ValueError('观察尝试编号须为非负整数。')
        if attempt: step_name += f'-attempt-{attempt}'
        cameras = observation.get('cameras', [])
        backend = observation.get('backend') or {}
        mode = backend.get('action_mode')
        declared = backend.get('camera_names',
            [] if mode == 'text' else ['front'] if mode == 'discrete' else ['front', 'side', 'wrist'])
        if (not isinstance(declared, list) or any(not isinstance(name, str)
                or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name)
                or re.fullmatch(r'CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]', name, re.I) for name in declared)
                or len({name.casefold() for name in declared}) != len(declared)):
            raise ValueError('后端 camera_names 须为安全且无重复的原生相机名称列表。')
        if mode == 'text' and declared:
            raise ValueError('文字环境不能声明原生相机。')
        if mode != 'text' and not declared:
            raise ValueError('视觉环境必须声明至少一台原生相机。')
        if not isinstance(cameras, list) or any(not isinstance(camera, dict) for camera in cameras):
            raise ValueError('原生相机观察须为对象列表。')
        names = [camera.get('name') for camera in cameras]
        if (any(not isinstance(name, str) or name not in declared for name in names)
                or len(names) != len(declared) or len(set(names)) != len(names)):
            raise ValueError(f'当前观察必须包含以下原生相机且无重复：{declared}。')
        blobs = {}
        depths = {}
        for camera in cameras:
            try:
                raw = base64.b64decode(camera['image_base64'], validate=True)
                with Image.open(io.BytesIO(raw)) as jpeg:
                    if jpeg.format != 'JPEG': raise ValueError('相机图像必须为 JPEG。')
                    jpeg.verify()
            except Exception as exc:
                raise ValueError('相机 JPEG 数据无效。') from exc
            blobs[camera['name']] = raw
            if 'depth' in camera:
                depth = camera['depth']
                try:
                    if (not isinstance(depth, dict) or depth.get('encoding') != 'npy-float32'
                            or depth.get('unit') != 'm' or not isinstance(depth.get('shape'), list)
                            or len(depth['shape']) != 2
                            or any(type(size) is not int or size <= 0 for size in depth['shape'])):
                        raise ValueError('深度须声明二维 npy-float32、米制单位和有效尺寸。')
                    data = base64.b64decode(depth['data_base64'], validate=True)
                    array = np.load(io.BytesIO(data), allow_pickle=False)
                    if (not isinstance(array, np.ndarray) or array.dtype != np.dtype('float32')
                            or list(array.shape) != depth['shape']
                            or not np.isfinite(array).all() or (array < 0).any()):
                        raise ValueError('深度必须是尺寸一致的有限非负 float32 数组，0 表示无效值。')
                    depths[camera['name']] = data
                except Exception as exc:
                    raise ValueError('相机深度数据无效。') from exc
        saved = self.clean(observation)
        for camera in saved['cameras']:
            name = camera['name']
            camera['image_ref'] = f'observations/{step_name}/{name}.jpg'
            camera['image_sha256'] = hashlib.sha256(blobs[name]).hexdigest()
            if name in depths:
                camera['depth'].pop('data_base64', None)
                camera['depth']['depth_ref'] = f'observations/{step_name}/{name}.depth.npy'
                camera['depth']['depth_sha256'] = hashlib.sha256(depths[name]).hexdigest()
        with self._lock:
            root = self.folder / 'observations'
            root.mkdir(exist_ok=True)
            destination = root / step_name
            if destination.exists(): raise FileExistsError('该步骤的观察已保存，不能覆盖。')
            staging = Path(tempfile.mkdtemp(prefix='.observation-', dir=root))
            try:
                for name, raw in blobs.items(): (staging / f'{name}.jpg').write_bytes(raw)
                for name, raw in depths.items(): (staging / f'{name}.depth.npy').write_bytes(raw)
                os.rename(staging, destination)
            finally:
                if staging.exists():
                    if not staging.resolve().is_relative_to(root.resolve()): raise ValueError('临时观察路径超出运行目录。')
                    shutil.rmtree(staging)
            record = {'step': step, 'phase': phase, 'time': saved.get('time'), 'robot': saved.get('robot'),
                      'generation': saved.get('generation'), 'cameras': saved['cameras']}
            for key in ('backend', 'environment'):
                if saved.get(key) is not None: record[key] = saved[key]
            with (root / 'manifest.jsonl').open('a', encoding='utf-8') as file:
                file.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + '\n')
            self.artifacts['observation_manifest'] = 'observations/manifest.jsonl'
            self.artifacts['observation_count'] += 1
        self._capture_observation_video(saved, blobs)
        return saved

    def _capture_observation_video(self, observation, blobs):
        if (not self._video_full.metadata['enabled']
                or self._video_full.metadata['status'] not in ('pending', 'recording')
                or not blobs):
            return
        sim_time = observation.get('time')
        if (not isinstance(sim_time, (int, float)) or isinstance(sim_time, bool)
                or not math.isfinite(sim_time)):
            return
        with self._lock:
            if self._finished:
                return
            if self._video_view_source is None:
                self._configure_video_views(list(blobs), source='observation', fps=self._video_full.metadata['fps'])
            if self._video_view_source == 'observation':
                images = {name: self._observation_rgb(blobs[name]) for name in self._video_views if name in blobs}
                self.capture_video_views(images, float(sim_time), force=True)
            raw = blobs.get('head') or next(iter(blobs.values()))
            rgb = self._observation_rgb(raw)
            if isinstance(rgb, Exception):
                return
            previous = self._video_full.metadata['status']
            self._video_full.capture(rgb, float(sim_time), force=True)
            if previous != 'failed' and self._video_full.metadata['status'] == 'failed':
                self.write('video_full_failed', self._video_full.metadata)

    @staticmethod
    def _observation_rgb(raw):
        try:
            with Image.open(io.BytesIO(raw)) as image:
                return np.asarray(image.convert('RGB'), dtype=np.uint8)
        except Exception as exc:
            return exc

    def save_checkpoint(self, checkpoint, name='initial'):
        if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name):
            raise ValueError('无效状态快照名称。')
        content = json.dumps(self.clean(checkpoint), ensure_ascii=False, allow_nan=False)
        relative = f'checkpoints/{name}.json'
        with self._lock:
            path = self.folder / relative
            path.parent.mkdir(exist_ok=True)
            with path.open('x', encoding='utf-8') as file: file.write(content)
            self.artifacts['checkpoints'][name] = {'path': relative, 'sha256': hashlib.sha256(content.encode()).hexdigest()}
        return relative

    def write_trajectory(self, frame):
        content = json.dumps(self.clean(frame), ensure_ascii=False, allow_nan=False)
        with self._lock:
            if self._finished: raise ValueError('已结束的运行不能追加轨迹。')
            if self._trajectory is None:
                self._trajectory = (self.folder / 'trajectory.jsonl').open('x', encoding='utf-8', buffering=65536)
                self.artifacts['trajectory'] = 'trajectory.jsonl'
            self._trajectory.write(content + '\n')
            self.artifacts['trajectory_frames'] += 1

    def flush_trajectory(self):
        with self._lock:
            if self._trajectory is not None: self._trajectory.flush()

    def _configure_video_views(self, names, *, source, fps):
        names = video_camera_names(names)
        if not self._video.metadata['enabled'] or len(names) < 2 or self._video_view_source is not None:
            return
        for index, name in enumerate(names):
            if source == 'native' and index == 0:
                video = self._video
                video.metadata['fps'] = fps
            else:
                video = SimulationVideo(self.folder / f'trajectory-camera-{name}.mp4', enabled=True, fps=fps)
            video.metadata.update(camera_id=name, source=source)
            self._video_views[name] = video
        self._video_view_source = source
        self.artifacts['video_views'] = [video.metadata for video in self._video_views.values()]

    def configure_video_views(self, names):
        with self._lock:
            self._configure_video_views(names, source='native', fps=min(15., self._video.metadata['fps']))

    def has_native_video_views(self):
        return self._video_view_source == 'native'

    def _active_video_views(self):
        return [video for name, video in self._video_views.items()
                if name not in self._video_view_unavailable and video.metadata['status'] in ('pending', 'recording')]

    def video_views_due(self, sim_time, *, final=False):
        with self._lock:
            if self._finished or not self.has_native_video_views():
                return ()
            due = []
            for video in self._active_video_views():
                try:
                    ready = video.due(sim_time)
                    last = video.metadata['end_sim_time']
                    if ready or (final and last is not None and sim_time > last + 1e-9):
                        due.append(video.metadata['camera_id'])
                except ValueError as exc:
                    self._fail_video_view(video, exc)
            return tuple(due)

    def _fail_video_view(self, video, error):
        if video.metadata['status'] == 'recording' and video.metadata['frame_count']:
            self._video_view_unavailable.add(video.metadata['camera_id'])
            video.metadata['capture_warning'] = str(error)[:1500]
            self.write('video_view_capture_stopped', video.metadata)
        elif video.metadata['status'] == 'pending':
            self.write('video_view_failed', video.fail(error))

    def capture_video_views(self, frames, sim_time, *, force=False):
        with self._lock:
            if self._finished:
                return
            for name, value in frames.items():
                video = self._video_views.get(name)
                if not video or name in self._video_view_unavailable or video.metadata['status'] not in ('pending', 'recording'):
                    continue
                if isinstance(value, Exception):
                    self._fail_video_view(video, value)
                    continue
                video.capture(value, sim_time, force=force)
                if video.metadata['status'] == 'failed':
                    self.write('video_view_failed', video.metadata)

    def video_due(self, sim_time):
        with self._lock:
            if self._finished or self._video_view_source == 'native': return False
            try: return self._video.due(sim_time)
            except Exception as exc:
                self.fail_video(exc)
                return False

    def video_sampling(self):
        """Read-only sampling schedule for an isolated physics process."""
        with self._lock:
            sample = {'video_enabled': self._video.metadata['status'] in ('pending', 'recording'),
                      'video_fps': self._video.metadata['fps'], 'next_video_time': self._video._next_time}
            if self._video_view_source == 'native':
                sample['video_enabled'] = False
                active = self._active_video_views()
                if active:
                    sample.update(video_view_names=[video.metadata['camera_id'] for video in active],
                                  video_view_fps=active[0].metadata['fps'],
                                  next_video_view_time=active[0]._next_time)
            return sample

    def capture_video_frame(self, rgb, sim_time):
        with self._lock:
            if self._finished: return False
            previous = self._video.metadata['status']
            captured = self._video.capture(rgb, sim_time)
            if previous != 'failed' and self._video.metadata['status'] == 'failed':
                self.write('video_failed', self._video.metadata)
            return captured

    def fail_video(self, error):
        with self._lock:
            previous = self._video.metadata['status']
            metadata = self._video.fail(error)
            if previous != 'failed' and metadata['status'] == 'failed': self.write('video_failed', metadata)
            return metadata.copy()

    def finalize_video(self):
        with self._lock:
            previous = self._video.metadata['status']
            primary = None
            for video in self._video_views.values():
                before = video.metadata['status']
                metadata = video.finalize()
                if metadata['status'] == 'saved' and primary is None:
                    primary = metadata
                    metadata['primary'] = True
                if before in ('pending', 'recording'):
                    self.write('video_view_finalized' if metadata['status'] == 'saved' else 'video_view_failed',
                               metadata)
            named_native = self._video_view_source == 'native'
            if named_native:
                native = primary or next(iter(self._video_views.values())).metadata
            else:
                native = self._video.finalize()
                if previous in ('pending', 'recording'):
                    self.write('video_finalized' if native['status'] == 'saved' else 'video_failed', native)
            full_previous = self._video_full.metadata['status']
            full = self._video_full.finalize()
            self.artifacts['video_native'] = native
            self.artifacts['video_full'] = full
            self.artifacts['video'] = (primary if named_native and primary
                                       else full if full['status'] == 'saved' else native)
            if full_previous not in ('disabled', 'saved', 'failed'):
                self.write('video_full_finalized' if full['status'] == 'saved' else 'video_full_failed', full)
            return self.artifacts['video'].copy()

    def finish(self, result):
        with self._lock:
            if self._finished: return
            cleanup_errors = []
            try: self.finalize_video()
            except Exception as exc: cleanup_errors.append({'phase': 'video', 'message': str(exc)})
            if self._trajectory is not None:
                try: self._trajectory.flush()
                except Exception as exc: cleanup_errors.append({'phase': 'trajectory_flush', 'message': str(exc)})
                try: self._trajectory.close()
                except Exception as exc: cleanup_errors.append({'phase': 'trajectory_close', 'message': str(exc)})
                finally: self._trajectory = None
            self._finished = True
            self._elapsed = time.monotonic() - self._started_clock
            self.ended_at = datetime.now(timezone.utc).isoformat()
            timing = self.timing_snapshot()
            if isinstance(result.get('timing'), dict):
                timing['timing'].update({key: value for key, value in result['timing'].items() if key != 'elapsed_wall_s'})
            result = {**result, **timing, 'artifacts': self.artifacts}
            from .costing import aggregate_costs
            costs = self._call_costs
            if self.metadata.get('kind') in ('comparison', 'research_experiment', 'subtask_router'):
                costs = list(self._call_costs) if self.metadata.get('kind')=='subtask_router' else []
                seen = set()
                for row in result.get('rows') or self.metadata.get('rows') or []:
                    child_id = row.get('run_id')
                    if not child_id or child_id in seen: continue
                    seen.add(child_id)
                    try:
                        child_summary = json.loads((run_folder(child_id) / 'summary.json').read_text(encoding='utf-8'))
                        if isinstance(child_summary.get('cost'), dict): costs.append(child_summary['cost'])
                        else: raise ValueError('子实验未记录调用时价格。')
                    except (OSError, ValueError) as exc:
                        costs.append({'status': 'unavailable', 'total_calls': 0, 'missing_calls': 1, 'call_count_incomplete': True,
                                      'warnings': [f'子实验 {child_id} 费用尚未归档：{exc}']})
            elif self.metadata.get('external_telemetry') and not costs:
                costs = [{'status': 'unavailable', 'total_calls': 0, 'missing_calls': 1,
                          'call_count_incomplete': True,
                          'warnings': ['外部执行器未记录逐调用费用；缺失费用不按零费用计算。']}]
            result['cost'] = aggregate_costs(costs)
            if cleanup_errors: result['cleanup_errors'] = cleanup_errors
            try:
                self.write('finish', result)
            except OSError as exc:
                result.setdefault('cleanup_errors', []).append({'phase': 'events_finish', 'message': str(exc)})
            finally:
                try:
                    self._close_events()
                except OSError as exc:
                    result.setdefault('cleanup_errors', []).append({'phase': 'events_close', 'message': str(exc)})
            summary = self.clean({**self.metadata, **result})
            raw_summary = json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False)
            fd, pending_name = tempfile.mkstemp(dir=self.folder, prefix='.summary-', suffix='.pending.json')
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as out:
                    out.write(raw_summary)
                    out.flush()
                    os.fsync(out.fileno())
                os.replace(pending_name, self.folder / 'summary.json')
            finally:
                if os.path.exists(pending_name):
                    os.unlink(pending_name)


def model_output(data):
    from .telemetry import model_output_evidence, note_response
    note_response(data)
    log = CURRENT_LOG.get()
    if log: log.write('model_output', model_output_evidence(data))


def run_folder(run_id):
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id): raise ValueError('无效日志编号。')
    folder = (RUNS / run_id).resolve()
    if not folder.is_relative_to(RUNS.resolve()): raise ValueError('日志路径超出运行目录。')
    if not folder.is_dir(): raise FileNotFoundError('日志不存在。')
    return folder


def safe_artifact_path(run_id, relative_path):
    folder = run_folder(run_id)
    if not isinstance(relative_path, str) or not relative_path or ':' in relative_path:
        raise ValueError('无效运行材料路径。')
    relative = Path(relative_path)
    if relative.is_absolute() or '..' in relative.parts or '\\' in relative_path:
        raise ValueError('无效运行材料路径。')
    path = (folder / relative).resolve()
    if not path.is_relative_to(folder): raise ValueError('运行材料路径超出日志目录。')
    if not path.is_file(): raise FileNotFoundError('运行材料不存在。')
    return path


def live_snapshot(log):
    """Parent controllers bind newly created children before results are read."""
    provider = getattr(log, 'snapshot_provider', None)
    snapshot = provider() if callable(provider) else log.timing_snapshot()
    return {**log.metadata, **snapshot, 'status': 'running'}


def list_runs(limit=100, offset=0, *, deleted=False):
    from .run_management import read_run_record, record_labels
    if not RUNS.exists(): return []
    result = []
    for folder in sorted(RUNS.iterdir(), reverse=True):
        if not RUN_ID.fullmatch(folder.name): continue
        if not (folder / 'summary.json').is_file() and not (folder / 'events.jsonl').is_file(): continue
        try:
            record = read_run_record(folder.name)
            record.update(record_labels(record))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            if deleted:
                continue
            stamp = folder.name[:15]
            record = {
                'run_id': folder.name, 'kind': 'unknown', 'status': 'corrupt',
                'corrupt': True, 'error': f'运行记录损坏：{exc}',
                'display_name': f'损坏记录 · {stamp}', 'default_name': f'损坏记录 · {stamp}',
                'custom_name': None, 'deleted_at': None,
            }
        if bool(record.get('deleted_at')) != deleted: continue
        result.append(record)
        if limit is not None and len(result) >= limit + offset: break
    return result[offset:] if limit is None else result[offset:offset + limit]
