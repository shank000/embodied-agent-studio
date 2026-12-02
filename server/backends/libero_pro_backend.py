"""Run published LIBERO-PRO assets in their own pinned native environment."""

import io
from pathlib import Path
import sys
import numpy as np

from .libero_backend import CAPABILITIES, LiberoSimulation
from .libero_pro_catalog import (
    ASSET_DIR, DATASET_REVISION, DEFAULT_SCENE, PRO_TASK_MAP, SOURCE_REVISION,
    asset_paths, catalog, read_asset_index, state_array_path, task_ready, verified_asset,
)


class LiberoProSimulation(LiberoSimulation):
    engine_id = 'libero_pro'
    engine_label = 'LIBERO-Pro / MuJoCo'
    default_scene = DEFAULT_SCENE
    task_map = PRO_TASK_MAP

    def _configure_tasks(self):
        if self.backend['source_revision'] != SOURCE_REVISION:
            raise ValueError('请在独立环境安装固定版本的 LIBERO-Pro 官方源码。')
        self.root = Path(sys.prefix) / ASSET_DIR
        self.asset_index = read_asset_index(self.root)
        self.task_catalog = catalog(self.root, self.asset_index)[1]
        self.backend['dataset_revision'] = DATASET_REVISION

    def _task_file(self, category, suffix):
        index = int(self.task_id.split(':', 1)[1])
        bddl, initial = asset_paths(self.scene_id, index)
        if suffix == '.bddl':
            path = self.root / bddl
            verified_asset(path, self.asset_index[self.task_id]['bddl_sha256'])
            return path
        return self.root / initial

    def _load_initial_states(self, path):
        evidence = self.asset_index[self.task_id]
        verified_asset(path, evidence['init_sha256'])
        index = int(self.task_id.split(':', 1)[1])
        decoded_path = self.root / state_array_path(self.scene_id, index)
        states = np.load(io.BytesIO(verified_asset(decoded_path, evidence['state_array_sha256'])), allow_pickle=False)
        if list(states.shape) != evidence['state_array_shape'] or states.dtype != np.dtype('<f8'):
            raise ValueError('LIBERO-Pro 初态数组与已核准的格式不一致。')
        return states

    def _load(self):
        index = int(self.task_id.split(':', 1)[1])
        if not task_ready(self.root, self.asset_index, self.scene_id, index):
            raise ValueError('LIBERO-Pro 当前任务的官方 BDDL 或初态未就绪。')
        super()._load()
