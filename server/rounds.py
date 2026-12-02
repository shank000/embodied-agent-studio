"""Measured decision rounds, shared by live inspection and offline training export."""
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import datetime, timezone
import time

from .task_verification import environment_success, trusted_evaluation
from .qwen_public_text import restore_qwen_public_text


def evaluation_snapshot(snapshot):
    evaluation = deepcopy(snapshot.get('evaluation') or {})
    valid = snapshot.get('ready') is True and trusted_evaluation(evaluation, snapshot)
    discrete = (snapshot.get('backend') or {}).get('action_mode') in ('text', 'discrete')
    return {'time': snapshot.get('time'), 'steps': snapshot.get('steps'),
            'generation': snapshot.get('generation'),
            'clock_mode': 'turn_based' if discrete else 'physics_paused',
            'evaluation': evaluation, 'evaluation_valid': valid,
            'success': environment_success(snapshot) if valid else None}


def evaluation_state(worker):
    with worker.lock:
        return evaluation_snapshot(worker.snapshot)


def terminal_evidence(after):
    """Classify only trusted environment outcomes; external stopping is separate."""
    if after.get('evaluation_valid') is not True:
        return {'terminated': None, 'truncated': None, 'termination_reason': None}
    evaluation = after.get('evaluation') or {}
    graph = evaluation.get('task_graph') or {}
    success = after.get('success') is True
    graph_failed = graph.get('terminal_failure') is True
    native_failed = evaluation.get('terminated') is True and evaluation.get('success') is False
    terminated = success or graph_failed or native_failed
    truncated = not terminated and evaluation.get('truncated') is True
    reason = None
    if success:
        reason = 'task_success'
    elif graph_failed:
        reason = graph.get('failure_reason') or 'task_failure'
    elif native_failed:
        reason = evaluation.get('termination_reason') or 'task_failure'
    elif truncated:
        reason = evaluation.get('termination_reason') or 'environment_limit'
    return {'terminated': terminated, 'truncated': truncated, 'termination_reason': reason}


def transition_evidence(before, after, elapsed_s):
    """Privileged measurements, kept separate from observations and scalar rewards."""
    valid = before.get('evaluation_valid') is True and after.get('evaluation_valid') is True
    bgraph = (before.get('evaluation') or {}).get('task_graph') or {}
    graph = (after.get('evaluation') or {}).get('task_graph') or {}
    failed = graph.get('terminal_failure') is True
    success = after.get('success') is True
    reward = float(success and before.get('success') is not True) if valid else None
    result = {'reward': reward, 'reward_version': 'native-success-transition-v1',
              **terminal_evidence(after),
              'clock_mode': after.get('clock_mode', 'physics_paused'),
              'reward_components_version': 'robot-decision-measurements-v1',
              'reward_components': {'task_success': reward, 'elapsed_wall_s': elapsed_s,
                                    'stage_potential_delta': None, 'first_achievements': None,
                                    'constraint_violation': float(failed) if valid else None},
              'stage_events': []}
    if valid and graph and bgraph.get('version') == graph.get('version'):
        result['reward_components'].update(
            stage_potential_delta=graph.get('potential', 0)-bgraph.get('potential', 0),
            first_achievements=graph.get('first_achievements', 0)-bgraph.get('first_achievements', 0))
        previous = {event['id'] for event in bgraph.get('events', [])}
        result['stage_events'] = [deepcopy(event) for event in graph.get('events', [])
                                  if event['id'] not in previous]
    return result


