"""Gateway-side client for the root-owned, fixed-policy container launcher."""
import asyncio
from collections import OrderedDict
import json
import re
import time

import httpx

from .loading import LoadingState


class RuntimeUnavailable(RuntimeError): pass
class RuntimeCapacity(RuntimeUnavailable): pass
class RuntimeStorageFull(RuntimeCapacity): pass


class RuntimeClient:
    def __init__(self, path='/run/tieract-workspaces/runtime.sock'):
        self.path = path

    async def call(self, op, workspace_id=None):
        payload = {'op': op}
        if workspace_id is not None: payload['workspace_id'] = workspace_id
        writer = None
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_unix_connection(self.path), 3)
            writer.write(json.dumps(payload).encode()+b'\n'); await writer.drain()
            raw = await asyncio.wait_for(reader.readline(), 120)
            data = json.loads(raw)
            if not data.get('ok'):
                code = data.get('code')
                if code == 'storage_full':
                    raise RuntimeStorageFull(data.get('detail', '工作区存储容量已满，已有记录保留。'))
                kind = RuntimeCapacity if code == 'capacity' else RuntimeUnavailable
                raise kind(data.get('detail', '工作区启动器返回错误。'))
            return data['result']
        except (OSError, ValueError, asyncio.TimeoutError) as exc:
            raise RuntimeUnavailable('隔离运行服务暂不可用：'+type(exc).__name__) from exc
        finally:
            if writer:
                writer.close(); await writer.wait_closed()


