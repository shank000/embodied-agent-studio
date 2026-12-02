"""Local LeRobot policy sidecar. Run in .venv-policy, independent of MuJoCo."""
import base64
import gc
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import threading
import time

# Xet's parallel transfer buffers exhausted available host memory during setup.
os.environ.setdefault('HF_HUB_DISABLE_XET', '1')
os.environ.setdefault('HF_HUB_DOWNLOAD_TIMEOUT', '120')

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from .vla_models import (
    TOKENIZERS, dimensions, find_installed, find_spec, find_tokenizer, infer_profile,
    model_root, public_specs,
)

app = FastAPI(title='Embodied Studio · Local LeRobot VLA')
lock = threading.Lock()
loaded = {}
status = {'status': 'idle', 'message': '尚未加载本地策略。'}


TOKENIZER_ALIASES = {
    'google/paligemma-3b-pt-224': 'paligemma',
    'paligemma-3b-pt-224': 'paligemma',
    'HuggingFaceTB/SmolVLM2-500M-Video-Instruct': 'smolvlm2',
    'facebook/bart-large': 'bart',
    'Qwen/Qwen2.5-VL-3B-Instruct': 'qwen25vl',
    'Qwen/Qwen3-VL-4B-Instruct': 'qwen3vl',
}


class LoadRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    model: str = 'lerobot/smolvla_base'
    device: str = 'cpu'


class InferenceRequest(LoadRequest):
    protocol: str = 'embodied-policy-v1'
    task: str
    observation: dict
    seed: int = 42
    reset: bool = False
    horizon: int = Field(default=10, ge=1, le=50)
    dt_s: float = Field(default=.05, ge=.02, le=.5)
    recovery_feedback: str | None = None


def _resolve_checkpoint(model_path):
    spec = find_spec(model_path)
    if os.path.isdir(model_path):
        root = Path(model_path)
    elif spec and spec.id == 'smolvla-base' and (installed := find_installed(spec)):
        root = installed
    else:
        from huggingface_hub import snapshot_download
        patterns = list(spec.patterns) if spec else ['**/*.json', '**/*.safetensors', 'README.md']
        root = Path(snapshot_download(model_path, allow_patterns=patterns,
                                     max_workers=1))
    if (root / 'config.json').is_file():
        return root
    if spec and spec.checkpoint:
        for candidate in (root / spec.checkpoint,
                          root / spec.target / spec.checkpoint):
            if (candidate / 'config.json').is_file():
                return candidate
    candidates = sorted(root.glob('**/config.json'))
    if len(candidates) == 1:
        return candidates[0].parent
    if not candidates:
        raise ValueError(f'策略检查点缺少 config.json：{root}')
    raise ValueError('策略检查点包含多个 config.json；请把模型路径直接指向所需的 checkpoint 子目录。')


def _policy_type(checkpoint_path):
    try:
        value = json.loads((checkpoint_path / 'config.json').read_text(encoding='utf-8'))
        result = value.get('type')
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError('策略检查点缺少有效的 config.json/type。') from exc
    if not isinstance(result, str) or not result:
        raise ValueError('策略检查点没有声明 policy type。')
    return result


def _processor_tokenizer_override(checkpoint_path):
    """Point a serialized processor at the reviewed local tokenizer when possible."""
    candidates = []
    path = checkpoint_path / 'policy_preprocessor.json'
    if path.is_file():
        try:
            value = json.loads(path.read_text(encoding='utf-8'))
            for step in value.get('steps') or []:
                if step.get('registry_name') == 'tokenizer_processor':
                    name = (step.get('config') or {}).get('tokenizer_name')
                    if isinstance(name, str):
                        candidates.append(name)
        except (OSError, ValueError, TypeError):
            pass
    spec = find_spec(str(checkpoint_path))
    if spec:
        candidates.extend(TOKENIZERS[name].repo for name in spec.tokenizers)
    for name in candidates:
        key = TOKENIZER_ALIASES.get(name)
        local = find_tokenizer(key) if key else None
        if local:
            return {'tokenizer_name': str(local)}
    configured = os.environ.get('TIERACT_PALIGEMMA_TOKENIZER')
    if configured and Path(configured).is_dir():
        return {'tokenizer_name': str(Path(configured).resolve())}
    return None


