"""Read-only checks shared by plan diagnostics and evaluation submission."""
import hashlib

from pydantic import ValidationError
from fastapi import HTTPException

from .lab_evaluation import BenchSpec, attempt_contract, attempt_identity, catalog_contract, freeze_plan, no_runnable_attempts, plan_methods, runtime_identity
from .lab_resume import RESUMABLE_ATTEMPTS, validate_resume_environment
from .lab_store import digest


DISCRETE_BACKENDS = frozenset({'alfworld', 'alfworld_thor', 'ai2thor'})


def _public_message(value, secrets=()):
    from .repair import redact

    return ' '.join(redact(value, secrets).split())[:700]


def _check(checks, key, status, title, message, *, method=None, secrets=()):
    row = {'id': key, 'status': status, 'title': title, 'message': _public_message(message, secrets)}
    if method:
        row['method'] = _public_message(method, secrets)
    checks.append(row)


def _check_local_actor(config, checks, key, method):
    from .uni_actor_runtime import _checkpoint_path

    if config.get('autonomy_actor_url'):
        _check(checks, key, 'unchecked', 'Hybrid 动作服务',
               '已配置外部 actor.v3 服务。服务连通性、模型及检查点需要实际握手确认。', method=method)
        return

    binding = config.get('autonomy_actor_binding', 'robodojo_x5_joint')
    if binding == 'robodojo_pi05':
        _check(checks, key, 'blocked', 'Hybrid 动作模型',
               '旧版 RoboDojo π0.5 绑定需要原始 OpenPI actor.v3 服务。本地社区检查点请使用双 X5 关节绑定。',
               method=method)
        return

    model = config.get('autonomy_actor_model') or 'robodojo-pi05-community'
    try:
        directory = _checkpoint_path(model)
        pin = (config.get('autonomy_actor_checkpoint_sha256') or '').strip()
        manifest = directory / 'SHA256SUMS'
        if pin and not manifest.is_file():
            _check(checks, key, 'unchecked', 'Hybrid 动作模型',
                   '本地检查点已找到。运行时会校验锁定的检查点指纹。', method=method)
            return
        if pin and pin != hashlib.sha256(manifest.read_bytes()).hexdigest():
            raise ValueError('本地 actor 检查点已改变，请重新绑定正确的检查点并创建新方法版本。')
    except ValueError as exc:
        _check(checks, key, 'blocked', 'Hybrid 动作模型', str(exc), method=method)
        return
    except OSError:
        _check(checks, key, 'blocked', 'Hybrid 动作模型', '无法读取本地 actor 检查点，请检查工作区的模型文件。', method=method)
        return
    _check(checks, key, 'pass', 'Hybrid 动作模型', '已找到本地检查点。动作服务会在执行时启动。', method=method)


def _check_method_environment(spec, agent, mode, checks, mid, name):
    from .uni_hybrid import validate_hybrid_scene

    if agent.get('harness') == 'uni_robot_agent_libero':
        from .uni_libero_profile import validate_libero_environment

        key = 'libero-direct:' + mid
        try:
            validate_libero_environment(spec.backend, spec.robot, spec.protocol)
            if agent.get('autonomy_actor_enabled'):
                raise ValueError('uni-robot-agent · LIBERO 只使用单模型 Direct，请关闭 Hybrid actor。')
        except ValueError as exc:
            _check(checks, key, 'blocked', 'LIBERO Direct 环境绑定', str(exc), method=name)
        else:
            _check(checks, key, 'pass', 'LIBERO Direct 环境绑定',
                   '标准 LIBERO 与单臂 Panda 符合此 Harness 的环境要求。', method=name)
        return

    if ((spec.backend in DISCRETE_BACKENDS and mode != 'agent')
            or (spec.backend == 'alfworld' and agent.get('harness') == 'uni_robot_agent')):
        _check(checks, 'action-contract:' + mid, 'blocked', '环境动作协议',
               '文字／离散环境需要可用的原生动作方法。请选择支持该环境的 Agent 方法。', method=name)
        return

    if agent.get('harness') == 'uni_robot_agent' and agent.get('autonomy_actor_enabled'):
        try:
            validate_hybrid_scene(spec.backend, spec.robot)
        except ValueError as exc:
            _check(checks, 'hybrid-binding:' + mid, 'blocked', 'Hybrid 机器人绑定', str(exc), method=name)
        else:
            _check(checks, 'hybrid-binding:' + mid, 'pass', 'Hybrid 机器人绑定',
                   '计划使用 RoboDojo 双臂 X5，符合所选 actor 的环境要求。', method=name)
            _check_local_actor(agent, checks, 'hybrid-actor:' + mid, name)
    elif agent.get('harness') == 'uni_robot_agent' and spec.backend != 'robodojo':
        _check(checks, 'action-contract:' + mid, 'warning', '环境动作协议',
               '当前 Direct 工具沿用 RoboDojo 的控制语义，该环境的动作和坐标兼容性需实跑确认。', method=name)
    elif agent.get('harness') in ('kimi_code', 'qwen_code') and spec.backend != 'mujoco':
        _check(checks, 'action-contract:' + mid, 'warning', '环境动作协议',
               '此方法读取平台环境的动作契约。首次使用该环境时，请先单任务验证动作与验收。', method=name)


