"""Keep one physical episode alive across prematurely ended planner turns.

Only scheduler state is inspected. No evaluator outcome or privileged scene
information is used to decide whether the planner should continue.
"""
import asyncio
import json
from urllib.parse import urlsplit, urlunsplit

import httpx


_MOTION_TOOLS = ('move', 'grasp', 'release', 'hold', 'actor_act')


class UniSessionLifecycle:
    def __init__(self, url, token, on_event, *, max_continuations=3):
        parsed = urlsplit(url)
        if parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost', '::1'):
            raise ValueError('Uni lifecycle endpoint must be loopback')
        self.url = urlunsplit((parsed.scheme, parsed.netloc, '/_tieract/session', '', ''))
        self.token, self.on_event = token, on_event
        self.max_continuations = max_continuations
        self.continuations = 0
        self._idle_continuations = 0
        self._seen_motion_jobs = set()

    async def after_turn(self, output):
        waiting_reported = False
        async with httpx.AsyncClient(trust_env=False, timeout=10) as client:
            while True:
                response = await client.get(self.url, headers={'Authorization': 'Bearer ' + self.token})
                response.raise_for_status()
                state = response.json()
                if state.get('schema') != 'uni-session-lifecycle-v1':
                    raise RuntimeError('Uni 运行时缺少会话衔接协议；未重新启动模型或重复执行动作。')
                if state.get('finish_submitted') is True:
                    return None
                if state.get('active') is not True:
                    raise RuntimeError('Uni 工具会话已经关闭，无法安全继续。')
                jobs = state.get('jobs')
                if not isinstance(jobs, list):
                    raise RuntimeError('Uni 工具队列状态不完整，无法安全继续。')
                pending = [j for j in jobs if j.get('status') in ('queued', 'running')]
                if not pending:
                    break
                if not waiting_reported:
                    self.on_event({'type': 'session_continuation', 'phase': 'waiting_for_actions',
                                   'pending_jobs': len(pending)})
                    waiting_reported = True
                # Outer episode timeout/cancellation stays authoritative, including
                # during draining; never reset its clock or cancel a valid action.
                await asyncio.sleep(.2)
        motion_jobs = {job['job_id'] for job in jobs
                       if job.get('tool_name') in _MOTION_TOOLS and job.get('status') == 'succeeded'
                       and isinstance(job.get('job_id'), str) and job['job_id']}
        new_motion_jobs = motion_jobs - self._seen_motion_jobs
        self._seen_motion_jobs.update(new_motion_jobs)
        if new_motion_jobs:
            # Count consecutive idle exits while retaining the total in the
            # trace. The original episode still owns all execution budgets.
            self._idle_continuations = 0
        elif self._idle_continuations >= self.max_continuations:
            raise RuntimeError('模型连续提前结束回合，期间没有新成功的动作作业，也未通过 finish 提交任务。已保留执行记录。')
        else:
            self._idle_continuations += 1
        self.continuations += 1
        recent = [{k: j.get(k) for k in ('job_id', 'tool_name', 'status')}
                  for j in jobs[-12:]]
        self.on_event({'type': 'session_continuation', 'phase': 'resuming_planner',
                       'index': self.continuations, 'reason': 'turn_ended_without_finish',
                       'completed_jobs': len(jobs), 'new_successful_motion_jobs': len(new_motion_jobs),
                       'consecutive_idle_exits': self._idle_continuations})
        return (
            'The assistant turn ended, but this robot episode has not received an explicit finish submission. '
            'This is lifecycle information, not task-success or evaluator feedback. '
            'Continue the SAME task using the existing conversation and remaining original budget. '
            'Previously submitted background jobs have finished; do not submit those actions again. '
            'Retrieve their results with get_tool_result / wait_for_tool, inspect returned observations, '
            'and replan as needed. Call finish only when you decide to submit the task. '
            'Scheduler records: ' + json.dumps(recent, ensure_ascii=False)
        )