class RoundClock:
    def __init__(self, number, log=None):
        self.number = number
        self.started = self.changed = time.monotonic()
        self.phase = 'observation'
        self.label = 'observe'
        self.durations = {}
        self.log = log
        self.sequence = 0
        self.phase_started_at = datetime.now(timezone.utc).isoformat()
        self._write_start()

    def _write_start(self):
        if self.log:
            self.log.write('phase_start', {'round': self.number, 'phase': self.phase,
                'label': self.label,
                'span_id': f'{self.number}:phase:{self.sequence}', 'started_at': self.phase_started_at})

    def close_phase(self, status='complete'):
        if self.log:
            self.log.write('phase_end', {'round': self.number, 'phase': self.phase,
                'label': self.label,
                'span_id': f'{self.number}:phase:{self.sequence}', 'started_at': self.phase_started_at,
                'ended_at': datetime.now(timezone.utc).isoformat(),
                'duration_s': time.monotonic()-self.changed, 'status': status})

    def set_phase(self, phase, label=None, previous_status='complete'):
        if phase == self.phase: return
        self.close_phase(previous_status)
        now = time.monotonic()
        self.durations[self.phase] = self.durations.get(self.phase, 0.) + now-self.changed
        self.changed, self.phase = now, phase
        self.label = label
        self.phase_started_at = datetime.now(timezone.utc).isoformat()
        self.sequence += 1
        self._write_start()

    def snapshot(self):
        now = time.monotonic()
        phases = dict(self.durations)
        phases[self.phase] = phases.get(self.phase, 0.) + now-self.changed
        return {'round': self.number, 'elapsed_s': now-self.started, 'phase_s': phases, 'phase': self.phase}


def round_phase(log, phase, label=None, previous_status='complete'):
    clock = getattr(log, '_round_clock', None)
    if clock:
        clock.set_phase(phase, label, previous_status)


@asynccontextmanager
async def measured_round(log, worker, number, state, evidence=None):
    """Measure one round and reuse an already captured paused observation."""
    before = evaluation_state(worker)
    if evidence is None:
        evidence = {}
    elif not isinstance(evidence, dict):
        raise TypeError('round evidence must be a mutable dictionary')
    clock = RoundClock(number, log)
    log.current_round = number
    log._round_clock = clock
    decision_id = f'{log.id}:round:{number}'
    log.write('round_start', {'round': number, 'decision_id': decision_id, 'before': before})
    error = None
    status = 'complete'
    try:
        yield
    except BaseException as exc:
        status = 'cancelled' if isinstance(exc, asyncio.CancelledError) else 'error'
        error = str(getattr(exc, 'detail', exc)) or type(exc).__name__
        raise
    finally:
        feedback_error = None
        feedback_cancel = None
        if error is None:
            clock.set_phase('feedback')
            try:
                observation = evidence.get('observation')
                if observation is None:
                    await worker.execute({'action': 'pause', 'value': True})
                    observation = await worker.execute({'action': 'observe'})
                saved = evidence.get('saved')
                if saved is None:
                    saved = log.save_observation(observation, number, phase='after')
                log.write('observation_after', {'round': number, 'observation': saved})
            except asyncio.CancelledError as exc:
                status, error = 'cancelled', '执行后观察采集已取消。'
                feedback_cancel = exc
            except Exception as exc:
                feedback_error = str(getattr(exc, 'detail', exc)) or type(exc).__name__
        after = evaluation_state(worker)
        if error is None and state.get('status') in ('verified', 'blocked', 'limit', 'replan', 'unverified'):
            status = state['status']
        timing = clock.snapshot()
        clock.close_phase(status)
        log.write('round_end', {**timing, 'decision_id': decision_id, 'status': status, 'error': error,
            'after': after, 'feedback_error': feedback_error,
            **transition_evidence(before, after, timing['elapsed_s']),
            'reward_semantics': '仅原生判据从未成功到成功时奖励 1；其他有效状态为 0；判据不可用为 null。'})
        log._round_clock = None
        if feedback_cancel is not None: raise feedback_cancel


