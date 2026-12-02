"""Root-owned source pins and per-workspace maintenance interlock. No SDK/Docker."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import stat

TRUSTED_UID=0
ID=re.compile(r'^[0-9a-f]{32}$')


def validate_release(value):
    if (not isinstance(value,dict) or set(value)!={'source_root','contract_sha256'}
            or not isinstance(value['source_root'],str) or not isinstance(value['contract_sha256'],str)
            or not re.fullmatch(r'[0-9a-f]{64}',value['contract_sha256'])):
        raise ValueError('Invalid root-approved source binding')
    root=Path(value['source_root'])
    if root.parent!=Path('/opt/tieract-workspaces/releases') or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,95}',root.name):
        raise ValueError('Source binding outside reviewed release root')
    return dict(value)


class SourceBindings:
    def __init__(self,data_root):self.folder=Path(data_root)/'source-bindings'
    def _directory(self):
        parent=self.folder.parent.lstat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid!=TRUSTED_UID or parent.st_mode&0o022:
            raise PermissionError('Unsafe root source-binding parent')
        try:self.folder.mkdir(mode=0o700)
        except FileExistsError:pass
        info=self.folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=TRUSTED_UID or info.st_mode&0o077:
            raise PermissionError('Source bindings must be root-owned and private')
    def _path(self,wid,suffix):
        if not isinstance(wid,str) or not ID.fullmatch(wid):raise ValueError('Invalid workspace ID')
        return self.folder/(wid+suffix)
    @staticmethod
    def _read(path):
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        try:
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_uid!=TRUSTED_UID or info.st_mode&0o077 or info.st_size>65536:
                raise PermissionError('Unsafe root source-binding file')
            with os.fdopen(fd,'rb',closefd=False) as f:raw=f.read(65537)
            if len(raw)>65536:raise ValueError('Oversized binding')
            return json.loads(raw)
        finally:os.close(fd)
    def read(self,wid):
        path=self._path(wid,'.json')
        if not self.folder.exists():return None
        self._directory()
        try:value=self._read(path)
        except FileNotFoundError:return None
        if value.get('workspace_id')!=wid or value.get('schema')!='tieract-source-pin-v1':raise ValueError('Binding identity differs')
        return validate_release(value['release'])
    def maintenance(self,wid):
        self._directory()
        try:return self._read(self._path(wid,'.maintenance.json'))
        except FileNotFoundError:return None
    @contextmanager
    def lock(self,wid):
        self._directory();path=self._path(wid,'.lock')
        fd=os.open(path,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
        try:
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_uid!=TRUSTED_UID or info.st_mode&0o077:
                raise PermissionError('Unsafe source lock')
            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise RuntimeError('工作区源码维护中，尚未启动新实例。') from None
            yield
        finally:os.close(fd)
    def _write(self,path,value):
        self._directory();temp=self.folder/('.pin-'+secrets.token_hex(12))
        try:
            fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
            with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(value,f,sort_keys=True);f.flush();os.fsync(f.fileno())
            os.replace(temp,path)
            fd=os.open(self.folder,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:os.fsync(fd)
            finally:os.close(fd)
        finally:
            try:temp.unlink()
            except FileNotFoundError:pass
    def pin(self,wid,release,*,expected):
        # Caller holds lock; unknown/current drift never overwritten.
        if self.read(wid)!=expected:raise ValueError('Source binding changed after review')
        release=validate_release(release)
        self._write(self._path(wid,'.json'),{'schema':'tieract-source-pin-v1','workspace_id':wid,'release':release})
    def begin(self,wid,evidence):
        if self.maintenance(wid) is not None:raise RuntimeError('Previous source maintenance requires explicit recovery')
        self._write(self._path(wid,'.maintenance.json'),{'workspace_id':wid,'status':'in_progress',**evidence})
    def finish(self,wid):
        # Only after hashes + pin verified; a failed transaction keeps its marker.
        self._path(wid,'.maintenance.json').unlink()
        fd=os.open(self.folder,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:os.fsync(fd)
        finally:os.close(fd)
