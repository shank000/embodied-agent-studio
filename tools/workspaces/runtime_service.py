"""Root-owned, fixed-policy Docker launcher. No shell or caller Docker options.

Install a reviewed copy outside the writable project. The public gateway is the
only local caller; guests never receive this socket or any Docker socket.
"""
import argparse
from contextlib import nullcontext
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import socketserver
import socket
import stat
import struct
import subprocess
import sys
from threading import BoundedSemaphore, RLock, Thread

if not __package__:
    _self_dir = str(Path(__file__).resolve().parent)
    if _self_dir not in sys.path:
        sys.path.insert(0, _self_dir)

try:
    from resource_ledger import NativeLedger, ResourcePolicyError, require_budget, unused_commitment, HEAVY_ENGINES
except ModuleNotFoundError:
    from tools.workspaces.resource_ledger import NativeLedger, ResourcePolicyError, require_budget, unused_commitment, HEAVY_ENGINES

try:
    from source_bindings import SourceBindings, validate_release
except ModuleNotFoundError:
    from tools.workspaces.source_bindings import SourceBindings, validate_release

ID = re.compile(r'^[0-9a-f]{32}$')
IMAGE = re.compile(r'^sha256:[0-9a-f]{64}$')
LABEL = 'org.tieract.managed=workspace-v1'
DOCKER = '/usr/bin/docker'
AUXILIARY_EXECUTABLES = frozenset(('ffmpeg', 'omni.telemetry.transmitter'))
SOCAT_PROXY_ARGS = (
    'TCP4-LISTEN:3128,bind=127.0.0.1,reuseaddr,fork',
    'UNIX-CONNECT:/workspace/private/egress/proxy.sock',
)


def classify_process(text, *, exe=None):
    """Classify a process without retaining argv; verify auxiliary helpers via /proc/<pid>/exe."""
    if exe is not None:
        if not isinstance(exe, str) or not exe or exe.endswith(' (deleted)') or not os.path.isabs(exe):
            executable = ''
        else:
            resolved = os.path.realpath(exe) if os.path.islink(exe) else exe
            executable = Path(resolved).name
    else:
        executable = Path(text[0]).name if text else ''
    if executable in AUXILIARY_EXECUTABLES: return True, None
    # The workspace proxy forks per connection. It is fixed platform plumbing,
    # not a surviving native workload, and must never anchor a heavy lease.
    if executable == 'socat' and tuple(text[1:3]) == SOCAT_PROXY_ARGS: return True, None
    main = next((value for value in text[1:] if not value.startswith('-')), '')
    native = Path(main).name == 'runtime.py' or main == 'server.backends.runtime'
    engine = None
    if native and '--engine' in text:
        index = text.index('--engine')
        if index + 1 < len(text) and text[index + 1] in HEAVY_ENGINES:
            engine = text[index + 1]
    return False, engine


class CapacityError(RuntimeError): pass
class StorageFullError(CapacityError): pass


def admission_busy():
    return {'status':'waiting', 'resource':'heavy', 'code':'scheduler_busy',
            'reason':'资源调度繁忙，等待下一次审核。', 'gpu_accounting':'unverified'}


