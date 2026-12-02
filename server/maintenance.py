"""Cached, read-only host probes; authorization belongs to the workspace gateway."""
import asyncio
from collections import defaultdict
from copy import deepcopy
import csv
import io
import json
import os
from pathlib import Path
import shutil
import ssl
import stat
import subprocess
from threading import Lock
import time
from urllib.parse import urlsplit

import httpx

from .access_gateway import is_lan_origin

SERVICES = {
    'frontend': 'embodied-agent-studio-frontend.service',
    'backend': 'embodied-agent-studio.service',
    'gateway': 'embodied-agent-studio-lan-gateway.service',
    'workspaces': 'tieract-workspace-gateway.service',
}
SYSTEM_SERVICES = {
    'runtime': 'tieract-workspace-runtime.service',
    'libero_agent': 'tieract-libero-agent-worker.service',
    'lab_error_monitor': 'tieract-lab-error-monitor.service',
}
ALLOWED_PAGES = frozenset((
    'workspace', 'rsi', 'routing', 'comparison', 'logs', 'benchmarks',
    'skills', 'manual', 'lab', 'model-api', 'account', 'maintenance', 'login',
))
MAX_SUMMARY_BYTES = 256 * 1024
MAX_EVENTS_TAIL_BYTES = 128 * 1024
MAX_RECENT_LAB_ERRORS = 20


def _read_bounded_regular(path: Path, max_bytes: int, *, tail: bool = False):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        if tail:
            seeked = False
            if info.st_size > max_bytes:
                os.lseek(fd, info.st_size - max_bytes, os.SEEK_SET)
                seeked = True
            with os.fdopen(fd, 'rb', closefd=False) as stream:
                raw = stream.read(max_bytes + 1)
            if seeked:
                newline = raw.find(b'\n')
                raw = raw[newline + 1:] if newline != -1 else b''
            return raw.decode('utf-8', 'replace')
        if info.st_size > max_bytes:
            return None
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            raw = stream.read(max_bytes + 1)
        if len(raw) > max_bytes:
            return None
        return raw.decode('utf-8', 'replace')
    except OSError:
        return None
    finally:
        os.close(fd)


def read_lab_errors(log_dir: Path, *, max_events: int = MAX_RECENT_LAB_ERRORS):
    """Read bounded lab error summary + recent events; return None if absent."""
    summary_text = _read_bounded_regular(log_dir / 'lab-errors-summary.json', MAX_SUMMARY_BYTES)
    events_text = _read_bounded_regular(log_dir / 'lab-errors.jsonl', MAX_EVENTS_TAIL_BYTES, tail=True)
    if summary_text is None and events_text is None:
        return None
    summary = {}
    if summary_text is not None:
        try:
            parsed = json.loads(summary_text)
            if isinstance(parsed, dict):
                summary = parsed
        except ValueError:
            pass
    recent = []
    if events_text:
        for line in events_text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if not isinstance(item, dict):
                continue
            bounded = {}
            for key in ('recorded_at', 'workspace_id', 'job_id', 'task_id', 'task_name',
                        'task_key', 'status', 'phase', 'category', 'limit_reached', 'run_id',
                        'method_id', 'seed', 'error', 'analysis'):
                if key in item:
                    value = item[key]
                    if isinstance(value, str) and len(value) > 400:
                        value = value[:400]
                    bounded[key] = value
            recent.append(bounded)
        if len(recent) > max_events:
            recent = recent[-max_events:]
    if not summary and not recent:
        return None
    return {
        'generated_at': summary.get('generated_at'),
        'workspaces': summary.get('workspaces'),
        'jobs': summary.get('jobs'),
        'attempts': summary.get('attempts'),
        'new_events': summary.get('new_events'),
        'recorded_events': summary.get('recorded_events'),
        'by_category': summary.get('by_category') if isinstance(summary.get('by_category'), dict) else {},
        'by_status': summary.get('by_status') if isinstance(summary.get('by_status'), dict) else {},
        'recent': recent,
    }