class WorkspaceManager:
    STARTING_STATES = frozenset(('created', 'restarting'))
    STOPPED_MESSAGE = '实例已停止，需显式重试。'

    def __init__(self, runtime=None, *, idle_s=1800, evict_s=None, clock=time.time, eligible=None):
        self.runtime = runtime or RuntimeClient()
        self.clock = clock
        self.idle_s = idle_s
        self.evict_s = max(idle_s * 2, 3600) if evict_s is None else evict_s
        self.eligible = eligible or (lambda workspace_id:True)
        self.entries = OrderedDict()
        self.queue = []
        self._endpoint_checks = {}
        self._lifecycle_locks = {}
        self.client = httpx.AsyncClient(trust_env=False, timeout=5)
        self.housekeeping = None
        self.runtime_status = {'available': False, 'error': '尚未探测'}

    def entry(self, workspace_id):
        if not re.fullmatch('[0-9a-f]{32}', workspace_id): raise ValueError('Invalid workspace identity')
        if workspace_id not in self.entries:
            self.entries[workspace_id] = {'id':workspace_id, 'url':None, 'task':None,
                'last_active':self.clock(), 'activity_version':0, 'status':'not_started', 'error':None,
                'queued_at':None, 'loading':LoadingState(clock=self.clock), 'last_state':None,
                'reconnect_existing':False}
        return self.entries[workspace_id]

    def touch(self, workspace_id):
        entry = self.entry(workspace_id)
        entry['last_active'] = self.clock()
        entry['activity_version'] += 1

    def start(self, workspace_id):
        entry = self.entry(workspace_id)
        self.touch(workspace_id)
        if not entry['url'] and (not entry['task'] or entry['task'].done()) and entry['status'] not in ('failed','stopping'):
            entry['reconnect_existing'] = False
            entry['queued_at'] = self.clock()
            entry['status'] = 'queued'
            if workspace_id not in self.queue: self.queue.append(workspace_id)
            entry['task'] = asyncio.create_task(self._boot(entry))
        return entry

    def retry(self, workspace_id):
        entry = self.entry(workspace_id)
        if entry['status'] == 'failed': entry['status'] = 'not_started'
        return self.start(workspace_id)

    @staticmethod
    def url(result):
        value = result.get('backend_url')
        if not isinstance(value, str) or not re.fullmatch(r'http://127\.0\.0\.1:[0-9]{1,5}', value):
            raise RuntimeUnavailable('隔离运行服务没有返回有效的私有端口。')
        if not 1 <= int(value.rsplit(':',1)[1]) <= 65535: raise RuntimeUnavailable('私有端口无效。')
        return value

    def _lifecycle_lock(self, workspace_id):
        return self._lifecycle_locks.setdefault(workspace_id, asyncio.Lock())

    async def _settle_starting(self, workspace_id, current):
        # docker run and a Docker inspect can race: a just-created container may
        # momentarily report "created" before the process reaches "running".
        # Wait only for that documented transitional state; terminal exits fail closed.
        for _ in range(40):
            if current.get('running') or current.get('status') not in self.STARTING_STATES:
                return current
            await asyncio.sleep(.25)
            current = await self.runtime.call('inspect', workspace_id)
        return current

    @classmethod
    def owned_url(cls, workspace_id, result):
        # Only the fixed root launcher establishes ownership, not an HTTP 200.
        if result.get('id') != workspace_id:
            raise RuntimeUnavailable('隔离启动器返回的工作区归属不匹配；未转发请求。')
        if not result.get('running'):
            raise RuntimeUnavailable(cls.STOPPED_MESSAGE)
        return cls.url(result)

    async def reconnect(self, workspace_id):
        """Let an authenticated read reattach to a backend an operator already started."""
        entry = self.entry(workspace_id)
        if entry['status'] == 'failed' and entry['reconnect_existing']:
            try:
                await self.endpoint(workspace_id, allow_reconnect=True)
            except RuntimeUnavailable:
                # Report the same authoritative status through the ordinary response.
                pass

    async def _is_eligible(self, workspace_id):
        return await asyncio.to_thread(self.eligible, workspace_id)

    async def _confirmed_ready_state(self, workspace_id, url):
        if not await self._is_eligible(workspace_id):
            raise RuntimeUnavailable('工作区访问已失效。')
        try:
            response = await self.client.get(url+'/api/state')
            response.raise_for_status()
            state = response.json()
        except (httpx.HTTPError, ValueError):
            raise RuntimeUnavailable('工作区正在重新连接，等待后端就绪。') from None
        if (not isinstance(state, dict) or state.get('ready') is not True
                or state.get('backend_switching')):
            raise RuntimeUnavailable('工作区正在重新连接，等待后端就绪。')
        latest = await self.runtime.call('inspect', workspace_id)
        if self.owned_url(workspace_id, latest) != url:
            raise RuntimeUnavailable('工作区连接已更新，等待新的状态确认。')
        if not await self._is_eligible(workspace_id):
            raise RuntimeUnavailable('工作区访问已失效。')
        return state

    async def endpoint(self, workspace_id, *, allow_reconnect=False):
        entry = self.entry(workspace_id)
        if entry['status'] != 'ready' and not (
                allow_reconnect and entry['status'] == 'failed' and entry['reconnect_existing']):
            raise RuntimeUnavailable('工作区尚未就绪或正在休眠；本次请求未执行。')
        task = self._endpoint_checks.get(workspace_id)
        # Coalesce only an inspection already in flight. A completed result is
        # never a TTL cache: host ports can be reassigned to another workspace.
        if task is None or task.done():
            task = asyncio.create_task(self._refresh_endpoint(entry, allow_reconnect=allow_reconnect))
            self._endpoint_checks[workspace_id] = task
            def finished(done):
                if self._endpoint_checks.get(workspace_id) is done:
                    self._endpoint_checks.pop(workspace_id, None)
                if not done.cancelled(): done.exception()
            task.add_done_callback(finished)
        # A disconnected browser must not cancel another request's inspection.
        return await asyncio.shield(task)

    async def _refresh_endpoint(self, entry, *, allow_reconnect):
        async with self._lifecycle_lock(entry['id']):
            return await self._refresh_endpoint_locked(entry, allow_reconnect=allow_reconnect)

    async def _refresh_endpoint_locked(self, entry, *, allow_reconnect=False):
        reconnecting = allow_reconnect and entry['status'] == 'failed' and entry['reconnect_existing']
        if not reconnecting and (entry['status'] != 'ready' or not entry['url']):
            raise RuntimeUnavailable('工作区尚未就绪或正在休眠；本次请求未执行。')
        wid = entry['id']
        try:
            if reconnecting and not await self._is_eligible(wid):
                raise RuntimeUnavailable('工作区访问已失效。')
            current = await self.runtime.call('inspect', wid)
            repaired_proxy = False
            if (not reconnecting and current.get('id') == wid
                    and current.get('app_running') is True
                    and current.get('proxy_running') is False):
                # Existing stateless proxy repair is separate from read-only recovery.
                current = await self.runtime.call('create', wid)
                repaired_proxy = current.get('backend_created') is False
            if not reconnecting and current.get('id') == wid and current.get('running') is False:
                # Only this transition from ready authorizes later read-only recovery.
                # A failed startup or uncertain pause still requires explicit retry.
                entry.update(url=None, status='failed', last_state=None, reconnect_existing=True)
                entry['loading'].begin('workspace')
                entry['loading'].finish(self.STOPPED_MESSAGE)
            url = self.owned_url(wid, current)
            if reconnecting or (url != entry['url'] and not repaired_proxy):
                entry['last_state'] = await self._confirmed_ready_state(wid, url)
            elif url != entry['url']:
                entry['last_state'] = None
        except RuntimeUnavailable as exc:
            # Never return an old endpoint after failed ownership or readiness checks.
            entry['error'] = str(exc)
            raise
        if reconnecting:
            entry['loading'].begin('workspace')
            entry['loading'].finish()
        entry.update(url=url, status='ready', error=None, reconnect_existing=False)
        return url

    async def _boot(self, entry):
        async with self._lifecycle_lock(entry['id']):
            await self._boot_locked(entry)

    async def _boot_locked(self, entry):
        wid = entry['id']
        created_here = False
        try:
            # First adopt an already running, owned container after gateway restart.
            current = await self.runtime.call('inspect', wid)
            if current.get('status') in self.STARTING_STATES:
                current = await self._settle_starting(wid, current)
            while not current.get('running'):
                if not await self._is_eligible(wid): raise RuntimeUnavailable('工作区访问已失效，未启动新实例。')
                if self.queue and self.queue[0] != wid:
                    await asyncio.sleep(2); continue
                try:
                    current = await self.runtime.call('create', wid)
                    if type(current.get('backend_created')) is not bool:
                        raise RuntimeUnavailable('隔离启动器未提供后端创建状态，请维护人员更新启动器；未更改仿真运行状态。')
                    created_here = current['backend_created']
                    if current.get('status') in self.STARTING_STATES:
                        current = await self._settle_starting(wid, current)
                    if not current.get('running'):
                        raise RuntimeUnavailable(f"工作区创建后未运行（status={current.get('status')}，exit={current.get('exit_code')}，OOM={current.get('oom_killed',False)}）。未自动重新创建，请检查日志后显式重试。")
                except RuntimeStorageFull as exc:
                    # Storage full is terminal: do not keep the workspace in queue
                    # or continue waiting for a slot that cannot appear.
                    if wid in self.queue: self.queue.remove(wid)
                    entry.update(status='failed', error=str(exc), url=None, queued_at=None)
                    entry['loading'].begin('workspace', {})
                    entry['loading'].finish(str(exc))
                    return
                except RuntimeCapacity as exc:
                    entry.update(status='queued', error=str(exc))
                    await asyncio.sleep(5)
            if wid in self.queue: self.queue.remove(wid)
            entry.update(status='starting', error=None)
            # Resource waiting is not simulator initialization. Start this clock
            # only once an owned running instance actually exists.
            entry['loading'].begin('workspace', {})
            entry['loading'].stage('runtime')
            url = self.owned_url(wid, current)
            start = self.clock()
            while self.clock()-start < 660:
                current = await self.runtime.call('inspect', wid)
                current_url = self.owned_url(wid, current)
                if current_url != url:
                    # A replacement was adopted; never pause its existing work.
                    created_here = False
                    url = current_url
                try:
                    response = await self.client.get(url+'/api/state')
                    response.raise_for_status(); state = response.json()
                except (httpx.HTTPError, ValueError):
                    await asyncio.sleep(1)
                    continue
                entry['last_state'] = state
                if state.get('ready'):
                    if created_here:
                        # No user API is released until this one-time pause is
                        # acknowledged. Adopting a live backend (including proxy
                        # repair) must never pause or stop its work.
                        if not self.safe_to_idle({**state, 'paused':True}):
                            raise RuntimeUnavailable('新建工作区存在活动任务或录制，未自动暂停。')
                        current_url = self.owned_url(wid, await self.runtime.call('inspect', wid))
                        if current_url != url:
                            created_here = False
                            url = current_url
                            continue
                        response = await self.client.post(url+'/api/command', json={'action':'pause','value':True})
                        response.raise_for_status()
                        # Read confirmation only; a failed/uncertain command is
                        # never automatically submitted a second time.
                        current_url = self.owned_url(wid, await self.runtime.call('inspect', wid))
                        if current_url != url:
                            created_here = False
                            url = current_url
                            continue
                        response = await self.client.get(url+'/api/state')
                        response.raise_for_status(); state = response.json()
                        if not state.get('ready') or not state.get('paused'):
                            raise RuntimeUnavailable('新建工作区未确认暂停，尚未开放控制。')
                        entry['last_state'] = state
                    entry.update(url=url, status='ready', error=None)
                    entry['loading'].finish()
                    return
                if state.get('error') and not state.get('backend_switching'):
                    raise RuntimeUnavailable(str(state['error']))
                await asyncio.sleep(1)
            raise RuntimeUnavailable('工作区启动超过660秒；未重新提交启动请求。')
        except asyncio.CancelledError:
            # Gateway shutdown does not stop already created simulations.
            raise
        except Exception as exc:
            if entry['status'] == 'queued':
                # A launcher/identity failure still exposes an explicit retry,
                # without treating the earlier resource wait as native loading.
                entry['loading'].begin('workspace', {})
            entry.update(status='failed', error=str(exc), url=None)
            entry['loading'].finish(str(exc))
        finally:
            if wid in self.queue: self.queue.remove(wid)

    def public_state(self, workspace_id):
        entry = self.entry(workspace_id)
        position = self.queue.index(workspace_id)+1 if workspace_id in self.queue else None
        queued = entry['status'] == 'queued'
        return {'status':entry['status'], 'error':entry['error'],
                'reattach_pending':entry['status'] == 'failed' and entry['reconnect_existing'],
                'queue_position':position,
                'queue':{'status':'waiting', 'position':position, 'started_at':entry['queued_at'],
                         'elapsed_s':max(0, self.clock()-entry['queued_at']) if entry['queued_at'] is not None else 0,
                         'reason':entry['error'] or '等待空闲工作区资源。'} if queued else None,
                'load_operation':None if queued else entry['loading'].snapshot()}

    @staticmethod
    def safe_to_idle(state):
        if not isinstance(state, dict) or not state.get('ready') or not state.get('paused'): return False
        if (state.get('backend_switching') or state.get('recording')
                or state.get('resource_wait') or state.get('resource_requests')): return False
        if state.get('task',{}).get('status') in ('running','settling'): return False
        # Explicitly cover every independent controller in the existing state contract.
        for name in ('agent','policy','comparison','research','experiment','composition','benchmark','behavior_benchmark','harnesspai','repair','lab'):
            if state.get(name, {}).get('active'): return False
        return True

    def _evict_entry_if_safe(self, workspace_id, *, allow_failed=False):
        entry = self.entries.get(workspace_id)
        if entry is None:
            return False
        allowed = ('idle', 'not_started', 'failed') if allow_failed else ('idle', 'not_started')
        if entry['url'] is not None or entry['status'] not in allowed:
            return False
        if workspace_id in self.queue or workspace_id in self._endpoint_checks:
            return False
        task = entry.get('task')
        if task is not None and not task.done():
            return False
        lock = self._lifecycle_locks.get(workspace_id)
        if lock is not None and lock.locked():
            return False
        self.entries.pop(workspace_id, None)
        self._lifecycle_locks.pop(workspace_id, None)
        return True

    async def maintain_once(self):
        try: self.runtime_status = await self.runtime.call('probe')
        except RuntimeUnavailable as exc: self.runtime_status = {'available':False,'error':str(exc)}
        for entry in list(self.entries.values()):
            if self.clock()-entry['last_active'] < self.idle_s: continue
            if entry['status'] == 'queued':
                async with self._lifecycle_lock(entry['id']):
                    if entry['status'] == 'queued' and not entry['url'] and self.clock()-entry['last_active'] >= self.idle_s:
                        if entry['task']: entry['task'].cancel()
                        entry.update(status='idle', error=None)
                continue
            if not entry['url']: continue
            async with self._lifecycle_lock(entry['id']):
                try:
                    if not entry['url']: continue
                    activity_version = entry['activity_version']
                    url = await self._refresh_endpoint_locked(entry)
                    response = await self.client.get(url+'/api/state')
                    response.raise_for_status(); state = response.json()
                    if (entry['activity_version'] != activity_version or entry['url'] != url
                            or self.clock()-entry['last_active'] < self.idle_s): continue
                    if not self.safe_to_idle(state): continue
                    # Withdraw routing before yielding to the launcher. A request
                    # arriving during stop must not reach this backend or start a
                    # concurrent boot against the same still-stopping container.
                    entry.update(url=None,status='stopping',error=None,last_state=None)
                    stopped = await self.runtime.call('stop', entry['id'])
                    if stopped.get('running'):
                        raise RuntimeUnavailable('启动器未确认工作区停止。')
                    entry.update(url=None,status='idle',error=None,last_state=None)
                except (RuntimeUnavailable, httpx.HTTPError, ValueError) as exc:
                    if entry['status']=='stopping':
                        entry.update(status='failed',url=None,error='空闲回收失败：'+str(exc))
                    else: entry['error'] = '空闲回收未执行：'+str(exc)[:300]
        now = self.clock()
        for wid, entry in list(self.entries.items()):
            if entry['url'] is not None:
                continue
            if entry['status'] in ('idle', 'not_started') and now - entry['last_active'] >= self.evict_s:
                self._evict_entry_if_safe(wid, allow_failed=False)
                continue
            if entry['status'] in ('idle', 'not_started', 'failed'):
                try:
                    still_eligible = await self._is_eligible(wid)
                except Exception:
                    still_eligible = True
                if not still_eligible:
                    self._evict_entry_if_safe(wid, allow_failed=True)
        for wid in list(self._lifecycle_locks):
            if wid not in self.entries and not self._lifecycle_locks[wid].locked():
                self._lifecycle_locks.pop(wid, None)

    async def _loop(self):
        while True:
            await self.maintain_once(); await asyncio.sleep(20)

    def run(self): self.housekeeping = asyncio.create_task(self._loop())

    async def close(self):
        tasks = [entry['task'] for entry in self.entries.values() if entry['task']]
        tasks.extend(self._endpoint_checks.values())
        if self.housekeeping: tasks.append(self.housekeeping)
        for task in tasks: task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.client.aclose()

    def snapshot(self):
        return {'runtime':self.runtime_status, 'idle_timeout_s':self.idle_s,
                'workspaces':[{'id':e['id'], 'status':e['status'], 'last_active':e['last_active'],
                               **self.public_state(e['id'])}
                              for e in self.entries.values()]}
