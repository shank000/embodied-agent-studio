"""Frozen profile for the TierAct LIBERO-Agent research protocol."""
from copy import deepcopy

PROTOCOL = 'libero-agent'
SOURCE_COMMIT = '4126630c04b8732f4f9f0a84ca201a4a60ffbc18'
TASK_KEY = 'libero_object/libero_object:0'
PROFILE = {
    'task_key': TASK_KEY, 'upstream_task': 11, 'task_index': 0,
    'suite': 'libero_object', 'seed': 100, 'init_index': 0, 'level': 3,
    'resolution': 256, 'wall_time_s': 1800, 'max_steps': 1_000_000,
}
UNAVAILABLE = 'LIBERO-Agent 独立运行环境尚未通过发布检查。'


def protocol_status():
    from .libero_agent_executor import libero_agent_readiness

    runtime = libero_agent_readiness()
    verified = (runtime.get('ready') is True and runtime.get('source_commit') == SOURCE_COMMIT
                and isinstance(runtime.get('fingerprint'), str) and bool(runtime['fingerprint']))
    return {
        'label': 'LIBERO-Agent 研究协议',
        'available': verified,
        'planning_available': verified,
        'benchmark_equivalent': False,
        'total_items': 1,
        'runnable_items': int(verified),
        'requires_method_adapter': False,
        'reason': None if verified else UNAVAILABLE,
        'profile': deepcopy(PROFILE),
    }, runtime if verified else {}


def catalog(engine):
    if engine != 'libero':
        raise ValueError('LIBERO-Agent 研究协议仅适用于 LIBERO / Panda。')
    protocol, runtime = protocol_status()
    return {
        'backend': 'libero', 'protocol': PROTOCOL, 'models': ['panda'],
        'scope': 'LIBERO-Agent 第 11 项固定案例。使用原生动作工具和环境验收。',
        'seed_label': '固定种子', 'benchmark_equivalent': False,
        'protocols': {PROTOCOL: protocol}, 'items': [{
            'key': TASK_KEY, 'scene_id': 'libero_object', 'task_id': 'libero_object:0',
            'suite': 'libero_object', 'name': 'pick up the alphabet soup and place it in the basket',
            'supported': protocol['available'], 'reason': protocol['reason'],
        }],
        'runtime': {
            'id': PROTOCOL, 'version': 'qwen-code-0.24.0', 'profile': 'level3-task11',
            'source_commit': SOURCE_COMMIT, 'benchmark_equivalent': False,
            'runtime_validation': {'fingerprint': runtime.get('fingerprint')},
        },
    }


def prepare_attempts(spec, attempts, methods, items):
    if spec.backend != 'libero' or spec.robot != 'panda' or len(methods) != 1:
        raise ValueError('LIBERO-Agent 研究协议需要 LIBERO / Panda 和一个已配置的 Qwen Code 方法。')
    recipe = methods[0].get('recipe') or {}
    agent = recipe.get('agent') or {}
    if (recipe.get('mode') != 'agent' or agent.get('harness') != 'qwen_code'
            or agent.get('harness_mode') != 'autonomous' or agent.get('provider') != 'compatible'
            or (agent.get('router') or {}).get('enabled')
            or agent.get('autonomy_actor_enabled')):
        raise ValueError('请选择使用兼容图像接口的 Qwen Code 自主 Agent 方法。')
    if spec.official_adapters:
        raise ValueError('LIBERO-Agent 使用原生机器人工具协议，无需配置策略适配器。')
    if {item['key'] for item in attempts} != {TASK_KEY} or spec.seeds != [PROFILE['seed']]:
        raise ValueError('本版本仅支持 LIBERO-Agent 第 11 项，固定种子 100。')
    if spec.max_steps != PROFILE['max_steps'] or spec.max_wall_time_s != PROFILE['wall_time_s'] or not spec.record_video:
        raise ValueError('此协议的动作提交上限为 100 万次、墙钟预算为 1800 秒，并启用录像。')
    if not items.get('available'):
        raise ValueError(UNAVAILABLE)
    request = {
        'suite': PROFILE['suite'], 'task_id': PROFILE['task_index'],
        'init_state_id': PROFILE['init_index'], 'seed': PROFILE['seed'],
        'max_wall_time_s': PROFILE['wall_time_s'], 'max_steps': PROFILE['max_steps'],
        'record_video': True,
    }
    for attempt in attempts:
        attempt['official_request'] = dict(request)
