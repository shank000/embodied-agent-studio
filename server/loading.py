"""Observable initialization stages, advanced only at real backend boundaries."""
from contextvars import ContextVar
import asyncio
from copy import deepcopy
from threading import RLock
from uuid import uuid4
import time

_current = ContextVar('simulation_loading', default=None)
LABELS = {
    'queued': '等待加载', 'backend': '仿真服务处理中', 'dependencies': '检查运行依赖',
    'runtime': '启动仿真运行时', 'scene': '加载机器人与场景',
    'frame': '获取首帧', 'validation': '核验状态与画面',
    'commit': '发布新场景', 'succeeded': '加载完成', 'failed': '加载失败',
}


def report(stage):
    tracker = _current.get()
    if tracker is not None:
        tracker.stage(stage)


def resource_admission(value):
    tracker = _current.get()
    if tracker is not None:
        tracker.resource_admission(value)


def resource_cancelled():
    tracker = _current.get()
    return tracker is not None and tracker.resource_cancelled()


def commit_resource_launch():
    tracker = _current.get()
    return tracker is None or tracker.commit_resource_launch()


def prepare_startup_retry():
    """Called by the native owner only after its failed child has been reaped."""
    tracker = _current.get()
    return tracker is None or tracker.prepare_startup_retry()


async def wait_for_loading(future, tracker, timeout):
    """Shield transaction ownership; only resource waits suspend its deadline."""
    began = time.monotonic()
    waited = tracker.waiting_seconds()
    while not future.done():
        remaining = timeout - (time.monotonic()-began) + tracker.waiting_seconds()-waited
        if remaining <= 0: raise TimeoutError()
        await asyncio.wait((future,),timeout=min(.25,remaining))
    return future.result()


class LoadingState:
    def __init__(self, clock=time.time):
        self._lock = RLock()
        self._clock = clock
        self._value = None
        self._wait_started = None
        self._wait_seconds = 0.

    def begin(self, action, target=None, request_id=None):
        with self._lock:
            now = self._clock()
            self._wait_started = None
            self._wait_seconds = 0.
            self._value = {'id': request_id or uuid4().hex, 'action': action,
                           'target': {k: v for k, v in (target or {}).items()
                                      if k in ('engine_id', 'model', 'scene_id', 'task_id', 'seed')},
                           'status': 'running', 'stage': 'queued', 'started_at': now,
                           'updated_at': now, 'finished_at': None, 'error': None,
                           'history': [{'stage': 'queued', 'at': now}]}
        return self._value['id']

    def resource_admission(self, value):
        with self._lock:
            if not self._value or self._value['status'] != 'running': return
            now = self._clock()
            if value['status'] == 'waiting':
                if self._wait_started is None: self._wait_started = now
                self._value['resource_wait'] = {**value, 'request_id':self._value['id'],
                                               'target':deepcopy(self._value['target']),
                                               'started_at':self._wait_started}
            elif value['status'] == 'granted':
                if self._wait_started is not None:
                    self._wait_seconds += max(0., now-self._wait_started)
                    self._wait_started = None
                self._value.pop('resource_wait',None)

    def waiting_seconds(self):
        with self._lock:
            return self._wait_seconds + (max(0.,self._clock()-self._wait_started)
                                        if self._wait_started is not None else 0.)

    def cancel_resource(self, request_id):
        with self._lock:
            if (not self._value or self._value['id'] != request_id
                    or self._value['status']!='running' or not self._value.get('resource_wait')
                    or self._value.get('resource_launch_committed')):
                raise ValueError('该请求当前不在资源等待阶段，未取消正在执行的物理或加载操作。')
            self._value['resource_wait']['cancel_requested'] = True
            self._value['resource_cancel_requested'] = True

    def resource_cancelled(self):
        with self._lock:
            return bool(self._value and self._value.get('resource_cancel_requested'))

    def commit_resource_launch(self):
        """Linearization point shared with cancel_resource, before sending ACK."""
        with self._lock:
            if (not self._value or self._value['status'] != 'running'
                    or self._value.get('resource_cancel_requested')
                    or self._value.get('resource_launch_committed')):
                return False
            self._value['resource_launch_committed'] = True
            self.resource_admission({'status':'granted'})
            return True

    def prepare_startup_retry(self):
        with self._lock:
            if (not self._value or self._value['status'] != 'running'
                    or self._value.get('resource_cancel_requested')
                    or self._value.get('startup_retry_count', 0)):
                return False
            self._value['startup_retry_count'] = 1
            self._value.pop('resource_launch_committed', None)
            # A new PID must acquire its own lease and parent acknowledgement.
            # Preserve request identity, elapsed time and accepted cancellation.
            self.resource_admission({'status': 'waiting', 'resource': 'heavy',
                'code': 'startup_recovery', 'reason': '渲染器启动中断，正在重新初始化。'})
            return True

    def bind(self):
        return _current.set(self)

    def stage(self, stage):
        if stage not in LABELS:
            raise ValueError('Unknown initialization stage')
        with self._lock:
            if not self._value or self._value['status'] != 'running':
                return
            if self._value['stage'] != stage:
                now = self._clock()
                self._value.update(stage=stage, updated_at=now)
                self._value['history'].append({'stage': stage, 'at': now})

    def finish(self, error=None):
        with self._lock:
            if not self._value or self._value['status'] != 'running':
                return
            stage = 'failed' if error is not None else 'succeeded'
            self.resource_admission({'status':'granted'})
            self.stage(stage)
            self._value.update(status=stage, error=str(error) if error is not None else None,
                               finished_at=self._clock())
            if error is not None and self._value.get('resource_cancel_requested'):
                self._value['cancelled'] = True

    def snapshot(self):
        with self._lock:
            if not self._value:
                return None
            value = deepcopy(self._value)
            waited = self.waiting_seconds()
            if value.get('resource_wait'):
                value['resource_wait']['elapsed_s'] = max(0., self._clock()-self._wait_started)
        value['label'] = LABELS[value['stage']]
        value['resource_wait_s'] = waited
        value['elapsed_s'] = max(0, (value['finished_at'] or self._clock()) - value['started_at'] - waited)
        return value
