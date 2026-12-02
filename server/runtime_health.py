"""Small local evidence records; catalog reads never start a simulator.

Dependency readiness permits an explicit attempt. Only an actual worker startup
or a named acceptance run can record success, and a changed runtime invalidates
that evidence. A failure is diagnostic, never a permanent loading veto.
"""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from .data_paths import data_path
import re
import tempfile
from threading import RLock

ROOT = Path(__file__).resolve().parents[1]
_LOCK = RLock()
SCHEMA = 'simulator-runtime-evidence-v1'
_DRIVER_VERSION_LOADED = False
_DRIVER_VERSION = None
_METADATA_GLOB_CACHE: dict[str, tuple[tuple, list[Path]]] = {}


def _nvidia_driver_version():
    global _DRIVER_VERSION_LOADED, _DRIVER_VERSION
    if not _DRIVER_VERSION_LOADED:
        driver = Path('/proc/driver/nvidia/version')
        try:
            _DRIVER_VERSION = driver.read_text() if driver.is_file() else None
        except OSError:
            _DRIVER_VERSION = None
        _DRIVER_VERSION_LOADED = True
    return _DRIVER_VERSION


def _dir_mtime_ns(path: Path):
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def _metadata_paths(env: Path) -> list[Path]:
    """Discover dist-info METADATA paths, cached by site-packages directory mtimes."""
    key = str(env)
    lib_dir = env / 'lib'
    win_site = env / 'Lib' / 'site-packages'
    sig_parts = [('lib', _dir_mtime_ns(lib_dir)), ('Lib/site-packages', _dir_mtime_ns(win_site))]
    site_dirs = []
    if sig_parts[0][1] is not None:
        try:
            for child in sorted(lib_dir.iterdir()):
                if child.name.startswith('python') and child.is_dir():
                    sp = child / 'site-packages'
                    mtime = _dir_mtime_ns(sp)
                    if mtime is not None:
                        sig_parts.append((str(sp), mtime))
                        site_dirs.append(sp)
        except OSError:
            pass
    if sig_parts[1][1] is not None:
        site_dirs.append(win_site)
    signature = tuple(sig_parts)
    with _LOCK:
        cached = _METADATA_GLOB_CACHE.get(key)
        if cached is not None and cached[0] == signature:
            return cached[1]
    found = []
    for sp in site_dirs:
        try:
            for entry in sorted(sp.iterdir()):
                if entry.name.endswith('.dist-info'):
                    meta = entry / 'METADATA'
                    if meta.is_file():
                        found.append(meta)
        except OSError:
            continue
    found.sort()
    with _LOCK:
        if len(_METADATA_GLOB_CACHE) >= 64:
            _METADATA_GLOB_CACHE.clear()
        _METADATA_GLOB_CACHE[key] = (signature, found)
    return found


def directory():
    return Path(os.environ.get('EMBODI_RUNTIME_HEALTH_DIR', data_path('.runtime', 'simulator-health')))


def source_revision(source):
    """Read Git HEAD/ref only, including worktrees; no checkout walk or subprocess."""
    if not source:
        return None
    from .workspace_revision import source_stamp
    if stamp := source_stamp(source):
        return {'revision':stamp['revision'], 'worktree_patch_sha256':stamp.get('worktree_patch_sha256')}
    git = Path(source) / '.git'
    try:
        if git.is_file():
            git = (Path(source) / git.read_text().strip().removeprefix('gitdir: ')).resolve()
        head = (git / 'HEAD').read_text().strip()
        if not head.startswith('ref: '):
            return head
        ref = head[5:]
        if not ref.startswith('refs/') or '..' in Path(ref).parts:
            return None
        common = git
        if (git / 'commondir').is_file():
            common = (git / (git / 'commondir').read_text().strip()).resolve()
        if (common / ref).is_file():
            return (common / ref).read_text().strip()
        for line in (common / 'packed-refs').read_text().splitlines():
            if line.endswith(' ' + ref):
                return line.split()[0]
    except OSError:
        pass
    return None


