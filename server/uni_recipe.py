"""Conformance labels derive from immutable configuration, never display names."""
from .uni_libero_profile import LIBERO_ADAPTER, UNI_HARNESSES, UNI_LIBERO_HARNESS


def uni_recipe_profile(config):
    value = config if isinstance(config, dict) else config.model_dump()
    if value.get('harness') not in UNI_HARNESSES:
        return None
    if value.get('harness') == UNI_LIBERO_HARNESS:
        return {'mode': 'Direct', 'label': 'Direct · LIBERO Panda 适配',
                'single_model_baseline': False, 'actor_enabled': False, 'actor_model': None,
                'actor_usage': 'disabled', 'extensions': ['标准 LIBERO 环境适配'],
                'environment_adapter': LIBERO_ADAPTER, 'benchmark_equivalent': False, 'source': 'frozen_config'}
    actor = value.get('autonomy_actor_enabled') is True
    router = bool((value.get('router') or {}).get('enabled'))
    extensions = []
    if router: extensions.append('Router')
    if value.get('autonomy_policy_kind'): extensions.append('外部动作策略')
    if value.get('autonomy_tools'): extensions.append('附加工具')
    mode = 'Hybrid' if actor else 'Direct'
    return {'mode': mode, 'label': mode + (' · ' + ' / '.join(extensions) + ' 扩展' if extensions else ''),
            'single_model_baseline': not extensions,
            'actor_enabled': actor, 'actor_model': value.get('autonomy_actor_model') if actor else None,
            'actor_usage': 'available_not_evidence_of_invocation' if actor else 'disabled',
            'extensions': extensions, 'source': 'frozen_config'}
