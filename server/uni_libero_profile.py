"""Identity and compatibility rules for the standard LIBERO Direct adapter."""

UNI_LIBERO_HARNESS = 'uni_robot_agent_libero'
UNI_HARNESSES = frozenset({'uni_robot_agent', UNI_LIBERO_HARNESS})
LIBERO_ADAPTER = 'tieract_uni_libero_panda_v1'
LIBERO_CONTROL_FRAME = 'panda_eef_site'
LIBERO_CONTROL_HZ = 20.0
LIBERO_MAX_NATIVE_STEPS = 1_000_000


def validate_libero_environment(backend, robot, protocol='platform-catalog'):
    if backend != 'libero' or robot != 'panda' or protocol != 'platform-catalog':
        raise ValueError('uni-robot-agent · LIBERO 仅支持平台目录测评中的标准 LIBERO 和 Panda。')


def validate_libero_recipe(config):
    if config.harness_mode != 'autonomous':
        raise ValueError('uni-robot-agent · LIBERO 需要自主工具编排模式。')
    if (config.router.enabled or config.autonomy_actor_enabled
            or config.autonomy_policy_kind or config.autonomy_tools):
        raise ValueError('uni-robot-agent · LIBERO 当前使用单模型 Direct，不接入 Router、Hybrid actor 或额外策略和工具。')
