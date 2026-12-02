"""Robot tools for one autonomous CLI session; the workbench owns execution."""
from __future__ import annotations

import asyncio
from copy import deepcopy
import json
import time

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .actions import EnvironmentAction, NativeAction, PoseAction
from .harnesspai_primitives import call_tool
from . import policy as policy_module
from .policy import PolicyOutput, policy_chunk_command, predict_policy
from .rounds import measured_round, round_phase
from .execution import ExecutionWatchdog, ExecutionFailure, execution_result
from .recovery import recover_execution, execution_recovered
from .runlog import CURRENT_LOG
from .task_verification import environment_stop, environment_success, public_feedback, verify_completion
from .uni_libero_profile import UNI_HARNESSES, UNI_LIBERO_HARNESS


class _Arguments(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)


class _ObservationArguments(_Arguments):
    observation_id: int = Field(ge=1)


class _ObserveArguments(_Arguments):
    calibrated: bool = False


class _ActionArguments(_ObservationArguments):
    action: dict


class _ArmStepArguments(_ObservationArguments):
    generation: int = Field(ge=0)
    arms: dict = Field(min_length=1, max_length=2)


class _PolicyArguments(_ObservationArguments):
    instruction: str = Field(min_length=1, max_length=2000)


class _PolicyChunkArguments(_Arguments):
    generation: int = Field(ge=0)
    robot_id: str = Field(min_length=1, max_length=40)
    joint_names: list[str] = Field(min_length=7, max_length=14)
    actions: list[list[float]] = Field(min_length=1, max_length=50)
    dt_s: float | None = Field(default=None, ge=.04, le=.5)

    @model_validator(mode='after')
    def action_shape(self):
        widths={len(row) for row in self.actions}
        if widths not in ({7}, {14}) or any(len(row)!=len(self.joint_names) for row in self.actions):
            raise ValueError('内部关节动作块须为 7 维单臂或 14 维双臂，并与 joint_names 一致。')
        return self


class _ToolArguments(_PolicyArguments):
    name: str = Field(pattern=r'^[a-z][a-z0-9_]{0,39}$')
    input: dict = Field(default_factory=dict)


class _PlanArguments(_Arguments):
    steps: list[str] = Field(min_length=1, max_length=64)
    current_step: int = Field(ge=0)
    reason: str = Field(default='', max_length=2000)


class _FinishArguments(_ObservationArguments):
    explanation: str = Field(default='请求环境验收当前任务。', max_length=2000)


