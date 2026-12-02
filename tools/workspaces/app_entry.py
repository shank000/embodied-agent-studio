"""Fixed container entrypoint; app has no network interface except loopback."""
import os
from pathlib import Path
import shutil
import subprocess
import time
import json
import sys

if __package__:
    from .source_contract import check, MigrationNeeded, require_private_mount
else:
    # The image invokes Python -I: enable only its own root-owned helper folder,
    # never the private HOME's user site, PYTHONPATH or working directory.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from source_contract import check, MigrationNeeded, require_private_mount

def configure_native_cache(home):
    """Use the existing executable private volume; global /tmp stays noexec."""
    cache = Path(home) / '.cache'
    paths = {'TORCHINDUCTOR_CACHE_DIR':cache / 'torch' / 'inductor',
             'TORCH_EXTENSIONS_DIR':cache / 'torch' / 'extensions',
             'PYTHONPYCACHEPREFIX':cache / 'python' / 'pycache'}
    for path in paths.values():
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.environ.update({key:str(path) for key,path in paths.items()})
    os.environ.pop('PYTHONDONTWRITEBYTECODE', None)


def main():
    root = Path(os.environ['TIERACT_APP_ROOT'])
    private_root = Path('/workspace/private/app')
    if os.environ.get('TIERACT_RESOURCE_ADMISSION') != '1':
        raise MigrationNeeded([{'path':'runtime policy','reason':'admission_not_enabled'}])
    require_private_mount(private_root)
    # Check before any private Python import, relay or backend startup.
    check(root, private_root, allow_absent=True)
    for leaf in ('data', 'home', 'run'):
        Path('/workspace/private', leaf).mkdir(exist_ok=True)
    configure_native_cache('/workspace/private/home')
    # Private source preserves the existing repair/apply feature without granting
    # write access to the maintainer source or to another workspace.
    if not private_root.exists():
        pending = Path('/workspace/private/app.new')
        if pending.exists():
            raise MigrationNeeded([{'path':'app.new','reason':'unfinished_copy_preserved'}])
        pending.mkdir()
        for item in root.iterdir():
            target = pending/item.name
            if item.name in ('server','tools','examples','tests','docs'):
                shutil.copytree(item,target,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
            elif item.is_file() and item.suffix in ('.json','.txt','.md'):
                shutil.copy2(item,target)
            else:
                target.symlink_to(item,target_is_directory=item.is_dir())
        pending.rename(private_root)
    # Verify the actual private copy, not a marker supplied by that copy.
    check(root, private_root)
    for name in ('runs','methods','protocols','artifacts'):
        target=Path('/workspace/private/data')/name
        target.mkdir(exist_ok=True)
        link=private_root/name
        if not link.exists(): link.symlink_to(target,target_is_directory=True)
    socket = Path('/workspace/private/egress/proxy.sock')
    deadline = time.monotonic() + 30
    while not socket.exists():
        if time.monotonic() >= deadline:
            raise RuntimeError('Workspace outbound proxy did not start')
        time.sleep(.1)
    Path('/workspace/private/run/backend.sock').unlink(missing_ok=True)
    os.umask(0o007)
    relay = subprocess.Popen(['/usr/bin/socat', 'TCP4-LISTEN:3128,bind=127.0.0.1,reuseaddr,fork',
                              'UNIX-CONNECT:/workspace/private/egress/proxy.sock'])
    try:
        backend = subprocess.Popen([str(root / '.venv/bin/python'), '-m', 'uvicorn', 'server.app:app',
                                    '--uds', '/workspace/private/run/backend.sock', '--no-proxy-headers'], cwd=private_root)
        while backend.poll() is None:
            if relay.poll() is not None:
                backend.terminate()
                raise RuntimeError('Workspace outbound relay exited')
            time.sleep(.5)
        raise SystemExit(backend.returncode)
    finally:
        relay.terminate()
        relay.wait(timeout=5)


if __name__ == '__main__':
    try:
        main()
    except MigrationNeeded as exc:
        print(json.dumps({'code':exc.code,'detail':str(exc),'issues':exc.issues},ensure_ascii=False),file=sys.stderr,flush=True)
        raise SystemExit(78)