def _load_smolvla(checkpoint_path, device, torch):
    from lerobot.policies.smolvla.configuration_smolvla import SmolVLAConfig
    from lerobot.policies.smolvla.modeling_smolvla import SmolVLAPolicy
    from lerobot.policies.factory import make_pre_post_processors
    config = SmolVLAConfig.from_pretrained(str(checkpoint_path))
    config.device = device
    config.load_vlm_weights = False
    from accelerate import init_empty_weights
    from safetensors.torch import load_file
    source = config.vlm_model_name
    local = find_tokenizer('smolvlm2') if source == TOKENIZERS['smolvlm2'].repo else None
    if local is None:
        with init_empty_weights():
            policy = SmolVLAPolicy(config)
    else:
        with TemporaryDirectory(prefix='tieract-smolvlm2-') as folder:
            processor_root = Path(folder)
            processor_files = ('tokenizer.json','tokenizer_config.json','special_tokens_map.json',
                               'added_tokens.json','processor_config.json','preprocessor_config.json')
            for name in processor_files:
                source_file = local / name
                if source_file.is_file():
                    (processor_root / name).symlink_to(source_file.resolve())
            config_file = Path(__file__).with_name('smolvlm2_architecture.json')
            (processor_root / 'config.json').write_bytes(config_file.read_bytes())
            config.vlm_model_name = str(processor_root)
            with init_empty_weights():
                policy = SmolVLAPolicy(config)
            config.vlm_model_name = source
    weights = load_file(str(checkpoint_path / 'model.safetensors'), device=device, backend='pread')
    aliases = {}
    for name, parameter in policy.named_parameters(remove_duplicate=False):
        aliases.setdefault(id(parameter), []).append(name)
    for group in aliases.values():
        source = next((name for name in group if name in weights), None)
        if source:
            for name in group:
                if name not in weights:
                    weights[name] = weights[source]
    policy.load_state_dict(weights, strict=True, assign=True)
    del weights
    policy.to(device).eval()
    overrides = {'device_processor': {'device': device}}
    tokenizer = _processor_tokenizer_override(checkpoint_path)
    if tokenizer:
        overrides['tokenizer_processor'] = tokenizer
    pre, post = make_pre_post_processors(policy.config, pretrained_path=str(checkpoint_path),
        preprocessor_overrides=overrides)
    return config, policy, pre, post


def _load_safetensors_pread(path, device):
    from safetensors.torch import load_file
    try:
        return load_file(str(path), device=device, backend='pread')
    except TypeError:
        return load_file(str(path), device=device)


def _load_checkpoint_weights_fast(policy_class, config, checkpoint_path, device, torch):
    """Low-RAM load via init_empty_weights + safetensors pread, with clean fallback."""
    single = checkpoint_path / 'model.safetensors'
    index = checkpoint_path / 'model.safetensors.index.json'
    shard_paths = []
    if single.is_file():
        shard_paths = [single]
    elif index.is_file():
        try:
            weight_map = (json.loads(index.read_text(encoding='utf-8')) or {}).get('weight_map') or {}
            names = list(dict.fromkeys(weight_map.values()))
            candidates = [checkpoint_path / name for name in names]
            if candidates and all(item.is_file() and item.suffix == '.safetensors' for item in candidates):
                shard_paths = candidates
        except (OSError, ValueError, TypeError):
            shard_paths = []
    if not shard_paths:
        return None
    policy = None
    weights = None
    try:
        from accelerate import init_empty_weights
        with init_empty_weights():
            policy = policy_class(config)
        weights = {}
        for shard in shard_paths:
            weights.update(_load_safetensors_pread(shard, device))
        aliases = {}
        for name, parameter in policy.named_parameters(remove_duplicate=False):
            aliases.setdefault(id(parameter), []).append(name)
        for group in aliases.values():
            source = next((name for name in group if name in weights), None)
            if source:
                for name in group:
                    if name not in weights:
                        weights[name] = weights[source]
        policy.load_state_dict(weights, strict=True, assign=True)
        del weights
        weights = None
        if any(tensor.is_meta for tensor in (*policy.parameters(), *policy.buffers())):
            raise RuntimeError('fast loader left meta tensors; falling back to from_pretrained')
        policy.to(device).eval()
        return policy
    except Exception:
        del weights
        del policy
        gc.collect()
        if device == 'cuda':
            torch.cuda.empty_cache()
        return None


