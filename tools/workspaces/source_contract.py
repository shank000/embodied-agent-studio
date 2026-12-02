"""Image-owned, stdlib-only source compatibility check; never imports guest code.

This prevents accidental mixed-version starts. It is not a sandbox for arbitrary
code written after startup. A root-reviewed read-only manifest pins the contract.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import sys

MANIFEST = 'tools/workspaces/resource-source-contract.json'
SCHEMA = 'tieract-resource-source-contract-v1'
TRUSTED_UID = 0
MAX_FILE = 4 * 1024 * 1024
PRIVATE_VOLUME = Path('/workspace/private')
# Exact Root-reviewed scope: 11 guest execution files plus the host ledger helper
# that was also copied into private apps. Equal count alone is not compatibility.
CORE_FILES = frozenset((
    'server/app.py', 'server/backends/process_backend.py',
    'server/behavior_benchmark.py', 'server/harnesspai.py', 'server/loading.py',
    'server/policy.py', 'server/repair.py', 'server/resource_admission.py',
    'server/robodojo.py', 'server/runtime_health.py', 'tools/workspaces/resource_runner.py',
    'tools/workspaces/resource_ledger.py',
))


class MigrationNeeded(ValueError):
    code = 'migration_needed'
    def __init__(self, issues):
        self.issues = issues
        paths = ', '.join(item['path'] for item in issues)
        if any(item.get('reason')=='private_volume_not_mounted' for item in issues):
            message='私有数据卷未按约定挂载；请维护人员将原数据卷挂到 /workspace/private 后再检查。未启动后端或写入源码。'
        else:
            message='工作区源码与资源协议不兼容，需要维护人员核对并迁移；数据与用户改动保留，后端未启动。'+paths
        super().__init__(message)


def digest(data): return hashlib.sha256(data).hexdigest()


def require_private_mount(private):
    """Only the fixed, mounted container volume; never a host _data directory.

    Docker owns the mount lifetime. The launcher/maintenance operator verifies
    its workspace identity; this check never mounts or repairs a volume itself.
    """
    if (Path(private) != PRIVATE_VOLUME/'app' or PRIVATE_VOLUME.is_symlink()
            or not os.path.ismount(PRIVATE_VOLUME)):
        raise MigrationNeeded([{'path':'private volume','reason':'private_volume_not_mounted',
            'detail':'Mount the reviewed original named volume at /workspace/private; no host mountpoint fallback.'}])


def relative_path(value):
    if not isinstance(value,str) or '\\' in value or not value or value != PurePosixPath(value).as_posix():
        raise ValueError('Invalid contract path')
    path=PurePosixPath(value)
    if not path.parts or path.is_absolute() or '..' in path.parts or '.' in path.parts:
        raise ValueError('Invalid contract path')
    return path.parts


def read_file(root, relative):
    """Reject links/devices/FIFOs, including symlinked parent directories."""
    parts=relative_path(relative)
    directory=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=directory)
            os.close(directory);directory=child
        fd=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
        try:
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_FILE:
                raise ValueError('Contract file must be a bounded regular file with one link')
            with os.fdopen(fd,'rb',closefd=False) as stream:data=stream.read(MAX_FILE+1)
            if len(data)>MAX_FILE:raise ValueError('Contract file too large')
            return data,info
        finally:os.close(fd)
    finally:os.close(directory)


def contract(trusted):
    raw,info=read_file(trusted,MANIFEST)
    if info.st_uid != TRUSTED_UID or info.st_mode & 0o022:
        raise ValueError('Trusted contract must be root-owned and not group/world writable')
    value=json.loads(raw)
    if not isinstance(value,dict) or set(value) != {'schema','protocol','files'} or value['schema']!=SCHEMA or value['protocol']!='native-parent-ack-v1':
        raise ValueError('Unknown resource source contract')
    files=value['files']
    if not isinstance(files,dict) or set(files)!=CORE_FILES:
        raise ValueError('Contract paths differ from the exact reviewed twelve-file set')
    for path,sha in files.items():
        relative_path(path)
        if not path.endswith('.py') or not path.startswith(('server/','tools/workspaces/')):
            raise ValueError('Contract file outside reviewed source scope')
        if not isinstance(sha,str) or len(sha)!=64 or any(c not in '0123456789abcdef' for c in sha):
            raise ValueError('Invalid contract hash')
        data,_=read_file(trusted,path)
        if digest(data)!=sha:raise ValueError('Trusted source differs from reviewed contract: '+path)
    return value


def check(trusted,private,*,allow_absent=False):
    try:value=contract(trusted)
    except (OSError,ValueError,TypeError,KeyError) as exc:
        raise MigrationNeeded([{'path':MANIFEST,'reason':'trusted_contract_invalid','detail':str(exc)}]) from exc
    private=Path(private)
    if allow_absent and not os.path.lexists(private):
        return {'status':'fresh','protocol':value['protocol'],'files':12}
    issues=[]
    for path,expected in value['files'].items():
        try:
            data,_=read_file(private,path)
            if digest(data)!=expected:issues.append({'path':path,'reason':'hash_mismatch'})
        except (OSError,ValueError):issues.append({'path':path,'reason':'missing_or_unsafe'})
    if issues:raise MigrationNeeded(issues)
    return {'status':'compatible','protocol':value['protocol'],'files':12}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation',choices=('check',))
    parser.add_argument('--trusted',required=True,type=Path)
    parser.add_argument('--private',default='/workspace/private/app',type=Path)
    args=parser.parse_args()
    try:
        require_private_mount(args.private)
        result=check(args.trusted,args.private,allow_absent=True)
        print(json.dumps({'ok':True,'result':result},ensure_ascii=False));return 0
    except MigrationNeeded as exc:
        print(json.dumps({'ok':False,'code':exc.code,'detail':str(exc),'issues':exc.issues},ensure_ascii=False));return 78


if __name__=='__main__':sys.exit(main())
