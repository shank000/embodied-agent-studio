"""Download reviewed public VLA checkpoints into TierAct's model root.

Run with the policy interpreter:
  .venv-policy/bin/python tools/download_vla_weights.py --list
  .venv-policy/bin/python tools/download_vla_weights.py --models pi05-base,pi0-base
  .venv-policy/bin/python tools/download_vla_weights.py --group core
  .venv-policy/bin/python tools/download_vla_weights.py --all

The catalog is shared with the local policy sidecar and the UI. Downloading a
base checkpoint does not claim that its action space matches an X5 or SO-101.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Large public checkpoints are mostly Xet-backed. The high-performance client
# uses bounded range concurrency; the sidecar still disables Xet at inference
# time so loading a local snapshot never competes with a download.
os.environ.setdefault('HF_XET_HIGH_PERFORMANCE', '1')

from server.vla_models import (
    TOKENIZERS, filter_specs, find_installed, model_root, public_specs,
)


def _files(path):
    return [item for item in Path(path).rglob('*')
            if item.is_file() and '.cache' not in item.parts]


def _download(repo, destination, patterns, workers=2):
    from huggingface_hub import snapshot_download
    destination.mkdir(parents=True, exist_ok=True)
    snapshot_download(repo, local_dir=str(destination), allow_patterns=list(patterns),
                      max_workers=workers)


def check_model(spec, root=None):
    path = find_installed(spec, root)
    files = _files(path) if path else []
    return {
        'id': spec.id, 'label': spec.label, 'repo': spec.repo,
        'path': str(path or model_root(root) / spec.relative_checkpoint),
        'installed': path is not None, 'policy_type': spec.policy_type,
        'state_dim': spec.state_dim, 'action_dim': spec.action_dim,
        'robot': spec.robot, 'profile': spec.profile, 'status': spec.status,
        'files': len(files),
        'bytes': sum(item.stat().st_size for item in files),
        'note': spec.note,
    }


def download(spec, root=None, workers=2):
    started = time.time()
    destination = model_root(root) / spec.target
    _download(spec.repo, destination, spec.patterns, workers)
    installed = find_installed(spec, root)
    if installed is None:
        raise RuntimeError(
            f'{spec.id} 下载后缺少 config.json/model.safetensors：'
            f'{model_root(root) / spec.relative_checkpoint}')
    files = _files(destination)
    try:
        from huggingface_hub import HfApi
        revision = HfApi().model_info(spec.repo).sha
    except Exception:
        revision = None
    manifest = {
        'name': spec.id, 'repo': spec.repo, 'revision': revision,
        'local_path': str(installed), 'target': spec.target,
        'checkpoint': spec.checkpoint, 'files': len(files),
        'bytes': sum(path.stat().st_size for path in files),
        'policy_type': spec.policy_type, 'state_dim': spec.state_dim,
        'action_dim': spec.action_dim, 'robot': spec.robot,
        'profile': spec.profile, 'status': spec.status,
        'note': spec.note,
        'downloaded_at': datetime.now(timezone.utc).isoformat(),
        'elapsed_s': round(time.time() - started, 2),
    }
    (destination / '.tieract-model.json').write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return manifest


def download_tokenizers(names=None, root=None, workers=2):
    selected = list(TOKENIZERS) if names is None else list(names)
    unknown = [name for name in selected if name not in TOKENIZERS]
    if unknown:
        raise ValueError('未知 tokenizer：' + ', '.join(unknown))
    results = []
    for name in selected:
        spec = TOKENIZERS[name]
        destination = model_root(root) / spec.target
        _download(spec.repo, destination, spec.patterns, workers)
        results.append({'type': 'tokenizer', 'name': name, 'repo': spec.repo,
                        'path': str(destination), 'files': len(_files(destination))})
    return results


def print_list(root=None):
    for row in public_specs(root):
        state = '已安装' if row['installed'] else '未下载'
        print(f"{row['id']:30} {row['policy_type']:14} "
              f"{row['state_dim']:>3}/{row['action_dim']:<3} "
              f"{row['profile']:20} {state:5} {row['path']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--list', action='store_true', help='列出目录与本地安装状态')
    parser.add_argument('--check', action='store_true', help='只检查，不下载')
    parser.add_argument('--json', action='store_true', help='以 JSON 输出')
    parser.add_argument('--models', default='', help='逗号分隔的模型 ID')
    parser.add_argument('--group', choices=('core', 'pi', 'vla', 'all'), default='',
                        help='按分组下载')
    parser.add_argument('--all', action='store_true', help='下载目录中的全部模型')
    parser.add_argument('--tokenizers-only', action='store_true')
    parser.add_argument('--skip-tokenizers', action='store_true')
    parser.add_argument('--root', default=str(model_root()))
    parser.add_argument('--workers', type=int, default=2)
    args = parser.parse_args()

    if args.list or (args.check and not args.models and not args.group and not args.all):
        rows = public_specs(args.root)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            print_list(args.root)
        if args.check:
            return 0 if all(row['installed'] for row in rows) else 2
        return 0

    names = [name.strip() for name in args.models.split(',') if name.strip()]
    group = None if args.group in ('', 'all') or args.all else args.group
    try:
        selected = filter_specs(group, names or None)
    except ValueError as exc:
        parser.error(str(exc))

    tokenizer_names = sorted({name for spec in selected for name in spec.tokenizers})
    if args.tokenizers_only:
        results = download_tokenizers(tokenizer_names, args.root, args.workers)
        print(json.dumps(results, ensure_ascii=False))
        return 0
    if not args.skip_tokenizers and tokenizer_names:
        try:
            download_tokenizers(tokenizer_names, args.root, args.workers)
        except Exception as exc:
            print(json.dumps({'type': 'tokenizer_error', 'error': f'{type(exc).__name__}: {exc}'},
                             ensure_ascii=False))

    results = []
    for spec in selected:
        installed = find_installed(spec, args.root)
        if installed is not None or args.check:
            results.append(check_model(spec, args.root))
            continue
        try:
            results.append(download(spec, args.root, args.workers))
        except Exception as exc:
            results.append({'id': spec.id, 'installed': False,
                            'error': f'{type(exc).__name__}: {exc}'})
    print(json.dumps(results, ensure_ascii=False))
    return 0 if not any(item.get('error') for item in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
