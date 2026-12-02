"""Parent-owned scratch space on the workspace's writable data volume.

An episode's image snapshots can exceed a container's small /tmp tmpfs. The
parent owns this directory so terminating a worker also removes its scratch,
even when the worker cannot execute its own Python finally blocks.
"""
import tempfile

from .data_paths import data_path


def runtime_temporary_directory(prefix):
    root = data_path('.runtime', 'temporary')
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return tempfile.TemporaryDirectory(prefix=prefix, dir=root)


def use_temporary_directory(environment, folder):
    """Set only the child environment, including non-Python CLI conventions."""
    environment.update(TMPDIR=str(folder), TMP=str(folder), TEMP=str(folder))
    return environment
