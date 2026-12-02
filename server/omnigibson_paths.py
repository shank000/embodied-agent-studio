"""Workspace-local OmniGibson experience; the installed Isaac SDK stays read-only.

Use the upstream EXP_PATH / OMNIGIBSON_APPDATA_PATH configuration hooks before
importing OmniGibson. No SDK source edits, patched copyfile, or physics changes.
"""
import atexit
import hashlib
import importlib.util
import os
from pathlib import Path
import shutil
import tempfile
from threading import Lock

PRIVATE_ROOT = Path('/workspace/private')
_EXPERIENCE_LOCK = Lock()
_ACTIVE_EXPERIENCES: list[Path] = []
_ATEXIT_REGISTERED = False


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    stat_path = Path(f'/proc/{pid}/stat')
    try:
        if stat_path.is_file():
            content = stat_path.read_text(encoding='utf-8', errors='replace')
            right = content.rfind(')')
            if right >= 0:
                fields = content[right + 2:].split()
                if fields and fields[0] == 'Z':
                    return False
    except OSError:
        pass
    return True


def prune_stale_experiences(experiences_dir: Path):
    """Remove per-PID experience directories left behind by dead worker processes."""
    try:
        resolved_root = experiences_dir.resolve()
        entries = list(experiences_dir.iterdir())
    except OSError:
        return 0
    removed = 0
    for entry in entries:
        try:
            if entry.is_symlink() or not entry.is_dir():
                continue
            prefix, sep, _ = entry.name.partition('-')
            if not sep or not prefix.isdigit():
                continue
            pid = int(prefix)
            if pid == os.getpid() or _pid_alive(pid):
                continue
            if not entry.resolve().is_relative_to(resolved_root):
                continue
            shutil.rmtree(entry, ignore_errors=True)
            removed += 1
        except OSError:
            continue
    return removed


def cleanup_workspace_paths():
    """Remove per-PID temporary experience directories created by this process."""
    with _EXPERIENCE_LOCK:
        pending = list(_ACTIVE_EXPERIENCES)
        _ACTIVE_EXPERIENCES.clear()
    for experience in pending:
        try:
            if experience.exists() and not experience.is_symlink():
                shutil.rmtree(experience, ignore_errors=True)
        except OSError:
            pass


def prepare_workspace_paths():
    global _ATEXIT_REGISTERED
    if os.environ.get('TIERACT_WORKSPACE') != '1':
        return None
    spec = importlib.util.find_spec('isaacsim')  # locate, never import/start Kit
    if spec is None or not spec.origin:
        raise RuntimeError('当前原生解释器未安装 Isaac Sim，无法准备工作区 experience。')
    sdk = Path(spec.origin).resolve().parent
    for name in ('apps', 'exts', 'extscache'):
        if not (sdk/name).is_dir():
            raise RuntimeError(f'Isaac Sim 安装缺少 {name} 目录；未改用其他运行时。')
    if not (sdk/'VERSION').is_file():
        raise RuntimeError('Isaac Sim 安装缺少 VERSION 文件。')
    home = Path(os.environ.get('HOME', ''))
    cache = (home/'.cache/tieract/omnigibson').resolve()
    if not home.is_absolute() or not cache.is_relative_to(PRIVATE_ROOT.resolve()):
        raise RuntimeError('OmniGibson 工作区缓存须位于本工作区私有数据卷。')
    identity = hashlib.sha256(str(sdk).encode('utf-8')).hexdigest()[:16]
    root = cache/identity
    # Reject a prior symlink redirecting writable state out of the private volume.
    for path in (root, root/'experiences', root/'appdata'):
        if not path.resolve().is_relative_to(PRIVATE_ROOT.resolve()):
            raise RuntimeError('OmniGibson 工作区缓存路径超出私有数据卷。')
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    prune_stale_experiences(root/'experiences')
    # Each candidate gets its own writable kit/icon files: upstream copyfile is
    # not atomic and an old worker may coexist with a transactional candidate.
    experience = Path(tempfile.mkdtemp(prefix=f'{os.getpid()}-', dir=root/'experiences'))
    with _EXPERIENCE_LOCK:
        _ACTIVE_EXPERIENCES.append(experience)
        if not _ATEXIT_REGISTERED:
            atexit.register(cleanup_workspace_paths)
            _ATEXIT_REGISTERED = True
    apps = experience/'apps'
    apps.mkdir(mode=0o700)
    # Preserve the official ${app}/../... extension layout without copying the
    # large SDK or granting it write access. extsUser is deliberately private.
    for name in ('exts', 'extscache', 'extsDeprecated', 'extsPhysics', 'VERSION'):
        target = sdk/name
        if target.exists():
            (experience/name).symlink_to(target, target_is_directory=target.is_dir())
    (experience/'extsUser').mkdir(mode=0o700)
    # Per-workspace persistent shader/Warp caches survive worker replacement.
    # ISAAC_PATH/CARB_APP_PATH still identify the genuine installed SDK.
    os.environ['EXP_PATH'] = str(apps)
    os.environ['OMNIGIBSON_APPDATA_PATH'] = str(root/'appdata')
    return {'experience_path': str(apps), 'appdata_path': str(root/'appdata')}
