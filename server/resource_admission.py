"""Controlled subprocess admission; the trusted host owns all resource decisions."""
import json
import os
from pathlib import Path
import sys

HEAVY_ENGINES = frozenset(('omnigibson','robodojo','isaacsim','isaac'))
ROOT = Path(__file__).resolve().parents[1]


class ResourceAdmissionError(ValueError):
    """The SDK was not admitted; this is not evidence of a native SDK failure."""


class ResourceWaitCancelled(ResourceAdmissionError):
    """The parent accepted cancellation before committing the SDK launch."""


def guarded_command(command, *, engine='code', kind='code', protocol=False):
    command = [str(part) for part in command]
    if os.environ.get('TIERACT_WORKSPACE') != '1' or kind=='native' and engine not in HEAVY_ENGINES:
        return command
    if os.environ.get('TIERACT_RESOURCE_ADMISSION') != '1':
        raise ResourceAdmissionError('此工作区尚未接入可信资源调度；请维护人员保留数据并更新运行实例，本次进程未启动。')
    return [sys.executable,'-u',str(ROOT/'tools/workspaces/resource_runner.py'),
            '--kind',kind,'--engine',engine,*(['--protocol','--parent-ack'] if protocol else []),'--',*command]


def pending_resources():
    if os.environ.get('TIERACT_WORKSPACE') != '1': return []
    from .data_paths import data_path
    folder = data_path('.runtime','resource-wait')
    values = []
    for path in sorted(folder.glob('*.json'))[:64]:
        try:
            if path.is_symlink() or path.stat().st_size>16384: continue
            value = json.loads(path.read_text(encoding='utf-8'))
            pid, started = value.pop('_pid'), value.pop('_process_start')
            if type(pid) is not int or pid<=0 or type(started) is not int or started<0: continue
            stat = Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()
            if int(stat[19]) != started or stat[0]=='Z': continue
            if value.get('status')=='waiting': values.append(value)
        except (OSError,ValueError,KeyError,TypeError,IndexError): continue
    return values
