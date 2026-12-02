"""Explicit offline migration of reviewed protocol files, never a startup update.

Run only in the root-selected maintenance container with the target app stopped.
No Docker socket, process execution, SDK import or automatic service restart.
Unknown edits block the whole plan. A partial I/O failure is journaled, never
silently rolled back or retried; the source compatibility check stays fail-closed.
"""
import argparse
import json
import os
from pathlib import Path
import secrets
import stat
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from source_contract import contract, digest, read_file, relative_path, require_private_mount


def inspect(private,path):
    try:
        data,info=read_file(private,path)
        return digest(data),data,info
    except FileNotFoundError:return None,None,None


def plan(trusted,private,baseline,workspace_id):
    if len(workspace_id)!=32 or any(c not in '0123456789abcdef' for c in workspace_id):raise ValueError('Invalid workspace ID')
    os.close(directory(private,()))
    value=contract(trusted)
    if set(baseline)!=set(value['files']):raise ValueError('Baseline must cover the exact reviewed contract')
    files=[];conflicts=[]
    for path,target in value['files'].items():
        allowed=baseline[path]
        if not isinstance(allowed,list) or not allowed:raise ValueError('Explicit old hashes or null required')
        for sha in allowed:
            if sha is not None and (not isinstance(sha,str) or len(sha)!=64 or any(c not in '0123456789abcdef' for c in sha)):
                raise ValueError('Invalid old source hash')
        try:before,_,_=inspect(private,path)
        except (OSError,ValueError):conflicts.append({'path':path,'reason':'unsafe_path'});continue
        if before==target:action='unchanged'
        elif before in allowed:action='create' if before is None else 'replace'
        else:conflicts.append({'path':path,'reason':'unreviewed_user_change','current_sha256':before});continue
        files.append({'path':path,'before_sha256':before,'after_sha256':target,'action':action})
    return {'schema':'tieract-source-migration-plan-v1','workspace_id':workspace_id,
            'contract_sha256':digest(json.dumps(value,sort_keys=True).encode()),'files':files,
            'conflicts':conflicts,'status':'blocked' if conflicts else 'review_required'}


def directory(root,parts,*,create=False):
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        for part in parts:
            if create:
                try:os.mkdir(part,0o755,dir_fd=fd)
                except FileExistsError:pass
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
            os.close(fd);fd=child
        return fd
    except BaseException:os.close(fd);raise