def _check_budgets(spec, agent, checks, mid, name):
    router = agent.get('router') or {}
    if router.get('enabled'):
        requests = [target.get('timeout_s') for target in router.get('targets', []) if target.get('weight', 0) > 0]
    else:
        requests = [agent.get('timeout_s')]
    timeouts = [value for value in requests if isinstance(value, (int, float))]
    if timeouts and max(timeouts) >= spec.max_wall_time_s:
        _check(checks, 'budget:' + mid, 'warning', '模型请求与任务时限',
               f'最长单次模型请求允许 {max(timeouts):g} 秒，每项任务墙钟预算为 {spec.max_wall_time_s:g} 秒。一次请求可能用完任务预算。',
               method=name)


def _environment_check(service, plan, catalog, spec, attempts, official, resume_job, checks):
    resume_environment = None
    runtime = catalog.get('runtime') or {}
    try:
        if spec.robot not in catalog.get('models', []):
            raise ValueError('这台机器人当前不属于所选仿真后端。请检查仿真依赖，或选择兼容的环境和机器人。')
        if resume_job is not None:
            resume_environment = validate_resume_environment(plan, catalog)
        else:
            if runtime_identity(catalog) != plan.get('runtime_identity'):
                raise ValueError('运行时版本已变化，请重新冻结计划。')
            if (plan.get('schema_version') == 'tieract-bench-plan-v2'
                    and digest(catalog_contract(catalog)) != plan.get('catalog_hash')):
                raise ValueError('任务目录已变化，请重新冻结计划。')
    except ValidationError:
        _check(checks, 'runtime', 'blocked', '仿真环境与任务目录', '冻结计划与现有任务目录不匹配，请重新生成测评计划。')
    except ValueError as exc:
        _check(checks, 'runtime', 'blocked', '仿真环境与任务目录', str(exc))
    else:
        if runtime.get('status') == 'runtime_failed':
            _check(checks, 'runtime', 'warning', '仿真环境与任务目录',
                   '运行时和任务目录与计划匹配。该后端最近一次实跑验收失败，实际加载仍需确认。')
        else:
            _check(checks, 'runtime', 'pass', '仿真环境与任务目录', '运行时及任务目录符合冻结计划。')

    if spec.protocol == 'libero-agent':
        key = 'libero-agent-runtime'
        try:
            fresh = freeze_plan(plan['spec'], catalog, list(plan_methods(plan).values()), plan.get('workbench_config_hash'))
            expected = {attempt_identity(item): item.get('official_request') for item in fresh['attempts']}
            if any(attempt_identity(item) not in expected
                   or expected[attempt_identity(item)] != item.get('official_request') for item in plan['attempts']):
                raise ValueError('LIBERO-Agent 的固定运行配置已变化，请重新生成测评计划。')
        except (KeyError, TypeError, ValidationError):
            _check(checks, key, 'blocked', 'LIBERO-Agent 协议', '无法核对运行环境和冻结配置，请重新生成计划。')
        except ValueError as exc:
            _check(checks, key, 'blocked', 'LIBERO-Agent 协议', str(exc))
        else:
            _check(checks, key, 'pass', 'LIBERO-Agent 协议', '固定版本、观测等级、种子和动作协议通过校验。')
        return resume_environment
    if not official or not any(item.get('supported', True) for item in attempts):
        return resume_environment
    try:
        service.official_guard(spec.backend)
        methods = plan_methods(plan)
        fresh = freeze_plan(plan['spec'], catalog, list(methods.values()), plan.get('workbench_config_hash'))
        fresh_attempts = {attempt_identity(item): item for item in fresh['attempts']}
        for item in plan['attempts']:
            current = fresh_attempts.get(attempt_identity(item))
            if current is None or digest(attempt_contract(current)) != digest(attempt_contract(item)):
                raise ValueError('官方协议运行条件已变化，请重新冻结计划。')
    except ValidationError:
        _check(checks, 'official-protocol', 'blocked', '官方协议适配', '官方协议适配器配置不完整，请重新生成测评计划。')
    except ValueError as exc:
        _check(checks, 'official-protocol', 'blocked', '官方协议适配', str(exc))
    else:
        _check(checks, 'official-protocol', 'pass', '官方协议适配', '所选评测适配器及执行条件符合冻结计划。')
    return resume_environment


