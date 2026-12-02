"""Read-only robotics physics, control reliability, and failure-taxonomy metrics.

Extracts embodied-robotics evaluation metrics strictly from archived run evidence
(summary.json, events.jsonl, trajectory.jsonl). Missing fields always remain None
and are never coerced to zero.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import re

SCHEMA_VERSION = 'tieract-robotics-metrics-v1'
MAX_SERIES_POINTS = 40
MAX_TRAJECTORY_BYTES = 64 * 1024 * 1024  # Bound single-run scan against runaway logs

IK_PATTERN = re.compile(r'\b(?:ik|inverse kinematics|unreachable|singular|joint limit)\b|不可达|逆解|关节限位', re.I)

FAILURE_LABELS = {
    'success': '验收通过',
    'false_completion': '误报完成',
    'ik_or_control_blocked': 'IK / 动作受阻',
    'grasp_or_stability_loss': '达标后失稳',
    'timeout_or_stall': '超时 / 停滞',
    'runtime_or_api_error': '运行 / 服务异常',
    'stopped_or_cancelled': '手动停止 / 中断',
    'incomplete_progress': '目标未达成',
    'unverified': '验收待确认',
}


def _finite(value) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def _nonneg(value) -> float | None:
    num = _finite(value)
    return num if num is not None and num >= 0.0 else None


def _int_nonneg(value) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _vec(value) -> list[float]:
    if not isinstance(value, list):
        return []
    out: list[float] = []
    for item in value:
        num = _finite(item)
        if num is None:
            return []
        out.append(num)
    return out


def _percentile(values: list[float], ratio: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = ratio * (len(ordered) - 1)
    lo = int(math.floor(pos))
    hi = min(len(ordered) - 1, lo + 1)
    frac = pos - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


def _extract_evaluation(result: dict, events: list[dict]) -> dict:
    metrics = result.get('metrics') if isinstance(result.get('metrics'), dict) else {}
    ev = metrics.get('evaluation') or result.get('evaluation')
    if isinstance(ev, dict):
        return ev
    for event in reversed(events):
        if event.get('event') == 'task_evaluation' and isinstance(event.get('data'), dict):
            cand = event['data'].get('evaluation')
            if isinstance(cand, dict):
                return cand
    return {}


def _extract_q_score(evaluation: dict, result: dict) -> float | None:
    q = evaluation.get('q_score')
    if isinstance(q, dict):
        val = _nonneg(q.get('final'))
        if val is not None:
            return val
    val = _nonneg(q)
    if val is not None:
        return val
    prog = _nonneg(evaluation.get('progress'))
    if prog is not None:
        return min(1.0, prog) if prog <= 1.0 else prog
    bench = result.get('benchmark')
    if isinstance(bench, dict) and isinstance(bench.get('summary'), dict):
        score = _nonneg(bench['summary'].get('score'))
        if score is not None:
            return round(score / 100.0, 4) if score > 1.0 else score
    return None


def _extract_stage_progress(evaluation: dict) -> tuple[int | None, int | None, float | None]:
    graph = evaluation.get('task_graph')
    if isinstance(graph, dict):
        stages = graph.get('stages') or graph.get('nodes') or []
        if isinstance(stages, list) and stages:
            total = len(stages)
            done = sum(
                1 for item in stages
                if isinstance(item, dict) and (
                    item.get('passed') is True
                    or item.get('completed') is True
                    or item.get('status') in ('passed', 'completed', 'done', 'succeeded')
                )
            )
            return done, total, round(done / total, 4)
    checks = evaluation.get('checks')
    if isinstance(checks, list) and checks:
        evaluated = [c for c in checks if isinstance(c, dict) and isinstance(c.get('passed'), bool)]
        if evaluated:
            total = len(evaluated)
            done = sum(1 for c in evaluated if c.get('passed') is True)
            return done, total, round(done / total, 4)
    return None, None, None


def _downsample_series(points: list[dict], limit: int = MAX_SERIES_POINTS) -> list[dict]:
    n = len(points)
    if n <= limit:
        return points
    indices = sorted({round(i * (n - 1) / (limit - 1)) for i in range(limit)})
    return [points[i] for i in indices]


def _scan_trajectory(folder: Path) -> tuple[dict, dict, list[dict]]:
    kinematics = {
        'trajectory_frames': 0,
        'trajectory_duration_s': None,
        'joint_path_length_rad': None,
        'mean_joint_speed': None,
        'smoothness_jerk_rms': None,
        'stall_ratio': None,
        'control_tracking_rms': None,
    }
    safety = {
        'peak_actuator_force': None,
        'rms_actuator_force': None,
        'control_energy_proxy': None,
        'peak_contacts': None,
        'mean_contacts': None,
        'contact_spike_count': None,
        'contact_scope': None,
    }
    traj_path = folder / 'trajectory.jsonl'
    if not traj_path.is_file():
        return kinematics, safety, []
    try:
        if traj_path.stat().st_size > MAX_TRAJECTORY_BYTES:
            return kinematics, safety, []
    except OSError:
        return kinematics, safety, []

    frames = 0
    first_t: float | None = None
    last_t: float | None = None
    prev_t: float | None = None
    prev_q: list[float] | None = None
    prev_v: list[float] | None = None
    prev_acc: list[float] | None = None
    prev_contacts: int | None = None

    path_length = 0.0
    path_samples = 0
    stall_intervals = 0
    speed_sum = 0.0
    speed_samples = 0
    jerk_sq_sum = 0.0
    jerk_samples = 0
    track_sq_sum = 0.0
    track_samples = 0

    force_peak: float | None = None
    force_sq_sum = 0.0
    force_elem_count = 0
    energy_sum = 0.0
    energy_samples = 0
    contacts_peak: int | None = None
    contacts_sum = 0
    contacts_samples = 0
    contact_spikes = 0
    contact_scope: str | None = None

    raw_series: list[dict] = []

    try:
        with traj_path.open(encoding='utf-8') as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    frame = json.loads(line)
                except (ValueError, TypeError):
                    continue
                if not isinstance(frame, dict):
                    continue
                frames += 1

                t = _nonneg(frame.get('time'))
                if t is not None:
                    if first_t is None:
                        first_t = t
                    last_t = t

                qpos = _vec(frame.get('qpos'))
                qvel = _vec(frame.get('qvel'))
                ctrl = _vec(frame.get('ctrl'))
                forces = _vec(frame.get('actuator_force'))

                # Use actuated joint slice when ctrl is present to avoid object freejoint qpos noise
                dof = len(ctrl) if ctrl and len(qpos) >= len(ctrl) else len(qpos)
                q_arm = qpos[:dof] if dof else []
                v_arm = qvel[:dof] if dof and len(qvel) >= dof else qvel

                dt = (t - prev_t) if (t is not None and prev_t is not None and t > prev_t + 1e-6) else None

                if q_arm and prev_q is not None and len(q_arm) == len(prev_q):
                    dq_norm = math.sqrt(sum((a - b) ** 2 for a, b in zip(q_arm, prev_q)))
                    path_length += dq_norm
                    path_samples += 1
                    if dq_norm < 1e-3:
                        stall_intervals += 1

                vel_rms: float | None = None
                if v_arm:
                    v_sq = sum(v * v for v in v_arm)
                    vel_rms = math.sqrt(v_sq / len(v_arm))
                    speed_sum += math.sqrt(v_sq)
                    speed_samples += 1
                    if dt is not None and dt >= 1e-4 and prev_v is not None and len(v_arm) == len(prev_v):
                        acc = [(a - b) / dt for a, b in zip(v_arm, prev_v)]
                        if prev_acc is not None and len(acc) == len(prev_acc):
                            jerk = [(a - b) / dt for a, b in zip(acc, prev_acc)]
                            jerk_rms_step = math.sqrt(sum(j * j for j in jerk) / len(jerk))
                            if math.isfinite(jerk_rms_step) and jerk_rms_step < 1e6:
                                jerk_sq_sum += jerk_rms_step * jerk_rms_step
                                jerk_samples += 1
                        prev_acc = acc
                    else:
                        prev_acc = None
                    prev_v = v_arm
                else:
                    prev_v = None
                    prev_acc = None

                if ctrl and len(qpos) >= len(ctrl):
                    err_sq = sum((c - q) ** 2 for c, q in zip(ctrl, qpos[:len(ctrl)]))
                    track_sq_sum += err_sq / len(ctrl)
                    track_samples += 1

                force_rms_frame: float | None = None
                if forces:
                    f_abs_max = max(abs(f) for f in forces)
                    force_peak = f_abs_max if force_peak is None else max(force_peak, f_abs_max)
                    f_sq = sum(f * f for f in forces)
                    force_sq_sum += f_sq
                    force_elem_count += len(forces)
                    force_rms_frame = math.sqrt(f_sq / len(forces))
                    if dt is not None:
                        energy_sum += f_sq * dt
                        energy_samples += 1

                contacts = _int_nonneg(frame.get('contacts'))
                if contacts is not None:
                    contacts_peak = contacts if contacts_peak is None else max(contacts_peak, contacts)
                    contacts_sum += contacts
                    contacts_samples += 1
                    if prev_contacts is not None and contacts - prev_contacts >= 4:
                        contact_spikes += 1
                    prev_contacts = contacts
                if contact_scope is None and isinstance(frame.get('contact_scope'), str) and frame['contact_scope']:
                    contact_scope = frame['contact_scope']

                ev = frame.get('evaluation') if isinstance(frame.get('evaluation'), dict) else {}
                prog = _extract_q_score(ev, {})
                if prog is None and ev.get('success') is True:
                    prog = 1.0
                if prog is None:
                    _, _, stage_p = _extract_stage_progress(ev)
                    prog = stage_p

                if t is not None and (prog is not None or force_rms_frame is not None or contacts is not None or vel_rms is not None):
                    raw_series.append({
                        't': round(t - first_t, 3),
                        'progress': round(prog, 4) if prog is not None else None,
                        'force_rms': round(force_rms_frame, 3) if force_rms_frame is not None else None,
                        'contacts': contacts,
                        'vel_rms': round(vel_rms, 4) if vel_rms is not None else None,
                    })

                if q_arm:
                    prev_q = q_arm
                if t is not None:
                    prev_t = t
    except OSError:
        return kinematics, safety, []

    kinematics['trajectory_frames'] = frames
    if first_t is not None and last_t is not None and last_t >= first_t:
        kinematics['trajectory_duration_s'] = round(last_t - first_t, 3)
    if path_samples > 0:
        kinematics['joint_path_length_rad'] = round(path_length, 4)
        kinematics['stall_ratio'] = round(stall_intervals / path_samples, 4)
    if speed_samples > 0:
        kinematics['mean_joint_speed'] = round(speed_sum / speed_samples, 4)
    if jerk_samples > 0:
        kinematics['smoothness_jerk_rms'] = round(math.sqrt(jerk_sq_sum / jerk_samples), 3)
    if track_samples > 0:
        kinematics['control_tracking_rms'] = round(math.sqrt(track_sq_sum / track_samples), 4)

    if force_peak is not None:
        safety['peak_actuator_force'] = round(force_peak, 3)
    if force_elem_count > 0:
        safety['rms_actuator_force'] = round(math.sqrt(force_sq_sum / force_elem_count), 3)
    if energy_samples > 0:
        safety['control_energy_proxy'] = round(energy_sum, 3)
    if contacts_samples > 0:
        safety['peak_contacts'] = contacts_peak
        safety['mean_contacts'] = round(contacts_sum / contacts_samples, 2)
        safety['contact_spike_count'] = contact_spikes
    safety['contact_scope'] = contact_scope

    return kinematics, safety, _downsample_series(raw_series)


def _classify_failure(
    *,
    status: str | None,
    success: bool | None,
    message: str | None,
    evaluation: dict,
    task_info: dict,
    kinematics: dict,
    reliability: dict,
    limit_reached: str | None,
) -> dict:
    if success is True and status not in ('error', 'failed', 'stopped', 'cancelled', 'interrupted', 'blocked'):
        return {'category': 'success', 'label': FAILURE_LABELS['success'], 'detail': '已通过环境物理验收。'}

    if status in ('stopped', 'cancelled', 'canceled', 'interrupted') and limit_reached != 'max_wall_time':
        return {
            'category': 'stopped_or_cancelled',
            'label': FAILURE_LABELS['stopped_or_cancelled'],
            'detail': '运行在结束前被手动停止或服务中断。',
        }

    if status in ('error', 'failed', 'blocked'):
        if reliability['ik_rejections'] > 0 and (message and IK_PATTERN.search(message)):
            return {
                'category': 'ik_or_control_blocked',
                'label': FAILURE_LABELS['ik_or_control_blocked'],
                'detail': f"发生 {reliability['ik_rejections']} 次 IK / 动作受阻导致终止。",
            }
        return {
            'category': 'runtime_or_api_error',
            'label': FAILURE_LABELS['runtime_or_api_error'],
            'detail': (str(message).strip()[:120] if message else '模型调用、工具或仿真运行时发生异常。'),
        }

    if status == 'timed_out' or limit_reached in ('max_wall_time', 'max_sim_time', 'max_steps'):
        stall = kinematics.get('stall_ratio')
        extra = f'，停滞占比 {stall * 100:.0f}%' if stall is not None else ''
        return {
            'category': 'timeout_or_stall',
            'label': FAILURE_LABELS['timeout_or_stall'],
            'detail': f'达到预设预算上限前未通过验收{extra}。',
        }

    if task_info['ever_success']:
        hold = task_info.get('hold_s')
        req = task_info.get('required_hold_s')
        hold_note = f'（稳定保持 {hold:.2f} / {req:.2f} s）' if hold is not None and req is not None else ''
        return {
            'category': 'grasp_or_stability_loss',
            'label': FAILURE_LABELS['grasp_or_stability_loss'],
            'detail': f'过程中曾满足成功条件但终局失稳{hold_note}。',
        }

    if task_info['false_completion_claims'] > 0:
        return {
            'category': 'false_completion',
            'label': FAILURE_LABELS['false_completion'],
            'detail': f"模型自报完成被环境拒绝 {task_info['false_completion_claims']} 次。",
        }

    if reliability['ik_rejections'] >= 2:
        return {
            'category': 'ik_or_control_blocked',
            'label': FAILURE_LABELS['ik_or_control_blocked'],
            'detail': f"执行期间累计 {reliability['ik_rejections']} 次 IK 不可达或动作受阻。",
        }

    stall = kinematics.get('stall_ratio')
    if stall is not None and stall >= 0.72:
        return {
            'category': 'timeout_or_stall',
            'label': FAILURE_LABELS['timeout_or_stall'],
            'detail': f'轨迹停滞占比达 {stall * 100:.0f}%，机械臂长时间无有效位移。',
        }

    if success is False:
        reasons = evaluation.get('failure_reasons')
        if isinstance(reasons, list) and reasons:
            return {
                'category': 'incomplete_progress',
                'label': FAILURE_LABELS['incomplete_progress'],
                'detail': str(reasons[0])[:120],
            }
        sp = task_info.get('stage_progress')
        q = task_info.get('q_score')
        if sp is not None:
            return {
                'category': 'incomplete_progress',
                'label': FAILURE_LABELS['incomplete_progress'],
                'detail': f"子阶段达成 {task_info['stage_completed']} / {task_info['stage_total']} 项。",
            }
        if q is not None:
            return {
                'category': 'incomplete_progress',
                'label': FAILURE_LABELS['incomplete_progress'],
                'detail': f'最终进度得分 {q:.3f}，未达到完整验收标准。',
            }
        return {
            'category': 'incomplete_progress',
            'label': FAILURE_LABELS['incomplete_progress'],
            'detail': '终局状态未满足环境物理判据。',
        }

    return {
        'category': 'unverified',
        'label': FAILURE_LABELS['unverified'],
        'detail': '缺少有效环境验收结论。',
    }


def compute_robotics_metrics(
    folder: Path,
    result: dict,
    events: list[dict],
    calls: list[dict],
    totals: dict,
    *,
    elapsed_s: float | None = None,
    include_trajectory: bool = True,
) -> dict:
    """Compute robotics evaluation metrics from a run's archived artifacts."""
    metrics = result.get('metrics') if isinstance(result.get('metrics'), dict) else {}
    evaluation = _extract_evaluation(result, events)

    success = metrics.get('success')
    if not isinstance(success, bool):
        ev_success = evaluation.get('success')
        success = ev_success if isinstance(ev_success, bool) else None

    stage_completed, stage_total, stage_progress = _extract_stage_progress(evaluation)
    q_score = _extract_q_score(evaluation, result)

    # Completion verification claims (false-positive / hallucinated success detection)
    claims = [e.get('data') or {} for e in events if e.get('event') == 'completion_verification' and isinstance(e.get('data'), dict)]
    false_claims = sum(
        1 for c in claims
        if c.get('accepted') is False or c.get('verified') is False or c.get('passed') is False
        or (isinstance(c.get('evaluation'), dict) and c['evaluation'].get('success') is False)
    )

    task_info = {
        'success': success,
        'q_score': round(q_score, 4) if q_score is not None else None,
        'stage_completed': stage_completed,
        'stage_total': stage_total,
        'stage_progress': stage_progress,
        'hold_s': _nonneg(evaluation.get('hold_s')),
        'required_hold_s': _nonneg(evaluation.get('required_hold_s')),
        'ever_success': evaluation.get('ever_success') is True,
        'completion_claims': len(claims),
        'false_completion_claims': false_claims,
    }

    # Reliability counters from events.jsonl
    ik_rejections = 0
    replan_count = 0
    tool_error_count = 0
    recovery_attempts = 0
    distinct_rounds: set[int] = set()
    limit_reached = result.get('limit_reached') if isinstance(result.get('limit_reached'), str) else None

    for event in events:
        kind = event.get('event')
        data = event.get('data') if isinstance(event.get('data'), dict) else {}
        r = data.get('round', data.get('step'))
        if isinstance(r, int) and not isinstance(r, bool) and r > 0:
            distinct_rounds.add(r)
        if kind == 'replan_trigger':
            replan_count += 1
        elif kind == 'recoverable_error':
            recovery_attempts += 1
        elif kind in ('tool_error', 'execution_error'):
            tool_error_count += 1
            msg = str(data.get('message') or data.get('error') or data.get('result') or '')
            if IK_PATTERN.search(msg):
                ik_rejections += 1
        elif kind in ('ik_rejected', 'ik_unreachable', 'action_rejected'):
            ik_rejections += 1
        elif kind == 'action':
            if data.get('ik_ok') is False or data.get('accepted') is False or data.get('reachable') is False:
                ik_rejections += 1
            else:
                msg = str(data.get('error') or data.get('warning') or '')
                if msg and IK_PATTERN.search(msg):
                    ik_rejections += 1
        elif kind == 'budget_exhausted' and limit_reached is None:
            budget = data.get('budget')
            if isinstance(budget, str):
                limit_reached = f'max_{budget}' if not budget.startswith('max_') else budget

    kinematics, safety, series = _scan_trajectory(folder) if include_trajectory else (
        {
            'trajectory_frames': _int_nonneg((result.get('artifacts') or {}).get('trajectory_frames')) or 0,
            'trajectory_duration_s': None,
            'joint_path_length_rad': None,
            'mean_joint_speed': None,
            'smoothness_jerk_rms': None,
            'stall_ratio': None,
            'control_tracking_rms': None,
        },
        {
            'peak_actuator_force': None,
            'rms_actuator_force': None,
            'control_energy_proxy': None,
            'peak_contacts': None,
            'mean_contacts': None,
            'contact_spike_count': None,
            'contact_scope': None,
        },
        [],
    )

    # Timing & closed-loop latency breakdown
    wall_time_s = _nonneg(elapsed_s)
    if wall_time_s is None:
        wall_time_s = _nonneg(metrics.get('wall_time_s'))
    sim_time_s = _nonneg(metrics.get('sim_time_s'))
    if sim_time_s is None:
        sim_time_s = kinematics.get('trajectory_duration_s')
    env_steps = _int_nonneg(metrics.get('environment_steps'))

    inf_complete = _nonneg(totals.get('inference_s'))
    inf_known = _nonneg(totals.get('known_inference_s'))
    if inf_complete is None:
        inf_complete = _nonneg(metrics.get('inference_s'))
    inference_s = inf_complete if inf_complete is not None else (inf_known if (inf_known is not None and inf_known > 0) else None)
    inference_is_complete = inf_complete is not None

    call_latencies = [_nonneg(c.get('inference_s')) for c in calls]
    call_latencies_clean = [v for v in call_latencies if v is not None]
    mean_inf = round(sum(call_latencies_clean) / len(call_latencies_clean), 3) if call_latencies_clean else _nonneg(metrics.get('mean_inference_s'))
    p50_inf = _percentile(call_latencies_clean, 0.5)
    p95_inf = _percentile(call_latencies_clean, 0.95)

    non_inference_s = round(max(0.0, wall_time_s - inference_s), 3) if (wall_time_s is not None and inference_s is not None) else None
    inference_share = round(min(1.0, inference_s / wall_time_s), 4) if (wall_time_s is not None and wall_time_s > 0 and inference_s is not None) else None
    sim_rtf = round(sim_time_s / wall_time_s, 4) if (wall_time_s is not None and wall_time_s > 0 and sim_time_s is not None) else None

    action_rounds = len(distinct_rounds) or (len(calls) if calls else 0)
    control_hz = round(action_rounds / wall_time_s, 3) if (action_rounds > 0 and wall_time_s is not None and wall_time_s > 0) else None

    timing = {
        'wall_time_s': round(wall_time_s, 3) if wall_time_s is not None else None,
        'sim_time_s': round(sim_time_s, 3) if sim_time_s is not None else None,
        'environment_steps': env_steps,
        'inference_s': round(inference_s, 3) if inference_s is not None else None,
        'inference_complete': inference_is_complete,
        'non_inference_s': non_inference_s,
        'inference_share': inference_share,
        'sim_realtime_factor': sim_rtf,
        'mean_inference_s': round(mean_inf, 3) if mean_inf is not None else None,
        'p50_inference_s': round(p50_inf, 3) if p50_inf is not None else None,
        'p95_inference_s': round(p95_inf, 3) if p95_inf is not None else None,
        'action_rounds': action_rounds,
        'effective_control_hz': control_hz,
    }

    reliability = {
        'ik_rejections': ik_rejections,
        'replan_count': replan_count,
        'tool_error_count': tool_error_count,
        'recovery_attempts': recovery_attempts,
        'self_recovered': bool(success is True and (ik_rejections + replan_count + tool_error_count + recovery_attempts) > 0),
    }

    failure = _classify_failure(
        status=result.get('status'),
        success=success,
        message=result.get('message') or result.get('error'),
        evaluation=evaluation,
        task_info=task_info,
        kinematics=kinematics,
        reliability=reliability,
        limit_reached=limit_reached,
    )

    return {
        'schema_version': SCHEMA_VERSION,
        'trajectory_included': include_trajectory,
        'task': task_info,
        'timing': timing,
        'kinematics': kinematics,
        'safety': safety,
        'reliability': reliability,
        'failure': failure,
        'series': series,
    }
