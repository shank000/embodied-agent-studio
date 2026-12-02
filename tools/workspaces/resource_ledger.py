"""Trusted admission ledger. Inputs are kernel process identities, never browser IDs.

Docker/cgroup inspection and fixed limit updates are supplied by Runtime. This
does not claim a hard per-guest CUDA quota on GB10 unified memory.
"""
import json
import os
from pathlib import Path
import time

HEAVY_ENGINES = frozenset(('omnigibson', 'robodojo', 'isaacsim', 'isaac'))
GIB = 1024 ** 3


class ResourcePolicyError(RuntimeError): pass


def resident_credit(row):
    """Only verified anonymous pages qualify; current includes reclaimable cache.

    stat counters overlap: kernel includes slab, file includes shmem, and LRU
    counters use another classification. Never add their subcounters here.
    A missing or incoherent sample gets zero credit, not a guessed RSS value.
    """
    used, limit, stats = row.get('used'), row.get('limit'), row.get('stat')
    if (type(used) is not int or type(limit) is not int or not 0 <= used <= limit
            or not isinstance(stats, dict)
            or not {'anon', 'file', 'kernel'}.issubset(stats)
            or any(type(v) is not int or v < 0 for v in stats.values())):
        return 0
    if stats['anon'] + stats['file'] + stats['kernel'] > used:
        return 0
    return stats['anon']


def unused_commitment(containers, *, total=None, available=None):
    limits, credit = 0, 0
    for row in containers:
        limit = row.get('limit')
        if type(limit) is not int or limit <= 0:
            raise ResourcePolicyError('运行实例没有可核实的内存上限，暂不接纳新资源。')
        limits += limit
        credit += resident_credit(row)
    if total is not None and available is not None:
        # /proc and cgroup reads are not atomic. Credit cannot exceed even the
        # host's total non-available memory; this also bounds stale anon stats.
        credit = min(credit, max(0, total - available))
    return limits - credit


def require_budget(containers, available, increase, reserve, *, total, minimum=0):
    if (type(total) is not int or total <= 0 or type(available) is not int
            or not 0 <= available <= total):
        raise ResourcePolicyError('无法核实主机总量与可用内存，暂不接纳新资源。')
    if any(type(v) is not int or v < 0 for v in (increase, reserve, minimum)):
        raise ResourcePolicyError('内存承诺增量、保留量或最低用量无效。')
    limits = 0
    for row in containers:
        limit = row.get('limit')
        if type(limit) is not int or limit <= 0:
            raise ResourcePolicyError('运行实例没有可核实的内存上限，暂不接纳新资源。')
        if 'used' in row:
            used = row['used']
            if type(used) is not int or not 0 <= used <= limit:
                raise ResourcePolicyError('运行实例内存占用无法核实，暂不接纳新资源。')
        limits += limit
    # A cgroup hard limit is an upper bound, not memory already consumed. Use
    # it only as an envelope check so idle workspace headroom cannot occupy the
    # host forever. The physical admission decision below uses MemAvailable and
    # still reserves at least one heavy working set even when a previously
    # raised cgroup needs no further limit increase.
    if limits + increase > total:
        raise ResourcePolicyError('内存承诺超过主机总量，等待资源；保留主机余量。')
    required = max(increase, minimum)
    if available < required + reserve:
        raise ResourcePolicyError('内存承诺预算不足，等待资源；保留主机余量。')


def process_key(row):
    return f"{row['pid']}:{row['start']}"


def process_subtree(pid, processes):
    children = {pid}
    while True:
        extra = {p['pid'] for p in processes.values()
                 if p['ppid'] in children and not p.get('auxiliary')}
        if extra.issubset(children): break
        children |= extra
    return sorted(process_key(processes[p]) for p in children if p in processes)