def timeline(run_id, *, include_trace=True):
    from .analysis import _events
    from .runlog import run_folder, LIVE_RUNS
    events, issues = _events(run_folder(run_id))
    rounds = {}
    current = 0
    excluded = {'start', 'finish', 'initial_state', 'video_finalized', 'video_failed', 'resources'}
    calls = {}
    preparation_calls = {}
    session_calls = {}

    def measured_call(data, number):
        call = {**data, 'round': number}
        recorded = call.get('cost')
        quote = call.get('pricing')
        if (call.get('status') == 'complete' and isinstance(recorded, dict) and isinstance(quote, dict)
                and recorded.get('status') == 'partial' and recorded.get('evidence_type') == 'public_model_reference'
                and not recorded.get('excluded_from_total')):
            from .pricing_sources import supplement_qwen4_plan_cache
            patched = supplement_qwen4_plan_cache(quote)
            if patched is not quote:
                from .costing import calculate_call_cost
                cost = calculate_call_cost(call, patched)
                if cost.get('status') != 'unavailable':
                    call.update(pricing=patched, cost=cost, recorded_cost=recorded)
        # Older request records kept the measured provider wall time but did
        # not promote it to inference_s. Reuse that real measurement; never
        # infer a duration from round or session wall time.
        if (call.get('usage_scope') != 'harness_session'
                and not isinstance(call.get('inference_s'), (int, float))
                and isinstance(call.get('provider_elapsed_s'), (int, float))):
            call['inference_s'] = call['provider_elapsed_s']
        return call

    for event in events:
        data = event.get('data') or {}
        if not isinstance(data, dict): continue
        if event['event'] in ('round_start', 'observation'):
            current = data.get('round', data.get('step', current))
        number = data.get('round', data.get('step', current))
        kind = event['event']
        if kind in ('inference_start', 'inference'):
            call = measured_call(data, number)
            if data.get('usage_scope') == 'harness_session':
                session_calls[data['call_id']] = call
                continue
            # Requests before the first tool round are preparation, not a
            # session aggregate and not a fabricated extra tool round.
            if not isinstance(number, int) or number < 1:
                preparation_calls[data['call_id']] = call
                continue
        if not isinstance(number, int) or number < 1 or event['event'] in excluded: continue
        row = rounds.setdefault(number, {'round': number, 'status': 'unmeasured', 'elapsed_s': None,
                                         'phase_s': {}, 'calls': [], 'events': []})
        if kind == 'round_start': row.update(started_at=event['timestamp'], before=data.get('before'), status='running')
        elif kind == 'round_end': row.update(data, ended_at=event['timestamp'])
        elif kind in ('inference_start', 'inference'):
            calls[data['call_id']] = measured_call(data, number)
        elif kind in ('phase_start', 'phase_end'): pass
        elif kind not in ('model_output',): row['events'].append(event)
        elif not any(call['round'] == number for call in calls.values()): row['events'].append(event)
    log = LIVE_RUNS.get(run_id)
    clock = getattr(log, '_round_clock', None) if log else None
    if clock and clock.number in rounds: rounds[clock.number].update(clock.snapshot())
    active = bool(log and not log._finished)
    all_calls = [*preparation_calls.values(), *calls.values(), *session_calls.values()]
    restore_qwen_public_text(events, all_calls)
    for call in all_calls:
        if call.get('status') == 'running':
            call['status'] = 'running' if active else 'interrupted'
            if active:
                elapsed = max(0., (datetime.now(timezone.utc)-datetime.fromisoformat(call['started_at'])).total_seconds())
                call['current_session_s' if call.get('usage_scope') == 'harness_session' else 'current_wait_s'] = elapsed
    for call in calls.values(): rounds[call['round']]['calls'].append(call)
    for row in rounds.values():
        if row['status'] == 'running' and not active: row['status'] = 'interrupted'
    metadata = next((e.get('data') or {} for e in events if e.get('event') == 'start'), {})
    result = {'run_id': run_id, 'active': active, 'rounds': list(rounds.values()),
              'round_numbers': sorted(rounds, reverse=True),
              'task_instruction': metadata.get('task') if isinstance(metadata.get('task'), str) else None,
              'preparation_calls': list(preparation_calls.values()),
              'session_calls': list(session_calls.values()), 'issues': issues}
    if include_trace:
        from .execution_trace import execution_trace
        from .model_router import router_summary
        result.update(execution_trace=execution_trace(events, all_calls, active),
                      probability_router=router_summary(all_calls, (metadata.get('settings') or {}).get('router')))
    return result