def fingerprint(engine_id, info=None):
    from .simulators import EVALUATORS, RUNTIMES, runtime_info
    if engine_id not in EVALUATORS:
        raise ValueError('未知仿真后端。')
    if info is None:
        info = runtime_info(engine_id) if engine_id != 'mujoco' else {'python': os.sys.executable}
    python = Path(info.get('python') or (ROOT / ('.venv' if engine_id == 'mujoco' else f'.venv-{engine_id}') / 'bin/python'))
    env = python.parent.parent
    paths = [python, env / 'pyvenv.cfg', ROOT / f'.venv-{engine_id}' / 'runtime.json']
    if engine_id == 'mujoco':
        paths += [ROOT / 'server/simulation.py', ROOT / 'server/scenes.py']
    elif engine_id in RUNTIMES:
        module = RUNTIMES[engine_id][2]
        paths += [ROOT / 'server/backends' / (module + '.py'),
                  ROOT / 'server/backends/process_backend.py', ROOT / 'server/backends/runtime.py',
                  ROOT / 'server/backends/native_lifecycle.py',
                  ROOT / 'server/native_environment.py', ROOT / 'server/resource_admission.py',
                  ROOT / 'tools/workspaces/resource_runner.py',
                  ROOT / 'server/app.py']
    if engine_id in ('robodojo', 'omnigibson'):
        paths += [ROOT / 'server/backends' / f'{engine_id}_native.py']
    if engine_id == 'omnigibson':
        paths += [ROOT / 'server/omnigibson_paths.py']
    if engine_id == 'robocasa365':
        paths += [ROOT / 'server/backends/robocasa_workspace_xml.py']
    if engine_id in ('ai2thor', 'alfworld_thor'):
        paths += [ROOT / 'server/backends/alfworld_backend.py']
    if engine_id in ('robodojo', 'omnigibson', 'isaacsim'):
        paths += [ROOT / 'server/backends/rtx_rendering.py']
    if engine_id == 'robodojo' and info.get('profile') == 'isaacsim62-research':
        paths += [ROOT / 'server/backends/robodojo_isaac62.py', ROOT / 'deployment/robodojo62-isaaclab-source.json']
    if engine_id == 'libero_pro':
        from .backends.libero_pro_catalog import ASSET_DIR, ASSET_INDEX
        paths += [ROOT / 'server/backends/libero_backend.py',
                  ROOT / 'server/backends/libero_pro_catalog.py',
                  env / ASSET_DIR / ASSET_INDEX]
    paths += _metadata_paths(env)
    stamps = []
    for path in paths:
        try:
            stat = path.stat()
            stamps.append((str(path), stat.st_size, stat.st_mtime_ns))
        except OSError:
            stamps.append((str(path), None))
    payload = {'engine': engine_id, 'version': info.get('version'), 'kind': info.get('kind'),
               'source_root': info.get('source_root'), 'source_revision': source_revision(info.get('source_root')),
               'data_path': info.get('data_path'),
               'profile': info.get('profile'), 'files': stamps,
               'driver': _nvidia_driver_version()}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def read(engine_id, info=None):
    signature = fingerprint(engine_id, info)
    try:
        value = json.loads((directory() / f'{engine_id}.json').read_text(encoding='utf-8'))
        if (value.get('schema') != SCHEMA or value.get('engine_id') != engine_id
                or value.get('outcome') not in ('succeeded', 'failed')
                or not isinstance(value.get('checked_at'), str)):
            raise ValueError('invalid evidence record')
    except (OSError, ValueError, AttributeError):
        return {'outcome': 'unverified', 'fingerprint': signature}
    if value.get('fingerprint') != signature:
        return {'outcome': 'unverified', 'fingerprint': signature, 'stale': True,
                'previous_outcome': value['outcome'], 'previous_checked_at': value['checked_at']}
    return value


def record(engine_id, outcome, *, error=None, scope='startup_state_and_frame', evidence=None, info=None, checked_at=None):
    """Best effort persistence must not break a healthy simulation or rollback."""
    if outcome not in ('succeeded', 'failed'):
        raise ValueError('运行记录必须为 succeeded 或 failed。')
    try:
        signature = fingerprint(engine_id, info)
        if checked_at is not None:
            datetime.fromisoformat(checked_at)
        message = str(error or '')
        message = re.sub(r'(?i)(api[_-]?key|token|password|authorization)(\s*[:=]\s*)(\S+)', r'\1\2[redacted]', message)
        value = {'schema': SCHEMA, 'engine_id': engine_id, 'outcome': outcome,
                 'checked_at': checked_at or datetime.now(timezone.utc).isoformat(), 'fingerprint': signature,
                 'scope': scope, 'error': message[:12000] or None, 'evidence': list(evidence or [])}
        with _LOCK:
            folder = directory()
            folder.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix=engine_id + '-', suffix='.json', dir=folder)
            pending = Path(name)
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                    json.dump(value, stream, ensure_ascii=False, indent=2)
                os.replace(pending, folder / f'{engine_id}.json')
            finally:
                pending.unlink(missing_ok=True)
        return value
    except (OSError, ValueError):
        return None