def _load_lerobot(checkpoint_path, device, torch, policy_type):
    from lerobot.configs import PreTrainedConfig
    from lerobot.policies.factory import get_policy_class, make_pre_post_processors
    # Every built-in config must be imported before draccus can resolve the
    # serialized "type" tag.  The module import is lazy and only happens when a
    # non-SmolVLA checkpoint is actually requested.
    import lerobot.policies  # noqa: F401
    if policy_type not in PreTrainedConfig.get_known_choices():
        raise ValueError(
            f'当前 LeRobot 运行时未注册策略类型 {policy_type}；'
            '需要安装对应的 LeRobot 插件或使用已发布的 LeRobot 转换检查点。')
    config = PreTrainedConfig.from_pretrained(str(checkpoint_path))
    config.device = device
    if hasattr(config, 'compile_model'):
        config.compile_model = False
    if hasattr(config, 'use_amp'):
        config.use_amp = False
    if policy_type == 'wall_oss_05':
        # The checkpoint ships its Qwen2.5-VL processor assets. Repin the
        # backbone and tokenizer step here so loading does not depend on a
        # second Hub download.
        config.pretrained_name_or_path = str(checkpoint_path)
    elif policy_type == 'lingbot_vla_v2':
        qwen = find_tokenizer('qwen3vl')
        if qwen is None:
            raise ValueError(
                'LingBot-VLA 2.0 需要本地 Qwen3-VL-4B config/tokenizer；'
                '请先运行 download_vla_weights.py --models lingbot-vla-v2-base。')
        config.tokenizer_path = str(qwen)
    policy_class = get_policy_class(config.type)
    policy = _load_checkpoint_weights_fast(policy_class, config, checkpoint_path, device, torch)
    if policy is None:
        policy = policy_class.from_pretrained(str(checkpoint_path), config=config, strict=True)
        policy.to(device).eval()
    overrides = {'device_processor': {'device': device}}
    if policy_type == 'wall_oss_05':
        overrides['wall_oss_05_tokenizer'] = {'processor_name': str(checkpoint_path)}
    elif policy_type == 'lingbot_vla_v2':
        chat = checkpoint_path / 'chat_template_tokenizer'
        tokenizer = checkpoint_path / 'tokenizer'
        if not chat.is_dir() or not tokenizer.is_dir():
            raise ValueError('LingBot-VLA 2.0 检查点缺少 tokenizer/chat_template_tokenizer。')
        qwen = find_tokenizer('qwen3vl')
        overrides.update({
            'lingbot_vla_v2_image': {'tokenizer_path': str(qwen)},
            'lingbot_vla_v2_chat_template': {'tokenizer_name': str(chat)},
            'tokenizer_processor': {'tokenizer_name': str(tokenizer)},
        })
    else:
        tokenizer = _processor_tokenizer_override(checkpoint_path)
        if tokenizer:
            overrides['tokenizer_processor'] = tokenizer
    pre, post = make_pre_post_processors(config, pretrained_path=str(checkpoint_path),
        preprocessor_overrides=overrides)
    return config, policy, pre, post


def load_policy(model_path, device):
    global loaded
    from .policy_artifact_registry import artifact_id, artifact_manifest, public_evidence
    key=artifact_id(model_path)
    artifact=None
    if key:
        artifact_path,manifest=artifact_manifest(key,verify_files=True)
        artifact=public_evidence(manifest)
    if loaded.get('model') == model_path and loaded.get('device') == device:
        evidence = artifact if artifact is not None else loaded.get('artifact_evidence')
        status.pop('artifact_evidence', None)
        if evidence:
            status['artifact_evidence'] = evidence
        policy_type = loaded.get('policy_type') or 'policy'
        status.update(status='ready', message=f'{policy_type} 已加载；权重来源与微调范围以 checkpoints 为准。',
                      model=model_path, device=device, policy_type=policy_type)
        return
    status.update(status='loading', message=f'正在加载 {model_path}；首次使用需要下载权重。')
    import torch
    torch.set_num_threads(4)
    if device not in ('cuda', 'cpu'):
        raise ValueError('推理设备仅支持 cuda 或 cpu。')
    if device == 'cuda' and not torch.cuda.is_available():
        raise ValueError('CUDA 不可用，请在策略配置中选择 CPU。')
    checkpoint_path = artifact_path if artifact else _resolve_checkpoint(model_path)
    policy_type = _policy_type(checkpoint_path)
    loaded = {}
    if device == 'cuda':
        torch.cuda.empty_cache()
    if policy_type == 'smolvla':
        config, policy, pre, post = _load_smolvla(checkpoint_path, device, torch)
    else:
        config, policy, pre, post = _load_lerobot(checkpoint_path, device, torch, policy_type)
    if artifact:
        artifact_manifest(key,verify_files=True)
    gc.collect()
    loaded = {
        'model': model_path, 'checkpoint_path': str(checkpoint_path), 'device': device,
        'policy_type': policy_type, 'policy': policy, 'pre': pre, 'post': post, 'config': config,
        'artifact_evidence': artifact,
    }
    status.pop('artifact_evidence',None)
    if artifact:
        status['artifact_evidence']=artifact
    status.update(status='ready', message=f'{policy_type} 已加载；权重来源与微调范围以 checkpoints 为准。',
                  model=model_path, device=device, policy_type=policy_type)


