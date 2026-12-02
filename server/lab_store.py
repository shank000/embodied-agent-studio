"""Workspace-local lab records. No pickle, paths supplied by clients, or credentials."""
from collections import OrderedDict
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from threading import RLock
import time
from uuid import uuid4
from .data_paths import data_path


_CACHE_MAX = 128
_CACHE_SETTLE_NS = 1_000_000_000


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, root=None):
        self.root = Path(root) if root is not None else data_path('lab')
        self._cache_lock = RLock()
        self._list_cache: OrderedDict[tuple[str, str], tuple[int, int, int, dict]] = OrderedDict()

    def path(self, kind, key):
        if kind not in ('datasets', 'policies', 'plans', 'jobs') or not re.fullmatch(r'[a-z]+-[0-9a-f]{32}', key):
            raise ValueError('无效实验室记录编号。')
        result = self.root/kind/(key+'.json')
        if not result.resolve().is_relative_to(self.root.resolve()): raise ValueError('记录路径越界。')
        return result

    def put(self, kind, value, key=None):
        key = key or {'datasets':'dataset','policies':'policy','plans':'plan','jobs':'job'}[kind]+'-'+uuid4().hex
        path = self.path(kind, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False,
                         separators=(',', ':'))+'\n'
        fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.pending-')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as out:
                out.write(raw); out.flush(); os.fsync(out.fileno())
            os.replace(temp, path)
        finally:
            if os.path.exists(temp): os.unlink(temp)
        with self._cache_lock:
            self._list_cache.pop((kind, key), None)
        return key

    def get(self, kind, key):
        value=json.loads(self.path(kind, key).read_text(encoding='utf-8'))
        if not isinstance(value,dict): raise ValueError('实验室记录必须是 JSON 对象。')
        return value

    def delete(self, kind, key):
        path=self.path(kind,key)
        path.unlink()
        with self._cache_lock:
            self._list_cache.pop((kind, key), None)
        return key

    def list(self, kind):
        folder = self.root/kind
        if not folder.exists(): return []
        now_ns = time.time_ns()
        paths=[]
        for path in folder.glob('*.json'):
            try: info = path.stat()
            except FileNotFoundError: continue  # Concurrent deletion after enumeration.
            except OSError: info = None  # Let the normal read record any persistent error.
            paths.append((info.st_mtime_ns if info is not None else 0, info, path))
        rows=[]
        for _, info, path in sorted(paths, key=lambda entry: entry[0], reverse=True):
            key = path.stem
            cache_key = (kind, key)
            if info is not None and (now_ns - info.st_mtime_ns) >= _CACHE_SETTLE_NS:
                sig = (info.st_ino, info.st_mtime_ns, info.st_size)
                with self._cache_lock:
                    cached = self._list_cache.get(cache_key)
                    if cached is not None and cached[:3] == sig:
                        self._list_cache.move_to_end(cache_key)
                        rows.append({**deepcopy(cached[3]), 'id': key})
                        continue
            try:
                record = self.get(kind, key)
                if info is not None and (now_ns - info.st_mtime_ns) >= _CACHE_SETTLE_NS:
                    with self._cache_lock:
                        self._list_cache[cache_key] = (info.st_ino, info.st_mtime_ns, info.st_size, deepcopy(record))
                        self._list_cache.move_to_end(cache_key)
                        while len(self._list_cache) > _CACHE_MAX:
                            self._list_cache.popitem(last=False)
                rows.append({**record, 'id': key})
            except FileNotFoundError: continue  # Concurrent deletion after sorting.
            except (OSError,ValueError) as exc:
                with self._cache_lock:
                    self._list_cache.pop(cache_key, None)
                rows.append({'id':key,'status':'invalid','error':'记录不可读取：'+str(exc),'kind':kind})
        return rows