class NativeHandler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(10)
        try:
            pid, uid, _ = struct.unpack('3i', self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            # Bind credentials to the process incarnation before reading input.
            start = int(Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()[19])
            raw = self.rfile.readline(1025)
            if len(raw)>1024 or not raw.endswith(b'\n'): raise ValueError('Invalid request framing')
            request = json.loads(raw)
            # Explicit waiting precedes the possibly slow audit. The runner
            # relays bounded heartbeats while awaiting this request's final
            # reply, without reconnecting or replaying an SDK command.
            self.wfile.write(json.dumps({'ok':True,'pending':True,'result':admission_busy()}).encode()+b'\n')
            result = self.server.runtime.admit_native(pid,uid,request,peer_start=start)
            response = {'ok':True,'result':result}
        except Exception as exc:
            response = {'ok':False,'detail':str(exc)}
        try:
            self.wfile.write(json.dumps(response,ensure_ascii=False).encode()+b'\n')
        except OSError:
            # Socket/HTTP cancellation is not proof that a worker has exited.
            # Reconciliation alone may release a granted lease.
            pass


class AdmissionServer(socketserver.ThreadingUnixStreamServer):
    # 15 supported workspaces, each with two lifecycle requests, plus two
    # spare handlers. Neither threads nor accepted-connection backlog is unbounded.
    max_handlers = 32
    request_queue_size = 64
    daemon_threads = True

    def __init__(self, address, runtime):
        self.runtime = runtime
        self.permits = BoundedSemaphore(self.max_handlers)
        super().__init__(address, NativeHandler)

    def process_request(self, request, address):
        if not self.permits.acquire(blocking=False):
            try:
                # Consume the tiny request before closing; no thread, ledger
                # entry, caller data or grant is created by this overload path.
                request.settimeout(.25)
                try: request.recv(1025)
                except socket.timeout: pass
                request.sendall(json.dumps({'ok':True,'result':admission_busy()}).encode()+b'\n')
            except OSError: pass
            finally: self.shutdown_request(request)
            return
        try: super().process_request(request,address)
        except BaseException:
            self.permits.release()
            self.shutdown_request(request)
            raise

    def process_request_thread(self, request, address):
        try: super().process_request_thread(request,address)
        finally: self.permits.release()


class ManagementServer(socketserver.ThreadingUnixStreamServer):
    """Bound concurrent runtime.sock handlers to prevent TasksMax exhaustion."""
    max_handlers = 16
    request_queue_size = 32
    daemon_threads = True

    def __init__(self, address, handler_cls):
        self.permits = BoundedSemaphore(self.max_handlers)
        super().__init__(address, handler_cls)

    def process_request(self, request, address):
        if not self.permits.acquire(blocking=False):
            try:
                request.settimeout(.25)
                try: request.recv(4097)
                except socket.timeout: pass
                request.sendall(json.dumps({
                    'ok': False, 'code': 'capacity',
                    'detail': '工作区管理服务繁忙，请稍后重试。',
                }, ensure_ascii=False).encode() + b'\n')
            except OSError: pass
            finally: self.shutdown_request(request)
            return
        try: super().process_request(request, address)
        except BaseException:
            self.permits.release()
            self.shutdown_request(request)
            raise

    def process_request_thread(self, request, address):
        try: super().process_request_thread(request, address)
        finally: self.permits.release()


class Runtime:
    def __init__(self, config, run=subprocess.run):
        self.config = config
        self.run = run
        self.lock = RLock()
        self._workspace_locks = {}
        self._workspace_locks_guard = RLock()
        self.workspace_proxy_profiles = config.get('workspace_proxy_profiles', {})
        if not isinstance(self.workspace_proxy_profiles, dict) or any(
                not isinstance(wid,str) or not ID.fullmatch(wid)
                or not isinstance(sha,str) or not re.fullmatch(r'[a-f0-9]{64}',sha)
                for wid,sha in self.workspace_proxy_profiles.items()):
            raise ValueError('Invalid workspace proxy profile pin')
        for key in ('app_image', 'proxy_image'):
            if not IMAGE.fullmatch(config[key]): raise ValueError('Images must be pinned immutable IDs')
        if type(config['max_workspaces']) is not int or not 1 <= config['max_workspaces'] <= 15:
            raise ValueError('Invalid fixed capacity')
        self.resource_policy = config.get('resource_policy_version') == 1
        if config['max_workspaces'] > 4 and not self.resource_policy:
            raise ValueError('More than four workspaces requires native admission and memory budgets')
        if self.resource_policy and (config['memory_bytes'] != 4*1024**3 or
                config.get('heavy_memory_bytes') != 48*1024**3 or
                config.get('max_native_workers') != 2 or config['reserve_bytes'] < 16*1024**3):
            raise ValueError('Reviewed resource policy requires 4/48 GiB, two workers and >=16 GiB reserve')
        try:
            cpu_count=len(os.sched_getaffinity(0))
        except (AttributeError,OSError):
            cpu_count=os.cpu_count() or 1
        base_cpus=config.get('cpus',4)
        default_heavy_cpus=min(8,max(base_cpus,cpu_count//2))
        self.heavy_cpus=config.get('heavy_cpus',default_heavy_cpus)
        if (type(base_cpus) is not int or type(self.heavy_cpus) is not int
                or not base_cpus <= self.heavy_cpus <= cpu_count):
            raise ValueError('Heavy native CPU quota must be an integer between the workspace quota and host CPUs')
        overrides = config.get('workspace_source_overrides', {})
        if not isinstance(overrides, dict): raise ValueError('Invalid source release overrides')
        for workspace_id, release in overrides.items():
            if (not isinstance(workspace_id, str) or not ID.fullmatch(workspace_id)
                    or not isinstance(release, dict) or set(release) != {'source_root', 'contract_sha256'}
                    or not isinstance(release['source_root'], str)
                    or not isinstance(release['contract_sha256'], str)
                    or not re.fullmatch(r'[0-9a-f]{64}', release['contract_sha256'])):
                raise ValueError('Invalid root-approved workspace source release')
        self.root = Path(config['data_root'])
        if not self.root.is_absolute(): raise ValueError('An absolute root-owned data directory is required')
        policy = config.get('workspace_source_policy', 0)
        if type(policy) is not int or policy not in (0, 1): raise ValueError('Invalid workspace source policy')
        if config.get('new_workspace_source') is not None:
            if policy != 1: raise ValueError('New workspace source requires persistent source pins')
            validate_release(config['new_workspace_source'])
        self.source_bindings = SourceBindings(self.root) if policy == 1 else None
        self.ledger = NativeLedger(self.root/'native-leases.json', maximum=2,
            heavy_bytes=config.get('heavy_memory_bytes',48*1024**3), base_bytes=config['memory_bytes'],
            heavy_cpus=self.heavy_cpus, base_cpus=base_cpus,
            reserve_bytes=config['reserve_bytes'],
            max_waiting_per_workspace=config.get('max_waiting_per_workspace', 6)) if self.resource_policy else None

    def _workspace_lock(self, workspace_id):
        with self._workspace_locks_guard:
            lock = self._workspace_locks.get(workspace_id)
            if lock is None:
                lock = RLock()
                self._workspace_locks[workspace_id] = lock
            return lock

    def docker(self, *args, timeout=25):
        value = self.run([DOCKER, *args], capture_output=True, text=True, timeout=timeout)
        if value.returncode:
            raise RuntimeError(value.stderr.strip()[:1500] or 'Docker operation failed')
        return value.stdout.strip()

    @staticmethod
    def names(workspace_id):
        if not ID.fullmatch(workspace_id): raise ValueError('Invalid workspace ID')
        return ('tieract-ws-' + workspace_id, 'tieract-egress-' + workspace_id)

    def inspect_one(self, name, workspace_id):
        result = self.run([DOCKER, 'inspect', name], capture_output=True, text=True, timeout=10)
        if result.returncode:
            if re.search(r'\bno such (?:object|container):\s*'+re.escape(name)+r'\s*$',result.stderr,re.I): return None
            raise RuntimeError(result.stderr[:1000])
        row = json.loads(result.stdout)[0]
        labels = row.get('Config', {}).get('Labels', {})
        if labels.get('org.tieract.managed') != 'workspace-v1' or labels.get('org.tieract.workspace') != workspace_id:
            raise PermissionError('Container ownership mismatch')
        return row

    def inspect(self, workspace_id):
        app, proxy = self.names(workspace_id)
        item = self.inspect_one(app, workspace_id)
        relay = self.inspect_one(proxy, workspace_id)
        ports = (relay or {}).get('NetworkSettings', {}).get('Ports', {}).get('8080/tcp') or []
        port = next((int(row['HostPort']) for row in ports if row['HostIp'] == '127.0.0.1'), None)
        return {'id': workspace_id, 'running': bool(item and item['State']['Running'] and relay and relay['State']['Running']),
                'app_running': bool(item and item['State']['Running']),
                'proxy_running': bool(relay and relay['State']['Running']),
                'source_binding_protocol':'root-source-pin-v1' if self.source_bindings else None,
                'source_policy_identity':self.source_policy_identity(),
                'status': item['State']['Status'] if item else 'not_started',
                'exit_code': item['State'].get('ExitCode') if item else None,
                'oom_killed': bool(item and item['State'].get('OOMKilled')),
                'backend_url': f'http://127.0.0.1:{port}' if port else None,
                'memory_limit_bytes': int(item.get('HostConfig',{}).get('Memory') or self.config['memory_bytes']) if item else int(self.config['memory_bytes']),
                'disk_limit_bytes': int(self.config.get('disk_bytes', 32*1024**3))}

    @staticmethod
    def cgroup(row):
        pid = int(row['State']['Pid'])
        group = next(line.split(':',2)[2] for line in Path(f'/proc/{pid}/cgroup').read_text().splitlines() if line.startswith('0::'))
        location = (Path('/sys/fs/cgroup')/group.lstrip('/')).resolve()
        if not location.is_relative_to('/sys/fs/cgroup'):
            raise ValueError('Invalid cgroup')
        return location

    @classmethod
    def memory_limit(cls, row):
        try:
            limit = int((cls.cgroup(row)/'memory.max').read_text())
            if limit <= 0: raise ValueError('Nonpositive limit')
            return limit
        except (OSError,ValueError,TypeError,StopIteration,KeyError) as exc:
            raise ResourcePolicyError('无法核实 cgroup 实际内存上限，暂不接纳新资源。') from exc

    @classmethod
    def memory_sample(cls, row):
        limit = cls.memory_limit(row)
        try:
            group = cls.cgroup(row)
            before = int((group/'memory.current').read_text())
            stats = {}
            for line in (group/'memory.stat').read_text().splitlines():
                key, value = line.split()
                if key in stats: raise ValueError('Duplicate memory.stat counter')
                stats[key] = int(value)
            after = int((group/'memory.current').read_text())
            return {'limit':limit, 'used':min(before,after), 'stat':stats}
        except (OSError,ValueError,TypeError,StopIteration,KeyError):
            return {'limit':limit, 'used':None, 'stat':None}

    @classmethod
    def processes(cls, row):
        try:
            group = cls.cgroup(row)
            result = {}
            files = list(group.rglob('cgroup.procs'))
            if len(files) > 512: return None
            for file in files:
                for pid in map(int, file.read_text().split()):
                    try:
                        raw = Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()
                        if raw[0] == 'Z': continue
                        args = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
                    except FileNotFoundError: continue
                    try:
                        exe_raw = os.readlink(f'/proc/{pid}/exe')
                        exe = '' if exe_raw.endswith(' (deleted)') else exe_raw
                    except OSError:
                        exe = ''
                    # Classify only the executing module, not a wrapped command
                    # later in argv. Never persist raw argv (it may contain secrets).
                    text = [a.decode('utf-8','replace') for a in args if a]
                    auxiliary, engine = classify_process(text, exe=exe)
                    result[pid] = {'pid':pid,'ppid':int(raw[1]),'sid':int(raw[3]),'start':int(raw[19]),
                                   'engine':engine, 'auxiliary':auxiliary}
            return result
        except (OSError,ValueError,TypeError,StopIteration,KeyError): return None

    def inventory(self, *, processes=False):
        names = self.docker('ps', '--filter', 'label='+LABEL, '--format', '{{.Names}}', timeout=5).splitlines()
        containers, apps = [], {}
        identities = []
        for name in names:
            match = re.fullmatch(r'tieract-(ws|egress)-([0-9a-f]{32})', name)
            if not match: raise ResourcePolicyError('存在无法核实归属的托管实例，未释放或分配资源。')
            identities.append(match.groups())
        # One inventory request, not up to 24 CLI processes per heartbeat.
        rows = json.loads(self.docker('inspect',*names,timeout=10)) if names else []
        if len(rows) != len(identities): raise ResourcePolicyError('容器清单发生变化，请重试资源申请。')
        for (kind,wid), row in zip(identities,rows):
            labels = row.get('Config',{}).get('Labels',{})
            if labels.get('org.tieract.managed')!='workspace-v1' or labels.get('org.tieract.workspace')!=wid:
                raise PermissionError('Container inventory ownership mismatch')
            if not row['State']['Running']: continue
            if self.resource_policy and kind=='ws' and row.get('HostConfig',{}).get('MemorySwap') != row.get('HostConfig',{}).get('Memory'):
                raise ResourcePolicyError('工作区内存与交换额度不符合固定策略，未分配新资源。')
            sample = self.memory_sample(row)
            if sample['limit'] != row.get('HostConfig',{}).get('Memory'):
                raise ResourcePolicyError('cgroup 与配置内存上限不一致，未分配新资源。')
            nano_cpus = row.get('HostConfig', {}).get('NanoCpus')
            cpus = (int(nano_cpus) // 1_000_000_000) if isinstance(nano_cpus, int) and nano_cpus > 0 else None
            item = {'workspace':wid,'kind':kind,**sample,'container_id':row['Id'],'cpus':cpus}
            containers.append(item)
            if kind=='ws': apps[wid] = {**item,'processes':self.processes(row) if processes else None}
        if processes and self.ledger:
            for wid in {e['workspace'] for e in self.ledger.entries.values()} - apps.keys():
                # docker ps is a successful authoritative running inventory.
                apps[wid] = {'processes':{},'container_id':None,'limit':0,'used':0}
        return apps, containers

    @staticmethod
    def host_memory():
        try:
            values = {}
            for line in Path('/proc/meminfo').read_text().splitlines():
                if line.split(':',1)[0] not in ('MemTotal','MemAvailable'): continue
                key, value, unit = line.split()
                if unit != 'kB' or key in values: raise ValueError('Invalid meminfo')
                values[key] = int(value)*1024
            total, available = values['MemTotal:'], values['MemAvailable:']
            if not 0 <= available <= total or total <= 0: raise ValueError('Invalid memory bounds')
            return total, available
        except (OSError,ValueError,KeyError) as exc:
            raise ResourcePolicyError('无法核实主机总量与可用内存，暂不接纳新资源。') from exc

    def _set_memory_limit(self, apps, wid, limit):
        name = self.names(wid)[0]
        current = self.inspect_one(name, wid)
        if not current or current['Id'] != apps[wid]['container_id'] or not current['State']['Running']:
            raise ResourcePolicyError('申请期间工作区实例已变化，未调整额度。')
        self.docker('update', '--memory', str(limit), '--memory-swap', str(limit), name)
        checked = self.inspect_one(name, wid)
        if (not checked or checked['Id'] != current['Id'] or checked['HostConfig']['Memory'] != limit
                or checked['HostConfig'].get('MemorySwap') != limit
                or self.memory_limit(checked) != limit):
            raise ResourcePolicyError('未确认实际内存额度，未授权启动。')

    def _set_cpu_limit(self, apps, wid, cpus):
        name = self.names(wid)[0]
        current = self.inspect_one(name, wid)
        if not current or current['Id'] != apps[wid]['container_id'] or not current['State']['Running']:
            raise ResourcePolicyError('申请期间工作区实例已变化，未调整 CPU 额度。')
        self.docker('update', '--cpus', str(cpus), name)
        checked = self.inspect_one(name, wid)
        if (not checked or checked['Id'] != current['Id']
                or checked['HostConfig'].get('NanoCpus') != cpus * 1_000_000_000):
            raise ResourcePolicyError('未确认实际 CPU 额度，未授权启动。')

    def admit_native(self, peer_pid, peer_uid, request, *, peer_start=None):
        if not self.ledger: raise ResourcePolicyError('原生资源调度尚未启用，请维护人员安装固定策略。')
        if peer_uid != 65532: raise PermissionError('Only isolated application processes may request resources')
        # A lifecycle operation or another audit may hold the shared lock for
        # seconds. Do not queue threads behind it past the client's deadline.
        if not self.lock.acquire(blocking=False): return admission_busy()
        try:
            apps, containers = self.inventory(processes=True)
            set_limit = lambda wid, limit: self._set_memory_limit(apps, wid, limit)
            set_cpu_limit = lambda wid, cpus: self._set_cpu_limit(apps, wid, cpus)
            total, available = self.host_memory()
            return self.ledger.acquire(peer_pid, request, apps, containers, available, set_limit,
                                       total=total, peer_start=peer_start, set_cpu_limit=set_cpu_limit)
        finally:
            self.lock.release()

    def _release_exited_volume_references(self, workspace_id, volume):
        """Clear an old loop mapping only after checking every Docker reference."""
        references = self.docker('ps', '-aq', '--no-trunc', '--filter', 'volume=' + volume).split()
        if not references:
            return

        owned = {}
        for name in self.names(workspace_id):
            row = self.inspect_one(name, workspace_id)
            if row is not None:
                owned[row['Id']] = row

        for container_id in references:
            row = owned.get(container_id)
            if not re.fullmatch(r'[0-9a-f]{64}', container_id) or row is None:
                raise RuntimeError('工作区数据卷仍被其他容器引用，保留原数据。')
            state = row['State']
            if (state.get('Status') != 'exited' or state.get('Running') is not False
                    or state.get('Paused') or state.get('Restarting')):
                raise RuntimeError('工作区数据卷仍被未退出的容器引用，保留原数据。')

        for container_id in references:
            # Without force, Docker rejects removal if a container has restarted.
            # Without -v, removal keeps both the named volume and its ext4 image.
            self.docker('rm', container_id)

    def volume(self, workspace_id):
        name = 'tieract-data-' + workspace_id
        folder = self.root / workspace_id
        image = folder / 'data.ext4'
        pending_image = folder / 'data.ext4.init'
        limit = int(self.config.get('disk_bytes', 32*1024**3))
        created_image = False
        # Hold the global lock ONLY for the quick quota check & atomic slot
        # reservation; run slow fallocate/mkfs.ext4 under the per-workspace lock.
        with self.lock:
            self._owned_directory(self.root, 0, 0, 0o700)
            self._owned_directory(folder, 0, 0, 0o700)
            if image.is_symlink() or pending_image.is_symlink():
                raise ValueError('Symlink disk images are forbidden')
            if not image.exists():
                if shutil.disk_usage(self.root).free < limit + self.config.get('disk_reserve_bytes', 50*1024**3):
                    raise StorageFullError('磁盘保留空间不足，暂不能创建新工作区。')
                existing_count = (
                    len(list(self.root.glob('*/data.ext4')))
                    + len(list(self.root.glob('*/data.ext4.init')))
                )
                if existing_count >= self.config.get('max_saved_workspaces', 24):
                    raise StorageFullError('工作区存储容量已满，已有记录保留。')
                fd = os.open(pending_image, os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o600); os.close(fd)
                created_image = True
        if created_image:
            try:
                subprocess.run(['/usr/bin/fallocate','-l',str(limit),str(pending_image)],check=True,capture_output=True,timeout=30)
                subprocess.run(['/usr/sbin/mkfs.ext4','-q','-F','-E','root_owner=65532:65532',str(pending_image)],check=True,capture_output=True,timeout=60)
                os.replace(pending_image, image)
            except Exception:
                pending_image.unlink(missing_ok=True)
                raise
        if image.stat().st_size != limit: raise ValueError('Existing workspace disk quota differs from fixed policy')
        # Docker's local driver calls mount(2); it does not implement mount(8)'s
        # automatic "loop" setup. Attach only our own fixed image explicitly.
        attached = self.run(['/usr/sbin/losetup','--find','--show','--nooverlap',str(image)],
                            capture_output=True,text=True,timeout=10)
        device=attached.stdout.strip()
        if attached.returncode or not re.fullmatch(r'/dev/loop[0-9]+',device):
            raise RuntimeError('Workspace disk attachment failed: '+attached.stderr[:300])
        info = self.run([DOCKER,'volume','inspect',name],capture_output=True,text=True,timeout=10)
        if info.returncode == 0:
            row=json.loads(info.stdout)[0]
            if row.get('Labels',{}).get('org.tieract.workspace') != workspace_id:
                raise PermissionError('Volume ownership mismatch')
            if row.get('Options',{}).get('device') != device:
                # A host reboot reassigns loop device numbers. The ext4 image
                # remains the source of truth; rebuild only Docker's local
                # volume mapping. Exited containers can still retain references
                # after a reboot; remove only the verified, stopped owners.
                self._release_exited_volume_references(workspace_id, name)
                self.docker('volume','rm',name)
                self.docker('volume','create','--label',LABEL,'--label','org.tieract.workspace='+workspace_id,
                            '--driver','local','--opt','type=ext4','--opt','device='+device,
                            '--opt','o=rw,nosuid,nodev',name)
        elif 'no such volume' in info.stderr.lower():
            self.docker('volume','create','--label',LABEL,'--label','org.tieract.workspace='+workspace_id,
                        '--driver','local','--opt','type=ext4','--opt','device='+device,'--opt','o=rw,nosuid,nodev',name)
        else: raise RuntimeError(info.stderr[:1000])
        return name

    def _detach_loop_devices(self, workspace_id):
        """Detach loop devices backed by this workspace's ext4 image after verified stop."""
        image = self.root / workspace_id / 'data.ext4'
        if image.is_symlink() or not image.exists():
            return
        associated = self.run(['/usr/sbin/losetup', '-j', str(image), '-O', 'NAME', '--noheadings'],
                              capture_output=True, text=True, timeout=10)
        if associated.returncode:
            return
        for line in associated.stdout.splitlines():
            device = line.strip()
            if re.fullmatch(r'/dev/loop[0-9]+', device):
                self.run(['/usr/sbin/losetup', '-d', device], capture_output=True, text=True, timeout=10)

    def _owned_directory(self, path, uid, gid, mode):
        if path.is_symlink(): raise ValueError('Symlink workspace directories are forbidden')
        path.mkdir(mode=mode, parents=True, exist_ok=True)
        if not path.resolve().is_relative_to(self.root.resolve()): raise ValueError('Invalid data path')
        os.chown(path, uid, gid); os.chmod(path, mode)

    def source_mounts(self, workspace_id):
        """Root config alone selects the template; unpinned workspaces keep legacy.

        Both the image-owned source preflight and actual app mount use this same
        selector. No request can supply a path, pin, manifest or Docker option.
        """
        if not ID.fullmatch(workspace_id): raise ValueError('Invalid workspace ID')
        mounts = [list(item) for item in self.config['readonly_mounts']]
        release = self.source_bindings.read(workspace_id) if self.source_bindings else None
        if release is None:
            release = self.config.get('workspace_source_overrides', {}).get(workspace_id)
        if release is None: return mounts
        return self.checked_source_mounts(release)

    def checked_source_mounts(self, release):
        validate_release(release)
        mounts = [list(item) for item in self.config['readonly_mounts']]
        root = Path(release['source_root'])
        parent = Path('/opt/tieract-workspaces/releases')
        if (root.parent != parent or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,95}', root.name)
                or root.resolve() != root):
            raise ValueError('Source release must be an immutable reviewed release directory')
        for directory in (parent, root, root/'tools', root/'tools/workspaces'):
            info = directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                raise ValueError('Source release directories must be root-owned and not writable by guests')
        manifest = root/'tools/workspaces/resource-source-contract.json'
        fd = os.open(manifest, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022
                    or info.st_nlink != 1 or info.st_size > 65536):
                raise ValueError('Unsafe root-approved source manifest')
            with os.fdopen(fd, 'rb', closefd=False) as stream: raw = stream.read(65537)
        finally: os.close(fd)
        if hashlib.sha256(raw).hexdigest() != release['contract_sha256']:
            raise ValueError('Root-approved source release hash differs')
        selected = [item for item in mounts if item[1] == self.config['app_root']]
        if len(selected) != 1: raise ValueError('Missing unique trusted application mount')
        selected[0][0] = str(root)
        return mounts

    def prepare_source_binding(self, workspace_id, app, proxy):
        # Called under the cross-process workspace lock, BEFORE volume creation.
        # Persist first selection so retries/restarts cannot turn an old volume
        # into a fresh one when the default release changes.
        bindings = self.source_bindings
        if bindings is None or bindings.read(workspace_id) is not None: return
        release = self.config.get('workspace_source_overrides', {}).get(workspace_id)
        if release is None:
            existing = bool(app or proxy or os.path.lexists(self.root/workspace_id))
            if not existing:
                info = self.run([DOCKER, 'volume', 'inspect', 'tieract-data-'+workspace_id],
                                capture_output=True, text=True, timeout=10)
                if info.returncode == 0: existing = True
                elif ('no such volume' not in info.stderr.lower() or 'tieract-data-'+workspace_id not in info.stderr):
                    raise RuntimeError('Unable to classify existing workspace storage; no new source selected')
            if not existing: release = self.config.get('new_workspace_source')
        if release is None:
            # Legacy storage, including unlisted volumes created after the census,
            # retains the original trusted source rather than the new default.
            mounts = [m for m in self.config['readonly_mounts'] if m[1] == self.config['app_root']]
            if len(mounts) != 1: raise ValueError('Missing unique legacy source mount')
            path = Path(mounts[0][0])/'tools/workspaces/resource-source-contract.json'
            release = {'source_root':mounts[0][0], 'contract_sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
        self.checked_source_mounts(release)  # validate BEFORE committing a durable pin
        bindings.pin(workspace_id, release, expected=None)

    def create_args(self, workspace_id):
        app, proxy = self.names(workspace_id)
        cfg = self.config
        volume = 'tieract-data-' + workspace_id
        common = ['--label', LABEL, '--label', 'org.tieract.workspace=' + workspace_id,
                  '--user', '65532:65532', '--read-only', '--cap-drop', 'ALL',
                  '--security-opt', 'no-new-privileges:true', '--log-driver', 'local',
                  '--log-opt', 'max-size=5m', '--log-opt', 'max-file=2']
        proxy_args = ['run', '-d', '--name', proxy, *common, '--network', 'tieract-workspaces', '--memory', '268435456',
                      '--cpus', '0.5', '--pids-limit', '256', '--restart', 'on-failure:5',
                      '--publish', '127.0.0.1::8080',
                      '--tmpfs', '/tmp:rw,nosuid,nodev,size=67108864,uid=65532,gid=65532',
                      '--mount', f'type=volume,src={volume},dst=/workspace/private', cfg['proxy_image']]
        profile_hash=self.workspace_proxy_profiles.get(workspace_id)
        if profile_hash:
            path=Path('/etc/tieract-workspaces/proxy-profiles')/(profile_hash+'.conf')
            for entry in (path.parent.parent,path.parent,path):
                info=entry.lstat()
                if info.st_uid!=0 or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode):
                    raise ValueError('Untrusted workspace proxy profile')
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=profile_hash:
                raise ValueError('Workspace proxy profile no longer matches its pin')
            proxy_args[-1:-1]=['--mount',f'type=bind,src={path},dst=/etc/squid/tieract.conf,readonly']
        app_args = ['run', '-d', '--name', app, *common, '--network', 'none',
                    '--memory', str(cfg['memory_bytes']), '--memory-swap', str(cfg['memory_bytes']),
                    '--cpus', str(cfg['cpus']), '--pids-limit', str(cfg['pids']),
                    '--shm-size', '2g', '--tmpfs', '/tmp:rw,nosuid,nodev,size=2147483648,uid=65532,gid=65532']
        if cfg.get('gpu'): app_args += ['--runtime', 'nvidia', '--gpus', 'all']
        app_args += ['--mount', f'type=volume,src={volume},dst=/workspace/private']
        if self.resource_policy:
            # This directory contains ONLY the narrow SO_PEERCRED admission
            # endpoint, never the host management socket or Docker socket.
            app_args += ['--mount', 'type=bind,src=/run/tieract-workspaces/admission,dst=/run/tieract-admission,readonly']
        for source, destination in self.source_mounts(workspace_id):
            app_args += ['--mount', f'type=bind,src={source},dst={destination},readonly']
        root = cfg['app_root']
        environment = {
            'TIERACT_APP_ROOT': root, 'EMBODI_DATA_ROOT': '/workspace/private/data', 'TIERACT_WORKSPACE': '1',
            'EMBODI_SERVE_FRONTEND': '0', 'EMBODI_ALLOWED_ORIGINS': cfg['origin'],
            'HOME': '/workspace/private/home', 'CODEX_HOME': '/workspace/private/home/.codex',
            'CLAUDE_CONFIG_DIR': '/workspace/private/home/.claude', 'XDG_CACHE_HOME': '/workspace/private/home/.cache',
            'HF_HOME': '/workspace/private/home/.cache/huggingface',
            'PYTHONPYCACHEPREFIX': '/workspace/private/home/.cache/python/pycache',
            'PYTHONUNBUFFERED': '1', 'PYTHONUTF8': '1', 'MUJOCO_GL': 'egl',
            'HTTP_PROXY': 'http://127.0.0.1:3128', 'HTTPS_PROXY': 'http://127.0.0.1:3128',
            'http_proxy': 'http://127.0.0.1:3128', 'https_proxy': 'http://127.0.0.1:3128',
            'NO_PROXY': '127.0.0.1,localhost', 'no_proxy': '127.0.0.1,localhost',
            'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility,graphics',
            'PATH': root + '/.venv/bin:' + root + '/.runtime/node-v22.23.4-linux-arm64/bin:/usr/local/bin:/usr/bin:/bin',
        }
        if self.resource_policy: environment['TIERACT_RESOURCE_ADMISSION'] = '1'
        # Reviewed SDK paths and explicit operator consent only; never request input.
        for key, value in cfg.get('runtime_environment', {}).items():
            if key == 'OMNI_KIT_ACCEPT_EULA' and value not in ('YES', 'NO'):
                raise ValueError('OMNI_KIT_ACCEPT_EULA must be explicit YES or NO in trusted runtime config')
            if key not in ('EMBODI_ROBODOJO_RUNTIME', 'EMBODI_OMNIGIBSON_RUNTIME', 'OMNI_KIT_ACCEPT_EULA'):
                raise ValueError('Unapproved runtime environment variable')
            environment[key] = value
        for key, value in environment.items(): app_args += ['--env', key + '=' + value]
        app_args += ['--workdir', root, cfg['app_image']]
        return proxy_args, app_args

    def check_private_source(self, workspace_id):
        """Read-only image-owned preflight; never executes the private app."""
        if not self.resource_policy: return
        root = self.config['app_root']
        mounts = [item for item in self.source_mounts(workspace_id) if item[1] == root]
        if len(mounts) != 1: raise RuntimeError('Missing unique trusted application mount')
        args = [DOCKER, 'run', '--rm', '--network', 'none', '--read-only',
                '--user', '65532:65532', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges:true',
                '--memory', str(256*1024**2), '--memory-swap', str(256*1024**2), '--cpus', '0.5', '--pids-limit', '32',
                '--label', 'org.tieract.role=source-compatibility-check',
                '--label', 'org.tieract.workspace='+workspace_id,
                '--mount', f'type=volume,src=tieract-data-{workspace_id},dst=/workspace/private,readonly',
                '--mount', f'type=bind,src={mounts[0][0]},dst={root},readonly',
                '--entrypoint', '/usr/bin/python3', self.config['app_image'],
                '-I', '-B', '/opt/tieract/source_contract.py', 'check', '--trusted', root]
        value = self.run(args, capture_output=True, text=True, timeout=30)
        try: result = json.loads(value.stdout)
        except (TypeError,ValueError):
            raise RuntimeError('工作区启动兼容检查不可用；请维护人员核对已固定镜像和协议清单，未启动后端。')
        if not isinstance(result,dict):
            raise RuntimeError('工作区源码兼容检查结果无效；未启动后端。')
        if value.returncode or result.get('ok') is not True:
            # Only the fixed image emits this message; never execute/import guest source.
            if result.get('code') == 'migration_needed':
                raise RuntimeError('migration_needed: '+str(result.get('detail','工作区需要保留数据迁移。'))[:1500])
            raise RuntimeError('工作区源码兼容检查失败；未启动后端。')
        if not isinstance(result.get('result'),dict) or result['result'].get('status') not in ('compatible','fresh'):
            raise RuntimeError('工作区源码兼容检查结果无效；未启动后端。')

    def _check_create_capacity(self, workspace_id):
        apps, containers = self.inventory(processes=self.resource_policy)
        if sum(bool(a.get('container_id')) for a in apps.values()) >= self.config['max_workspaces']:
            raise CapacityError('工作区运行容量已满，等待空闲资源。')
        if self.ledger:
            set_limit = lambda wid, limit: self._set_memory_limit(apps, wid, limit)
            set_cpu_limit = lambda wid, cpus: self._set_cpu_limit(apps, wid, cpus)
            self.ledger.reconcile(apps, set_limit=set_limit, set_cpu_limit=set_cpu_limit,
                                  containers=containers, exclude_workspace=workspace_id)
        try:
            # Includes the new proxy, and each existing container's ACTUAL
            # hard limit. A recently upgraded 48/96 GiB app is not counted as 4.
            total, available = self.host_memory()
            require_budget(containers, available,
                           self.config['memory_bytes'] + 256*1024**2, self.config['reserve_bytes'], total=total)
        except ResourcePolicyError as exc:
            raise CapacityError(str(exc)) from exc

    def create(self, workspace_id):
        app_name, proxy_name = self.names(workspace_id)
        with self._workspace_lock(workspace_id), (self.source_bindings.lock(workspace_id) if self.source_bindings else nullcontext()):
            if self.source_bindings and self.source_bindings.maintenance(workspace_id) is not None:
                raise RuntimeError('工作区源码维护尚未完成，原数据保留，未启动实例。')
            with self.lock:
                current = self.inspect(workspace_id)
                if current['running']: return {**current, 'backend_created': False}
                app = self.inspect_one(app_name, workspace_id)
                proxy = self.inspect_one(proxy_name, workspace_id)
                if app and app['State']['Running']:
                    # Recover only the failed transport; preserve the live simulation.
                    if proxy: self.docker('rm', proxy_name)
                    self.docker(*self.create_args(workspace_id)[0])
                    return {**self.inspect(workspace_id), 'backend_created': False}
                self._check_create_capacity(workspace_id)
                self.prepare_source_binding(workspace_id, app, proxy)
            # Slow per-workspace storage provisioning and read-only preflight
            # run outside self.lock so native admission and other workspaces proceed.
            self.volume(workspace_id)
            self.check_private_source(workspace_id)
            with self.lock:
                self._check_create_capacity(workspace_id)
                proxy = self.inspect_one(proxy_name, workspace_id)
                if proxy and proxy['State']['Running']:
                    self.docker('stop', '--time', '10', proxy_name)
                for name in self.names(workspace_id):
                    old = self.inspect_one(name, workspace_id)
                    if old and old['State']['Running']:
                        raise RuntimeError('Partial runtime is still running; inspect it before recreation')
                    if old: self.docker('rm', name)
                proxy_args, app_args = self.create_args(workspace_id)
                self.docker(*proxy_args)
                try:
                    self.docker(*app_args)
                except Exception:
                    self.docker('stop', '--time', '10', self.names(workspace_id)[1])
                    raise
                return {**self.inspect(workspace_id), 'backend_created': True}

    def stop(self, workspace_id):
        with self._workspace_lock(workspace_id):
            for name in self.names(workspace_id):
                row = self.inspect_one(name, workspace_id)
                if row and row['State']['Running']:
                    self.docker('stop', '--time', '20', name, timeout=30)
            status = self.inspect(workspace_id)
            if not status['app_running'] and not status['proxy_running']:
                self._detach_loop_devices(workspace_id)
            return status

    @staticmethod
    def sample_gpu_compute_apps(apps=None):
        """Sample per-PID GB10 GPU memory safely without claiming hard CUDA quotas."""
        try:
            proc = subprocess.run(
                ['nvidia-smi', '--query-compute-apps=pid,process_name,used_gpu_memory',
                 '--format=csv,noheader,nounits'],
                capture_output=True, text=True, timeout=2,
            )
            if proc.returncode:
                return None
        except (OSError, subprocess.TimeoutExpired):
            return None
        pid_to_wid = {}
        if apps:
            for wid, app in apps.items():
                procs = app.get('processes')
                if isinstance(procs, dict):
                    for pid in procs:
                        pid_to_wid[pid] = wid
        items = []
        for row in csv.reader(io.StringIO(proc.stdout)):
            if len(row) != 3:
                continue
            try:
                pid = int(row[0].strip())
            except ValueError:
                continue
            try:
                used_mib = float(row[2].strip())
            except ValueError:
                used_mib = None
            items.append({
                'pid': pid,
                'workspace': pid_to_wid.get(pid),
                'process_name': Path(row[1].strip()).name[:120],
                'used_mib': used_mib,
            })
            if len(items) >= 64:
                break
        return items

    def native_status(self):
        with self.lock:
            apps, containers = self.inventory(processes=True)
            self.ledger.reconcile(apps)
            total, available = self.host_memory()
            committed = unused_commitment(containers, total=total, available=available)
            limits = sum(row['limit'] for row in containers)
            status = {**self.ledger.snapshot(), 'host_available_bytes':available, 'host_total_bytes':total,
                      'actual_limit_commitment_bytes':limits, 'resident_anon_credit_bytes':limits-committed,
                      'unused_commitment_bytes':committed,'reserve_bytes':self.config['reserve_bytes'],
                      'available_for_new_commitment_bytes':max(0,min(available-self.config['reserve_bytes'],total-limits)),
                      'usage_unknown_containers':sum(row['used'] is None for row in containers),
                      'memory_release':'downsized on verified quiescence or confirmed container exit'}
            if self.config.get('gpu'):
                gpu_apps = self.sample_gpu_compute_apps(apps)
                if gpu_apps is not None:
                    status['gpu_compute_apps'] = gpu_apps
                    status['gpu_used_mib'] = round(
                        sum(item['used_mib'] for item in gpu_apps if item['used_mib'] is not None), 1
                    )
            return status

    def source_policy_identity(self):
        keys = ('workspace_source_policy', 'new_workspace_source', 'workspace_source_overrides',
                'data_root', 'app_root', 'readonly_mounts')
        raw = json.dumps({key:self.config.get(key) for key in keys}, sort_keys=True).encode()
        return hashlib.sha256(raw).hexdigest()

    def handle(self, request):
        if not isinstance(request, dict) or set(request) - {'op', 'workspace_id'}:
            raise ValueError('Only fixed operation and workspace ID are accepted')
        op = request.get('op')
        if op == 'probe':
            version = self.docker('info', '--format', '{{.ServerVersion}}', timeout=4)
            self.docker('image', 'inspect', '--format', '{{.Id}}', self.config['app_image'], self.config['proxy_image'], timeout=4)
            return {'available': True, 'capacity': self.config['max_workspaces'],
                    'source_binding_protocol':'root-source-pin-v1' if self.source_bindings else None,
                    'source_policy_identity':self.source_policy_identity(),
                    'isolation': 'docker-private-network-namespace', 'memory_bytes': self.config['memory_bytes'],
                    'docker_version': version, 'resource_policy_version':1 if self.resource_policy else None,
                    'native_resources':self.native_status() if self.ledger else None}
        if op not in ('create', 'inspect', 'stop'): raise ValueError('Unsupported operation')
        workspace_id = request.get('workspace_id')
        if not isinstance(workspace_id, str) or not ID.fullmatch(workspace_id):
            raise ValueError('Invalid workspace ID')
        return getattr(self, op)(workspace_id)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', default='/etc/tieract-workspaces/config.json')
    args = parser.parse_args()
    if os.geteuid() != 0: raise PermissionError('Install and run the reviewed root-owned service')
    config_file = Path(args.config)
    info = config_file.stat()
    if info.st_uid != 0 or info.st_mode & 0o022 or config_file.is_symlink():
        raise PermissionError('Launcher configuration must be root-owned and not group/world writable')
    runtime = Runtime(json.loads(config_file.read_text()))
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.request.settimeout(120)
            raw = self.rfile.readline(4097)
            try:
                if len(raw) > 4096: raise ValueError('Request too large')
                response = {'ok': True, 'result': runtime.handle(json.loads(raw))}
            except StorageFullError as exc:
                response = {'ok': False, 'code': 'storage_full', 'detail': str(exc)}
            except CapacityError as exc:
                response = {'ok': False, 'code': 'capacity', 'detail': str(exc)}
            except Exception as exc:
                response = {'ok': False, 'code': 'runtime', 'detail': str(exc)}
            self.wfile.write(json.dumps(response, ensure_ascii=False).encode() + b'\n')
    path = Path('/run/tieract-workspaces/runtime.sock')
    path.parent.mkdir(mode=0o750, exist_ok=True)
    os.chown(path.parent, 0, runtime.config['gateway_gid'])
    path.unlink(missing_ok=True)
    admission = None
    if runtime.resource_policy:
        folder = path.parent/'admission'
        if folder.is_symlink(): raise PermissionError('Admission directory must not be a symlink')
        folder.mkdir(exist_ok=True, mode=0o755)
        os.chown(folder,0,0); os.chmod(folder,0o755)
        narrow = folder/'native.sock'; narrow.unlink(missing_ok=True)
        admission = AdmissionServer(str(narrow), runtime)
        admission.daemon_threads = True
        os.chown(narrow,0,65532); os.chmod(narrow,0o660)
        Thread(target=admission.serve_forever,name='native-admission',daemon=True).start()
    with ManagementServer(str(path), Handler) as server:
        os.chown(path, 0, runtime.config['gateway_gid']); os.chmod(path, 0o660)
        try: server.serve_forever()
        finally:
            if admission: admission.shutdown(); admission.server_close()


if __name__ == '__main__': main()