@app.get('/health')
def health():
    return {'service': 'embodied-local-vla', 'legacy_service': 'embodied-smolvla', **status}


@app.get('/models')
def models():
    tokenizers = {}
    for name in TOKENIZERS:
        path = find_tokenizer(name)
        if path:
            tokenizers[name] = str(path)
    return {'root': str(model_root()), 'models': public_specs(), 'tokenizers': tokenizers}


@app.post('/load')
def load(request: LoadRequest):
    with lock:
        try:
            load_policy(request.model, request.device)
        except Exception as exc:
            status.update(status='error', message=f'{type(exc).__name__}: {exc}')
            raise HTTPException(400, status['message']) from exc
    return health()


def _x5_state(obs):
    robots = obs.get('robots') or []
    if len(robots) != 2:
        raise ValueError('RoboDojo π0.5 需要左右双 X5 的完整状态。')
    values, names = [], []
    for robot in robots:
        actuators = robot.get('actuators') or []
        if len(actuators) == 7:
            values.extend(float(item['position']) for item in actuators)
            names.extend(item['name'] for item in actuators)
            continue
        joints = robot.get('joints') or []
        if len(joints) != 6:
            raise ValueError('双 X5 每臂需要 6 个关节。')
        values.extend(float(item['position_rad']) for item in joints)
        values.append(float((robot.get('gripper') or {}).get('position', 1.0)))
        names.extend(item['name'] for item in joints)
        names.append('gripper')
    return values, names


def _so101_state(obs, degrees=False):
    controls = obs.get('actuators') or []
    if obs.get('robot') != 'so101' or len(controls) != 6:
        raise ValueError('SO-101 检查点需要 6 个执行器状态。')
    values = [float(item['position']) for item in controls]
    if degrees:
        import math
        values = [math.degrees(value) for value in values]
    return values, [item['name'] for item in controls]


def _feature_is_visual(feature):
    value = getattr(feature, 'type', feature.get('type') if isinstance(feature, dict) else None)
    return str(value).rsplit('.', 1)[-1] == 'VISUAL' or value == 'VISUAL'


def _camera_for_key(key, index, cameras):
    aliases = {
        'cam_high': ('head', 'front', 'camera1'),
        'base_0_rgb': ('head', 'front', 'camera1'),
        'camera_top': ('head', 'front', 'camera1'),
        'face_view': ('head', 'front', 'camera1'),
        'image': ('head', 'front', 'camera1', 'side'),
        'camera1': ('head', 'front', 'camera1'),
        'front': ('front', 'head', 'camera1'),
        'cam_left_wrist': ('left_wrist', 'wrist', 'camera3'),
        'left_wrist_0_rgb': ('left_wrist', 'wrist', 'camera3'),
        'camera_wrist_left': ('left_wrist', 'wrist', 'camera3'),
        'image2': ('left_wrist', 'wrist', 'camera2', 'side'),
        'camera2': ('wrist', 'side', 'camera2'),
        'wrist': ('wrist', 'side', 'camera2'),
        'wrist_image': ('wrist', 'side', 'camera2'),
        'right_wrist_view': ('right_wrist', 'wrist', 'camera3'),
        'cam_right_wrist': ('right_wrist', 'wrist', 'camera3'),
        'right_wrist_0_rgb': ('right_wrist', 'wrist', 'camera3'),
        'camera_wrist_right': ('right_wrist', 'wrist', 'camera3'),
        'image3': ('right_wrist', 'side', 'camera3'),
        'camera3': ('right_wrist', 'side', 'camera3'),
    }
    name = key.rsplit('.', 1)[-1]
    if name.startswith('empty_camera'):
        return None
    for preferred in aliases.get(name, (name,)):
        if preferred in cameras:
            return preferred
    ordered = list(cameras)
    if index >= len(ordered):
        raise ValueError('策略相机键与当前观察数量不匹配。')
    return ordered[index]


