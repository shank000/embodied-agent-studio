"""Official actor.v3 service backed by the installed LeRobot π0.5 sidecar."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import threading
from typing import Any
from urllib.parse import urlsplit

import httpx

from . import policy as policy_module
from .vla_models import find_installed, find_spec

ROOT = Path(__file__).resolve().parents[1]
POLICY_PORT = 8010
POLICY_URL = f'http://127.0.0.1:{POLICY_PORT}'


def _run_async(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    result: dict[str, Any] = {}
    error: list[BaseException] = []

    def runner():
        try:
            result['value'] = asyncio.run(coro)
        except BaseException as exc:
            error.append(exc)

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    thread.join()
    if error:
        raise error[0]
    return result.get('value')


def _checkpoint_path(model: str | Path) -> Path:
    value = Path(model).expanduser()
    if value.is_dir():
        candidates = [value] if (value / 'config.json').is_file() else []
        candidates.extend(path.parent for path in sorted(value.glob('**/config.json')))
        if len(candidates) == 1:
            return candidates[0].resolve()
        if not candidates:
            raise ValueError(f'本地 actor 检查点缺少 config.json：{value}')
        raise ValueError('本地 actor 模型路径包含多个检查点；请直接指向所需 checkpoint 目录。')
    spec = find_spec(model)
    installed = find_installed(spec) if spec else None
    if installed is None:
        raise ValueError(
            '本地 actor 模型未安装。请选择已下载的 RoboDojo π0.5 检查点，'
            '或配置外部 actor.v3 服务地址。')
    return installed.resolve()


def checkpoint_identity(path: str | Path) -> tuple[str, str]:
    """Return a stable manifest digest without re-reading multi-GB weights."""
    root = _checkpoint_path(path)
    manifest = root / 'SHA256SUMS'
    if manifest.is_file():
        digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
        return str(root), digest
    digest = hashlib.sha256()
    files = sorted(item for item in root.rglob('*') if item.is_file())
    for item in files:
        digest.update(str(item.relative_to(root)).encode() + b'\0')
        with item.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
    return str(root), digest.hexdigest()


def ensure_policy_service():
    """Reuse the shared policy sidecar via policy.py (guarded_command + data_path)."""
    try:
        with httpx.Client(timeout=2, trust_env=False) as client:
            response = client.get(POLICY_URL + '/health')
            if response.is_success and response.json().get('service') in (
                    'embodied-smolvla', 'embodied-local-vla'):
                return False
    except (httpx.HTTPError, ValueError):
        pass
    previous = policy_module._local_processes.get(POLICY_PORT)
    _run_async(policy_module.ensure_local_service(POLICY_PORT))
    current = policy_module._local_processes.get(POLICY_PORT)
    return current is not None and current is not previous


def _profile():
    from uni_robot_agent.integrations.robodojo.actor_profiles import x5_joint_profile
    return x5_joint_profile(['head', 'left_wrist', 'right_wrist'], 50)


@dataclass
class PolicySession:
    client: httpx.Client
    sequence: int = 0

    def close(self):
        self.client.close()


class LeRobotActorBackend:
    """One actor.v3 backend over the existing local LeRobot HTTP service."""

    def __init__(self, model: str | Path, *, device: str = 'cuda', timeout_s: float = 600):
        from uni_robot_agent.services.actor.contracts import ActorInfo

        path, digest = checkpoint_identity(model)
        self.model_path = path
        self.device = device
        self.timeout_s = timeout_s
        self.profile = _profile()
        identity = hashlib.sha256(json.dumps({
            'model_path': path, 'checkpoint_sha256': digest,
            'profile': self.profile.model_dump(mode='json'), 'runtime': 'lerobot_http',
        }, sort_keys=True).encode()).hexdigest()
        self.info = ActorInfo(
            model='pi05-community', runtime='lerobot_http', model_id=identity,
            checkpoint_sha256=digest, model_config_name='robodojo-pi05-community/50x14',
            profile=self.profile, policy_rng_seed=0,
        )
        self._owned_policy_process = None

    def create_session(self):
        previous = policy_module._local_processes.get(POLICY_PORT)
        started = ensure_policy_service()
        current = policy_module._local_processes.get(POLICY_PORT)
        if started is True or (current is not None and current is not previous):
            self._owned_policy_process = current
        # The first /predict lazily loads the checkpoint inside the sidecar.
        # Session creation must stay cheap so the harness can publish readiness
        # before a multi-GB model load.
        return PolicySession(httpx.Client(base_url=POLICY_URL, timeout=self.timeout_s, trust_env=False))

    def close_session(self, state):
        if state is not None:
            state.close()

    def predict_batch(self, requests):
        from uni_robot_agent.services.actor.contracts import NumericChunk

        results = []
        for work in requests:
            try:
                results.append(self._predict(work.state, work.observation))
            except Exception as error:  # noqa: BLE001 - actor receipts carry the failure.
                results.append(error)
        return results

    def _predict(self, session: PolicySession, observation):
        from uni_robot_agent.services.actor.contracts import NumericChunk

        state = list(observation.state)
        if len(state) != 14:
            raise ValueError('actor observation must contain 14 X5 joint/gripper values')
        image_names = {
            'head': 'head', 'left_wrist': 'left_wrist', 'right_wrist': 'right_wrist',
            'cam_high': 'head', 'cam_left_wrist': 'left_wrist', 'cam_right_wrist': 'right_wrist',
        }
        cameras = []
        for name in self.profile.cameras:
            image = observation.images.get(name)
            if image is None:
                raise ValueError(f'actor observation is missing camera {name}')
            cameras.append({'name': image_names.get(name, name), 'image_base64': image.data})
        robots = [
            {
                'id': 'arm1',
                'joints': [
                    {'name': f'joint{index + 1}', 'position_rad': float(value)}
                    for index, value in enumerate(state[:6])
                ],
                'gripper': {'position': float(state[6]), 'target_open_fraction': float(state[6])},
            },
            {
                'id': 'arm2',
                'joints': [
                    {'name': f'joint{index + 1}', 'position_rad': float(value)}
                    for index, value in enumerate(state[7:13])
                ],
                'gripper': {'position': float(state[13]), 'target_open_fraction': float(state[13])},
            },
        ]
        response = session.client.post('/predict', json={
            'protocol': 'embodied-policy-v1',
            'model': self.model_path,
            'device': self.device,
            'task': observation.instruction,
            'observation': {'robots': robots, 'cameras': cameras},
            'seed': self.info.policy_rng_seed + session.sequence,
            'reset': session.sequence == 0,
            'horizon': self.profile.action_horizon,
            'dt_s': 1.0 / self.profile.control_frequency_hz,
        })
        if not response.is_success:
            try:
                detail = response.json().get('detail', response.text)
            except ValueError:
                detail = response.text
            raise RuntimeError(f'本地 π0.5 推理失败（HTTP {response.status_code}）：{detail}')
        body = response.json()
        if (not isinstance(body, dict) or body.get('protocol') != 'embodied-policy-v1'
                or body.get('action_type') != 'actuator_targets' or body.get('model') != self.model_path):
            raise ValueError('actor 推理响应与请求的模型或动作协议不一致；未执行动作。')
        actions = body.get('actions')
        if not isinstance(actions, list) or len(actions) != self.profile.action_horizon:
            raise ValueError(
                f'本地 π0.5 返回的动作块长度应为 {self.profile.action_horizon}，'
                f'实际为 {len(actions) if isinstance(actions, list) else "非数组"}。')
        for row in actions:
            if not isinstance(row, list) or len(row) != len(self.profile.action_fields):
                raise ValueError('本地 π0.5 返回的动作维度不是 14 维。')
            if any(type(value) not in (int, float) or not math.isfinite(value) for value in row):
                raise ValueError('actor 返回了无效的关节数值；未执行动作。')
        session.sequence += 1
        return NumericChunk(actions=actions, evidence={
            'runtime': 'lerobot_http',
            'model': body.get('model'),
            'inference_s': body.get('inference_s'),
            'checkpoint_sha256': self.info.checkpoint_sha256,
        })

    def close(self):
        process = self._owned_policy_process
        self._owned_policy_process = None
        if process is not None and policy_module._local_processes.get(POLICY_PORT) is process:
            try:
                _run_async(policy_module.release_local_service(POLICY_PORT))
            except Exception:
                pass


def review_config(config: dict[str, Any], api_key: str) -> tuple[dict[str, Any] | None, str | None]:
    """Resolve the official Responses reviewer from the configured model endpoint."""
    if not config.get('autonomy_actor_review', True):
        return None, 'reviewer disabled'
    if not api_key:
        return None, 'reviewer has no model API key'
    provider = config.get('provider')
    base_url = str(config.get('base_url') or '').rstrip('/')
    model = config.get('autonomy_actor_review_model') or config.get('model')
    if provider == 'openai':
        adapter = 'passthrough.responses'
    elif provider == 'compatible':
        host = (urlsplit(base_url).hostname or '').lower()
        if host == 'api.deepseek.com':
            adapter = 'deepseek.chat_completions'
        elif host in ('api.moonshot.cn', 'api.moonshot.ai'):
            adapter = 'moonshot.chat_completions'
        elif host == 'aliyuncs.com' or host.endswith('.aliyuncs.com'):
            adapter = 'aliyun.chat_completions'
        else:
            return None, 'reviewer requires a Responses-compatible endpoint or a supported vendor adapter'
    else:
        return None, 'reviewer requires an API model; Codex local login and Messages-only endpoints are not inherited'
    if not base_url:
        return None, 'reviewer model endpoint is empty'
    return {
        'enabled': True, 'model': model or 'reviewer',
        'base_url': base_url, 'api_key': api_key, 'adapter': adapter,
    }, None

