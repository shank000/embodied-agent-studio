"""Physical-action deadlines measure progress separately from model requests."""
import time


class ExecutionFailure(RuntimeError):
    def __init__(self, message, *, reason='execution_failed', details=None):
        super().__init__(message)
        self.reason = reason
        self.details = details or {}


class ExecutionWatchdog:
    def __init__(self, snapshot, *, timeout_s=600, stall_timeout_s=45, clock=time.monotonic):
        self.clock = clock
        self.started = self.last_progress = clock()
        self.timeout_s, self.stall_timeout_s = timeout_s, stall_timeout_s
        self.initial_time = snapshot.get('time', 0.)
        self.progress = self._progress(snapshot)

    @staticmethod
    def _progress(snapshot):
        return (snapshot.get('time', 0.), snapshot.get('steps', 0),
                (snapshot.get('task') or {}).get('progress', 0.) or 0.)

    def check(self, snapshot):
        now = self.clock()
        progress = self._progress(snapshot)
        if any(a > b + 1e-9 for a, b in zip(progress, self.progress)):
            self.last_progress = now
        self.progress = tuple(max(a, b) for a, b in zip(progress, self.progress))
        details = {'elapsed_s': now-self.started, 'stalled_s': now-self.last_progress,
                   'sim_elapsed_s': snapshot.get('time', 0.)-self.initial_time,
                   'progress': progress[2], 'timeout_s': self.timeout_s,
                   'stall_timeout_s': self.stall_timeout_s}
        if now-self.started >= self.timeout_s:
            raise ExecutionFailure(f'动作执行达到墙钟上限 {self.timeout_s:g} 秒；将停止旧动作并重新观察。',
                                   reason='action_timeout', details=details)
        if now-self.last_progress >= self.stall_timeout_s:
            raise ExecutionFailure(f'动作连续 {self.stall_timeout_s:g} 秒无仿真进展；将停止旧动作并重新观察。',
                                   reason='action_stalled', details=details)
        return details


def execution_result(snapshot):
    task = snapshot.get('task') or {}
    return {'status': task.get('status'), 'actual_tcp': snapshot.get('tcp_pose'),
            'message': task.get('message') or task.get('title'),
            **{key: task.get(key) for key in ('joint_errors_rad', 'contacts', 'position_error_m',
                                             'orientation_error_rad', 'motion_result', 'progress')}}