def _decode_image(camera, np, torch, Image):
    pixels = np.array(Image.open(io.BytesIO(base64.b64decode(camera['image_base64']))).convert('RGB'))
    return torch.from_numpy(pixels.copy()).permute(2, 0, 1).float() / 255


def _empty_image(key, torch):
    match = re.search(r'empty_camera_(\d+)', key)
    if not match:
        return None
    return torch.zeros((3, 224, 224), dtype=torch.float32)


def _visual_keys(config):
    keys = [key for key, feature in (config.input_features or {}).items()
            if _feature_is_visual(feature)]
    if keys:
        return keys
    return []


def _state_and_names(obs, profile, config):
    if profile == 'x5_joint14':
        return _x5_state(obs)
    if profile in ('so101_joint6_deg', 'so101_norm6'):
        return _so101_state(obs, degrees=profile == 'so101_joint6_deg')
    state_dim = dimensions({'input_features': config.input_features})[0]
    if obs.get('robot') == 'so101' and state_dim == 6:
        return _so101_state(obs)
    raise ValueError(
        f'当前检查点需要 {state_dim or "未知"} 维状态，未声明 {obs.get("robot") or "当前机器人"} 的状态适配器。')


def _generic_state(obs, profile):
    controls = obs.get('actuators') or []
    expected = 26 if profile == 'generic26' else 55 if profile == 'generic55' else None
    if expected is None or len(controls) != expected:
        raise ValueError(
            f'{profile} 需要 {expected} 维原生状态；当前观察提供 {len(controls)} 维。'
            '该基础检查点需要先登记对应本体的槽位映射。')
    return ([float(item['position']) for item in controls],
            [item['name'] for item in controls])


