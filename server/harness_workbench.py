"""Run the built-in visual loop on a private MuJoCo Worker."""
import asyncio
import time

from pydantic import Field, ValidationError

from .agent import uses_managed_model
from .harness_workflow_execution import ENVIRONMENT
from .harness_workflow_graph import Strict
from .lab_evaluation import NativeExecutor, WallClockLimitReached
from .lab_methods import agent_config
from .lab_store import digest
from .model_router import target_config
from .simulators import supported_catalog, validate_selection


KIND = 'workbench_visual'
SELECTED_MODEL = 'selected'
SETTINGS = {'provider', 'model', 'base_url', 'reasoning', 'reasoning_native', 'deepseek_thinking',
            'max_output_tokens', 'max_rounds', 'timeout_s', 'router', 'catalog_ref'}


class WorkbenchRun(Strict):
    configuration_id: str = Field(pattern=r'^[0-9a-f]{64}$')
    model_choice: str = Field(default=SELECTED_MODEL, pattern=r'^(selected|target:[A-Za-z0-9_-]{1,64})$')
    scene: str = Field(min_length=1, max_length=64)
    task: str = Field(min_length=1, max_length=64)
    seed: int = Field(ge=0, lt=2**32)
    max_steps: int = Field(default=12, ge=1, le=60)
    max_sim_time_s: float = Field(default=30, ge=1, le=300)
    max_wall_time_s: float = Field(default=600, ge=15, le=1800)
    video: bool = True


def workbench_model_targets(agent):
    return {f'target:{target.id}': target for target in agent.config.router.targets
            if target.base_url and (target.api_key.get_secret_value() or uses_managed_model(target))}


def workbench_configuration(agent, choice=SELECTED_MODEL):
    current = agent.config
    if choice != SELECTED_MODEL:
        target = workbench_model_targets(agent).get(choice)
        if target is None:
            raise ValueError('该模型的工作台配置或凭证已失效，请刷新后重新选择。')
        current = target_config(current, target)
    resolver = getattr(agent, 'runtime_model_config', None)
    if resolver is not None:
        current = resolver(current)
    settings = current.model_dump(mode='json', include=SETTINGS)
    settings.update(harness='workbench', harness_mode='action')
    router = settings['router']
    if not router['enabled']:
        router['targets'] = []
    targets = [target for target in current.router.targets if router['enabled'] and target.weight > 0]
    model = {'provider': current.provider, 'name': current.model, 'router_enabled': router['enabled'],
             'targets': [{'provider': target.provider, 'name': target.model, 'weight': target.weight}
                         for target in targets]}
    credentials = {'agent_api_key': current.api_key.get_secret_value(),
                   'router_api_keys': {target.id: target.api_key.get_secret_value() for target in targets}}
    return settings, credentials, model


def validate_workbench_access(settings, credentials):
    from .agent import validate_agent_access
    try:
        validate_agent_access(agent_config(settings, credentials))
    except ValidationError as exc:
        detail = exc.errors(include_url=False, include_context=False, include_input=False)[0]['msg']
        raise ValueError(detail.removeprefix('Value error, ')) from None


def workbench_selection(agent):
    engine, robot = ENVIRONMENT['engine'], ENVIRONMENT['robot']
    _, scenes, tasks = supported_catalog(engine)
    options = [{'id': scene_id, 'name': scene['name'], 'tasks': [
        {'id': task_id, 'name': tasks[task_id]['name']}
        for task_id in scene['tasks'] if tasks[task_id].get('supported') is not False
    ]} for scene_id, scene in scenes.items() if scene.get('supported') is not False]
    with agent.worker.lock:
        state = agent.worker.snapshot
        scene, task, seed = state.get('scene_id'), (state.get('evaluation') or {}).get('task_id'), state.get('seed')
        current = ((state.get('backend') or {}).get('engine_id'), state.get('model')) == (engine, robot)
    if current:
        try:
            validate_selection(engine, robot, scene, task)
        except ValueError:
            current = False
    if not current:
        scene, task, seed = ENVIRONMENT['scene'], ENVIRONMENT['task'], 42
    if type(seed) is not int or not 0 <= seed < 2**32:
        seed = 42
    return {'engine': engine, 'robot': robot, 'scene': scene, 'task': task, 'seed': seed}, options


def workbench_run_spec(body, selection, settings):
    method_id = 'workbench-visual-template'
    return {'spec': {'method_id': method_id, 'backend': selection['engine'], 'robot': selection['robot'],
                     'max_steps': body.max_steps, 'max_sim_time_s': body.max_sim_time_s,
                     'max_wall_time_s': body.max_wall_time_s, 'record_video': body.video},
            'method': {'id': method_id, 'recipe': {'mode': 'agent', 'agent': settings}}}


def configuration_id(settings, choice=SELECTED_MODEL):
    return digest(settings if choice == SELECTED_MODEL else {'choice': choice, 'settings': settings})


async def run_workbench(worker_factory, plan, selection, credentials, cancelled, progress):
    executor = NativeExecutor(worker_factory, credentials, cancelled)
    item = {'scene_id': selection['scene'], 'task_id': selection['task'], 'seed': selection['seed']}
    secrets = [credentials['agent_api_key'], *credentials['router_api_keys'].values()]
    started = time.monotonic()

    def safe_message(message):
        if not isinstance(message, str):
            return None
        for secret in secrets:
            if secret:
                message = message.replace(secret, '[已隐藏密钥]')
        return message[:400]

    def update(status, detail):
        phase = detail.get('phase') or detail.get('stage') or detail.get('status') or status
        progress({'phase': phase, 'round': detail.get('round'), 'run_id': detail.get('run_id'),
                  'message': safe_message(detail.get('message')), 'elapsed_s': time.monotonic() - started})

    run_id = None
    stopping = False
    result = {'status': 'error', 'success': None, 'evaluation_valid': False, 'evaluation': None}
    task = asyncio.create_task(executor.run(plan, item, update))
    try:
        while not task.done():
            if cancelled():
                stopping = True
                executor.cancel_wait()
                if executor.controller is not None:
                    await executor.controller.stop()
            await asyncio.wait({task}, timeout=.25)
        outcome = await task
        run_id = outcome.get('run_id')
        if stopping or outcome['status'] == 'cancelled':
            result.update(status='stopped', message='本次视觉闭环已停止。')
        elif outcome['status'] == 'completed':
            result.update(status='complete', success=outcome['success'], evaluation_valid=True,
                          evaluation=outcome.get('evaluation'),
                          message='环境已验收通过。' if outcome['success'] else '任务结束，环境未确认通过。')
        else:
            result.update(message=safe_message(outcome.get('error')) or '视觉闭环运行异常。',
                          evaluation_valid=outcome.get('evaluation_valid') is True,
                          evaluation=outcome.get('evaluation'))
    except asyncio.CancelledError:
        if asyncio.current_task().cancelling():
            raise
        result.update(status='stopped' if cancelled() else 'error', message='视觉闭环会话已取消。')
    except WallClockLimitReached:
        result.update(status='stopped' if cancelled() else 'limit',
                      message='本次视觉闭环已停止。' if cancelled() else '已达到单任务墙钟预算。')
    except (ValueError, OSError, RuntimeError) as exc:
        result.update(status='stopped' if cancelled() else 'error',
                      message='本次视觉闭环已停止。' if cancelled() else safe_message(str(exc)))
    finally:
        if executor.controller is not None and not run_id:
            run_id = executor.controller.snapshot().get('run_id')
        try:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        finally:
            await executor.close()
    return {**result, 'run_id': run_id}