class Presence:
    WINDOW = 90

    def __init__(self, clock=time.time):
        self.clock = clock
        self.tabs = {}
        self.connections = defaultdict(int)

    def touch(self, identity, tab, page):
        if not isinstance(tab, str) or not 8 <= len(tab) <= 64 or not all(c.isalnum() or c in '-_' for c in tab):
            raise ValueError('标签页编号无效。')
        if page not in ALLOWED_PAGES:
            raise ValueError('页面标识无效。')
        self._expire()
        own = [key for key in self.tabs if key[0] == identity.workspace_id]
        if len(own) >= 24 and (identity.workspace_id, tab) not in self.tabs:
            del self.tabs[min(own, key=lambda key: self.tabs[key]['at'])]
        self.tabs[(identity.workspace_id, tab)] = {'at': self.clock(), 'page': page, 'role': identity.role}

    def _expire(self):
        now = self.clock()
        self.tabs = {key: value for key, value in self.tabs.items() if now-value['at'] < self.WINDOW}

    def snapshot(self):
        self._expire()
        guests = {key[0] for key, value in self.tabs.items() if value['role'] == 'guest'}
        admins = {key[0] for key, value in self.tabs.items() if value['role'] == 'maintenance'}
        return {'window_s': self.WINDOW, 'visitors': len(guests), 'maintenance_identities': len(admins),
                'tabs': len(self.tabs), 'connections': sum(self.connections.values()),
                'connection_definition': '当前代理中的HTTP请求与流连接',
                'workspaces': [{'id': wid, 'tabs': sum(key[0] == wid for key in self.tabs),
                                'connections': self.connections.get(wid, 0),
                                'pages': sorted({v['page'] for k,v in self.tabs.items() if k[0] == wid})}
                               for wid in sorted(guests | admins)]}