@app.post('/predict')
def predict(request: InferenceRequest):
    if request.protocol != 'embodied-policy-v1':
        raise HTTPException(400, '不支持的策略协议。')
    obs = request.observation
    with lock:
        try:
            load_policy(request.model, request.device)
            import numpy as np
            import torch
            from PIL import Image
            policy = loaded['policy']
            if request.reset:
                policy.reset()
            torch.manual_seed(request.seed)
            cameras = {camera['name']: camera for camera in obs.get('cameras', [])}
            profile, reason = infer_profile(loaded['checkpoint_path'], obs.get('robot'))
            if profile == 'unsupported':
                raise ValueError(reason)
            config = loaded['config']
            state_dim, action_dim = dimensions({
                'input_features': config.input_features,
                'output_features': config.output_features,
            })
            if profile == 'so101_norm6' and loaded['policy_type'] != 'smolvla':
                profile = 'so101_joint6_deg'
            if profile == 'so101_norm6':
                if obs.get('robot') != 'so101':
                    raise ValueError('默认 SmolVLA 适配 SO-101；请切换机械臂，或选择 π0.5 RoboDojo 检查点。')
                controls = obs['actuators']
                if len(controls) != 6:
                    raise ValueError('SO-101 应有 6 个执行器。')
                lower = np.array([a['min'] for a in controls])
                upper = np.array([a['max'] for a in controls])
                position = np.array([a['position'] for a in controls])
                normalized = (position - lower) / (upper - lower) * 200 - 100
                normalized[-1] = (position[-1] - lower[-1]) / (upper[-1] - lower[-1]) * 100
                batch = {'observation.state': torch.tensor(normalized, dtype=torch.float32), 'task': request.task}
                keys = list(policy.config.image_features)
                if len(keys) != 3:
                    raise ValueError('本地 SmolVLA 适配器要求三路相机。')
                for key, name in zip(keys, ('front', 'side', 'wrist')):
                    if name not in cameras:
                        raise ValueError(f'SmolVLA 需要相机 {name}。')
                    batch[key] = _decode_image(cameras[name], np, torch, Image)
            elif profile in ('x5_joint14', 'so101_joint6_deg', 'generic26', 'generic55'):
                state, joint_names = (_generic_state(obs, profile)
                                      if profile in ('generic26', 'generic55')
                                      else _state_and_names(obs, profile, config))
                state_feature = config.input_features['observation.state']
                state_dim = tuple(state_feature.shape)[0]
                if len(state) != state_dim:
                    raise ValueError(f'检查点要求 {state_dim} 维状态，当前观察为 {len(state)} 维；请选择匹配本体的权重。')
                batch = {'observation.state': torch.tensor(state, dtype=torch.float32), 'task': request.task}
                keys = _visual_keys(config)
                for index, key in enumerate(keys):
                    empty = _empty_image(key, torch)
                    if empty is not None:
                        batch[key] = empty
                        continue
                    name = _camera_for_key(key, index, cameras)
                    if name not in cameras:
                        raise ValueError(f'策略需要的相机 {name} 当前未提供。')
                    batch[key] = _decode_image(cameras[name], np, torch, Image)
            else:
                raise ValueError(reason or f'{profile} 尚无当前平台动作适配器。')
            started = time.perf_counter()
            precision = torch.autocast(request.device, dtype=torch.bfloat16)
            with torch.inference_mode(), precision:
                processed = loaded['pre'](batch)
                raw = policy.predict_action_chunk(processed)
                actions = loaded['post'](raw)[0, :request.horizon].float().cpu().numpy()
            if not np.isfinite(actions).all():
                raise ValueError('策略输出包含非有限值。')
            if profile == 'so101_norm6':
                if actions.shape[1] != 6:
                    raise ValueError('SmolVLA 输出形状无效。')
                targets = (actions + 100) / 200 * (upper - lower) + lower
                targets[:, -1] = actions[:, -1] / 100 * (upper[-1] - lower[-1]) + lower[-1]
                return {
                    'protocol': 'embodied-policy-v1', 'action_type': 'actuator_targets',
                    'joint_names': [a['name'] for a in controls], 'actions': targets.tolist(),
                    'dt_s': request.dt_s, 'model': request.model,
                    'inference_s': time.perf_counter() - started,
                    'summary': ('SmolVLA 使用已复核的训练产物。' if loaded.get('artifact_evidence')
                                else 'SmolVLA 直接预测关节动作块；基础权重未在当前仿真场景微调。'),
                    **({'artifact_evidence': loaded['artifact_evidence']} if loaded.get('artifact_evidence') else {}),
                    'model_output': actions.tolist(),
                    'mapping': {
                        'state_units': 'SO normalized [-100,100]; gripper [0,100]',
                        'joint_limits_rad': np.stack([lower, upper], axis=1).tolist(),
                        'camera_keys': dict(zip(keys, ('front', 'side', 'wrist'))),
                    },
                }
            if profile == 'x5_joint14':
                if actions.shape[1] != 14:
                    raise ValueError(f'当前检查点输出 {actions.shape[1]} 维动作，不是 arx_x5 的 14 维；请选择 RoboDojo π0.5 检查点。')
                # The pinned legacy binding clips finite normalized gripper
                # predictions; joints remain un-clipped and are validated natively.
                actions[:, [6, 13]] = np.clip(actions[:, [6, 13]], 0., 1.)
                model_output = actions.tolist()
                robot_id, mapping = 'both', {
                    'state_dim': len(state), 'action_dim': action_dim,
                    'camera_keys': keys, 'policy_type': loaded['policy_type'],
                    'control_profile': profile,
                }
            else:
                if actions.shape[1] != len(joint_names):
                    raise ValueError(
                        f'当前检查点输出 {actions.shape[1]} 维动作，与当前本体 {len(joint_names)} 维不一致。')
                model_output = actions.tolist()
                if profile == 'so101_joint6_deg':
                    actions = np.deg2rad(actions)
                robot_id = obs.get('active_robot', 'arm1') if profile in ('generic26', 'generic55') else 'arm1'
                mapping = {
                    'state_dim': len(state), 'action_dim': action_dim,
                    'camera_keys': keys, 'policy_type': loaded['policy_type'],
                    'control_profile': profile,
                    'units': 'degrees_to_radians' if profile == 'so101_joint6_deg' else 'native',
                }
            return {
                'protocol': 'embodied-policy-v1', 'action_type': 'actuator_targets',
                'robot_id': robot_id, 'joint_names': joint_names, 'actions': actions.tolist(),
                'dt_s': request.dt_s, 'model': request.model,
                'inference_s': time.perf_counter() - started,
                'summary': f'{loaded["policy_type"]} 本地权重预测关节动作块。',
                'model_output': model_output,
                'mapping': mapping,
            }
        except Exception as exc:
            status.update(status='error', message=f'{type(exc).__name__}: {exc}')
            raise HTTPException(400, status['message']) from exc