def inspect_plan(service, plan, catalog, *, resume_job=None):
    from .artifacts import verify_method
    from .repair import secret_values

    checks, credentials = [], {}
    attempts = plan.get('attempts') or []
    if resume_job is not None:
        attempts = [item for item, saved in zip(attempts, resume_job['attempts'])
                    if saved.get('status') in RESUMABLE_ATTEMPTS]
    runnable_attempts = [item for item in attempts if item.get('supported', True)]
    runtime_valid = False
    try:
        spec = BenchSpec.model_validate(plan.get('spec'))
        methods = plan_methods(plan)
        runtime_valid = True
    except (KeyError, TypeError, ValidationError):
        _check(checks, 'runtime', 'blocked', '冻结计划配置', '冻结计划配置不完整，请重新生成测评计划。')

    if runtime_valid:
        official = plan.get('suite') == 'official-protocol'
        resume_environment = _environment_check(service, plan, catalog, spec, attempts, official, resume_job, checks)
        blocked = no_runnable_attempts({**plan, 'attempts': attempts})
        if blocked:
            _check(checks, 'tasks', 'blocked', '任务运行条件', blocked)
        elif len(runnable_attempts) < len(attempts):
            reasons = list(dict.fromkeys(item.get('reason') for item in attempts if item.get('supported') is False and item.get('reason')))
            examples = ' ' + '；'.join(reasons[:2]) if reasons else ''
            _check(checks, 'tasks', 'warning', '任务运行条件',
                   f'{len(runnable_attempts)} / {len(attempts)} 次尝试满足运行条件。其余子任务会按既有规则标记为条件不足。{examples}')
        else:
            _check(checks, 'tasks', 'pass', '任务运行条件', f'{len(attempts)} 次尝试满足任务目录中的运行条件。')

        method_ids = {item.get('method_id', spec.method_id) for item in runnable_attempts}
        if not method_ids.issubset(spec.method_ids):
            _check(checks, 'task-methods', 'blocked', '任务与方法对应关系',
                   '冻结计划中的任务缺少对应的方法，请重新生成测评计划。')
        for mid in spec.method_ids:
            method = methods.get(mid) or {}
            recipe = method.get('recipe') or {}
            name = recipe.get('name') or mid
            agent = recipe.get('agent') or {}
            key = 'configuration:' + mid
            secrets = ()
            try:
                if official or mid not in method_ids:
                    if not method or digest(verify_method(mid)) != digest(method):
                        raise ValueError('方法与冻结计划不一致，请重新创建计划。')
                else:
                    secrets = secret_values(service.method_credentials.get(mid, {}))
                    credentials[mid] = service.preflight(method, spec.robot)
            except FileNotFoundError:
                _check(checks, key, 'blocked', '方法配置与运行依赖', '找不到冻结的方法版本，请在方法库重新选择。', method=name)
            except (OSError, ValidationError, KeyError):
                _check(checks, key, 'blocked', '方法配置与运行依赖', '无法读取或校验方法配置，请检查所选方法和工作区依赖。', method=name)
            except HTTPException as exc:
                _check(checks, key, 'blocked', '方法配置与运行依赖', str(exc.detail or '所选模型或连接已失效，请重新绑定。'), method=name, secrets=secrets)
            except ValueError as exc:
                _check(checks, key, 'blocked', '方法配置与运行依赖', str(exc), method=name, secrets=secrets)
            else:
                message = ('已核对冻结方法版本和本地配置、凭据及运行依赖。' if not official and mid in method_ids
                           else '已核对冻结方法版本。')
                _check(checks, key, 'pass', '方法配置与运行依赖', message, method=name, secrets=secrets)
            if mid in method_ids:
                if (not official and spec.protocol != 'libero-agent'
                        or agent.get('harness') == 'uni_robot_agent_libero'):
                    _check_method_environment(spec, agent, recipe.get('mode'), checks, mid, name)
                if not official:
                    _check_budgets(spec, agent, checks, mid, name)
    else:
        resume_environment = None

    _check(checks, 'model-connectivity', 'unchecked', '在线连通性与额度',
           '本次检查不会发起付费推理。模型服务连通性、密钥有效性与额度需在方法配置中单独验证。')
    _check(checks, 'runtime-execution', 'unchecked', '实跑验证',
           '本次检查不加载场景或执行动作。实际仿真初始化、动作执行及任务验收将在测评时记录。')
    blockers = [row['id'] for row in checks if row['status'] == 'blocked']
    blocked_methods = {key.partition(':')[2] for key in blockers}
    compatible = (sum((item.get('method_id') or spec.method_id) not in blocked_methods for item in runnable_attempts)
                  if runtime_valid and '' not in blocked_methods else 0)
    report = {'ready': not blockers, 'checks': checks, 'runnable_attempts': compatible,
              'catalog_runnable_attempts': len(runnable_attempts), 'total_attempts': len(attempts)}
    return report, credentials, resume_environment
