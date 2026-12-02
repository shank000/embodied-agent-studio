"""Validate installed VLA checkpoints, tokenizers, and LeRobot plugin runtimes.

Run with the policy interpreter:
  .venv-policy/bin/python tools/validate_vla_weights.py --json
  .venv-policy/bin/python tools/validate_vla_weights.py --deep
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server.vla_models import (
    MODELS, PLUGIN_POLICY_TYPES, TOKENIZERS, dimensions, find_installed,
    find_tokenizer, model_root, read_checkpoint_config,
)


def _interpreter(plugin):
    return ROOT / ('.venv-policy-v07' if plugin else '.venv-policy') / (
        'Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def _run(interpreter, code, args=(), timeout=60):
    env = {**os.environ, 'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1',
           'HF_HUB_DISABLE_XET': '1', 'PYTHONPATH': str(ROOT)}
    value = subprocess.run([str(interpreter), '-c', code, *map(str, args)],
                           cwd=ROOT, env=env, capture_output=True, text=True,
                           timeout=timeout)
    if value.returncode:
        raise RuntimeError((value.stderr or value.stdout).strip()[-1600:])
    try:
        return json.loads(value.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError) as exc:
        raise RuntimeError(f'验证进程没有返回 JSON：{value.stdout[-800:]}') from exc


CONFIG_CHECK = r'''
import json, sys
from lerobot.configs import PreTrainedConfig
import lerobot.policies
c=PreTrainedConfig.from_pretrained(sys.argv[1])
print(json.dumps({"type": c.type, "class": type(c).__name__}))
'''

PROCESSOR_CHECK = r'''
import json, sys
from pathlib import Path
from lerobot.configs import PreTrainedConfig
from lerobot.policies.factory import make_pre_post_processors
import lerobot.policies
path=Path(sys.argv[1]); c=PreTrainedConfig.from_pretrained(str(path)); c.device='cpu'
overrides={'device_processor': {'device': 'cpu'}}
if c.type == 'wall_oss_05':
    c.pretrained_name_or_path=str(path)
    overrides['wall_oss_05_tokenizer']={'processor_name': str(path)}
elif c.type == 'lingbot_vla_v2':
    qwen=sys.argv[2]
    c.tokenizer_path=qwen
    overrides.update({
        'lingbot_vla_v2_image': {'tokenizer_path': qwen},
        'lingbot_vla_v2_chat_template': {'tokenizer_name': str(path/'chat_template_tokenizer')},
        'tokenizer_processor': {'tokenizer_name': str(path/'tokenizer')},
    })
pre,post=make_pre_post_processors(c, pretrained_path=str(path), preprocessor_overrides=overrides)
print(json.dumps({'pre_steps': len(pre.steps), 'post_steps': len(post.steps)}))
'''


def validate(spec, deep=False):
    path = find_installed(spec)
    result = {'id': spec.id, 'policy_type': spec.policy_type, 'path': str(path or ''),
              'installed': path is not None, 'errors': [], 'warnings': []}
    if path is None:
        result['status'] = 'missing'
        return result
    target = path
    try:
        config = read_checkpoint_config(path)
        state_dim, action_dim = dimensions(config)
        if config.get('type') != spec.policy_type:
            result['errors'].append(f"类型不一致：config.type={config.get('type')} / catalog={spec.policy_type}")
        if (state_dim, action_dim) != (spec.state_dim, spec.action_dim):
            result['errors'].append(f'维度不一致：config={state_dim}/{action_dim}，catalog={spec.state_dim}/{spec.action_dim}')
        for name in ('config.json', 'model.safetensors'):
            if not (path / name).is_file():
                result['errors'].append(f'缺少 {name}')
        if spec.policy_type == 'wall_oss_05':
            for name in ('processor_config.json', 'preprocessor_config.json', 'tokenizer.json'):
                if not (path / name).is_file():
                    result['errors'].append(f'缺少 Wall processor 资源 {name}')
        if spec.policy_type == 'lingbot_vla_v2':
            for name in ('tokenizer/tokenizer_config.json', 'chat_template_tokenizer/tokenizer_config.json',
                         'image_processor/preprocessor_config.json'):
                if not (path / name).is_file():
                    result['errors'].append(f'缺少 LingBot 资源 {name}')
        missing = [name for name in spec.tokenizers if find_tokenizer(name) is None]
        if missing:
            result['errors'].append('缺少 tokenizer：' + ', '.join(missing))
        incomplete = [item for item in target.rglob('*.incomplete')] if target.is_dir() else []
        if incomplete:
            result['warnings'].append(f'存在 {len(incomplete)} 个未完成下载文件')
        manifest = model_root() / spec.target / '.tieract-model.json'
        if manifest.is_file():
            value = json.loads(manifest.read_text(encoding='utf-8'))
            result['revision'] = value.get('revision')
            result['bytes'] = value.get('bytes')
        plugin = spec.policy_type in PLUGIN_POLICY_TYPES
        interpreter = _interpreter(plugin)
        result['interpreter'] = str(interpreter)
        if not interpreter.is_file():
            result['errors'].append(f'缺少插件解释器：{interpreter}')
        else:
            parsed = _run(interpreter, CONFIG_CHECK, [path])
            if parsed.get('type') != spec.policy_type:
                result['errors'].append(f"运行时解析类型为 {parsed.get('type')}，期望 {spec.policy_type}")
            result['runtime_class'] = parsed.get('class')
            if deep and plugin:
                qwen = find_tokenizer('qwen3vl')
                if spec.policy_type == 'lingbot_vla_v2' and not qwen:
                    result['errors'].append('LingBot 缺少 qwen3vl tokenizer 目录')
                else:
                    processor = _run(interpreter, PROCESSOR_CHECK, [path, qwen or ''], timeout=120)
                    result['processors'] = processor
    except Exception as exc:
        result['errors'].append(f'{type(exc).__name__}: {exc}')
    result['status'] = 'ok' if not result['errors'] else 'error'
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--deep', action='store_true',
                        help='实例化 WALL-OSS/LingBot 的 LeRobot processor 管道')
    parser.add_argument('--strict', action='store_true',
                        help='未安装的模型也作为失败处理')
    parser.add_argument('--models', default='')
    args = parser.parse_args()
    names = [name.strip() for name in args.models.split(',') if name.strip()]
    selected = [MODELS[name] for name in (names or MODELS)]
    rows = [validate(spec, deep=args.deep) for spec in selected]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        for row in rows:
            print(f"{row['id']:30} {row['status']:8} {row['path']}")
            for message in row['errors']:
                print('  ERROR', message)
            for message in row['warnings']:
                print('  WARN ', message)
    failed = any(row['errors'] or (args.strict and not row['installed']) for row in rows)
    return 0 if not failed else 1


if __name__ == '__main__':
    raise SystemExit(main())
