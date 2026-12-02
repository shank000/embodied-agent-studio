"""Per-process writable roots; the legacy workbench keeps its existing paths.

This selects storage, not a security sandbox. Public code execution additionally
requires the workspace runtime's OS/container boundary.
"""
import os
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parents[1]


def data_path(*parts):
    configured = os.environ.get('EMBODI_DATA_ROOT')
    root = Path(configured) if configured else SOURCE_ROOT
    if not root.is_absolute():
        raise ValueError('EMBODI_DATA_ROOT must be an absolute directory.')
    root = root.resolve()
    path = root.joinpath(*parts).resolve()
    if not path.is_relative_to(root):
        raise ValueError('Writable path escapes this workspace data root.')
    return path
