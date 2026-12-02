"""Stage a source-only release and a reviewable mount policy, without sudo."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import os
import subprocess

ROOT=Path(__file__).resolve().parents[2]
DEST=os.environ.get('TIERACT_RELEASE_DEST','/opt/tieract-workspaces/releases/current')
DEFAULT_ORIGIN='https://localhost:8443'


def _is_excluded_staging_file(path):
    name=path.name
    return ('.bak' in name or name.endswith('.bak') or name.startswith('.app.recover')
            or name.endswith('.orig') or name.endswith('.tmp'))


def prepare(output, *, dest=None, origin=None, robodojo_runtime=None, omnigibson_runtime=None):
    dest=(dest or os.environ.get('TIERACT_RELEASE_DEST') or DEST).rstrip('/')
    origin=(origin or os.environ.get('TIERACT_ORIGIN') or DEFAULT_ORIGIN).rstrip('/')
    output=Path(output); output.mkdir(parents=True,exist_ok=True)
    release=output/'release'; release.mkdir(exist_ok=True)
    manifest=[]
    files=[]
    for folder in ('server','tools','examples','tests','docs'):
        files.extend(p for p in (ROOT/folder).rglob('*') if p.is_file() and not p.is_symlink()
                     and '__pycache__' not in p.parts and not _is_excluded_staging_file(p)
                     and (p.suffix in ('.py','.json','.md','.txt','.mjs','.js','.ps1','.sh','.csv') or p.name in ('LICENSE','NOTICE')))
    files.extend(p for p in ROOT.iterdir() if p.is_file() and not _is_excluded_staging_file(p) and
                 (p.name in ('package.json','package-lock.json','README.md','LICENSE') or p.name.startswith('requirements') and p.suffix=='.txt'))
    for source in sorted(set(files)):
        relative=source.relative_to(ROOT); target=release/relative
        target.parent.mkdir(parents=True,exist_ok=True); shutil.copyfile(source,target)
        manifest.append({'path':str(relative),'sha256':hashlib.sha256(target.read_bytes()).hexdigest()})
    runtime_environment = {}
    for path, filename, key in (
        (robodojo_runtime, 'robodojo62-runtime.json', 'EMBODI_ROBODOJO_RUNTIME'),
        (omnigibson_runtime, 'omnigibson62-runtime.json', 'EMBODI_OMNIGIBSON_RUNTIME'),
    ):
        if path is None:
            continue
        source = Path(path).resolve(strict=True)
        document = json.loads(source.read_text(encoding='utf-8'))
        if not isinstance(document, dict) or not document:
            raise ValueError(f'{filename} must be a non-empty JSON object.')
        relative = Path('deployment') / filename
        target = release / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        runtime_environment[key] = str(ROOT / relative)
    mounts=[[dest,str(ROOT)]]
    for name in ('.venv','.venv-genesis','.venv-isaac','.venv-isaacsim','.venv-libero','.venv-libero_pro',
                 '.venv-maniskill','.venv-mujoco4','.venv-robocasa365','.venv-alfworld','.venv-harnesspai',
                 '.venv-policy','.venv-policy-v07','.venv-robot-harness',
                 '.venv-robodojo62','.venv-omnigibson62','node_modules','assets'):
        source=ROOT/name
        if source.is_dir():
            (release/name).mkdir(exist_ok=True); mounts.append([str(source.resolve()),str(source)])
    for name in ('python','node-v22.23.4-linux-arm64','behavior-data','robocasa365'):
        source=ROOT/'.runtime'/name
        if source.is_dir():
            (release/'.runtime'/name).mkdir(parents=True,exist_ok=True); mounts.append([str(source),str(source)])
    models_root=Path(os.environ.get('TIERACT_MODEL_ROOT','/opt/tieract-models'))
    if models_root.is_dir():
        mounts.append([str(models_root),str(models_root)])
    # Split mounts only at directories with Git metadata below them. This
    # excludes all nested .git metadata without copying large official assets.
    audit=[]; revisions=[]
    excluded={'.git','.cache','logs','outputs','results'}
    for name in ('mujoco_menagerie','realman','gaia_hand','LIBERO','harnesspai','alfworld_data',
                 'robodojo','robodojo-isaaclab62','behavior-isaac6','robocasa365','robosuite365','textworld-pddl-arm64'):
        source=ROOT/'vendor'/name
        if not source.is_dir(): continue
        split={source}; stamps={}; excluded_paths=set()
        for folder,dirs,names in os.walk(source,followlinks=False):
            folder=Path(folder)
            for child in list(dirs)+names:
                path=folder/child
                if path.is_symlink():
                    resolved=path.resolve()
                    approved=resolved.is_relative_to(ROOT/'vendor') or resolved.is_relative_to(ROOT/'.runtime/robocasa365')
                    audit.append({'path':str(path.relative_to(ROOT)),'target':str(resolved),'approved_asset_scope':approved})
                    if not approved:
                        excluded_paths.add(path)
                        current=folder
                        while current.is_relative_to(source):
                            split.add(current)
                            if current==source: break
                            current=current.parent
            if excluded.intersection(set(dirs)|set(names)):
                current=folder
                while current.is_relative_to(source):
                    split.add(current)
                    if current==source: break
                    current=current.parent
            if '.git' in dirs or '.git' in names:
                revision=subprocess.run(['git','-C',str(folder),'rev-parse','HEAD'],capture_output=True,text=True,timeout=10)
                if revision.returncode: raise RuntimeError('Cannot record SDK revision: '+str(folder))
                diff=subprocess.run(['git','-C',str(folder),'diff','--binary','HEAD'],capture_output=True,timeout=20)
                if diff.returncode: raise RuntimeError('Cannot record SDK patch: '+str(folder))
                stamps[folder]={'revision':revision.stdout.strip(),'worktree_patch_sha256':hashlib.sha256(diff.stdout).hexdigest(),
                                'dirty':bool(diff.stdout),'scope':'read-only SDK worktree; Git metadata excluded'}
                revisions.append({'path':str(folder.relative_to(ROOT)),**stamps[folder]})
            dirs[:]=[child for child in dirs if child not in excluded]
        def mount_tree(folder):
            target=release/folder.relative_to(ROOT);target.mkdir(parents=True,exist_ok=True)
            if folder in stamps:
                (target/'.tieract-source.json').write_text(json.dumps(stamps[folder],ensure_ascii=False,indent=2)+'\n')
                (target/'.embodiworks-source-revision').write_text(stamps[folder]['revision']+'\n')
            for child in folder.iterdir():
                if child.name in excluded or child in excluded_paths: continue
                destination=release/child.relative_to(ROOT)
                if child in split and child.is_dir(): mount_tree(child); continue
                if child.is_dir(): destination.mkdir(exist_ok=True)
                else: destination.touch()
                mounts.append([str(child),str(child)])
        mount_tree(source)
    (output/'sdk-path-audit.json').write_text(json.dumps({'symlinks':audit,'revisions':revisions,'excluded':sorted(excluded)},ensure_ascii=False,indent=2)+'\n')
    config={'app_image':'REPLACE_WITH_REVIEWED_APP_SHA256','proxy_image':'REPLACE_WITH_REVIEWED_PROXY_SHA256',
            'max_workspaces':12,'max_saved_workspaces':24,'data_root':'/var/lib/tieract-workspaces',
            'resource_policy_version':1,'max_native_workers':2,'heavy_memory_bytes':48*1024**3,
            'heavy_cpus':8,'app_root':str(ROOT),'gateway_gid':os.getgid(),'gpu':True,'memory_bytes':4*1024**3,
            'reserve_bytes':16*1024**3,'disk_bytes':32*1024**3,'disk_reserve_bytes':50*1024**3,
            'cpus':4,'pids':512,'origin':origin,
            'readonly_mounts':mounts,'runtime_environment':runtime_environment}
    (output/'config.template.json').write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n')
    manifest=[{'path':str(p.relative_to(release)),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in sorted(release.rglob('*')) if p.is_file()]
    (output/'release-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
    return {'source_files':len(manifest),'readonly_mounts':len(mounts),'release':str(release),'dest':dest,'origin':origin}


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',required=True)
    parser.add_argument('--dest',default=None,help='Target release install path (or TIERACT_RELEASE_DEST)')
    parser.add_argument('--origin',default=None,help='Gateway origin URL (or TIERACT_ORIGIN)')
    parser.add_argument('--robodojo-runtime', help='Operator-reviewed local RoboDojo runtime config')
    parser.add_argument('--omnigibson-runtime', help='Operator-reviewed local OmniGibson runtime config')
    args=parser.parse_args()
    print(json.dumps(prepare(args.output,dest=args.dest,origin=args.origin,
                             robodojo_runtime=args.robodojo_runtime,
                             omnigibson_runtime=args.omnigibson_runtime),ensure_ascii=False))
