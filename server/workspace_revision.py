"""Read the root-reviewed SDK revision when Git metadata is not mounted."""
import json
import os
from pathlib import Path
import re


def source_stamp(path):
    if os.environ.get('TIERACT_WORKSPACE')!='1': return None
    try:
        data=json.loads((Path(path)/'.tieract-source.json').read_text(encoding='utf-8'))
        if re.fullmatch('[0-9a-f]{40}',data.get('revision','')): return data
    except (OSError,ValueError,TypeError): pass
    return None


def source_revision(path):
    stamp=source_stamp(path)
    return stamp['revision'] if stamp else None
