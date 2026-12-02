"""Single source of truth for public VLA checkpoints installed by TierAct.

The catalog separates a checkpoint being downloadable from it being runnable
on one of TierAct's action contracts.  A 32-D OpenPI base checkpoint or a
7-D LIBERO delta-end-effector policy must not be presented as a drop-in
X5 joint controller.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Iterable

MODEL_ROOT_ENV = 'TIERACT_MODEL_ROOT'
DEFAULT_MODEL_ROOT = Path('/opt/tieract-models')
CORE_CHECKOUT_FILES = ('config.json', 'model.safetensors')


@dataclass(frozen=True)
class TokenizerSpec:
    id: str
    label: str
    repo: str
    target: str
    patterns: tuple[str, ...] = ('*.json', '*.model', '*.txt', '*.jsonl')


@dataclass(frozen=True)
class ModelSpec:
    id: str
    label: str
    repo: str
    target: str
    policy_type: str
    state_dim: int
    action_dim: int
    robot: str
    profile: str
    group: str
    note: str
    checkpoint: str = ''
    patterns: tuple[str, ...] = CORE_CHECKOUT_FILES + (
        'README.md', 'policy_preprocessor*', 'policy_postprocessor*', 'train_config.json')
    cameras: tuple[str, ...] = ()
    tokenizers: tuple[str, ...] = ()
    auxiliary_repos: tuple[str, ...] = ()
    status: str = 'downloadable'
    official: bool = False

    @property
    def relative_checkpoint(self) -> str:
        return '/'.join(part for part in (self.target, self.checkpoint) if part)


TOKENIZERS = {
    'paligemma': TokenizerSpec(
        'paligemma', 'PaliGemma tokenizer', 'leo009/paligemma-3b-pt-224',
        'tokenizers/paligemma-3b-pt-224',
        ('tokenizer*', 'special_tokens_map.json', 'added_tokens.json')),
    'smolvlm2': TokenizerSpec(
        'smolvlm2', 'SmolVLM2 tokenizer', 'HuggingFaceTB/SmolVLM2-500M-Video-Instruct',
        'tokenizers/smolvlm2-500m-video-instruct',
        ('tokenizer*', 'special_tokens_map.json', 'added_tokens.json',
         'processor_config.json', 'preprocessor_config.json')),
    'bart': TokenizerSpec(
        'bart', 'BART tokenizer', 'facebook/bart-large',
        'tokenizers/bart-large',
        ('tokenizer*', 'special_tokens_map.json', 'vocab.json', 'merges.txt',
         'config.json')),
    'qwen25vl': TokenizerSpec(
        'qwen25vl', 'Qwen2.5-VL tokenizer', 'Qwen/Qwen2.5-VL-3B-Instruct',
        'tokenizers/qwen2.5-vl-3b-instruct',
        ('tokenizer*', 'special_tokens_map.json', 'added_tokens.json',
         'preprocessor_config.json', 'processor_config.json', 'chat_template*')),
    'qwen3vl': TokenizerSpec(
        'qwen3vl', 'Qwen3-VL-4B tokenizer and vision metadata', 'Qwen/Qwen3-VL-4B-Instruct',
        'tokenizers/qwen3-vl-4b-instruct',
        ('config.json', 'tokenizer*', 'special_tokens_map.json', 'added_tokens.json',
         'preprocessor_config.json', 'processor_config.json', 'chat_template*',
         'vocab.json', 'merges.txt')),
}

PLUGIN_POLICY_TYPES = frozenset(('wall_oss_05', 'lingbot_vla_v2'))


def _policy_files(*extra: str) -> tuple[str, ...]:
    return CORE_CHECKOUT_FILES + (
        'README.md', 'policy_preprocessor*', 'policy_postprocessor*',
        'train_config.json', *extra)


MODELS = {
    'robodojo-pi05-community': ModelSpec(
        'robodojo-pi05-community', 'π0.5 · RoboDojo 社区基线',
        'Myungkyu/pi05_robodojo_vanilla_b128_60k',
        'lerobot/pi05_robodojo_step45000', 'pi05', 14, 14, 'arx_x5',
        'x5_joint14', 'core',
        '社区 14D 双 X5 绝对关节动作；非 RoboDojo 官方私有 checkpoint。',
        checkpoint='checkpoints/step-45000',
        patterns=('README.md', 'checkpoints/step-45000/*'),
        cameras=('cam_high', 'cam_left_wrist', 'cam_right_wrist'),
        tokenizers=('paligemma',), status='ready'),
    'so101-stack-bowls-pi05': ModelSpec(
        'so101-stack-bowls-pi05', 'π0.5 · SO-101 stack bowls',
        'RoboColosseum/so101-stack-bowls-pi0.5', 'lerobot/so101_stack_bowls_pi05',
        'pi05', 6, 6, 'so101', 'so101_joint6_deg', 'core',
        'SO-101 stack bowls 任务微调；输出角度，侧车转换为平台弧度。',
        checkpoint='checkpoints/040000/pretrained_model',
        patterns=('README.md', 'checkpoints/040000/pretrained_model/*'),
        cameras=('front', 'wrist'), tokenizers=('paligemma',), status='ready'),
    'pi05-base': ModelSpec(
        'pi05-base', 'π0.5 基础权重', 'lerobot/pi05_base', 'lerobot/pi05_base',
        'pi05', 32, 32, 'generic', 'generic_base', 'pi',
        '32D 通用基础权重；需要机器人动作空间映射或微调后才能执行。',
        tokenizers=('paligemma',)),
    'pi05-libero-base': ModelSpec(
        'pi05-libero-base', 'π0.5 LIBERO 基础权重', 'lerobot/pi05_libero_base',
        'lerobot/pi05_libero_base', 'pi05', 8, 7, 'libero', 'libero_delta7', 'pi',
        'LIBERO 7D delta end-effector；平台需要 OSC/IK 适配器，不能作为关节块执行。',
        cameras=('image', 'image2'), tokenizers=('paligemma',), status='requires_adapter'),
    'pi05-libero': ModelSpec(
        'pi05-libero', 'π0.5 LIBERO 微调权重', 'lerobot/pi05-libero',
        'lerobot/pi05-libero', 'pi05', 8, 7, 'libero', 'libero_delta7', 'pi',
        'LIBERO 微调检查点；保留公开参考路径，当前平台不做 delta EEF 到关节目标的伪造转换。',
        cameras=('image', 'image2'), tokenizers=('paligemma',), status='requires_adapter'),
    'pi05-droid': ModelSpec(
        'pi05-droid', 'π0.5 DROID', 'lerobot/pi05_droid', 'lerobot/pi05_droid',
        'pi05', 32, 32, 'droid', 'generic_base', 'pi',
        'DROID 32D 检查点；与 X5、SO-101 和 LIBERO 的动作空间不同。',
        cameras=('base_0_rgb', 'left_wrist_0_rgb', 'right_wrist_0_rgb'),
        tokenizers=('paligemma',)),
    'pi05-robocasa': ModelSpec(
        'pi05-robocasa', 'π0.5 RoboCasa', 'lerobot/pi05_robocasa',
        'lerobot/pi05_robocasa', 'pi05', 16, 12, 'robocasa', 'robocasa_native12', 'pi',
        '12D RoboCasa 原生命令；平台 RoboCasa 后端可继续接入，当前未声明为即插即用。',
        cameras=('robot0_agentview_left', 'robot0_eye_in_hand', 'robot0_agentview_right'),
        tokenizers=('paligemma',), status='requires_adapter'),
    'pi0-base': ModelSpec(
        'pi0-base', 'π0 基础权重', 'lerobot/pi0_base', 'lerobot/pi0_base',
        'pi0', 32, 32, 'generic', 'generic_base', 'pi',
        '32D 通用基础权重；不是 RoboDojo 微调模型。',
        tokenizers=('paligemma',)),
    'pi0-libero-base': ModelSpec(
        'pi0-libero-base', 'π0 LIBERO 基础权重', 'lerobot/pi0_libero_base',
        'lerobot/pi0_libero_base', 'pi0', 8, 7, 'libero', 'libero_delta7', 'pi',
        'LIBERO 7D delta end-effector；需要 OSC/IK 适配器。',
        cameras=('image', 'image2'), tokenizers=('paligemma',), status='requires_adapter'),
    'pi0fast-base': ModelSpec(
        'pi0fast-base', 'π0-FAST 基础权重', 'lerobot/pi0fast-base', 'lerobot/pi0fast_base',
        'pi0_fast', 32, 32, 'generic', 'generic_base', 'pi',
        '32D 通用基础权重；需要机器人动作空间映射或微调。',
        tokenizers=('paligemma',)),
    'pi0fast-libero': ModelSpec(
        'pi0fast-libero', 'π0-FAST LIBERO', 'lerobot/pi0fast-libero',
        'lerobot/pi0fast_libero', 'pi0_fast', 32, 7, 'libero', 'libero_delta7', 'pi',
        'LIBERO 7D delta end-effector；需要 OSC/IK 适配器。',
        cameras=('image', 'image2', 'empty_camera_0'), tokenizers=('paligemma',),
        status='requires_adapter'),
    'smolvla-base': ModelSpec(
        'smolvla-base', 'SmolVLA 基础权重', 'lerobot/smolvla_base', 'lerobot/smolvla_base',
        'smolvla', 6, 6, 'so101', 'so101_norm6', 'core',
        'SO-101 6D 基础权重；平台按现有归一化标定映射。',
        cameras=('camera1', 'camera2', 'camera3'), tokenizers=('smolvlm2',), status='ready'),
    'smolvla-libero': ModelSpec(
        'smolvla-libero', 'SmolVLA LIBERO', 'lerobot/smolvla_libero',
        'lerobot/smolvla_libero', 'smolvla', 8, 7, 'libero', 'libero_delta7', 'vla',
        'LIBERO 7D delta end-effector；需要 OSC/IK 适配器。',
        cameras=('camera1', 'camera2'), tokenizers=('smolvlm2',), status='requires_adapter'),
    'so101-stack-bowls-molmoact2': ModelSpec(
        'so101-stack-bowls-molmoact2', 'MolmoAct2 · SO-101 stack bowls',
        'RoboColosseum/so101-stack-bowls-molmoact2', 'lerobot/so101_stack_bowls_molmoact2',
        'molmoact2', 6, 6, 'so101', 'so101_joint6_deg', 'vla',
        'SO-101 stack bowls 任务微调；角度动作转换为平台弧度。',
        checkpoint='checkpoints/040000/pretrained_model',
        patterns=('README.md', 'checkpoints/040000/pretrained_model/*'),
        cameras=('front', 'wrist'), auxiliary_repos=('allenai/MolmoAct2',),
        status='experimental'),
    'so101-stack-bowls-groot': ModelSpec(
        'so101-stack-bowls-groot', 'GR00T N1.7 · SO-101 stack bowls',
        'RoboColosseum/so101-stack-bowls-gr00t-n1.7',
        'lerobot/so101_stack_bowls_groot_n17', 'groot', 6, 6, 'so101',
        'so101_joint6_deg', 'vla',
        'SO-101 stack bowls 任务微调；依赖 GR00T N1.7 处理器与基座资产。',
        checkpoint='checkpoints/040000/pretrained_model',
        patterns=('README.md', 'checkpoints/040000/pretrained_model/*'),
        cameras=('front', 'wrist'), auxiliary_repos=('nvidia/GR00T-N1.7-3B',),
        status='experimental'),
    'wall-oss-05': ModelSpec(
        'wall-oss-05', 'WALL-OSS 0.5', 'lerobot/wall-oss-0.5', 'lerobot/wall_oss_05',
        'wall_oss_05', 26, 26, 'generic', 'generic26', 'vla',
        '26D 通用操作策略；由 LeRobot 0.7.0 插件侧车加载，当前平台没有 26D 本体合同。',
        patterns=_policy_files('preprocessor_config.json', 'processor_config.json',
                               'tokenizer*', 'vocab.json', 'merges.txt', 'chat_template.jinja'),
        cameras=('face_view', 'right_wrist_view'), status='plugin_ready'),
    'xvla-base': ModelSpec(
        'xvla-base', 'X-VLA 基础权重', 'lerobot/xvla-base', 'lerobot/xvla_base',
        'xvla', 8, 20, 'generic', 'xvla20', 'vla',
        '20D 多本体基础权重；需要 embodiment/domain 映射。',
        cameras=('image', 'image2', 'image3'), tokenizers=('bart',),
        status='requires_adapter'),
    'xvla-libero': ModelSpec(
        'xvla-libero', 'X-VLA LIBERO', 'lerobot/xvla-libero', 'lerobot/xvla_libero',
        'xvla', 9, 20, 'libero', 'xvla20', 'vla',
        'LIBERO 检查点；20D 输出不是平台 8D 关节合同。',
        cameras=('image', 'image2'), tokenizers=('bart',), status='requires_adapter'),
    'molmoact2-libero': ModelSpec(
        'molmoact2-libero', 'MolmoAct2 LIBERO', 'lerobot/MolmoAct2-LIBERO-LeRobot',
        'lerobot/molmoact2_libero', 'molmoact2', 8, 7, 'libero', 'libero_delta7',
        'vla', 'LIBERO 7D delta end-effector；需要 OSC/IK 适配器。',
        cameras=('image', 'wrist_image'), auxiliary_repos=('allenai/MolmoAct2',),
        status='requires_adapter'),
    'vla-jepa-libero': ModelSpec(
        'vla-jepa-libero', 'VLA-JEPA LIBERO', 'lerobot/VLA-JEPA-LIBERO',
        'lerobot/vla_jepa_libero', 'vla_jepa', 8, 7, 'libero', 'libero_delta7',
        'vla', 'LIBERO 7D delta end-effector；需要 OSC/IK 适配器。',
        cameras=('image', 'image2'), tokenizers=('qwen25vl',), status='requires_adapter'),
    'eo1-base': ModelSpec(
        'eo1-base', 'EO1 基础权重', 'lerobot/eo1-base', 'lerobot/eo1_base',
        'eo1', 32, 32, 'generic', 'generic32', 'vla',
        '32D 通用策略；需本体动作映射。',
        patterns=_policy_files('processor_config.json', 'tokenizer*'),
        tokenizers=('qwen25vl',), status='requires_adapter'),
    'lingbot-vla-v2-base': ModelSpec(
        'lingbot-vla-v2-base', 'LingBot VLA v2 基础权重',
        'lerobot/lingbot_vla_v2_base', 'lerobot/lingbot_vla_v2_base',
        'lingbot_vla_v2', 55, 55, 'generic', 'generic55', 'vla',
        '55D 全本体槽位策略；由 LeRobot 0.7.0 插件侧车加载，需 canonical joint/slot 映射。',
        patterns=_policy_files('tokenizer/*', 'chat_template_tokenizer/*',
                               'image_processor/*'),
        cameras=('camera_top', 'camera_wrist_left', 'camera_wrist_right'),
        tokenizers=('qwen3vl',), auxiliary_repos=('Qwen/Qwen3-VL-4B-Instruct',),
        status='plugin_ready'),
}


PROFILE_ROBOTS = {
    'x5_joint14': ('arx_x5',),
    'so101_joint6_deg': ('so101',),
    'so101_norm6': ('so101',),
    'libero_delta7': (),
    'robocasa_native12': ('robocasa',),
    'generic26': (),
    'xvla20': (),
    'generic32': (),
    'generic55': (),
    'generic_base': (),
}


def model_root(root: str | Path | None = None) -> Path:
    if root:
        return Path(root).expanduser().resolve()
    configured = os.environ.get(MODEL_ROOT_ENV)
    if configured:
        return Path(configured).expanduser().resolve()
    return DEFAULT_MODEL_ROOT


def model_roots(root: str | Path | None = None) -> tuple[Path, ...]:
    if root:
        return (Path(root).expanduser().resolve(),)
    roots = [model_root()]
    try:
        from .data_paths import data_path
        roots.append(data_path('models'))
    except (ImportError, ValueError, OSError):
        pass
    unique = []
    for item in roots:
        if item not in unique:
            unique.append(item)
    return tuple(unique)


def checkpoint_path(spec: ModelSpec, root: str | Path | None = None) -> Path:
    return model_root(root).joinpath(spec.relative_checkpoint)


def find_installed(spec: ModelSpec, root: str | Path | None = None) -> Path | None:
    for base in model_roots(root):
        path = base.joinpath(spec.relative_checkpoint)
        if all((path / name).is_file() for name in CORE_CHECKOUT_FILES):
            return path
    return None


def find_tokenizer(name: str, root: str | Path | None = None) -> Path | None:
    spec = TOKENIZERS[name]
    for base in model_roots(root):
        path = base / spec.target
        if path.is_dir() and any(path.iterdir()):
            return path
    return None


def tokenizer_paths(root: str | Path | None = None) -> dict[str, Path]:
    return {name: path for name in TOKENIZERS if (path := find_tokenizer(name, root))}


def compatible(spec: ModelSpec, robot: str | None) -> tuple[bool, str]:
    """Return whether the checkpoint can target the current robot action contract."""
    if spec.status in ('gated',):
        return False, spec.note
    if spec.status in ('requires_adapter', 'requires_plugin'):
        return False, spec.note
    if not robot:
        return True, ''
    allowed = PROFILE_ROBOTS.get(spec.profile, ())
    if robot in allowed:
        return True, ''
    if not allowed:
        return False, spec.note
    return False, f'{spec.label} 仅适配 {", ".join(allowed)}；当前机器人为 {robot}。'


def public_specs(root: str | Path | None = None, *, installed_only: bool = False,
                 robot: str | None = None) -> list[dict]:
    rows = []
    for spec in MODELS.values():
        path = find_installed(spec, root)
        if installed_only and path is None:
            continue
        compatible_here, reason = compatible(spec, robot)
        rows.append({
            'id': spec.id, 'label': spec.label, 'repo': spec.repo,
            'path': str(path) if path else str(checkpoint_path(spec, root)),
            'installed': path is not None, 'policy_type': spec.policy_type,
            'state_dim': spec.state_dim, 'action_dim': spec.action_dim,
            'robot': spec.robot, 'profile': spec.profile, 'group': spec.group,
            'cameras': list(spec.cameras), 'status': spec.status,
            'compatible': compatible_here, 'reason': reason,
            'official': spec.official, 'note': spec.note,
            'sidecar_port': 8011 if spec.policy_type in PLUGIN_POLICY_TYPES else 8010,
        })
    return rows


def find_spec(value: str | Path) -> ModelSpec | None:
    text = str(value).strip()
    for spec in MODELS.values():
        if text == spec.id or text == spec.repo:
            return spec
        if (text.rstrip('/').endswith(spec.relative_checkpoint)
                or text.rstrip('/').endswith(spec.target)):
            return spec
    return None


def preferred_model(profile: str, root: str | Path | None = None) -> str | None:
    for spec in MODELS.values():
        if spec.profile == profile and find_installed(spec, root):
            return str(find_installed(spec, root))
    for spec in MODELS.values():
        if spec.profile == profile:
            return spec.repo
    return None


def policy_type_for_model(model: str | Path) -> str | None:
    """Resolve a local checkpoint or catalog repo to its LeRobot policy type."""
    spec = find_spec(model)
    if spec:
        return spec.policy_type
    path = Path(model)
    if path.is_dir() and (path / 'config.json').is_file():
        try:
            value = read_checkpoint_config(path).get('type')
        except (OSError, ValueError, TypeError):
            return None
        return value if isinstance(value, str) else None
    return None


def local_policy_port(model: str | Path) -> int:
    """0.7.0 plugin policies use an isolated sidecar on 8011."""
    return 8011 if policy_type_for_model(model) in PLUGIN_POLICY_TYPES else 8010


def read_checkpoint_config(path: str | Path) -> dict:
    value = json.loads((Path(path) / 'config.json').read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError('检查点 config.json 必须是对象。')
    return value


def dimensions(config: dict) -> tuple[int | None, int | None]:
    def shape(feature):
        try:
            values = feature.get('shape') if isinstance(feature, dict) else feature.shape
            return int(values[0])
        except (AttributeError, KeyError, IndexError, TypeError, ValueError):
            return None
    return (shape((config.get('input_features') or {}).get('observation.state', {})),
            shape((config.get('output_features') or {}).get('action', {})))


def infer_profile(path: str | Path, robot: str | None) -> tuple[str, str]:
    """Infer a safe mapping for paths outside the curated registry."""
    config = read_checkpoint_config(path)
    state_dim, action_dim = dimensions(config)
    spec = next((item for item in MODELS.values()
                 if Path(path).as_posix().endswith(item.relative_checkpoint)), None)
    if spec:
        return spec.profile, spec.note
    if robot == 'arx_x5' and state_dim == 14 and action_dim == 14:
        return 'x5_joint14', '14D 双 X5 绝对关节动作。'
    if robot == 'so101' and state_dim == 6 and action_dim == 6:
        names = config.get('action_feature_names') or []
        if names and any(str(name).endswith('.pos') for name in names):
            return 'so101_joint6_deg', 'SO-101 角度动作；侧车转换为平台弧度。'
        return 'so101_norm6', 'SO-101 归一化动作；侧车使用范围标定。'
    return 'unsupported', (
        f'检查点需要 {state_dim or "未知"} 维状态、{action_dim or "未知"} 维动作；'
        f'当前机器人为 {robot or "未连接"}，没有声明匹配的动作适配器。')


def filter_specs(group: str | None = None, ids: Iterable[str] | None = None) -> list[ModelSpec]:
    selected = list(ids) if ids is not None else list(MODELS)
    unknown = [name for name in selected if name not in MODELS]
    if unknown:
        raise ValueError('未知模型：' + ', '.join(unknown))
    return [MODELS[name] for name in selected
            if group in (None, '', 'all') or MODELS[name].group == group]
