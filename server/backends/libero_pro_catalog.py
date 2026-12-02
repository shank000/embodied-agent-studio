"""Released LIBERO-PRO 1.0 task suites and their immutable asset identifiers."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from threading import Lock

from .libero_catalog import TASK_MAP

_INDEX_LOCK = Lock()
_INDEX_CACHE: dict[str, tuple[tuple[int, int], dict]] = {}


SOURCE_REVISION = 'eafdb809426b13153aa1e4c42d6601844217dfec'
DATASET_REVISION = 'c86fc3b8293185a6f373677018ff3e37f8391602'
ASSET_TREE_SHA256 = '19d97395269fce5aa9b2911b916cf9b29dd43a363457a1a14eb38618ddcaa7f3'
DATASET_URL = 'https://huggingface.co/datasets/zhouxueyang/LIBERO-Pro'
REPO_URL = 'https://github.com/Zxy-MLlab/LIBERO-PRO'
ASSET_DIR = 'libero-pro-assets'
ASSET_INDEX = 'tieract-assets.json'
DEFAULT_SCENE = 'libero_goal_lan'

# Each of these pinned upstream suite lists preserves the matching base order.
PERTURBATIONS = {'lan': '语言改写', 'object': '物体变化', 'swap': '位置交换', 'task': '任务变化'}
BASE_SCENES = {'libero_spatial': 'Spatial', 'libero_object': 'Object',
               'libero_goal': 'Goal', 'libero_10': 'Long'}
SCENES = {f'{base}_{suffix}': (name, label)
          for base, name in BASE_SCENES.items() for suffix, label in PERTURBATIONS.items()}
PRO_TASK_MAP = {scene: TASK_MAP[scene.rsplit('_', 1)[0]] for scene in SCENES}


def asset_paths(scene, index):
    stem = PRO_TASK_MAP[scene][index]
    return (f'bddl_files/{scene}/{stem}.bddl', f'init_files/{scene}/{stem}.pruned_init')


def state_array_path(scene, index):
    return Path(asset_paths(scene, index)[1]).with_suffix('.npy')


def read_asset_index(root):
    index_path = Path(root) / ASSET_INDEX
    try:
        st = index_path.stat()
        sig = (st.st_size, st.st_mtime_ns)
    except OSError:
        return {}
    key = str(index_path)
    with _INDEX_LOCK:
        cached = _INDEX_CACHE.get(key)
        if cached is not None and cached[0] == sig:
            return deepcopy(cached[1])
    try:
        value = json.loads(index_path.read_bytes())
    except (OSError, ValueError):
        return {}
    if (not isinstance(value, dict) or value.get('dataset_revision') != DATASET_REVISION
            or value.get('receipt_sha256') != ASSET_TREE_SHA256):
        return {}
    tasks = value.get('tasks')
    result = tasks if isinstance(tasks, dict) else {}
    with _INDEX_LOCK:
        if len(_INDEX_CACHE) >= 16:
            _INDEX_CACHE.clear()
        _INDEX_CACHE[key] = (sig, deepcopy(result))
    return result


def task_ready(root, tasks, scene, index):
    row = tasks.get(f'{scene}:{index}')
    if not isinstance(row, dict) or not isinstance(row.get('instruction'), str) or not row['instruction']:
        return False
    files = (*asset_paths(scene, index), state_array_path(scene, index))
    for key, rel in zip(('bddl_sha256', 'init_sha256', 'state_array_sha256'), files, strict=True):
        digest = row.get(key)
        if not isinstance(digest, str) or len(digest) != 64 or not (root / rel).is_file():
            return False
    return True


def verified_asset(path, expected_sha256):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected_sha256:
        raise ValueError(f'LIBERO-Pro 官方资产校验失败：{path.name}。请重新安装固定版本数据。')
    return data


def catalog(root, asset_index=None):
    root = Path(root)
    index = read_asset_index(root) if asset_index is None else asset_index
    scenes, tasks = {}, {}
    for scene, (base, perturbation) in SCENES.items():
        ids = []
        for i, stem in enumerate(PRO_TASK_MAP[scene]):
            key = f'{scene}:{i}'
            ids.append(key)
            available = task_ready(root, index, scene, i)
            instruction = index[key]['instruction'] if available else None
            tasks[key] = {
                'name': instruction or f'官方任务 {i + 1:02d}',
                'instruction': instruction,
                'criterion': 'LIBERO-Pro 官方扰动 BDDL 目标谓词。',
                'official_task_name': stem,
                'supported': available,
                **({} if available else {'reason': '需安装固定版本的 LIBERO-Pro 官方 BDDL 和初态。'}),
            }
        scenes[scene] = {
            'id': scene, 'suite': scene, 'name': f'LIBERO-Pro · {base} · {perturbation}',
            'description': f'LIBERO-Pro 1.0 官方预制{perturbation}套件，10 项任务。',
            'tasks': ids,
        }
    return scenes, tasks