class NativeLedger:
    def __init__(self, path, *, maximum=2, heavy_bytes=48*GIB, base_bytes=4*GIB, heavy_cpus=8,
                 base_cpus=4, reserve_bytes=16*GIB, max_waiting=32, max_waiting_per_workspace=None,
                 clock=time.time):
        self.path = Path(path)
        self.maximum, self.heavy_bytes, self.heavy_cpus, self.reserve_bytes = maximum, heavy_bytes, heavy_cpus, reserve_bytes
        self.base_bytes, self.base_cpus = base_bytes, base_cpus
        self.max_waiting = max_waiting
        self.max_waiting_per_workspace = max_waiting_per_workspace
        self.clock = clock
        self.entries = {}
        if self.path.exists():
            if self.path.is_symlink(): raise ResourcePolicyError('Resource ledger cannot be a symlink')
            value = json.loads(self.path.read_text(encoding='utf-8'))
            if value.get('schema') != 1 or not isinstance(value.get('entries'), dict):
                raise ResourcePolicyError('资源登记文件损坏；保留原文件，不能清空运行额度。')
            self.entries = value['entries']

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        pending = self.path.with_suffix('.pending')
        fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump({'schema':1, 'entries':self.entries}, stream, ensure_ascii=False)
            stream.flush(); os.fsync(stream.fileno())
        os.replace(pending, self.path)

    @staticmethod
    def _is_quiescent_for_downsize(app, target_bytes):
        if not app.get('container_id'):
            return False
        procs = app.get('processes')
        if procs is None:
            return False
        if any(p.get('engine') in HEAVY_ENGINES for p in procs.values() if not p.get('auxiliary')):
            return False
        limit = app.get('limit')
        used = app.get('used')
        if type(limit) is not int or limit <= target_bytes:
            return False
        ceiling = int(target_bytes * 0.75)
        if type(used) is not int or not 0 <= used <= ceiling:
            return False
        stats = app.get('stat')
        if isinstance(stats, dict) and {'anon', 'file', 'kernel'}.issubset(stats):
            if any(type(v) is not int or v < 0 for v in stats.values()):
                return False
            if stats['anon'] + stats['kernel'] > ceiling:
                return False
        return True

    def reclaim_idle_limits(self, apps, containers=None, *, set_limit=None, set_cpu_limit=None,
                            exclude_workspace=None, released_workspaces=None):
        """Safely downsize released CPU quotas and verified-quiescent idle memory limits."""
        if set_limit is None and set_cpu_limit is None:
            return
        for wid, app in apps.items():
            if wid == exclude_workspace or not app.get('container_id') or app.get('processes') is None:
                continue
            ws_grants = sum(e['workspace'] == wid and e['status'] == 'granted' for e in self.entries.values())
            ws_waiting = sum(e['workspace'] == wid and e['status'] == 'waiting' for e in self.entries.values())
            if set_cpu_limit is not None:
                target_cpus = self.heavy_cpus * ws_grants if ws_grants > 0 else self.base_cpus
                current_cpus = app.get('cpus')
                should_downsize_cpu = (
                    (type(current_cpus) is int and current_cpus > target_cpus)
                    or (released_workspaces and wid in released_workspaces
                        and (current_cpus is None or current_cpus > target_cpus))
                )
                if should_downsize_cpu:
                    try:
                        set_cpu_limit(wid, target_cpus)
                        app['cpus'] = target_cpus
                    except ResourcePolicyError:
                        pass
            if set_limit is not None and ws_grants == 0 and ws_waiting == 0:
                if self._is_quiescent_for_downsize(app, self.base_bytes):
                    try:
                        set_limit(wid, self.base_bytes)
                        app['limit'] = self.base_bytes
                        if containers is not None:
                            for row in containers:
                                if row is not app and row.get('workspace') == wid and row.get('kind', 'ws') == 'ws':
                                    row['limit'] = self.base_bytes
                    except ResourcePolicyError:
                        pass

    def reconcile(self, apps, *, set_limit=None, set_cpu_limit=None, containers=None, exclude_workspace=None):
        """Hold reservations until actual roots AND surviving children have exited."""
        changed = False
        released_workspaces = set()
        for wid, app in apps.items():
            procs = app['processes']
            if procs is None:
                continue  # Unknown process accounting never releases a reservation.
            keys = {process_key(p):p for p in procs.values()}
            tracked = {key for key, proc in keys.items() if not proc.get('auxiliary')}
            for key, entry in list(self.entries.items()):
                if entry['workspace'] != wid: continue
                if entry.get('container_id') != app.get('container_id'):
                    if entry.get('status') == 'granted':
                        released_workspaces.add(wid)
                    del self.entries[key]; changed = True
                    continue
                if entry['status'] == 'waiting' and key not in keys:
                    # No worker was authorized for this dead requester. A child
                    # cannot inherit a waiting request (or block FIFO forever).
                    del self.entries[key]; changed = True
                    continue
                # A separately registered candidate owns its own subtree. Do
                # not keep its former parent reservation alive by double
                # counting that same candidate after the parent exits.
                foreign = {k for k,e in self.entries.items() if k!=key and e['workspace']==wid and k in keys}
                # A newly discovered heavy root (including a reused PID) owns
                # a separate slot even before adoption at the end of this scan.
                foreign |= {k for k,p in keys.items() if k!=key and p.get('engine') in HEAVY_ENGINES}
                growing = True
                while growing:
                    parents = {keys[k]['pid'] for k in foreign}
                    extra = {k for k,p in keys.items() if p['ppid'] in parents and k!=key and k in tracked}
                    growing = not extra.issubset(foreign)
                    foreign |= extra
                live = set(entry['members']).intersection(tracked)-foreign
                growing = True
                while growing:
                    parents = {keys[k]['pid'] for k in live}
                    extra = {k for k,p in keys.items() if p['ppid'] in parents and k not in foreign and k in tracked}
                    growing = not extra.issubset(live)
                    live |= extra
                if key not in keys and entry['status'] == 'granted':
                    # A detached child might have outlived its parent between
                    # samples. Conservatively retain unknown newcomers; never
                    # release based only on EOF, a TTL, or an HTTP response.
                    accounted = {m for e in self.entries.values() if e['workspace']==wid for m in e['members']}
                    live |= set(keys) - set(entry['baseline']) - accounted - foreign
                    live = {member for member in live if member in tracked}
                if not live:
                    if entry.get('status') == 'granted':
                        released_workspaces.add(wid)
                    del self.entries[key]; changed = True
                elif sorted(live) != entry['members']:
                    entry['members'] = sorted(live); changed = True
            # Adopt running native workers after restart / staged deployment.
            accounted = {m for e in self.entries.values() if e['workspace']==wid for m in e['members']}
            for key, proc in keys.items():
                if key in tracked and proc.get('engine') in HEAVY_ENGINES and key not in accounted:
                    self.entries[key] = {'workspace':wid, 'engine':proc['engine'], 'kind':'native',
                        'status':'granted', 'created':self.clock(), 'members':process_subtree(proc['pid'],procs),
                        'baseline':sorted(keys), 'adopted':True, 'container_id':app.get('container_id')}
                    changed = True
        # Missing apps are removed only when inventory confirms the container
        # exited. Runtime includes stopped apps with an empty process map.
        if changed: self.save()
        if set_limit is not None or set_cpu_limit is not None:
            self.reclaim_idle_limits(
                apps, containers, set_limit=set_limit, set_cpu_limit=set_cpu_limit,
                exclude_workspace=exclude_workspace, released_workspaces=released_workspaces,
            )

    def _ancestor_code(self, pid, wid, processes):
        visited = set()
        while pid in processes and pid not in visited:
            visited.add(pid)
            proc = processes[pid]
            entry = self.entries.get(process_key(proc))
            if entry and entry['workspace']==wid and entry['kind']=='code' and entry['status']=='granted':
                return entry
            pid = proc['ppid']
        return None

    def acquire(self, peer_pid, request, apps, containers, available, set_limit, *,
                total, peer_start=None, set_cpu_limit=None):
        if not isinstance(request, dict) or set(request) != {'kind', 'engine'}:
            raise ValueError('Only kind and engine are accepted; identity comes from SO_PEERCRED')
        kind, engine = request['kind'], request['engine']
        if kind not in ('native', 'code') or (engine not in HEAVY_ENGINES if kind=='native' else engine!='code'):
            raise ValueError('Unknown resource class')
        requester_wids = [w for w, a in apps.items() if a['processes'] is not None and peer_pid in a['processes']]
        exclude_wid = requester_wids[0] if len(requester_wids) == 1 else None
        self.reconcile(apps, set_limit=set_limit, set_cpu_limit=set_cpu_limit,
                       containers=containers, exclude_workspace=exclude_wid)
        match = [(wid, app, app['processes'][peer_pid]) for wid,app in apps.items()
                 if app['processes'] is not None and peer_pid in app['processes']]
        if len(match) != 1: raise PermissionError('Caller is not in exactly one owned application cgroup')
        wid, app, proc = match[0]; key = process_key(proc)
        if peer_start is not None and proc['start'] != peer_start:
            raise PermissionError('Caller process identity changed before admission')
        if kind == 'code':
            ancestor = self._ancestor_code(proc['ppid'], wid, app['processes'])
            if ancestor:
                if key not in ancestor['members']:
                    ancestor['members'] = sorted(set(ancestor['members']) | set(process_subtree(peer_pid,app['processes'])))
                    self.save()
                return {'status':'granted', 'inherited':True, 'resource':'heavy', 'gpu_accounting':'unverified'}
        entry = self.entries.get(key)
        if entry and (entry['engine'] != engine or entry['kind'] != kind):
            raise ValueError('A process cannot change its resource class')
        if entry is None:
            waiting_entries = [e for e in self.entries.values() if e['status']=='waiting']
            if len(waiting_entries) >= self.max_waiting:
                return {'status':'waiting', 'resource':'heavy', 'code':'queue_full',
                        'reason':'资源申请队列已满，等待下一次调度。', 'gpu_accounting':'unverified'}
            per_ws_cap = self.max_waiting_per_workspace
            if per_ws_cap is None and len(apps) > 1:
                per_ws_cap = max(4, self.max_waiting // 4)
            if per_ws_cap is not None and sum(e['workspace'] == wid for e in waiting_entries) >= per_ws_cap:
                return {'status':'waiting', 'resource':'heavy', 'code':'workspace_queue_full',
                        'reason':'当前工作区等待中的资源申请已达上限，请等待现有请求完成。', 'gpu_accounting':'unverified'}
            entry = self.entries[key] = {'workspace':wid, 'engine':engine, 'kind':kind,
                'status':'waiting', 'created':self.clock(), 'members':process_subtree(peer_pid,app['processes']),
                'baseline':sorted(process_key(p) for p in app['processes'].values() if not p.get('auxiliary')), 'adopted':False,
                'container_id':app.get('container_id')}
            self.save()
        if entry['status'] == 'granted':
            return {'status':'granted', 'resource':'heavy', 'gpu_accounting':'unverified'}
        waiting = sorted(((k,e) for k,e in self.entries.items() if e['status']=='waiting'), key=lambda r:r[1]['created'])
        position = next(i+1 for i,(k,_) in enumerate(waiting) if k==key)
        granted = [e for e in self.entries.values() if e['status']=='granted']
        reason = None
        if position != 1: reason = '等待前序重型资源申请。'
        elif len(granted) >= self.maximum: reason = '重型原生进程额度已满（含旧实例、候选与代码执行）。'
        elif any(a['processes'] is None for a in apps.values()): reason = '进程占用暂无法核实，保留现有额度。'
        else:
            ws_granted_count = sum(e['workspace']==wid for e in granted)
            desired = self.heavy_bytes * (1 + ws_granted_count)
            increase = max(0, desired - app['limit'])
            try:
                require_budget(containers, available, increase, self.reserve_bytes,
                               total=total, minimum=self.heavy_bytes)
            except ResourcePolicyError as exc: reason = str(exc)
            if reason is None:
                host_cpus = os.cpu_count() or 0
                desired_cpus = self.heavy_cpus * (1 + ws_granted_count)
                if host_cpus > 0:
                    desired_cpus = min(desired_cpus, float(host_cpus))
                rollback_cpus = self.heavy_cpus * ws_granted_count if ws_granted_count > 0 else self.base_cpus
                if host_cpus > 0:
                    rollback_cpus = min(rollback_cpus, float(host_cpus))
                cpu_updated = False
                try:
                    if set_cpu_limit is not None:
                        set_cpu_limit(wid, desired_cpus)
                        cpu_updated = True
                    if increase:
                        set_limit(wid, desired)
                except (ResourcePolicyError, RuntimeError) as exc:
                    reason = str(exc)
                    if cpu_updated and set_cpu_limit is not None:
                        try:
                            set_cpu_limit(wid, rollback_cpus)
                        except Exception:
                            pass
            if reason is None:
                # Persist before telling the child to import/execute its SDK.
                entry['status'] = 'granted'; self.save()
                return {'status':'granted', 'resource':'heavy', 'memory_limit_bytes':max(desired, app['limit']),
                        'cpu_limit':desired_cpus, 'gpu_accounting':'unverified'}
        return {'status':'waiting', 'resource':'heavy', 'position':position, 'reason':reason,
                'started_at':entry['created'], 'elapsed_s':max(0,self.clock()-entry['created']),
                'engine':engine, 'gpu_accounting':'unverified'}

    def snapshot(self):
        return {'maximum':self.maximum, 'granted':sum(e['status']=='granted' for e in self.entries.values()),
                'waiting':sum(e['status']=='waiting' for e in self.entries.values()),
                'heavy_cpus':self.heavy_cpus,
                'gpu_accounting':'unverified', 'scope':'registered native and controlled code processes'}