class RobotToolSession:
    """Serialize tools against one controller, with immutable observation IDs.

    A CLI is permitted to choose tools and repeat them; it never receives the
    simulator object, external model credentials or privileged evaluator state.
    """

    _schemas = {'observe': _ObserveArguments, 'execute_action': _ActionArguments,
                'run_policy': _PolicyArguments, 'call_tool': _ToolArguments,
                'update_plan': _PlanArguments, 'verify_task': _FinishArguments,
                'finish': _FinishArguments}
    _internal_schemas = {'policy_chunk': _PolicyChunkArguments, 'arm_step': _ArmStepArguments}

    def __init__(self, owner, config, log, initial_state, policy_config=None):
        self.owner, self.config, self.log = owner, config, log
        self.worker = owner.worker
        self.initial_state = deepcopy(initial_state)
        self.policy_config = policy_config.model_copy(deep=True) if policy_config is not None else None
        self._tools = {tool.name: tool.model_copy(deep=True) for tool in config.autonomy_tools}
        if len(self._tools) != len(config.autonomy_tools):
            raise ValueError('自主工具名称必须唯一。')
        self.secrets = [tool.api_key.get_secret_value() for tool in self._tools.values()]
        if self.policy_config is not None: self.secrets.append(self.policy_config.api_key.get_secret_value())
        self.secrets = [secret for secret in self.secrets if secret]
        self.log.secrets.extend(secret for secret in self.secrets if secret not in self.log.secrets)
        self._lock = asyncio.Lock()
        self._tasks = set()
        self._closed = self._terminal = False
        self._number = 0
        self._observation = None
        self._observation_id = int(getattr(owner, 'observation_id', 0))
        self._last_saved = None
        self._last_saved_observation_id = None
        self._policy_calls = 0
        self._local_policy_process = None
        self._local_policy_ready = False
        self.tool_time_s = 0.
        self.finished = asyncio.Event()

    def _snapshot(self):
        with self.worker.lock: return deepcopy(self.worker.snapshot)

    def _action_type(self):
        mode = (self.initial_state.get('backend') or {}).get('action_mode')
        return EnvironmentAction if mode in ('text', 'discrete') else NativeAction if mode == 'native' else PoseAction

    def tools(self):
        descriptions = {
            'observe': 'Read synchronized public camera images and robot state. Returns observation_id and the native action schema; no privileged object poses.',
            'execute_action': 'Execute one validated action bound to the latest observation_id, wait for physical feedback, then return a new observation. Use the supplied action schema and motion limits.',
            'run_policy': 'Ask the configured VLA/WAM/SmolVLA for one action chunk, validate and execute it, then return new feedback. Does not start another task. The configured max_chunks budget counts policy requests, including failed requests; other robot tools remain available when it is exhausted.',
            'call_tool': 'Call a configured perception/decision model on the latest observation. Returns its result without moving the robot. Available tools: ' + json.dumps([
                {'name': tool.name, 'kind': tool.kind, 'description': tool.description} for tool in self._tools.values()], ensure_ascii=False),
            'update_plan': 'Record your public task plan and zero-based current_step. Use environment feedback to revise the plan; this does not move the robot.',
            'verify_task': 'Ask the trusted environment evaluator whether the task has completed. Rejection allows further planning and actions; no evaluator coordinates are returned.',
            'finish': 'End this session after environment verification. If the evaluator rejects completion the task is recorded as unverified, never successful.'}
        result = []
        for name, schema in self._schemas.items():
            if name == 'run_policy' and self.policy_config is None: continue
            if name == 'call_tool' and not self._tools: continue
            specification = schema.model_json_schema()
            if name == 'execute_action': specification['properties']['action'] = self._action_type().action_schema()
            result.append({'name': name, 'description': descriptions[name], 'inputSchema': specification,
                'annotations': {'readOnlyHint': name in ('observe', 'verify_task'),
                                'destructiveHint': False,
                                'openWorldHint': name in ('call_tool', 'run_policy')}})
        return result

    def _end(self, status, message, **details):
        self.owner.state.update(status=status, message=message, **details)
        self._terminal = True

    def _assert_accepting(self):
        if self._closed or not self.owner._accepting or asyncio.current_task().cancelling():
            raise asyncio.CancelledError('自主任务已停止；迟到的工具结果不会执行。')

    def _check_environment(self):
        self._assert_accepting()
        current = self._snapshot()
        if current.get('ready') is not True:
            self._end('error', current.get('error') or '仿真服务未就绪。')
        elif current.get('generation') != self.initial_state.get('generation'):
            self._end('error', '场景已切换，当前自主任务停止。')
        else:
            ending = environment_stop(current, evaluator_stop=self.owner.state.get('evaluator_stop', True))
            if ending:
                self._end(ending['status'], ending['message'], termination_reason=ending.get('termination_reason'))
            elif self._remaining(current) <= 1e-8:
                self._end('limit', '已达到本次任务的环境执行预算。')
        return current

    def _remaining(self, current):
        discrete = (self.initial_state.get('backend') or {}).get('action_mode') in ('text', 'discrete')
        if discrete:
            elapsed = current.get('steps', current.get('time', 0)) - self.initial_state.get('steps', self.initial_state.get('time', 0))
            return self.owner.state.get('max_environment_steps', 120) - elapsed
        return self.owner.state.get('max_sim_time_s', 120.) - (current.get('time', 0.) - self.initial_state.get('time', 0.))

    def _current_observation(self, observation_id):
        self._assert_accepting()
        if self._observation is None or observation_id != self._observation_id:
            raise ValueError('观察已过期或尚未读取；请调用 observe，使用最新 observation_id。')
        current = self._check_environment()
        if self._terminal: raise ValueError(self.owner.state['message'])
        if (current.get('generation') != self._observation.get('generation')
                or abs(current.get('time', -1.) - self._observation.get('time', -2.)) > 1e-7):
            raise ValueError('观察后的物理状态已变化；请调用 observe 后重新规划，旧动作未执行。')
        return self._observation

    async def _capture(self, *, save=False, calibrated=False, pause=True):
        self._assert_accepting()
        if pause:
            await self.worker.execute({'action': 'pause', 'value': True})
        command = {'action': 'observe'}
        harness = getattr(self.config, 'harness', None)
        engine = (self.initial_state.get('backend') or {}).get('engine_id')
        if ((calibrated and harness == 'uni_robot_agent' and engine == 'robodojo')
                or (harness == UNI_LIBERO_HARNESS and engine == 'libero')):
            command['calibrated'] = True
        observation = await self.worker.execute(command)
        self._assert_accepting()
        if observation.get('generation') != self.initial_state.get('generation'):
            self._end('error', '场景已切换，当前自主任务停止。')
            raise ValueError(self.owner.state['message'])
        self._observation_id += 1
        self._observation = deepcopy(public_feedback(observation))
        self._observation['observation_id'] = self._observation_id
        self.owner.observation = deepcopy(self._observation)
        self.owner.observation_id = self._observation_id
        if save: self._save_before(self._observation)
        return self._observation

    def _save_before(self, observation):
        obs_id = observation.get('observation_id')
        if obs_id is not None and obs_id == self._last_saved_observation_id and self._last_saved is not None:
            return self._last_saved
        saved = self.log.save_observation(observation, self._number)
        self._last_saved = saved
        self._last_saved_observation_id = obs_id
        self.log.write('observation', {'round': self._number, 'observation': saved})
        return saved

    def _public_status(self):
        return {'finished': self._terminal or self._closed, 'status': self.owner.state.get('status'),
                'message': self.owner.state.get('message'), 'success': environment_success(self._snapshot())}

    def _result(self, value, *, observation=None, error=False):
        session = self._public_status()
        if getattr(self.config, 'harness', None) in UNI_HARNESSES:
            # The paper condition keeps the official outcome out of every
            # model-visible result; only the environment may use it.
            session.pop('success', None)
            if self._terminal:
                session.update(status='ended', message='The environment session has ended.')
                if error: value = 'The environment session has ended; no further actions can execute.'
        payload = {'round': self._number, 'result': value, 'session': session}
        if observation is not None:
            public_observation = deepcopy(observation)
            for camera in public_observation.get('cameras', []):
                camera.pop('image_base64', None)
                if isinstance(camera.get('depth'), dict): camera['depth'].pop('data_base64', None)
            payload['observation'] = public_observation
            payload['action_schema'] = self._action_type().action_schema()
        content = [{'type': 'text', 'text': json.dumps(self.log.clean(public_feedback(payload)), ensure_ascii=False, allow_nan=False)}]
        if observation is not None:
            for camera in observation.get('cameras', []):
                content.extend([{'type': 'text', 'text': 'Camera: ' + camera['name']},
                                {'type': 'image', 'data': camera['image_base64'], 'mimeType': camera.get('mime_type', 'image/jpeg')}])
        return {'content': content, **({'isError': True} if error else {})}

    async def call(self, name, arguments):
        task = asyncio.current_task()
        self._tasks.add(task)
        try:
            async with self._lock:
                self._assert_accepting()
                if self._terminal: return self._result(self.owner.state['message'], error=True)
                started = time.monotonic()
                token = CURRENT_LOG.set(self.log)
                try:
                    self._check_environment()
                    limit = self.owner.state.get('max_rounds', self.config.max_rounds)
                    if not self._terminal and limit is not None and self._number >= limit:
                        self._end('limit', '已达到自主工具交互次数上限。')
                    if self._terminal: return self._result(self.owner.state['message'], error=True)
                    self._number += 1
                    self.owner.state.update(round=self._number, status='thinking', message=f'Harness 正在调用 {name}。')
                    self.log.write('tool_call', {'round': self._number, 'name': name, 'arguments': arguments})
                    try:
                        round_evidence = {}
                        async with measured_round(self.log, self.worker, self._number,
                                                  self.owner.state, round_evidence):
                            schema = self._schemas.get(name) or self._internal_schemas.get(name)
                            if schema is None: raise ValueError('未知机器人工具：' + str(name))
                            parsed = schema.model_validate(arguments)
                            if name != 'observe' and self._observation is not None: self._save_before(self._observation)
                            value, observation = await self._dispatch(name, parsed)
                            if observation is not None:
                                round_evidence['observation'] = observation
                                if name == 'observe' and self._last_saved is not None:
                                    round_evidence['saved'] = self._last_saved
                        self._check_environment()
                        if not self._terminal and limit is not None and self._number >= limit:
                            self._end('limit', '已达到自主工具交互次数上限。')
                        replan = isinstance(value, dict) and value.get('replan_required') is True
                        result = self._result(value, observation=observation, error=replan)
                        self.log.write('tool_error' if replan else 'tool_result', {'round': self._number, 'name': name, 'result': value,
                                                      'message':value.get('message') if replan else None,
                                                      'observation_id': self._observation_id, 'status': self._public_status()})
                        return result
                    except asyncio.CancelledError:
                        await self._stop_physics()
                        raise
                    except Exception as exc:
                        message = self.log.clean(str(getattr(exc, 'detail', exc)) or type(exc).__name__)[:2400]
                        self._check_environment()
                        if not self._terminal:
                            self.owner.state.update(status='thinking', message=f'工具调用未完成，请根据反馈调整：{message}')
                        observation = None
                        if not self._terminal and ('观察已过期' in message or '物理状态已变化' in message):
                            try:
                                observation = await self._capture()
                                self.log.write('observation_recovery', {
                                    'round': self._number, 'reason': message,
                                    'observation_id': self._observation_id})
                            except asyncio.CancelledError:
                                raise
                            except Exception as recovery:
                                self.log.write('cleanup_error', {
                                    'phase': 'observation_recovery',
                                    'message': str(getattr(recovery, 'detail', recovery))})
                        self.log.write('tool_error', {'round': self._number, 'name': name, 'message': message,
                            'observation_id': self._observation_id,
                            'recovered_observation': observation is not None})
                        if limit is not None and self._number >= limit and not self._terminal:
                            self._end('limit', '已达到自主工具交互次数上限。')
                        return self._result(message, observation=observation, error=True)
                finally:
                    self.tool_time_s += time.monotonic() - started
                    CURRENT_LOG.reset(token)
                    if self._terminal: self.finished.set()
        finally:
            self._tasks.discard(task)

    async def _dispatch(self, name, arguments):
        if name == 'observe':
            return {'message': '已读取当前同步观察。'}, await self._capture(save=True, calibrated=arguments.calibrated)
        if name == 'update_plan':
            if any(not step.strip() or len(step) > 2000 for step in arguments.steps):
                raise ValueError('每条计划须为非空文本，最多 2000 字符。')
            if arguments.current_step > len(arguments.steps): raise ValueError('current_step 超出计划步骤范围。')
            plan = arguments.model_dump()
            self.owner.state['plan'] = plan
            self.log.write('plan', {'round': self._number, **plan})
            return plan, None
        if name == 'policy_chunk':
            harness = getattr(self.config, 'harness', None)
            if harness is not None and harness not in UNI_HARNESSES:
                raise ValueError('内部关节动作块仅供 uni-robot-agent 环境协议使用。')
            observation = self._current_observation(self._observation_id)
            if arguments.generation != observation.get('generation'):
                raise ValueError('场景已改变，请重新观察。')
            command = {'action': 'policy_chunk', **arguments.model_dump(exclude_none=True)}
            self.log.write('policy_chunk', {'round': self._number, 'robot_id': arguments.robot_id,
                'frames': len(arguments.actions), 'dt_s': arguments.dt_s})
            return await self._execute_command(command, observation, timeout=120)
        if name == 'arm_step':
            if getattr(self.config, 'harness', None) != 'uni_robot_agent':
                raise ValueError('同步控制仅供当前 uni-robot-agent 环境协议使用。')
            observation = self._current_observation(arguments.observation_id)
            if arguments.generation != observation.get('generation'):
                raise ValueError('场景已改变，请重新观察。')
            if observation.get('control_capabilities', {}).get('arm_step') != 'synchronized':
                raise ValueError('当前环境未提供同步双臂控制。')
            command = {'action': 'arm_step', 'generation': arguments.generation, 'arms': arguments.arms}
            return await self._execute_command(command, observation, timeout=120)
        observation = self._current_observation(arguments.observation_id)
        if name in ('verify_task', 'finish'):
            accepted = await verify_completion(self.owner, self.worker, self.log, self._number,
                                               arguments.explanation, observation['generation'])
            if accepted: self._end('verified', '场景评价器已确认任务成功。', termination_reason='task_success')
            elif name == 'finish': self._end('unverified', 'Harness 已结束任务，但环境未确认成功。')
            return {'accepted': accepted, 'message': self.owner.state['message']}, await self._capture()
        if name == 'call_tool':
            tool = self._tools.get(arguments.name)
            if tool is None: raise ValueError('未配置该视觉／决策工具：' + arguments.name)
            round_phase(self.log, 'inference')
            result = await call_tool(tool, {'protocol': 'embodied-tool-v1', 'model': tool.model,
                'task': arguments.instruction, 'observation': deepcopy(observation), 'input': arguments.input})
            self._current_observation(arguments.observation_id)
            return {'name': tool.name, 'result': result}, None
        if name == 'run_policy':
            if self.policy_config is None: raise ValueError('尚未配置自主动作策略；请在模型设置中选择 VLA/WAM/SmolVLA。')
            if self._action_type() is EnvironmentAction: raise ValueError('当前文字／离散环境不接受连续策略动作块。')
            config = self.policy_config
            if self._policy_calls >= config.max_chunks:
                raise ValueError(f'已达到本次自主任务的策略调用上限 {config.max_chunks} 次；可改用直接动作或其他工具，或结束任务。')
            if config.kind in ('smolvla', 'lerobot'):
                policy_module.validate_local_model(config.kind, config.model, observation.get('robot'))
                if not self._local_policy_ready:
                    previous = policy_module._local_process
                    try:
                        await policy_module.warmup_policy(self.worker, config)
                    finally:
                        if policy_module._local_process is not previous: self._local_policy_process = policy_module._local_process
                    self._local_policy_ready = True
            elif not config.endpoint: raise ValueError('请配置策略推理接口地址。')
            self._current_observation(arguments.observation_id)
            remaining = self._remaining(self._snapshot())
            self._policy_calls += 1
            round_phase(self.log, 'inference')
            raw = await predict_policy(config, {'protocol': 'embodied-policy-v1', 'model': config.model,
                'device': config.device, 'task': arguments.instruction, 'observation': deepcopy(observation),
                'seed': self.initial_state.get('seed', 42) + self._policy_calls - 1,
                'reset': self._policy_calls == 1, 'horizon': min(config.horizon, max(1, int(remaining / config.dt_s))), 'dt_s': config.dt_s})
            output = PolicyOutput.model_validate(raw)
            self._current_observation(arguments.observation_id)
            self.log.write('policy_action', {'round': self._number, 'output': output.model_dump()})
            if output.action_type == 'tcp_pose': return await self._execute(output.pose, observation)
            return await self._execute_command(policy_chunk_command(output, observation['generation']), observation, timeout=120)
        action = self._action_type().model_validate(arguments.action)
        return await self._execute(action, observation)

    async def _execute(self, action, observation):
        self.owner.state['action'] = action.model_dump()
        self.log.write('action', {'round': self._number, 'action': action.model_dump()})
        if action.status == 'done':
            accepted = await verify_completion(self.owner, self.worker, self.log, self._number,
                                               action.explanation, observation['generation'])
            if accepted: self._end('verified', '场景评价器已确认任务成功。', termination_reason='task_success')
            return {'accepted': accepted, 'message': self.owner.state['message']}, await self._capture()
        if action.status == 'blocked':
            self._end('blocked', 'Harness 无法继续：' + action.explanation)
            return {'message': self.owner.state['message']}, None
        if isinstance(action, EnvironmentAction):
            command = {'action': 'environment_action', 'generation': observation['generation'], 'environment_action': action.action}
        elif isinstance(action, NativeAction):
            command = {'action': 'native_action', 'generation': observation['generation'], 'native_action': action.model_dump()}
        else:
            if self._action_type() is NativeAction: raise ValueError('当前原生环境要求 native 动作，不能执行 TCP 策略。')
            command = {'action': 'move_tcp', 'generation': observation['generation'], 'pose': action.model_dump()}
        return await self._execute_command(command, observation, timeout=120 if isinstance(action, NativeAction) else 45)

    async def _execute_command(self, command, observation, *, timeout=None):
        self._current_observation(observation['observation_id'])
        round_phase(self.log, 'execution')
        self.owner.state.update(status='executing', message='执行 Harness 选择的机器人动作。')
        default_stall = timeout if timeout is not None else 45
        default_wall = max(600, timeout) if timeout is not None else 600
        watchdog = ExecutionWatchdog(
            observation,
            timeout_s=self.owner.state.get('action_timeout_s', default_wall),
            stall_timeout_s=self.owner.state.get('action_stall_timeout_s', default_stall),
        )
        try:
            submitted = await self.worker.execute(command)
            self._assert_accepting()
            while True:
                current = self._check_environment()
                if self._terminal: break
                if current.get('task', {}).get('status') not in ('running', 'settling'):
                    if current.get('task', {}).get('status') in ('failed','error','cancelled'):
                        details = execution_result(current)
                        raise ExecutionFailure(details['message'] or '动作执行未完成。', details=details)
                    break
                self.owner.state['execution_progress'] = watchdog.check(current)
                await asyncio.sleep(.04)
            await self.worker.execute({'action': 'pause', 'value': True})
        except ExecutionFailure as exc:
            self.log.write('execution_error', {'round':self._number, 'command':command, 'reason':exc.reason,
                'message':str(exc), 'details':exc.details})
            round_phase(self.log, 'observation', label='recovery_observe', previous_status='error')
            await self._stop_physics()
            fresh = await self._capture()
            self._check_environment()
            if self._terminal: raise
            round_phase(self.log, 'inference', label='execution_diagnosis')
            try:
                if getattr(self.config, 'harness', None) in UNI_HARNESSES:
                    # The official planner owns reflection/replanning. Do not
                    # inject an unrequested second model's action diagnosis.
                    feedback = f'{exc}；请根据最新观察重新规划，未自动重放动作。'
                else:
                    feedback, _ = await recover_execution(self.owner, exc, fresh, self.config)
            except asyncio.CancelledError:
                raise
            except Exception as diagnosis:
                detail = str(getattr(diagnosis, 'detail', diagnosis)) or type(diagnosis).__name__
                self.log.write('recovery_error', {'round': self._number, 'message': detail})
                feedback = f'{exc}；自动恢复诊断失败：{detail}。请基于最新观察重新规划。'
            await self.worker.execute({'action':'run_limits', 'duration_s':self._remaining(self._snapshot()),
                                       'evaluator_stop':self.owner.state.get('evaluator_stop',True)})
            # The CLI remains the sole planner. Return the new observation and
            # diagnosis to its existing tool loop instead of replaying a tool.
            return {'replan_required':True, 'message':feedback}, fresh
        except BaseException:
            await self._stop_physics()
            raise
        feedback = public_feedback({'submitted': submitted, 'status': current.get('task', {}).get('status'),
            'message': current.get('task', {}).get('message'), 'actual_tcp': current.get('tcp_pose')})
        self.log.write('execution', {'round': self._number, 'result': feedback})
        if not self._terminal: execution_recovered(self.owner, self.log)
        self.owner.state.setdefault('history', []).append({'round': self._number, 'result': feedback})
        self.owner.state['history'] = self.owner.state['history'][-30:]
        return feedback, await self._capture(pause=False)

    async def _stop_physics(self):
        try: await self.worker.execute({'action': 'stop'})
        except Exception as exc:
            self.log.write('cleanup_error', {'phase': 'autonomous_tool_stop', 'message': str(getattr(exc, 'detail', exc))})

    async def close(self):
        self._closed = True
        current = asyncio.current_task()
        pending = [task for task in self._tasks if task is not current and not task.done()]
        for task in pending: task.cancel()
        if pending: await asyncio.gather(*pending, return_exceptions=True)
        try:
            if self._local_policy_process is not None and policy_module._local_process is self._local_policy_process:
                await policy_module.release_local_service()
        finally:
            self.finished.set()
