"""Install official prebuilt LIBERO-PRO task and initial-state pairs."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha1, sha256
import io
import json
from pathlib import Path
import pickle
import re
import sys
from tempfile import TemporaryDirectory
from urllib.parse import quote
from urllib.request import urlopen
from zipfile import ZipFile

from server.backends.libero_pro_catalog import (
    ASSET_DIR, ASSET_INDEX, ASSET_TREE_SHA256, DATASET_REVISION, DATASET_URL,
    PRO_TASK_MAP, asset_paths, read_asset_index, state_array_path, verified_asset,
)


TREE_URL = 'https://huggingface.co/api/datasets/zhouxueyang/LIBERO-Pro/tree'


def download(url):
    for attempt in range(3):
        try:
            with urlopen(url, timeout=25) as response:
                return response.read(16 * 1024 * 1024)
        except OSError:
            if attempt == 2:
                raise


def language(bddl):
    match = re.search(r'\(:language\s+([^()]+)\)', bddl.decode('utf-8'), flags=re.IGNORECASE)
    if not match:
        raise ValueError('官方 BDDL 缺少语言指令。')
    return ' '.join(match[1].split())


def decode_numpy_states(source):
    """Read the upstream torch ZIP without importing torch or general pickle globals."""
    import numpy as np
    from numpy import __version__ as numpy_version

    if int(numpy_version.partition('.')[0]) >= 2:
        from numpy._core.multiarray import _reconstruct
    else:
        from numpy.core.multiarray import _reconstruct

    allowed = {('numpy.core.multiarray', '_reconstruct'): _reconstruct,
               ('numpy._core.multiarray', '_reconstruct'): _reconstruct,
               ('numpy', 'ndarray'): np.ndarray, ('numpy', 'dtype'): np.dtype}

    class InitialStateUnpickler(pickle.Unpickler):
        def find_class(self, module, name):
            try:
                return allowed[module, name]
            except KeyError:
                raise pickle.UnpicklingError(f'未核验的 NumPy 初态全局名称：{module}.{name}') from None

    with ZipFile(io.BytesIO(source)) as archive:
        records = [entry for entry in archive.infolist() if entry.filename.endswith('/data.pkl')]
        if len(records) != 1 or not 0 < records[0].file_size <= 1024 * 1024:
            raise ValueError('LIBERO-Pro 初态档案的数据记录不符合已核准的格式。')
        states = InitialStateUnpickler(io.BytesIO(archive.read(records[0]))).load()
    if (type(states) is not np.ndarray or states.dtype != np.dtype('<f8') or states.ndim != 2
            or states.shape[0] != 50 or not 0 < states.shape[1] <= 4096 or not np.isfinite(states).all()):
        raise ValueError('LIBERO-Pro 初态必须是 50 条形状一致的有限 float64 状态。')
    return np.ascontiguousarray(states)


def verify_index(root, pairs):
    index = read_asset_index(root)
    if set(index) != set(pairs):
        raise ValueError('已安装的 LIBERO-Pro 资产索引不完整。')
    for key, (bddl, init) in pairs.items():
        entry = index[key]
        verified_asset(root / bddl, entry['bddl_sha256'])
        verified_asset(root / init, entry['init_sha256'])
        scene, row = key.split(':')
        verified_asset(root / state_array_path(scene, int(row)), entry['state_array_sha256'])


def install(root, source_data=None, tree_receipt=None):
    root = Path(root)
    pairs = {f'{scene}:{index}': asset_paths(scene, index)
             for scene, names in PRO_TASK_MAP.items() for index in range(len(names))}
    if root.exists():
        verify_index(root, pairs)
        return len(pairs)
    meta = json.loads(Path(tree_receipt).read_bytes() if tree_receipt
                      else download(f'{TREE_URL}/{DATASET_REVISION}?recursive=true&expand=false'))
    remote = {entry['path']: entry for entry in meta if entry['type'] == 'file'}
    required = {path for pair in pairs.values() for path in pair}
    if not required.issubset(remote):
        raise ValueError('官方数据版本缺少预期的 BDDL / 初态配对。')
    receipt = {path: {'oid': remote[path]['oid'], 'size': remote[path]['size'],
                      'lfs_oid': (remote[path].get('lfs') or {}).get('oid')}
               for path in required}
    canonical = json.dumps(receipt, sort_keys=True, separators=(',', ':')).encode('utf-8')
    if sha256(canonical).hexdigest() != ASSET_TREE_SHA256:
        raise ValueError('LIBERO-Pro 官方文件清单与已核验的固定版本不一致。')
    if source_data:
        source_data = Path(source_data)

    def write_asset(relative, folder):
        entry = receipt[relative]
        data = ((source_data / relative).read_bytes() if source_data
                else download(f'{DATASET_URL}/resolve/{DATASET_REVISION}/{quote(relative)}'))
        digest = sha256(data).hexdigest()
        if entry['lfs_oid']:
            expected = entry['lfs_oid']
            actual = digest
        else:
            expected = entry['oid']
            actual = sha1(f'blob {len(data)}\0'.encode() + data, usedforsecurity=False).hexdigest()
        if len(data) != entry['size'] or actual != expected:
            raise ValueError(f'官方下载的内容与固定版本不符：{relative}')
        target = folder / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return digest, data

    root.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.libero-pro-', dir=root.parent) as temporary:
        staged = Path(temporary) / 'assets'

        def write_pair(item):
            import numpy as np

            key, (bddl, init) = item
            bddl_hash, bddl_bytes = write_asset(bddl, staged)
            init_hash, init_bytes = write_asset(init, staged)
            states = decode_numpy_states(init_bytes)
            scene, row = key.split(':')
            numeric = staged / state_array_path(scene, int(row))
            np.save(numeric, states, allow_pickle=False)
            return key, {'instruction': language(bddl_bytes), 'bddl_sha256': bddl_hash,
                         'init_sha256': init_hash, 'state_array_shape': list(states.shape),
                         'state_array_sha256': sha256(numeric.read_bytes()).hexdigest()}

        with ThreadPoolExecutor(max_workers=12) as pool:
            installed = dict(pool.map(write_pair, pairs.items()))
        marker = {'dataset_revision': DATASET_REVISION, 'receipt_sha256': ASSET_TREE_SHA256, 'tasks': installed}
        (staged / ASSET_INDEX).write_text(json.dumps(marker, ensure_ascii=False, indent=2), encoding='utf-8')
        verify_index(staged, pairs)
        staged.rename(root)
    return len(pairs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path(sys.prefix) / ASSET_DIR)
    parser.add_argument('--source-data', type=Path, help='本地预下载的官方资产根目录')
    parser.add_argument('--tree-receipt', type=Path, help='官方固定版本的文件清单 JSON')
    args = parser.parse_args()
    if bool(args.source_data) != bool(args.tree_receipt):
        parser.error('--source-data 和 --tree-receipt 需一起指定。')
    count = install(args.output, args.source_data, args.tree_receipt)
    print(f'已核验 {count} 组 LIBERO-PRO BDDL 与初态 · {DATASET_REVISION}')


if __name__ == '__main__':
    main()
