"""Isaac's Linux ARM loader requirement, scoped to the native child process."""
import os
from pathlib import Path
import platform
import sys

ISAAC_ENGINES = frozenset(('omnigibson', 'robodojo', 'isaacsim'))
ARM_LIBGOMP = '/lib/aarch64-linux-gnu/libgomp.so.1'


def native_environment(engine_id, base=None):
    environment = dict(os.environ if base is None else base)
    if engine_id == 'robocasa365':
        # Upstream fixture registries can build dicts from sets. Pin their
        # iteration order before Python starts so a saved seed also fixes
        # choices such as the target stove burner across isolated processes.
        environment['PYTHONHASHSEED'] = '0'
    # fast-downward copies its native library into tempfile.gettempdir() before
    # dlopen. Guest /tmp is noexec; use this workspace's existing private volume.
    if engine_id == 'alfworld' and environment.get('TIERACT_WORKSPACE') == '1':
        temporary = Path(environment['HOME']) / '.cache' / 'embodiworks' / 'alfworld' / 'tmp'
        temporary.mkdir(parents=True, exist_ok=True, mode=0o700)
        environment['TMPDIR'] = str(temporary)
    if engine_id in ISAAC_ENGINES and environment.get('TIERACT_WORKSPACE') == '1':
        # IsaacLab calls tempfile.gettempdir() while configuring logging, before
        # the first scene is loaded. Keep native SDK scratch off the small tmpfs.
        temporary = Path(environment['HOME']) / '.cache' / 'embodiworks' / engine_id / 'tmp'
        temporary.mkdir(parents=True, exist_ok=True, mode=0o700)
        environment.update(TMPDIR=str(temporary), TMP=str(temporary), TEMP=str(temporary))
    if (engine_id in ISAAC_ENGINES and sys.platform == 'linux'
            and platform.machine().lower() in ('aarch64', 'arm64')):
        if not Path(ARM_LIBGOMP).is_file():
            raise ValueError(f'{engine_id} 的 Linux ARM 运行环境缺少 {ARM_LIBGOMP}；请修复当前容器的 libgomp1 依赖。')
        # Isaac 6.2 checks this literal path (not /usr/lib's equivalent inode).
        # Preserve other preload entries; never mutate the server environment.
        previous = environment.get('LD_PRELOAD', '')
        if ARM_LIBGOMP not in previous.split(':'):
            environment['LD_PRELOAD'] = ARM_LIBGOMP + (':' + previous if previous else '')
    return environment
