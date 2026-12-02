"""Direct action-chunk policies, independent of the language-agent control loop."""
import asyncio
import base64
from copy import deepcopy
import math
import os
from pathlib import Path
from .data_paths import data_path
import subprocess
import time
from typing import Literal
from urllib.parse import urlsplit

from .workspace_network import workspace_proxy_enabled
import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from . import recovery as recovery_module
from .control import PoseAction
from .execution import ExecutionFailure, ExecutionWatchdog
from .runlog import RunLog, CURRENT_LOG, model_output
from .rounds import measured_round, round_phase
from .telemetry import track_inference, controller_timing, enter_recorded_run
from .task_verification import verify_completion, environment_success, environment_stop
from .vla_models import (
    compatible, find_installed, find_spec, infer_profile, local_policy_port,
    preferred_model, public_specs,
)

ROOT = Path(__file__).resolve().parents[1]
POLICY_KINDS = ('smolvla', 'lerobot', 'vla', 'wam')
_local_process = None
_local_processes = {}
LOCAL_POLICY_VENVS = {
    8010: ('.venv-policy', 'policy-server'),
    8011: ('.venv-policy-v07', 'policy-server-v07'),
}
LOCAL_SERVICE_STARTUP_TIMEOUT_S = 60.0


class PolicyConfig(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    kind: Literal['smolvla', 'lerobot', 'vla', 'wam'] = 'smolvla'
    model: str = Field(default='lerobot/smolvla_base', min_length=1, max_length=300)
    endpoint: str = ''
    api_key: SecretStr = SecretStr('')
    device: Literal['cuda', 'cpu'] = 'cpu'
    horizon: int = Field(default=10, ge=1, le=50)
    dt_s: float = Field(default=.05, ge=.02, le=.5)
    timeout_s: int = Field(default=120, ge=15, le=600)
    max_chunks: int = Field(default=60, ge=1, le=600)

    @model_validator(mode='after')
    def check_artifact_kind(self):
        from .policy_artifact_registry import artifact_id
        if artifact_id(self.model) and (self.kind!='smolvla' or self.endpoint):
            raise ValueError('已登记训练产物只能走本地 SmolVLA 策略侧车。')
        return self

    @field_validator('endpoint')
    @classmethod
    def valid_endpoint(cls, value):
        if not value: return ''
        parts = urlsplit(value)
        if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError('策略接口须为不含账号、密钥或参数的 HTTP(S) URL。')
        if parts.scheme == 'http' and parts.hostname not in ('localhost', '127.0.0.1', '::1'):
            raise ValueError('远程策略接口请使用 HTTPS。')
        return value.rstrip('/')


class PolicyStart(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    kind: Literal['smolvla', 'lerobot', 'vla', 'wam'] = 'smolvla'
    task: str = Field(min_length=1, max_length=2000)
    one_chunk: bool = False
    record_video: bool = False
    max_sim_time_s: float = Field(default=60, ge=1)


class PolicyOutput(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    protocol: Literal['embodied-policy-v1']
    action_type: Literal['actuator_targets', 'tcp_pose', 'native']
    robot_id: str | None = Field(default=None, min_length=1, max_length=40)
    joint_names: list[str] = Field(default_factory=list, max_length=64)
    action_names: list[str] = Field(default_factory=list, max_length=128)
    actions: list[list[float]] = Field(default_factory=list, max_length=50)
    dt_s: float = Field(default=.05, ge=.02, le=.5)
    pose: PoseAction | None = None
    model: str | None = None
    inference_s: float | None = None
    summary: str = Field(default='', max_length=2000)
    model_output: list | dict | str | None = None
    mapping: dict | None = None
    artifact_evidence: dict[str, str] | None = Field(default=None, exclude_if=lambda value: value is None)
    usage: dict | None = None
    reasoning_content: str | None = None
    thinking: str | None = None

    @model_validator(mode='after')
    def required_action(self):
        if self.action_type == 'actuator_targets' and (not self.actions or not self.joint_names):
            raise ValueError('动作块需要非空 actions 与明确的 joint_names。')
        if self.action_type == 'native' and (not self.actions or not self.action_names or self.joint_names or self.pose is not None):
            raise ValueError('原生动作块需要 actions 与 action_names；不能混用 joint_names 或 TCP pose。')
        if self.action_type == 'native' and (len(set(self.action_names)) != len(self.action_names)
                or any(not name or len(row) != len(self.action_names) for name in self.action_names for row in self.actions)):
            raise ValueError('原生动作名称须非空且唯一，每帧维度必须与 action_names 一致。')
        if self.action_type == 'tcp_pose' and self.pose is None: raise ValueError('TCP 策略输出必须包含 pose。')
        if self.pose is not None and self.robot_id:
            if self.pose.robot_id and self.pose.robot_id != self.robot_id: raise ValueError('策略外层与 TCP 动作的 robot_id 不一致。')
            self.pose = self.pose.model_copy(update={'robot_id':self.robot_id})
        return self


def policy_chunk_command(output, generation):
    command = {'action': 'policy_chunk', 'generation': generation, 'actions': output.actions,
               'dt_s': output.dt_s, 'robot_id': output.robot_id}
    if output.action_type == 'native':
        command.update(action_space='native', action_names=output.action_names)
    else:
        command['joint_names'] = output.joint_names
    return command


async def ensure_local_service(port=8010):
    global _local_process
    if port not in LOCAL_POLICY_VENVS:
        raise ValueError(f'未登记本地策略端口 {port}。')
    venv_name, log_name = LOCAL_POLICY_VENVS[port]
    base_url = f'http://127.0.0.1:{port}'
    async with httpx.AsyncClient(timeout=5, trust_env=workspace_proxy_enabled()) as client:
        try:
            response = await client.get(base_url + '/health')
            response.raise_for_status()
            if response.json().get('service') not in ('embodied-smolvla', 'embodied-local-vla'):
                raise ValueError(f'{port} 端口被其他服务占用。')
            return
        except (httpx.ConnectError, httpx.ConnectTimeout): pass
        python = ROOT / venv_name / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        if not python.exists():
            if port == 8011:
                raise ValueError(
                    '缺少 WALL-OSS/LingBot 的 LeRobot 0.7.0 插件环境；'
                    '请安装 .venv-policy-v07（见 docs/VLA_MODELS.md）。')
            raise ValueError('缺少本地策略环境；请按 docs/INSTALL.md 安装 .venv-policy。')
        from .resource_admission import guarded_command
        arguments = guarded_command([str(python), '-m', 'uvicorn', 'server.policy_service:app',
                                     '--host', '127.0.0.1', '--port', str(port), '--no-access-log'])
        out_path = data_path('artifacts', log_name + '.log')
        err_path = data_path('artifacts', log_name + '-error.log')
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open('ab') as out, err_path.open('ab') as err:
            process = subprocess.Popen(arguments,
                cwd=ROOT, stdout=out, stderr=err, creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        _local_processes[port] = process
        _local_process = process
        deadline = time.monotonic() + LOCAL_SERVICE_STARTUP_TIMEOUT_S
        while time.monotonic() < deadline:
            if process.poll() is not None:
                break
            await asyncio.sleep(.25)
            try:
                response = await client.get(base_url + '/health')
                if response.is_success and response.json().get('service') in ('embodied-smolvla', 'embodied-local-vla'):
                    return
            except (httpx.ConnectError, httpx.ConnectTimeout): pass
    # A waiting sidecar must not start later after its caller has reported failure.
    await release_local_service(port)
    raise RuntimeError(f'本地策略服务 {port} 未能在启动期限内就绪（含资源等待），请查看 artifacts/{log_name}-error.log。')


async def _terminate_local_process(process):
    if process is None:
        return False
    if process.poll() is None:
        if os.name == 'nt':
            await asyncio.to_thread(subprocess.run,
                ['taskkill', '/PID', str(process.pid), '/T', '/F'],
                capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            process.terminate()
    await asyncio.to_thread(process.wait, timeout=10)
    return True


async def release_local_service(port=None):
    """Release sidecar process trees; with no port, release both runtimes."""
    global _local_process
    ports = list(_local_processes) if port is None else [port]
    released = False
    released_processes = []
    for selected in ports:
        process = _local_processes.pop(selected, None)
        if process is not None:
            released = await _terminate_local_process(process) or released
            released_processes.append(process)
    # Preserve compatibility with tests/callers that inject _local_process.
    legacy = _local_process
    if (legacy is not None
            and all(legacy is not process for process in _local_processes.values())
            and all(legacy is not process for process in released_processes)):
        released = await _terminate_local_process(legacy) or released
    _local_process = next(reversed(_local_processes.values()), None) if _local_processes else None
    return released


def http_result(response):
    if not response.is_success:
        try: detail = response.json().get('detail', response.text)
        except ValueError: detail = response.text
        raise ValueError(f'策略服务 HTTP {response.status_code}：{detail}')
    return response.json()


def policy_task_with_feedback(task, history):
    """Keep the v1 request shape; expose only a generic rejected-completion hint."""
    if any(record.get('result', {}).get('status') == 'completion_rejected' for record in history[-8:]):
        return task + '\n环境验收反馈：环境尚未确认任务完成，请根据当前三路图像和机器人状态继续操作。'
    return task


def validate_policy_timestep(config, observation):
    """Reject an incompatible native cadence before paying for inference."""
    native = observation.get('backend', {}).get('action_mode') == 'native'
    if observation.get('backend', {}).get('engine_id') != 'robodojo' and not native: return
    name = observation.get('backend', {}).get('engine_id', '原生环境')
    interval = (observation.get('native_action_spec') or observation.get('action_space') or {}).get('dt_s') if native else None
    if interval is None: interval = observation.get('limits', {}).get('control_timestep_s', observation.get('timestep'))
    if interval is None or not math.isfinite(interval) or interval <= 0:
        raise ValueError(f'{name} 未返回有效原生控制周期，请重新加载环境。')
    ratio = config.dt_s / interval
    if ratio < 1 - 1e-6 or abs(ratio - round(ratio)) > 1e-6:
        raise ValueError(f'{name} 策略动作周期须为 {interval:g} 秒的正整数倍；当前配置为 {config.dt_s:g} 秒，请修改策略配置。')


@track_inference('policy_inference')
async def predict_policy(config, body, client=None):
    """Inference only. The episode owner controls observation and execution."""
    validate_policy_timestep(config, body.get('observation', {}))
    port = local_policy_port(config.model)
    endpoint = (f'http://127.0.0.1:{port}/predict'
                if config.kind in ('smolvla', 'lerobot') else config.endpoint)
    headers = {'Authorization': 'Bearer ' + config.api_key.get_secret_value()} if config.api_key.get_secret_value() else {}
    from .telemetry import routing_request_context
    headers.update({f'X-EmbodiWorks-{name.replace("_", "-")}': value
                    for name, value in routing_request_context().items() if isinstance(value, str)})
    if client is not None:
        response = await client.post(endpoint, json=body, headers=headers, timeout=config.timeout_s)
    else:
        async with httpx.AsyncClient(timeout=config.timeout_s, trust_env=workspace_proxy_enabled()) as session:
            response = await session.post(endpoint, json=body, headers=headers)
    try: raw = response.json()
    except ValueError: raw = {'content': response.text}
    model_output({'provider': config.kind, 'model': config.model, 'response': raw})
    result=http_result(response)
    from .policy_artifact_registry import check_receipt
    check_receipt(config.model,result)
    return result


async def warmup_policy(worker, config):
    port = local_policy_port(config.model)
    await ensure_local_service(port)
    await worker.execute({'action':'render_suspend', 'value':True})
    try:
        async with httpx.AsyncClient(timeout=600, trust_env=workspace_proxy_enabled()) as client:
            result=http_result(await client.post(
                f'http://127.0.0.1:{port}/load',
                json={'model': config.model, 'device': config.device}))
            from .policy_artifact_registry import check_receipt
            check_receipt(config.model,result)
            return result
    finally:
        if not worker.failure:
            await worker.execute({'action':'render_suspend', 'value':False})


def default_lerobot_model():
    """Prefer the installed RoboDojo π0.5 checkpoint over a remote download."""
    return preferred_model('x5_joint14') or 'Myungkyu/pi05_robodojo_vanilla_b128_60k'


def default_smolvla_model():
    return preferred_model('so101_norm6') or 'lerobot/smolvla_base'


def validate_local_model(kind, model, robot):
    """Reject a known-incompatible checkpoint before spending time loading it."""
    from .policy_artifact_registry import artifact_id, artifact_manifest
    if key := artifact_id(model):
        _,manifest=artifact_manifest(key)
        if kind!='smolvla' or manifest['robot']!=robot:
            raise ValueError('训练产物的机器人动作契约与当前本体不一致。')
        return
    spec = find_spec(model)
    if spec:
        ok, reason = compatible(spec, robot)
        if not ok:
            raise ValueError(reason)
        return
    path = Path(model)
    if path.is_dir():
        profile, reason = infer_profile(path, robot)
        if profile == 'unsupported':
            raise ValueError(reason)
        return
    if kind == 'smolvla' and robot != 'so101':
        raise ValueError('默认 SmolVLA 当前适配 SO-101。其他机器人请接入对应 VLA/WAM 策略。')
    if kind == 'lerobot' and robot not in ('arx_x5', 'so101'):
        raise ValueError('本地 LeRobot VLA 当前适配双 X5 与 SO-101；其他机器人请配置外部接口。')


async def wait_for_policy_motion(worker, generation, sim_deadline, *,
                                 timeout_s=600, stall_timeout_s=60, clock=time.monotonic):
    """Wait for policy motion using ExecutionWatchdog across all engines."""
    with worker.lock:
        initial = worker.snapshot.copy()
    watchdog = ExecutionWatchdog(
        initial, timeout_s=timeout_s, stall_timeout_s=stall_timeout_s, clock=clock)
    while True:
        await asyncio.sleep(.04)
        with worker.lock:
            current = worker.snapshot.copy()
        if not current.get('ready'):
            raise RuntimeError(current.get('error') or '仿真服务未就绪。')
        if current['generation'] != generation:
            raise RuntimeError('场景已切换，策略运行结束。')
        if current['time'] >= sim_deadline or environment_stop(current):
            await worker.execute({'action': 'stop'})
            return current
        task = current['task']
        if task['status'] == 'failed':
            raise RuntimeError(task.get('message') or task.get('title') or '仿真器拒绝执行策略动作。')
        if task['status'] not in ('running', 'settling'):
            return current
        try:
            watchdog.check(current)
        except ExecutionFailure:
            try:
                await worker.execute({'action': 'stop'})
            except Exception:
                pass
            raise


class PolicyController:
    def __init__(self, worker):
        self.worker = worker
        self.configs = {kind: PolicyConfig(kind=kind, dt_s=.04 if kind == 'lerobot' else .05,
            device='cuda' if kind == 'lerobot' else 'cpu', horizon=50 if kind == 'lerobot' else 10,
            model=default_smolvla_model() if kind == 'smolvla' else
                  default_lerobot_model() if kind == 'lerobot' else
                  kind.upper() + ' 自定义模型') for kind in POLICY_KINDS}
        self.state = {'active': False, 'status': 'idle', 'round': 0, 'message': '选择策略模型后开始。'}
        self.observation = None; self.observation_id = 0; self.task = None
        self._accepting = False
        self.retain_local_service = False
    def configure(self, config):
        if self.state['active'] and self.state.get('status') != 'repair_paused': raise ValueError('请先停止策略运行。')
        previous = self.configs[config.kind]
        if previous.endpoint == config.endpoint and not config.api_key.get_secret_value(): config.api_key = previous.api_key
        self.configs[config.kind] = config
        return self.public_config(config.kind)

    def public_config(self, kind):
        config = self.configs[kind]
        snapshot = getattr(getattr(self, 'worker', None), 'snapshot', {}) or {}
        robot = snapshot.get('model') if isinstance(snapshot, dict) else None
        return {**config.model_dump(exclude={'api_key'}),
                'has_api_key': bool(config.api_key.get_secret_value()),
                'catalog': public_specs(robot=robot)}

    def snapshot(self):
        return {**controller_timing(self.state, getattr(self, 'run_log', None)), 'observation_id': self.observation_id,
                'observation_time': self.observation['time'] if self.observation else None,
                'observation_robot': self.observation['robot'] if self.observation else None,
                'observation_cameras': [camera['name'] for camera in self.observation.get('cameras', [])] if self.observation else []}

    def reset_observation(self):
        if self.state.get('active'): raise ValueError('请先停止当前策略任务，再清除场景观察。')
        self.observation = None; self.observation_id += 1
        self.run_log = None
        self.state = {'active': False, 'status': 'idle', 'round': 0,
                      'message': '场景已重置，选择策略模型后开始。', 'history': []}

    def validate_start(self, kind, robot):
        config = self.configs[kind]
        if kind in ('smolvla', 'lerobot'):
            validate_local_model(kind, config.model, robot)
        if kind in ('vla', 'wam') and not config.endpoint: raise ValueError(f'请先配置 {kind.upper()} 推理接口。')
        with self.worker.lock: snapshot = self.worker.snapshot.copy()
        validate_policy_timestep(config, snapshot)

    async def warmup(self, kind='smolvla'):
        return await warmup_policy(self.worker, self.configs[kind])

    async def start(self, request):
        if self.state['active']: raise ValueError('已有策略任务在运行。')
        with self.worker.lock: mode = self.worker.snapshot.get('backend', {}).get('action_mode')
        if mode in ('text','discrete'):
            raise ValueError('当前环境使用原生离散命令，请使用 Agent 接管或环境动作；连续机械臂 VLA/WAM 动作块不适用于此环境。')
        with self.worker.lock: robot = self.worker.snapshot['model']
        self.validate_start(request.kind, robot)
        await self.worker.execute({'action': 'stop'})
        config = self.configs[request.kind]
        self.state = {'active': True, 'status': 'loading', 'round': 0, 'kind': request.kind, 'model': config.model,
                      'max_rounds': 1 if request.one_chunk else config.max_chunks,
                      'message': '准备策略模型。', 'task': request.task, 'history': []}
        self.task = asyncio.create_task(self.run(request, config.model_copy(deep=True)))
        self._accepting = True
        await enter_recorded_run(self.task, self.state)
        return self.snapshot()

    async def stop(self):
        self._accepting = False
        if self.task and not self.task.done():
            self.task.cancel()
            try: await self.task
            except asyncio.CancelledError: pass
        self.task = None
        if self.state.get('active'):
            self.state.update(active=False, status='stopped', message='策略已停止，迟到的推理结果不会执行。')

    async def run(self, request, config):
        started = time.monotonic(); latencies = []; frames = 0; limited = 0
        with self.worker.lock: initial = self.worker.snapshot.copy()
        log = RunLog('policy', {'model': config.model, 'provider': config.kind, 'robot': initial['model'],
            'backend': initial.get('backend'), 'session_id': initial.get('session_id'),
            'scene_id': initial.get('scene_id'), 'seed': initial.get('seed'), 'task': request.task,
            'settings': {**config.model_dump(exclude={'api_key'}), 'max_sim_time_s':request.max_sim_time_s,
                         'one_chunk':request.one_chunk, 'record_video':request.record_video}},
                         [config.api_key.get_secret_value()], record_video=request.record_video)
        self.state['run_id'] = log.id
        self.state['video_views'] = []
        self.run_log = log
        context = CURRENT_LOG.set(log)
        recording = False
        try:
            log.save_checkpoint(await self.worker.execute({'action': 'checkpoint'}))
            recording = True
            await self.worker.execute({'action': 'record_start', 'log': log})
            await self.worker.execute({'action':'run_limits', 'duration_s':request.max_sim_time_s, 'evaluator_stop':True})
            if config.kind in ('smolvla', 'lerobot'):
                self.state['message'] = '加载本地策略权重；首次下载可能需要数分钟。'
                warmed=await self.warmup(config.kind)
                if warmed.get('artifact_evidence'):
                    log.write('policy_artifact_loaded', warmed['artifact_evidence'])
            async with httpx.AsyncClient(timeout=config.timeout_s, trust_env=workspace_proxy_enabled()) as client:
                for number in range(1, self.state['max_rounds']+1):
                    with self.worker.lock: current = self.worker.snapshot.copy()
                    remaining = request.max_sim_time_s - (current['time']-initial['time'])
                    ending = environment_stop(current)
                    if ending:
                        self.state.update(ending); return
                    if remaining < config.dt_s:
                        self.state.update(status='limit', message='已达到仿真时间上限。'); return
                    async with measured_round(log, self.worker, number, self.state):
                        self.state.update(status='observing', round=number, message='采集三路相机和实际关节状态。')
                        await self.worker.execute({'action': 'pause', 'value': True})
                        self.observation = await self.worker.execute({'action': 'observe'}); self.observation_id += 1
                        obs = self.observation
                        body = {'protocol': 'embodied-policy-v1', 'model': config.model, 'device': config.device,
                                'task': policy_task_with_feedback(request.task, self.state['history']),
                                'observation': obs, 'seed': initial.get('seed',42)+number-1,
                                'reset': number == 1, 'horizon': min(config.horizon, max(1, int(remaining/config.dt_s))), 'dt_s': config.dt_s}
                        saved = log.save_observation(obs, number)
                        log.write('observation', {'round': number, 'request': body, 'observation': saved})
                        round_phase(log, 'inference')
                        self.state.update(status='thinking', message=f'{config.model} 正在预测动作块。')
                        async def infer(feedback, effective_config):
                            from .policy_artifact_registry import artifact_id
                            if artifact_id(config.model) and effective_config.model!=config.model:
                                raise ValueError('训练产物的冻结绑定不得在执行恢复时替换。')
                            attempt_body = {**body, 'model': effective_config.model, 'device': effective_config.device,
                                'horizon': min(effective_config.horizon, max(1, int(remaining/effective_config.dt_s))),
                                'dt_s': effective_config.dt_s, **({'recovery_feedback': feedback} if feedback else {})}
                            inference_start = time.monotonic()
                            raw = await predict_policy(effective_config, attempt_body, client)
                            output = PolicyOutput.model_validate(raw)
                            return raw, output, time.monotonic()-inference_start, effective_config
                        raw, output, latency, config = await recovery_module.invoke_with_recovery(
                            self, 'policy_inference', infer, obs, config)
                        if not self._accepting or asyncio.current_task().cancelling(): raise asyncio.CancelledError
                        latencies.append(latency)
                        log.write('model_output', {'round': number, 'response': raw, 'latency_s': latencies[-1]})
                        log.write('policy_action', {'round': number, 'output': output.model_dump(exclude={'reasoning_content', 'thinking'})})
                        round_phase(log, 'execution')
                        self.state.update(status='executing', message=output.summary or '执行策略动作块。', latency_s=round(latencies[-1],3))
                        if output.action_type == 'tcp_pose':
                            if output.pose.status == 'done':
                                if await verify_completion(self, self.worker, log, number,
                                        output.pose.explanation, obs['generation']): return
                                self.state['history'].append({'round': number,
                                    'result': {'status': 'completion_rejected', 'message': self.state['message']}})
                                self.state['history'] = self.state['history'][-30:]
                                continue
                            if output.pose.status == 'blocked':
                                self.state.update(status='blocked', message=output.pose.explanation); return
                            result = await self.worker.execute({'action': 'move_tcp', 'generation': obs['generation'], 'pose': output.pose.model_dump()})
                            frames += 1
                        else:
                            result = await self.worker.execute(policy_chunk_command(output, obs['generation']))
                            frames += result['frames']; limited += result['limited_targets']
                        current = await wait_for_policy_motion(
                            self.worker, obs['generation'], initial['time'] + request.max_sim_time_s)
                        await self.worker.execute({'action':'pause', 'value':True})
                        record = {'round': number, 'latency_s': latencies[-1], 'execution': result, 'evaluation': current.get('evaluation')}
                        log.write('execution', record)
                        self.state['history'].append({'round':number, 'frames': result.get('frames',1), 'limited_targets':result.get('limited_targets',0), 'latency_s':round(latencies[-1],3)})
                        self.state['history'] = self.state['history'][-30:]
                        ending = environment_stop(current)
                        if ending:
                            self.state.update(ending); return
                self.state.update(status='round_complete' if request.one_chunk else 'limit', message='本次策略运行结束；任务结果以场景评价器为准。')
        except asyncio.CancelledError:
            self.state.update(status='stopped', message='策略已停止，迟到的推理结果不会执行。'); raise
        except Exception as exc:
            message = str(getattr(exc, 'detail', exc)) or type(exc).__name__
            for key in log.secrets:
                if key: message = message.replace(key, '[已隐藏密钥]')
            self.state.update(status='error', message=message[:2400])
            error_event = {'message': message[:2400]}
            if isinstance(exc, ExecutionFailure):
                error_event.update(reason=exc.reason, details=exc.details)
            log.write('error', error_event)
        finally:
            try: await self.worker.execute({'action':'stop'})
            except Exception: pass
            if recording:
                try: await self.worker.execute({'action': 'record_stop'})
                except Exception as exc: log.write('cleanup_error', {'phase': 'recording', 'message': str(getattr(exc, 'detail', exc))})
            with self.worker.lock: final = self.worker.snapshot.copy()
            log.write('task_evaluation', {'phase': 'final', 'termination': self.state['status'],
                'engine_ready': final.get('ready', False), 'evaluation': final.get('evaluation')})
            self.state['metrics'] = {'success': environment_success(final),
                'engine_ready':final.get('ready',False),
                'wall_time_s':round(time.monotonic()-started,3), 'sim_time_s':round(final.get('time',0)-initial['time'],3),
                'inference_s': log.timing_snapshot()['timing']['inference_elapsed_s'],
                'inference_count': log._inference_count,
                'mean_inference_s': log.timing_snapshot()['timing']['inference_elapsed_s']/log._inference_count if log._inference_count else None,
                'action_frames':frames, 'limited_targets':limited, 'evaluation':final.get('evaluation')}
            try:
                if config.kind in ('smolvla', 'lerobot') and not self.retain_local_service:
                    released = await release_local_service()
                    log.write('resources', {'local_service_released':released})
            except Exception as exc:
                self.state.update(status='error', message=f'本地策略进程未能释放：{exc}')
                log.write('error', {'phase':'cleanup', 'message':self.state['message']})
            finally:
                self.state['active'] = False
                self._accepting = False
                try:
                    log.finish({'status':self.state['status'], 'message':self.state['message'], 'metrics':self.state['metrics']})
                    self.state['video'] = log.artifacts.get('video', {}).copy()
                    self.state['video_views'] = deepcopy(log.artifacts.get('video_views', []))
                finally: CURRENT_LOG.reset(context)