def apply(trusted,private,reviewed_plan,backup):
    workspace_id=reviewed_plan.get('workspace_id','')
    if not isinstance(workspace_id,str) or len(workspace_id)!=32 or any(c not in '0123456789abcdef' for c in workspace_id):
        raise ValueError('Invalid reviewed workspace ID')
    # Missing app is handled by the normal fresh copy, never a partial migration.
    os.close(directory(private,()))
    value=contract(trusted)
    if (reviewed_plan.get('schema')!='tieract-source-migration-plan-v1' or reviewed_plan.get('status')!='review_required'
            or reviewed_plan.get('conflicts') or reviewed_plan.get('contract_sha256')!=digest(json.dumps(value,sort_keys=True).encode())):
        raise ValueError('Plan is blocked or no longer matches the reviewed contract')
    rows=reviewed_plan['files']
    if len(rows)!=len(value['files']) or {r['path'] for r in rows}!=set(value['files']):raise ValueError('Incomplete migration plan')
    prepared=[]
    # Full preflight before ANY backup/write: a single changed user file blocks all.
    for row in rows:
        path=row['path'];before,data,info=inspect(private,path)
        action='unchanged' if before==value['files'][path] else 'create' if before is None else 'replace'
        if before!=row['before_sha256'] or row['after_sha256']!=value['files'][path] or row['action']!=action:
            raise ValueError('Source changed after review; no writes: '+path)
        replacement,_=read_file(trusted,path)
        prepared.append((row,data,info,replacement))
    backup=Path(backup)
    if backup.resolve().is_relative_to(Path(private).resolve()) or backup.resolve().is_relative_to(Path(trusted).resolve()):
        raise ValueError('Backups must be outside both source trees')
    backup.mkdir(mode=0o700,exist_ok=False)
    journal={'workspace_id':reviewed_plan['workspace_id'],'status':'backing_up','committed':[],'originals':[]}
    def save():
        temp=backup/'journal.pending'
        temp.write_text(json.dumps(journal,indent=2),encoding='utf-8');os.chmod(temp,0o600)
        os.replace(temp,backup/'journal.json')
    try:
        for row,data,info,_ in prepared:
            if row['action']=='unchanged':continue
            entry={'path':row['path'],'sha256':row['before_sha256'],'existed':data is not None}
            if info is not None:entry.update(mode=stat.S_IMODE(info.st_mode),uid=info.st_uid,gid=info.st_gid)
            if data is not None:
                target=backup/'original'/row['path'];target.parent.mkdir(parents=True,exist_ok=True)
                with target.open('xb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
                os.chmod(target,0o600)
            journal['originals'].append(entry)
        journal['status']='applying';save()
        for row,_,info,replacement in prepared:
            if row['action']=='unchanged':continue
            path=row['path']
            if inspect(private,path)[0]!=row['before_sha256']:raise ValueError('Source changed during migration: '+path)
            parts=relative_path(path);fd=directory(private,parts[:-1],create=True)
            temporary='.tieract-migrate-'+secrets.token_hex(12)
            try:
                write_fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
                try:
                    metadata=info if info is not None else os.fstat(fd)
                    if os.geteuid()==0:os.fchown(write_fd,metadata.st_uid,metadata.st_gid)
                    os.fchmod(write_fd,stat.S_IMODE(info.st_mode) if info is not None else 0o644)
                    with os.fdopen(write_fd,'wb',closefd=False) as stream:stream.write(replacement);stream.flush();os.fsync(write_fd)
                finally:os.close(write_fd)
                os.replace(temporary,parts[-1],src_dir_fd=fd,dst_dir_fd=fd)
                # Replacement already happened even if syncing its directory fails.
                journal['committed'].append(path)
                os.fsync(fd)
            finally:
                try:os.unlink(temporary,dir_fd=fd)
                except FileNotFoundError:pass
                os.close(fd)
            save()
        journal['status']='completed';save()
    except BaseException as exc:
        journal.update(status='interrupted',error=type(exc).__name__);save();raise
    return journal


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation',choices=('plan','apply'))
    parser.add_argument('--trusted',type=Path,required=True)
    parser.add_argument('--private',type=Path,default='/workspace/private/app')
    parser.add_argument('--workspace-id',required=True)
    parser.add_argument('--baseline',type=Path)
    parser.add_argument('--reviewed-plan',type=Path)
    parser.add_argument('--reviewed-plan-sha256')
    parser.add_argument('--backup',type=Path)
    args=parser.parse_args()
    # Stopping Docker can unmount its local volume. Never create/write into the
    # exposed host mountpoint; use a maintenance container with that volume held.
    require_private_mount(args.private)
    if args.operation=='plan':
        if args.baseline is None:parser.error('A reviewed baseline file is required')
        result=plan(args.trusted,args.private,json.loads(args.baseline.read_text(encoding='utf-8')),args.workspace_id)
    else:
        if args.reviewed_plan is None or not args.reviewed_plan_sha256 or args.backup is None:parser.error('Reviewed plan, exact digest and backup directory required')
        raw=args.reviewed_plan.read_bytes()
        if digest(raw)!=args.reviewed_plan_sha256:raise ValueError('Reviewed plan digest differs')
        value=json.loads(raw)
        if value.get('workspace_id')!=args.workspace_id:raise ValueError('Reviewed workspace differs')
        result=apply(args.trusted,args.private,value,args.backup)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