class Monitor:
    def __init__(self, root, public_origin, *, lab_error_log_dir=None, caddy_ca_path=None):
        self.root = Path(root)
        self.public_origin = public_origin
        self.lab_error_log_dir = Path(
            lab_error_log_dir or os.environ.get('TIERACT_LAB_ERROR_LOG_DIR', '/opt/tieract-models/logs')
        )
        self.caddy_ca_path = Path(
            caddy_ca_path or os.environ.get(
                'TIERACT_CADDY_LOCAL_CA',
                str(Path.home() / '.local/share/caddy/pki/authorities/local/root.crt'),
            )
        )
        self._snapshot = {'sampled_at': None, 'status': 'sampling'}
        self._cpu = None
        self._task = None
        self._lock = Lock()

    @staticmethod
    def _parse_number(value):
        try:
            return float(value.strip())
        except (ValueError, AttributeError):
            return None

    def _sample_gpu(self, host_total_bytes=None):
        try:
            gpu = subprocess.run(
                ['nvidia-smi', '--query-gpu=index,name,utilization.gpu,memory.total,memory.used,temperature.gpu',
                 '--format=csv,noheader,nounits'],
                capture_output=True, text=True, timeout=2,
            )
            if gpu.returncode:
                raise RuntimeError(gpu.stderr.strip()[:240] or 'nvidia-smi failed')
            devices = [
                {'index': row[0].strip(), 'name': row[1].strip(), 'percent': self._parse_number(row[2]),
                 'total_mib': self._parse_number(row[3]), 'used_mib': self._parse_number(row[4]),
                 'temperature_c': self._parse_number(row[5])}
                for row in csv.reader(io.StringIO(gpu.stdout)) if len(row) == 6
            ]
            result = {'status': 'available', 'devices': devices}
            if devices and any(device['used_mib'] is None for device in devices):
                compute_apps = self._sample_gpu_compute_apps()
                if compute_apps is not None:
                    result['compute_apps'] = compute_apps
                    if len(devices) == 1 and devices[0]['used_mib'] is None:
                        used_values = [app['used_mib'] for app in compute_apps if app['used_mib'] is not None]
                        devices[0]['used_mib'] = round(sum(used_values), 1)
                        devices[0]['memory_source'] = 'compute_apps'
                        if devices[0]['total_mib'] is None and host_total_bytes:
                            devices[0]['total_mib'] = round(host_total_bytes / (1024 * 1024), 1)
                            devices[0]['unified_memory'] = True
            return result
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            return {'status': 'unknown', 'error': str(exc)[:240], 'devices': []}

    def _sample_gpu_compute_apps(self):
        try:
            proc = subprocess.run(
                ['nvidia-smi', '--query-compute-apps=pid,process_name,used_gpu_memory',
                 '--format=csv,noheader,nounits'],
                capture_output=True, text=True, timeout=2,
            )
            if proc.returncode:
                return None
            apps = []
            for row in csv.reader(io.StringIO(proc.stdout)):
                if len(row) != 3:
                    continue
                try:
                    pid = int(row[0].strip())
                except ValueError:
                    continue
                apps.append({
                    'pid': pid,
                    'process_name': row[1].strip()[:200],
                    'used_mib': self._parse_number(row[2]),
                })
                if len(apps) >= 64:
                    break
            return apps
        except (OSError, subprocess.TimeoutExpired):
            return None

    def system(self):
        result = {'sampled_at': time.time()}
        ticks = [int(value) for value in Path('/proc/stat').read_text().splitlines()[0].split()[1:]]
        total, idle = sum(ticks[:8]), ticks[3]+ticks[4]
        previous, self._cpu = self._cpu, (total, idle)
        cpu = 100*(1-(idle-previous[1])/(total-previous[0])) if previous and total>previous[0] else None
        result['cpu'] = {'percent': round(max(0, min(100, cpu)), 1) if cpu is not None else None,
                         'cores': os.cpu_count(), 'load_1m': os.getloadavg()[0]}
        memory = {line.split(':')[0]: int(line.split()[1])*1024 for line in Path('/proc/meminfo').read_text().splitlines() if line.startswith(('MemTotal:', 'MemAvailable:'))}
        result['memory'] = {'total_bytes': memory['MemTotal'], 'available_bytes': memory['MemAvailable'],
                            'used_bytes': memory['MemTotal']-memory['MemAvailable']}
        disk = shutil.disk_usage(self.root)
        result['disk'] = {'total_bytes': disk.total, 'used_bytes': disk.used, 'free_bytes': disk.free}
        result['gpu'] = self._sample_gpu(memory.get('MemTotal'))
        services = {}
        try:
            raw = subprocess.run(['systemctl','--user','show', *SERVICES.values(), '-p','Id','-p','MainPID','-p','ActiveState'],
                                 capture_output=True,text=True,timeout=2)
            if raw.returncode: raise RuntimeError('user service manager unavailable')
            by_name = {}
            for block in raw.stdout.strip().split('\n\n'):
                fields = dict(line.split('=',1) for line in block.splitlines() if '=' in line)
                by_name[fields.get('Id')] = fields
            for name, unit in SERVICES.items():
                row=by_name.get(unit,{})
                services[name]={'state':row.get('ActiveState','unknown'),'pid':int(row.get('MainPID','0')) or None,
                                'unit':unit,'scope':'user'}
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            services={name:{'state':'unknown','pid':None,'unit':unit,'scope':'user'} for name,unit in SERVICES.items()}
        system_units = list(SYSTEM_SERVICES.items())
        try:
            active_proc = subprocess.run(['systemctl', 'is-active', *(unit for _, unit in system_units)],
                                         capture_output=True, text=True, timeout=2)
            states = [line.strip() for line in active_proc.stdout.splitlines()]
        except (OSError, subprocess.TimeoutExpired):
            states = []
        sys_pids = {}
        try:
            pid_proc = subprocess.run(['systemctl', 'show', *(unit for _, unit in system_units), '-p', 'Id', '-p', 'MainPID'],
                                      capture_output=True, text=True, timeout=2)
            if pid_proc.returncode == 0:
                for block in pid_proc.stdout.strip().split('\n\n'):
                    fields = dict(line.split('=', 1) for line in block.splitlines() if '=' in line)
                    if fields.get('Id'):
                        sys_pids[fields['Id']] = int(fields.get('MainPID', '0')) or None
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        for index, (name, unit) in enumerate(system_units):
            state = states[index] if index < len(states) and states[index] else 'unknown'
            services[name] = {'state': state, 'pid': sys_pids.get(unit), 'unit': unit,
                              'scope': 'system', 'http_ok': state == 'active'}
        result['services'] = services
        result['lab_errors'] = read_lab_errors(self.lab_error_log_dir)
        return result

    async def _probe_gateway(self, entry):
        if not self.public_origin:
            return
        parsed = urlsplit(self.public_origin)
        if parsed.scheme == 'https' and is_lan_origin(self.public_origin):
            if self.caddy_ca_path.is_file():
                try:
                    ssl_context = ssl.create_default_context(cafile=str(self.caddy_ca_path))
                    async with httpx.AsyncClient(timeout=3, trust_env=False, follow_redirects=False, verify=ssl_context) as lan_client:
                        start = time.monotonic()
                        response = await lan_client.get(self.public_origin + '/TierAct')
                        entry.update(http_status=response.status_code,
                                     latency_ms=round((time.monotonic() - start) * 1000, 1),
                                     http_ok=response.status_code in (200, 303))
                    return
                except (httpx.HTTPError, OSError, ssl.SSLError) as exc:
                    entry.update(http_ok=False, latency_ms=None, error=type(exc).__name__)
                    return
            # Without Caddy's local root CA, verify the LAN listener via TCP
            # instead of repeatedly failing self-signed TLS validation.
            host = parsed.hostname
            port = parsed.port or 443
            if host:
                start = time.monotonic()
                writer = None
                try:
                    _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 3)
                    entry.update(latency_ms=round((time.monotonic() - start) * 1000, 1), http_ok=True)
                except (OSError, asyncio.TimeoutError) as exc:
                    entry.update(http_ok=False, latency_ms=None, error=type(exc).__name__)
                finally:
                    if writer is not None:
                        writer.close()
                        try:
                            await writer.wait_closed()
                        except OSError:
                            pass
                return
        async with httpx.AsyncClient(timeout=3, trust_env=False, follow_redirects=False) as client:
            start = time.monotonic()
            try:
                response = await client.get(self.public_origin + '/TierAct')
                entry.update(http_status=response.status_code,
                             latency_ms=round((time.monotonic() - start) * 1000, 1),
                             http_ok=response.status_code in (200, 303))
            except httpx.HTTPError as exc:
                entry.update(http_ok=False, latency_ms=None, error=type(exc).__name__)

    async def sample(self):
        try:
            result = await asyncio.to_thread(self.system)
            async with httpx.AsyncClient(timeout=3, trust_env=False, follow_redirects=False) as client:
                for name, url in [('frontend','http://127.0.0.1:8080/'), ('backend','http://127.0.0.1:8000/api/state'),
                                  ('workspaces','http://127.0.0.1:8083/login')]:
                    start = time.monotonic()
                    try:
                        response = await client.get(url)
                        result['services'][name].update(http_status=response.status_code,
                            latency_ms=round((time.monotonic()-start)*1000,1), http_ok=response.status_code in (200,303))
                    except httpx.HTTPError as exc:
                        result['services'][name].update(http_ok=False, latency_ms=None, error=type(exc).__name__)
            await self._probe_gateway(result['services']['gateway'])
            result['status'] = 'available'
        except Exception as exc:
            result = {'status':'unknown', 'sampled_at':time.time(), 'error':str(exc)[:240]}
        with self._lock: self._snapshot = result

    async def _loop(self):
        while True:
            await self.sample()
            await asyncio.sleep(10)

    def start(self): self._task = asyncio.create_task(self._loop())

    async def close(self):
        if self._task:
            self._task.cancel()
            try: await self._task
            except asyncio.CancelledError: pass

    def snapshot(self):
        with self._lock: value=deepcopy(self._snapshot)
        value['age_s']=max(0,time.time()-value['sampled_at']) if value.get('sampled_at') else None
        return value
