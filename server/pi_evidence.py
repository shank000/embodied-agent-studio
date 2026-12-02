"""Read only the actor's public lifecycle and correlated tool receipts."""
from dataclasses import dataclass
from functools import lru_cache
import json
from os import fstat
from threading import Lock

PI_MODELS = {'pi05', 'pi05-community', 'robodojo-pi05-community', 'pi0.5', 'π0.5'}
CONTROLS = {'wait_for_tool', 'wait_for_tools', 'get_tool_result', 'list_tool_jobs'}
ENVELOPES = ('content', 'text', 'structured_content', 'structuredContent', 'results', 'result', 'output', 'jobs')


def natural(value):
    return value if type(value) is int and value >= 0 else None


def documents(value, job=None, depth=0):
    if depth > 12:
        return
    if isinstance(value, str):
        if not value.lstrip().startswith(('{', '[')):
            return
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return
    if isinstance(value, list):
        for item in value:
            yield from documents(item, job, depth+1)
    elif isinstance(value, dict):
        job = value.get('job_id') or job
        yield job, value
        for key in ENVELOPES:
            if key in value:
                yield from documents(value[key], job, depth+1)


@dataclass(eq=False)
class Call:
    model: str = ''
    round: int | None = None
    receipt_round: int | None = None
    queued: bool = False
    predicted: bool = False
    ended: bool = False
    failed: bool = False
    unknown_execution: bool = False
    known_zero: bool = False
    acknowledged: int = 0
    reason: str = ''

    def receipt(self, result, number=None):
        execution = result.get('execution')
        if isinstance(execution, dict):
            count = natural(execution.get('acknowledged_commands'))
            self.acknowledged = max(self.acknowledged, count or 0)
            self.unknown_execution |= execution.get('execution_uncertain') is True
            self.known_zero |= count == 0 and execution.get('no_execution') is True
            stage = result.get('error_stage')
            reason = execution.get('stop_reason')
            self.predicted |= bool(self.acknowledged or stage == 'reviewer' or
                                   (reason in ('stop', 'actor_yield', 'phase_complete', 'max_chunks') and result.get('call_ok') is True))
            self.failed |= result.get('call_ok') is False
            self.reason = 'reviewer_error' if stage == 'reviewer' else 'actor_error' if stage == 'actor' else reason or ''
        elif result.get('call_ok') is False and ('validation' in result or result.get('no_execution') is True):
            self.failed = self.known_zero = True
            self.reason = 'invalid_request'
        elif result.get('status') in ('cancelled', 'failed', 'succeeded', 'missing'):
            # A scheduler acknowledgement does not establish inference or robot motion.
            self.ended = True
            return
        else:
            return
        if self.receipt_round is None:
            self.receipt_round = number
        self.ended = True

    def public(self, live):
        if self.acknowledged:
            state = 'executed'
        elif self.unknown_execution:
            state = 'unconfirmed'
        elif self.predicted and self.known_zero:
            state = 'inferred'
        elif self.predicted and live and not self.ended:
            state = 'reviewing'
        elif self.failed and self.known_zero:
            state = 'failed'
        elif live and self.queued and not self.ended:
            state = 'queued'
        else:
            state = 'unconfirmed'
        return {'round': self.round, 'receipt_round': self.receipt_round, 'state': state,
                'acknowledged': self.acknowledged if self.acknowledged or self.known_zero else None,
                'uncertain': self.unknown_execution, 'reason': self.reason}


class ActorJournal:
    def __init__(self):
        self.model = ''
        self.calls = []
        self.jobs = {}
        self.submissions = {}
        self.waits = {}
        self.finished = self.started = self.damaged = False

    def call(self, number):
        row = Call(model=self.model, round=number)
        self.calls.append(row)
        return row

    def job(self, job, number, submission=None):
        row = self.jobs.get(job)
        if row is None:
            row = self.jobs[job] = submission or self.call(number)
        elif submission is not None and submission is not row:
            # Worker telemetry can arrive before the CLI emits its queue ticket.
            row.round = submission.round if submission.round is not None else row.round
            row.model = row.model or submission.model
            self.calls.remove(submission)
        return row

    def feed(self, event):
        kind, data = event.get('event'), event.get('data')
        if kind == 'start':
            self.started = True
        if kind == 'finish':
            self.finished = True
        if kind != 'harness_event' or not isinstance(data, dict):
            return
        tag, name, token = data.get('type'), data.get('name'), data.get('tool_call_id')
        number = natural(data.get('round'))
        if tag == 'hybrid_actor':
            self.model = str(data.get('model') or '').lower()
        elif tag == 'pi_actor_evidence' and data.get('job_id'):
            row = self.job(data['job_id'], number)
            row.model = str(data.get('model') or row.model).lower()
            row.queued = True
            if data.get('phase') == 'predicted':
                row.predicted = True
            elif data.get('phase') == 'finished':
                # Prefer the round in which the planner received the result;
                # the worker can finish during a different planner turn.
                row.receipt(data)
                row.ended = True
        elif tag == 'tool_call' and name == 'actor_act':
            if token not in self.submissions:
                self.submissions[token] = self.call(number)
        elif tag == 'tool_call' and name in CONTROLS:
            args = data.get('arguments')
            if isinstance(args, dict):
                self.waits[token] = args.get('job_id')
        elif tag == 'tool_queue':
            for resource in (data.get('snapshot') or {}).get('resources', {}).values():
                for entry in [*resource.get('queued', []), *resource.get('running', [])]:
                    if entry.get('tool_name') == 'actor_act' and entry.get('job_id'):
                        self.job(entry['job_id'], number).queued = True
        elif tag == 'tool_result' and (name == 'actor_act' or name in CONTROLS):
            submission = self.submissions.pop(token, None) if name == 'actor_act' else None
            fallback = self.waits.pop(token, None)
            if name in CONTROLS and not self.jobs:
                return
            if submission is None and name == 'actor_act' and token is not None:
                # Some CLI integrations record tool feedback without a call event.
                submission = self.call(number)
            for job, packet in documents(data.get('result'), fallback):
                if submission is not None and isinstance(job, str):
                    row = self.job(job, number, submission)
                    submission = row
                else:
                    row = self.jobs.get(job) if isinstance(job, str) else submission
                if row is not None:
                    row.queued |= bool(job and packet.get('status') in ('queued', 'running', 'succeeded'))
                    row.receipt(packet, number)

    def public(self, live):
        rows = [c.public(live and not self.finished) for c in self.calls if c.model in PI_MODELS]
        unknown = self.damaged or any(not c.model for c in self.calls) or not self.started or not (live or self.finished)
        states = {r['state'] for r in rows}
        ranking = ('executed', 'reviewing', 'queued', 'inferred', 'unconfirmed', 'failed')
        state = next((s for s in ranking if s in states), 'unconfirmed' if unknown else 'not_called')
        partial = unknown or any(r['acknowledged'] is None or r['uncertain'] for r in rows)
        count = sum(r['acknowledged'] or 0 for r in rows)
        return {'state': state, 'calls': rows, 'acknowledged': count if count or not partial else None,
                'partial': partial, 'finished': self.finished, 'live': live and not self.finished}


class JournalReader:
    def __init__(self):
        self.lock = Lock()
        self.journal = ActorJournal()
        self.identity = None
        self.offset = 0
        self.last_size = self.last_mtime = None

    def read(self, path, live):
        with self.lock, path.open('rb') as stream:
            st = fstat(stream.fileno())
            identity = (st.st_dev, st.st_ino)
            if (identity != self.identity or st.st_size < (self.last_size or 0) or
                    (st.st_size == self.last_size and st.st_mtime_ns != self.last_mtime)):
                self.journal, self.identity, self.offset = ActorJournal(), identity, 0
            stream.seek(self.offset)
            for line in stream:
                if not line.endswith(b'\n'):
                    break
                self.offset += len(line)
                if b'"harness_event"' in line or b'"start"' in line[:130] or b'"finish"' in line[:130]:
                    try:
                        self.journal.feed(json.loads(line))
                    except (ValueError, TypeError, AttributeError, RecursionError):
                        self.journal.damaged = True
            self.last_size, self.last_mtime = st.st_size, st.st_mtime_ns
            return self.journal.public(live)


@lru_cache(maxsize=160)
def reader(path):
    return JournalReader()


def run_evidence(run_id):
    from .runlog import LIVE_RUNS, run_folder
    path = run_folder(run_id)/'events.jsonl'
    log = LIVE_RUNS.get(run_id)
    return reader(path).read(path, bool(log and not log._finished))

