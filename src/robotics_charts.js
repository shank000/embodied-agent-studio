// Read-only robotics physics, control reliability, and failure-taxonomy renderer
// plus graceful client-side fallback for older pinned guest workspace backends.

const IK_PATTERN = /\b(?:ik|inverse kinematics|unreachable|singular|joint limit)\b|不可达|逆解|关节限位/i;
const MAX_SERIES_POINTS = 40;
const MAX_FALLBACK_TRAJ_CHARS = 8 * 1024 * 1024;

export const FAILURE_META = {
  success: {label: '验收通过', tone: 'success', color: '#10b981'},
  incomplete_progress: {label: '目标未达成', tone: 'warn', color: '#f59e0b'},
  grasp_or_stability_loss: {label: '达标后失稳', tone: 'warn', color: '#ea580c'},
  false_completion: {label: '误报完成', tone: 'danger', color: '#e11d48'},
  ik_or_control_blocked: {label: 'IK / 动作受阻', tone: 'danger', color: '#9333ea'},
  timeout_or_stall: {label: '超时 / 停滞', tone: 'muted', color: '#d97706'},
  runtime_or_api_error: {label: '运行 / 服务异常', tone: 'danger', color: '#dc2626'},
  stopped_or_cancelled: {label: '手动停止 / 中断', tone: 'muted', color: '#64748b'},
  unverified: {label: '验收待确认', tone: 'muted', color: '#94a3b8'},
};

const numFmt = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 2});
const intFmt = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 0});

function finite(v) {
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}

function nonneg(v) {
  const n = finite(v);
  return n !== null && n >= 0 ? n : null;
}

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

function percentile(values, ratio) {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  if (sorted.length === 1) return sorted[0];
  const pos = ratio * (sorted.length - 1);
  const lo = Math.floor(pos);
  const hi = Math.min(sorted.length - 1, lo + 1);
  const frac = pos - lo;
  return sorted[lo] * (1 - frac) + sorted[hi] * frac;
}

function vec(value) {
  if (!Array.isArray(value)) return [];
  const out = [];
  for (const item of value) {
    const n = finite(item);
    if (n === null) return [];
    out.push(n);
  }
  return out;
}

function extractQScore(evaluation, result) {
  if (evaluation && typeof evaluation === 'object') {
    const q = evaluation.q_score;
    if (q && typeof q === 'object') {
      const fin = nonneg(q.final);
      if (fin !== null) return fin;
    }
    const qNum = nonneg(q);
    if (qNum !== null) return qNum;
    const prog = nonneg(evaluation.progress);
    if (prog !== null) return prog <= 1 ? prog : prog;
  }
  const benchScore = nonneg(result?.benchmark?.summary?.score);
  if (benchScore !== null) return benchScore > 1 ? +(benchScore / 100).toFixed(4) : benchScore;
  return null;
}

function extractStageProgress(evaluation) {
  const graph = evaluation?.task_graph;
  if (graph && typeof graph === 'object') {
    const stages = Array.isArray(graph.stages) ? graph.stages : Array.isArray(graph.nodes) ? graph.nodes : [];
    if (stages.length) {
      const done = stages.filter(s => s && (
        s.passed === true || s.completed === true || ['passed', 'completed', 'done', 'succeeded'].includes(s.status)
      )).length;
      return {stage_completed: done, stage_total: stages.length, stage_progress: +(done / stages.length).toFixed(4)};
    }
  }
  const checks = Array.isArray(evaluation?.checks) ? evaluation.checks : [];
  const evaluated = checks.filter(c => c && typeof c.passed === 'boolean');
  if (evaluated.length) {
    const done = evaluated.filter(c => c.passed === true).length;
    return {stage_completed: done, stage_total: evaluated.length, stage_progress: +(done / evaluated.length).toFixed(4)};
  }
  return {stage_completed: null, stage_total: null, stage_progress: null};
}

function downsample(points, limit = MAX_SERIES_POINTS) {
  const n = points.length;
  if (n <= limit) return points;
  const idxSet = new Set();
  for (let i = 0; i < limit; i++) idxSet.add(Math.round((i * (n - 1)) / (limit - 1)));
  return [...idxSet].sort((a, b) => a - b).map(i => points[i]);
}

export function scanTrajectoryText(rawText) {
  const kinematics = {
    trajectory_frames: 0, trajectory_duration_s: null, joint_path_length_rad: null,
    mean_joint_speed: null, smoothness_jerk_rms: null, stall_ratio: null, control_tracking_rms: null,
  };
  const safety = {
    peak_actuator_force: null, rms_actuator_force: null, control_energy_proxy: null,
    peak_contacts: null, mean_contacts: null, contact_spike_count: null, contact_scope: null,
  };
  if (typeof rawText !== 'string' || !rawText.trim() || rawText.length > MAX_FALLBACK_TRAJ_CHARS) {
    return {kinematics, safety, series: []};
  }
  let frames = 0, firstT = null, lastT = null, prevT = null, prevQ = null, prevV = null, prevAcc = null, prevContacts = null;
  let pathLength = 0, pathSamples = 0, stallIntervals = 0, speedSum = 0, speedSamples = 0;
  let jerkSqSum = 0, jerkSamples = 0, trackSqSum = 0, trackSamples = 0;
  let forcePeak = null, forceSqSum = 0, forceCount = 0, energySum = 0, energySamples = 0;
  let contactsPeak = null, contactsSum = 0, contactsSamples = 0, contactSpikes = 0, contactScope = null;
  const rawSeries = [];

  for (const line of rawText.split(/\r?\n/)) {
    if (!line.trim()) continue;
    let frame;
    try { frame = JSON.parse(line); } catch { continue; }
    if (!frame || typeof frame !== 'object') continue;
    frames++;
    const t = nonneg(frame.time);
    if (t !== null) {
      if (firstT === null) firstT = t;
      lastT = t;
    }
    const qpos = vec(frame.qpos), qvel = vec(frame.qvel), ctrl = vec(frame.ctrl), forces = vec(frame.actuator_force);
    const dof = ctrl.length && qpos.length >= ctrl.length ? ctrl.length : qpos.length;
    const qArm = dof ? qpos.slice(0, dof) : [];
    const vArm = dof && qvel.length >= dof ? qvel.slice(0, dof) : qvel;
    const dt = t !== null && prevT !== null && t > prevT + 1e-6 ? t - prevT : null;

    if (qArm.length && prevQ && qArm.length === prevQ.length) {
      let sq = 0;
      for (let i = 0; i < qArm.length; i++) { const d = qArm[i] - prevQ[i]; sq += d * d; }
      const dq = Math.sqrt(sq);
      pathLength += dq; pathSamples++;
      if (dq < 1e-3) stallIntervals++;
    }

    let velRms = null;
    if (vArm.length) {
      let vSq = 0;
      for (let i = 0; i < vArm.length; i++) vSq += vArm[i] * vArm[i];
      velRms = Math.sqrt(vSq / vArm.length);
      speedSum += Math.sqrt(vSq); speedSamples++;
      if (dt !== null && dt >= 1e-4 && prevV && vArm.length === prevV.length) {
        const acc = vArm.map((v, i) => (v - prevV[i]) / dt);
        if (prevAcc && acc.length === prevAcc.length) {
          let jSq = 0;
          for (let i = 0; i < acc.length; i++) { const j = (acc[i] - prevAcc[i]) / dt; jSq += j * j; }
          const jRms = Math.sqrt(jSq / acc.length);
          if (Number.isFinite(jRms) && jRms < 1e6) { jerkSqSum += jRms * jRms; jerkSamples++; }
        }
        prevAcc = acc;
      } else prevAcc = null;
      prevV = vArm;
    } else { prevV = null; prevAcc = null; }

    if (ctrl.length && qpos.length >= ctrl.length) {
      let eSq = 0;
      for (let i = 0; i < ctrl.length; i++) { const d = ctrl[i] - qpos[i]; eSq += d * d; }
      trackSqSum += eSq / ctrl.length; trackSamples++;
    }

    let forceRmsFrame = null;
    if (forces.length) {
      let fMax = 0, fSq = 0;
      for (let i = 0; i < forces.length; i++) { const a = Math.abs(forces[i]); if (a > fMax) fMax = a; fSq += forces[i] * forces[i]; }
      forcePeak = forcePeak === null ? fMax : Math.max(forcePeak, fMax);
      forceSqSum += fSq; forceCount += forces.length;
      forceRmsFrame = Math.sqrt(fSq / forces.length);
      if (dt !== null) { energySum += fSq * dt; energySamples++; }
    }

    const contacts = Number.isInteger(frame.contacts) && frame.contacts >= 0 ? frame.contacts : null;
    if (contacts !== null) {
      contactsPeak = contactsPeak === null ? contacts : Math.max(contactsPeak, contacts);
      contactsSum += contacts; contactsSamples++;
      if (prevContacts !== null && contacts - prevContacts >= 4) contactSpikes++;
      prevContacts = contacts;
    }
    if (!contactScope && typeof frame.contact_scope === 'string' && frame.contact_scope) contactScope = frame.contact_scope;

    const ev = frame.evaluation && typeof frame.evaluation === 'object' ? frame.evaluation : {};
    let prog = extractQScore(ev, null);
    if (prog === null && ev.success === true) prog = 1;
    if (prog === null) prog = extractStageProgress(ev).stage_progress;

    if (t !== null && (prog !== null || forceRmsFrame !== null || contacts !== null || velRms !== null)) {
      rawSeries.push({
        t: +(t - firstT).toFixed(3),
        progress: prog !== null ? +prog.toFixed(4) : null,
        force_rms: forceRmsFrame !== null ? +forceRmsFrame.toFixed(3) : null,
        contacts,
        vel_rms: velRms !== null ? +velRms.toFixed(4) : null,
      });
    }
    if (qArm.length) prevQ = qArm;
    if (t !== null) prevT = t;
  }

  kinematics.trajectory_frames = frames;
  if (firstT !== null && lastT !== null && lastT >= firstT) kinematics.trajectory_duration_s = +(lastT - firstT).toFixed(3);
  if (pathSamples > 0) {
    kinematics.joint_path_length_rad = +pathLength.toFixed(4);
    kinematics.stall_ratio = +(stallIntervals / pathSamples).toFixed(4);
  }
  if (speedSamples > 0) kinematics.mean_joint_speed = +(speedSum / speedSamples).toFixed(4);
  if (jerkSamples > 0) kinematics.smoothness_jerk_rms = +Math.sqrt(jerkSqSum / jerkSamples).toFixed(3);
  if (trackSamples > 0) kinematics.control_tracking_rms = +Math.sqrt(trackSqSum / trackSamples).toFixed(4);
  if (forcePeak !== null) safety.peak_actuator_force = +forcePeak.toFixed(3);
  if (forceCount > 0) safety.rms_actuator_force = +Math.sqrt(forceSqSum / forceCount).toFixed(3);
  if (energySamples > 0) safety.control_energy_proxy = +energySum.toFixed(3);
  if (contactsSamples > 0) {
    safety.peak_contacts = contactsPeak;
    safety.mean_contacts = +(contactsSum / contactsSamples).toFixed(2);
    safety.contact_spike_count = contactSpikes;
  }
  safety.contact_scope = contactScope;
  return {kinematics, safety, series: downsample(rawSeries)};
}

export function classifyFailureClient({status, success, message, evaluation, task, kinematics, reliability, limitReached}) {
  const make = (category, detail) => ({category, label: (FAILURE_META[category] || FAILURE_META.unverified).label, detail});
  if (success === true && !['error', 'failed', 'stopped', 'cancelled', 'interrupted', 'blocked'].includes(status)) {
    return make('success', '已通过环境物理验收。');
  }
  if (['stopped', 'cancelled', 'canceled', 'interrupted'].includes(status) && limitReached !== 'max_wall_time') {
    return make('stopped_or_cancelled', '运行在结束前被手动停止或服务中断。');
  }
  if (['error', 'failed', 'blocked'].includes(status)) {
    if (reliability.ik_rejections > 0 && message && IK_PATTERN.test(message)) {
      return make('ik_or_control_blocked', `发生 ${reliability.ik_rejections} 次 IK / 动作受阻导致终止。`);
    }
    return make('runtime_or_api_error', message ? String(message).trim().slice(0, 120) : '模型调用、工具或仿真运行时发生异常。');
  }
  if (status === 'timed_out' || ['max_wall_time', 'max_sim_time', 'max_steps'].includes(limitReached)) {
    const stall = kinematics.stall_ratio;
    return make('timeout_or_stall', `达到预设预算上限前未通过验收${stall != null ? `，停滞占比 ${Math.round(stall * 100)}%` : ''}。`);
  }
  if (task.ever_success) {
    const hold = task.hold_s != null && task.required_hold_s != null
      ? `（稳定保持 ${task.hold_s.toFixed(2)} / ${task.required_hold_s.toFixed(2)} s）` : '';
    return make('grasp_or_stability_loss', `过程中曾满足成功条件但终局失稳${hold}。`);
  }
  if (task.false_completion_claims > 0) {
    return make('false_completion', `模型自报完成被环境拒绝 ${task.false_completion_claims} 次。`);
  }
  if (reliability.ik_rejections >= 2) {
    return make('ik_or_control_blocked', `执行期间累计 ${reliability.ik_rejections} 次 IK 不可达或动作受阻。`);
  }
  if (kinematics.stall_ratio != null && kinematics.stall_ratio >= 0.72) {
    return make('timeout_or_stall', `轨迹停滞占比达 ${Math.round(kinematics.stall_ratio * 100)}%，机械臂长时间无有效位移。`);
  }
  if (success === false) {
    const reasons = Array.isArray(evaluation?.failure_reasons) ? evaluation.failure_reasons : [];
    if (reasons.length) return make('incomplete_progress', String(reasons[0]).slice(0, 120));
    if (task.stage_progress != null) return make('incomplete_progress', `子阶段达成 ${task.stage_completed} / ${task.stage_total} 项。`);
    if (task.q_score != null) return make('incomplete_progress', `最终进度得分 ${task.q_score.toFixed(3)}，未达到完整验收标准。`);
    return make('incomplete_progress', '终局状态未满足环境物理判据。');
  }
  return make('unverified', '缺少有效环境验收结论。');
}

export function computeRoboticsMetricsFallback(analysis = {}, run = {}, events = [], trajectoryText = null) {
  const metrics = analysis.metrics || run.metrics || {};
  const evaluation = metrics.evaluation || analysis.evaluation || run.evaluation || {};
  const success = typeof metrics.success === 'boolean' ? metrics.success : (typeof evaluation.success === 'boolean' ? evaluation.success : null);
  const stages = extractStageProgress(evaluation);
  const qScore = extractQScore(evaluation, analysis);
  const verifications = Array.isArray(analysis.completion_verifications)
    ? analysis.completion_verifications
    : events.filter(e => e?.event === 'completion_verification').map(e => e.data || {});
  const falseClaims = verifications.filter(c => c && (
    c.accepted === false || c.verified === false || c.passed === false || c.evaluation?.success === false
  )).length;

  const task = {
    success,
    q_score: qScore !== null ? +qScore.toFixed(4) : null,
    ...stages,
    hold_s: nonneg(evaluation.hold_s),
    required_hold_s: nonneg(evaluation.required_hold_s),
    ever_success: evaluation.ever_success === true,
    completion_claims: verifications.length,
    false_completion_claims: falseClaims,
  };

  let ikRejections = 0, replanCount = 0, toolErrorCount = 0, recoveryAttempts = Number(analysis.recovery_attempts) || 0;
  const distinctRounds = new Set();
  let limitReached = typeof analysis.limit_reached === 'string' ? analysis.limit_reached : (typeof run.limit_reached === 'string' ? run.limit_reached : null);
  for (const event of events) {
    const kind = event?.event, data = event?.data && typeof event.data === 'object' ? event.data : {};
    const r = data.round ?? data.step;
    if (Number.isInteger(r) && r > 0) distinctRounds.add(r);
    if (kind === 'replan_trigger') replanCount++;
    else if (kind === 'tool_error' || kind === 'execution_error') {
      toolErrorCount++;
      if (IK_PATTERN.test(String(data.message || data.error || data.result || ''))) ikRejections++;
    } else if (kind === 'ik_rejected' || kind === 'ik_unreachable' || kind === 'action_rejected') {
      ikRejections++;
    } else if (kind === 'action' && (data.ik_ok === false || data.accepted === false || data.reachable === false || IK_PATTERN.test(String(data.error || data.warning || '')))) {
      ikRejections++;
    } else if (kind === 'budget_exhausted' && !limitReached && typeof data.budget === 'string') {
      limitReached = data.budget.startsWith('max_') ? data.budget : 'max_' + data.budget;
    }
  }

  const traj = trajectoryText != null ? scanTrajectoryText(trajectoryText) : {
    kinematics: {
      trajectory_frames: Number.isInteger(run.artifacts?.trajectory_frames) ? run.artifacts.trajectory_frames : 0,
      trajectory_duration_s: null, joint_path_length_rad: null, mean_joint_speed: null,
      smoothness_jerk_rms: null, stall_ratio: null, control_tracking_rms: null,
    },
    safety: {
      peak_actuator_force: null, rms_actuator_force: null, control_energy_proxy: null,
      peak_contacts: null, mean_contacts: null, contact_spike_count: null, contact_scope: null,
    },
    series: [],
  };

  const wallTimeS = nonneg(analysis.elapsed_s) ?? nonneg(metrics.wall_time_s) ?? nonneg(run.elapsed_s);
  const simTimeS = nonneg(metrics.sim_time_s) ?? traj.kinematics.trajectory_duration_s;
  const envSteps = Number.isInteger(metrics.environment_steps) && metrics.environment_steps >= 0 ? metrics.environment_steps : null;
  const total = analysis.total || {};
  const infComplete = nonneg(total.inference_s) ?? nonneg(metrics.inference_s);
  const infKnown = nonneg(total.known_inference_s);
  const inferenceS = infComplete ?? (infKnown && infKnown > 0 ? infKnown : null);
  const rounds = Array.isArray(analysis.rounds) ? analysis.rounds : [];
  const callLatencies = rounds.map(r => nonneg(r?.inference_s)).filter(v => v !== null);
  const meanInf = callLatencies.length ? +(callLatencies.reduce((a, b) => a + b, 0) / callLatencies.length).toFixed(3) : nonneg(metrics.mean_inference_s);
  const p50Inf = percentile(callLatencies, 0.5);
  const p95Inf = percentile(callLatencies, 0.95);
  const actionRounds = distinctRounds.size || rounds.length || (Number.isInteger(total.calls) ? total.calls : 0);

  const timing = {
    wall_time_s: wallTimeS !== null ? +wallTimeS.toFixed(3) : null,
    sim_time_s: simTimeS !== null ? +simTimeS.toFixed(3) : null,
    environment_steps: envSteps,
    inference_s: inferenceS !== null ? +inferenceS.toFixed(3) : null,
    inference_complete: infComplete !== null,
    non_inference_s: wallTimeS !== null && inferenceS !== null ? +Math.max(0, wallTimeS - inferenceS).toFixed(3) : null,
    inference_share: wallTimeS !== null && wallTimeS > 0 && inferenceS !== null ? +Math.min(1, inferenceS / wallTimeS).toFixed(4) : null,
    sim_realtime_factor: wallTimeS !== null && wallTimeS > 0 && simTimeS !== null ? +(simTimeS / wallTimeS).toFixed(4) : null,
    mean_inference_s: meanInf,
    p50_inference_s: p50Inf !== null ? +p50Inf.toFixed(3) : null,
    p95_inference_s: p95Inf !== null ? +p95Inf.toFixed(3) : null,
    action_rounds: actionRounds,
    effective_control_hz: actionRounds > 0 && wallTimeS !== null && wallTimeS > 0 ? +(actionRounds / wallTimeS).toFixed(3) : null,
  };

  const reliability = {
    ik_rejections: ikRejections,
    replan_count: replanCount,
    tool_error_count: toolErrorCount,
    recovery_attempts: recoveryAttempts,
    self_recovered: Boolean(success === true && (ikRejections + replanCount + toolErrorCount + recoveryAttempts) > 0),
  };

  const failure = classifyFailureClient({
    status: analysis.status || run.status,
    success,
    message: analysis.message || analysis.error || run.message,
    evaluation,
    task,
    kinematics: traj.kinematics,
    reliability,
    limitReached,
  });

  return {
    schema_version: 'tieract-robotics-metrics-v1',
    trajectory_included: trajectoryText != null,
    task,
    timing,
    kinematics: traj.kinematics,
    safety: traj.safety,
    reliability,
    failure,
    series: traj.series,
  };
}

let roboticsEndpointAvailable;

export async function fetchRunRobotics(runId, fetcher, signal, fallbackSummary = null) {
  const id = encodeURIComponent(runId);
  const fetchText = async path => {
    const res = await fetcher(path, {signal});
    if (!res.ok) return null;
    return res.text();
  };
  const fetchJson = async path => {
    const res = await fetcher(path, {signal});
    if (res.status === 404) {
      let detail = null;
      try { detail = (await res.json())?.detail; } catch { /* ignore */ }
      return {notFound: true, routeMissing: !detail || detail === 'Not Found'};
    }
    if (!res.ok) throw new Error('HTTP ' + res.status);
    return {data: await res.json()};
  };

  if (roboticsEndpointAvailable !== false) {
    try {
      const res = await fetchJson(`/api/runs/${id}/robotics`);
      if (res.notFound) {
        if (res.routeMissing) roboticsEndpointAvailable = false;
      } else if (res.data?.schema_version) {
        roboticsEndpointAvailable = true;
        return res.data;
      }
    } catch (err) {
      if (signal?.aborted) throw err;
    }
  }

  // Graceful fallback for older pinned workspace containers without /robotics route
  let summary = fallbackSummary;
  if (!summary) {
    try {
      const res = await fetchJson(`/api/runs/${id}/artifact/summary.json`);
      summary = res.data || {};
    } catch { summary = {}; }
  }
  let events = [];
  try {
    const res = await fetchJson(`/api/runs/${id}/events?limit=200`);
    if (Array.isArray(res.data)) events = res.data;
    else if (Array.isArray(res.data?.events)) events = res.data.events;
  } catch { /* optional */ }
  let trajText = null;
  try {
    trajText = await fetchText(`/api/runs/${id}/artifact/trajectory.jsonl`);
  } catch { trajText = null; }
  return computeRoboticsMetricsFallback(summary, summary, events, trajText);
}

// Crisp, overlap-free SVG area/line chart with strict coordinate padding and
// at most 3 Y ticks & 4 X ticks so labels never collide at any viewport width.
export function roboticsLineChartMarkup(series, {field, title, unit = '', color = '#3e63dd', fixedMax = null, integer = false}) {
  const pts = (Array.isArray(series) ? series : [])
    .map(row => ({t: finite(row?.t), v: finite(row?.[field])}))
    .filter(p => p.t !== null && p.v !== null);
  if (!pts.length) {
    return `<div class="robotics-chart-empty">当前运行未记录「${escapeHtml(title)}」逐帧数据。</div>`;
  }
  const W = 460, H = 178;
  const pad = {top: 18, right: 18, bottom: 32, left: 56};
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  const tMin = pts[0].t, tMax = Math.max(pts[pts.length - 1].t, tMin + 0.001);
  const rawMax = Math.max(...pts.map(p => p.v));
  const yMax = fixedMax != null ? Math.max(fixedMax, rawMax) : (rawMax > 0 ? rawMax * 1.12 : 1);
  const yMin = 0;

  const xOf = t => pad.left + ((t - tMin) / (tMax - tMin)) * plotW;
  const yOf = v => pad.top + plotH - ((v - yMin) / (yMax - yMin)) * plotH;
  const fmtY = v => {
    if (integer) return intFmt.format(Math.round(v));
    if (yMax <= 1.2) return v.toFixed(2);
    return v >= 1000 ? `${(v / 1000).toFixed(1)}k` : numFmt.format(v);
  };

  const coords = pts.map(p => [xOf(p.t), yOf(p.v), p]);
  const linePath = coords.map(([x, y], i) => `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
  const baseY = (pad.top + plotH).toFixed(1);
  const areaPath = `${linePath} L${coords[coords.length - 1][0].toFixed(1)},${baseY} L${coords[0][0].toFixed(1)},${baseY} Z`;

  const yTicks = [0, 0.5, 1].map(r => {
    const val = yMin + (yMax - yMin) * r;
    const y = yOf(val);
    return `<line x1="${pad.left}" y1="${y.toFixed(1)}" x2="${W - pad.right}" y2="${y.toFixed(1)}" class="robotics-grid-line" />`
      + `<text x="${pad.left - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" stroke="none" class="robotics-axis-label">${escapeHtml(fmtY(val))}</text>`;
  }).join('');

  const xCount = pts.length === 1 ? 1 : Math.min(4, pts.length);
  const tSpan = tMax - tMin;
  const xDec = tSpan < 1 ? 2 : tSpan < 10 ? 1 : 0;
  const xTicks = Array.from({length: xCount}, (_, i) => {
    const frac = xCount === 1 ? 0 : i / (xCount - 1);
    const tVal = tMin + tSpan * frac;
    const x = xOf(tVal);
    const anchor = i === 0 ? 'start' : i === xCount - 1 ? 'end' : 'middle';
    return `<text x="${x.toFixed(1)}" y="${H - 8}" text-anchor="${anchor}" stroke="none" class="robotics-axis-label">${tVal.toFixed(xDec)}s</text>`;
  }).join('');

  const dots = coords.map(([x, y, p]) =>
    `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.2" fill="#ffffff" stroke="${color}" stroke-width="2"><title>t = ${p.t.toFixed(2)} s · ${escapeHtml(title)}: ${escapeHtml(fmtY(p.v))}${unit ? ' ' + escapeHtml(unit) : ''}</title></circle>`
  ).join('');

  return `<svg class="robotics-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet" role="img" aria-label="${escapeHtml(title)} 趋势图">`
    + yTicks
    + `<path d="${areaPath}" fill="${color}" fill-opacity="0.11" stroke="none" />`
    + `<path d="${linePath}" fill="none" stroke="${color}" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round" />`
    + dots
    + xTicks
    + `</svg>`;
}

function fmtSec(v) { return finite(v) === null ? '未记录' : `${v.toFixed(v >= 10 ? 1 : 2)} s`; }
function fmtPct(v) { return finite(v) === null ? '未记录' : `${(v * 100).toFixed(1)}%`; }

export function renderSingleRunRobotics(container, robotics) {
  if (!container) return;
  if (!robotics || typeof robotics !== 'object') {
    container.hidden = true;
    container.replaceChildren();
    return;
  }
  const task = robotics.task || {};
  const timing = robotics.timing || {};
  const kin = robotics.kinematics || {};
  const safety = robotics.safety || {};
  const rel = robotics.reliability || {};
  const fail = robotics.failure || {category: 'unverified', label: '验收待确认', detail: ''};
  const meta = FAILURE_META[fail.category] || FAILURE_META.unverified;
  const series = Array.isArray(robotics.series) ? robotics.series : [];

  container.hidden = false;

  const progressVal = task.q_score != null
    ? `Q ${task.q_score.toFixed(3)}`
    : task.stage_total != null
      ? `${task.stage_completed} / ${task.stage_total} 阶段`
      : task.success === true ? '100%' : task.success === false ? '未达标' : '未记录';
  const progressSub = task.hold_s != null && task.required_hold_s != null
    ? `稳定保持 ${task.hold_s.toFixed(2)} / ${task.required_hold_s.toFixed(2)} s`
    : task.ever_success && task.success !== true ? '过程中曾达标后失稳' : '物理判据进度';

  const kpis = [
    {
      label: '仿真物理时长',
      value: fmtSec(timing.sim_time_s),
      sub: timing.sim_realtime_factor != null
        ? `实时倍率 ${timing.sim_realtime_factor.toFixed(2)}×`
        : timing.environment_steps != null ? `环境步数 ${intFmt.format(timing.environment_steps)}` : '引擎推进时长',
    },
    {
      label: '细粒度进度 / Q 分',
      value: progressVal,
      sub: progressSub,
    },
    {
      label: '关节总行程',
      value: kin.joint_path_length_rad != null ? `${numFmt.format(kin.joint_path_length_rad)} rad` : '未记录',
      sub: kin.stall_ratio != null ? `停滞占比 ${fmtPct(kin.stall_ratio)}` : (kin.trajectory_frames ? `共 ${intFmt.format(kin.trajectory_frames)} 帧轨迹` : '无逐帧轨迹'),
    },
    {
      label: '运动平滑度 (Jerk)',
      value: kin.smoothness_jerk_rms != null ? `${numFmt.format(kin.smoothness_jerk_rms)} rad/s³` : '未记录',
      sub: kin.control_tracking_rms != null ? `跟踪偏差 ${kin.control_tracking_rms.toFixed(3)} rad` : '数值越低越平顺',
    },
    {
      label: '峰值执行器力矩',
      value: safety.peak_actuator_force != null ? `${numFmt.format(safety.peak_actuator_force)} N·m` : '未记录',
      sub: safety.rms_actuator_force != null ? `RMS ${numFmt.format(safety.rms_actuator_force)} N·m` : '动力学负载',
    },
    {
      label: '物理接触统计',
      value: safety.peak_contacts != null ? `峰值 ${intFmt.format(safety.peak_contacts)}` : '未记录',
      sub: safety.mean_contacts != null
        ? `均值 ${safety.mean_contacts.toFixed(1)} · 尖峰 ${intFmt.format(safety.contact_spike_count || 0)} 次`
        : '接触检测未上报',
    },
    {
      label: '闭环频率 / 延迟',
      value: timing.effective_control_hz != null ? `${timing.effective_control_hz.toFixed(2)} Hz` : '未记录',
      sub: timing.p95_inference_s != null
        ? `单轮 P50 ${timing.p50_inference_s.toFixed(2)}s · P95 ${timing.p95_inference_s.toFixed(2)}s`
        : timing.mean_inference_s != null ? `均耗时 ${timing.mean_inference_s.toFixed(2)}s` : '闭环响应速率',
    },
    {
      label: '控制可靠性与纠错',
      value: rel.self_recovered ? '自恢复成功' : `${intFmt.format(rel.ik_rejections || 0)} IK阻 · ${intFmt.format(task.false_completion_claims || 0)} 误报`,
      sub: `重规划 ${intFmt.format(rel.replan_count || 0)} · 工具错 ${intFmt.format(rel.tool_error_count || 0)} · 恢复 ${intFmt.format(rel.recovery_attempts || 0)}`,
    },
  ];

  // Latency Breakdown Bar (never puts text inside narrow segments!)
  let breakdownHtml = '';
  if (timing.wall_time_s != null && timing.wall_time_s > 0 && timing.inference_s != null) {
    const infPct = Math.max(0, Math.min(100, (timing.inference_share ?? (timing.inference_s / timing.wall_time_s)) * 100));
    const otherPct = Math.max(0, 100 - infPct);
    breakdownHtml = `<div class="robotics-breakdown">
      <div class="robotics-breakdown-head">
        <strong>闭环耗时结构拆解</strong>
        <span>总墙钟 ${fmtSec(timing.wall_time_s)}${timing.sim_time_s != null ? ` · 仿真推进 ${fmtSec(timing.sim_time_s)}` : ''}</span>
      </div>
      <div class="robotics-bar-track" role="img" aria-label="模型推理占比 ${infPct.toFixed(1)}%，仿真与系统开销占比 ${otherPct.toFixed(1)}%">
        <span class="robotics-bar-seg seg-inf" data-bar-width="${infPct.toFixed(2)}%"></span>
        <span class="robotics-bar-seg seg-exec" data-bar-width="${otherPct.toFixed(2)}%"></span>
      </div>
      <div class="robotics-bar-legend">
        <span><i class="seg-inf"></i>模型推理：<strong>${fmtSec(timing.inference_s)}</strong>（${infPct.toFixed(1)}%${timing.inference_complete ? '' : ' · 已知部分'}）</span>
        <span><i class="seg-exec"></i>仿真执行与系统开销：<strong>${fmtSec(timing.non_inference_s)}</strong>（${otherPct.toFixed(1)}%）</span>
      </div>
    </div>`;
  }

  // Trajectory Charts Section (clean 2-card responsive grid + channel switcher for dynamics)
  const hasProgress = series.some(p => finite(p.progress) !== null);
  const hasForce = series.some(p => finite(p.force_rms) !== null);
  const hasContacts = series.some(p => finite(p.contacts) !== null);
  const hasVel = series.some(p => finite(p.vel_rms) !== null);
  const hasAnyChart = hasProgress || hasForce || hasContacts || hasVel;

  const dynChannels = [
    hasForce ? {key: 'force_rms', label: '力矩 RMS', title: '执行器力矩 RMS', unit: 'N·m', color: '#4f46e5', integer: false} : null,
    hasContacts ? {key: 'contacts', label: '接触数', title: '物理接触数量', unit: '个', color: '#d97706', integer: true} : null,
    hasVel ? {key: 'vel_rms', label: '关节速度', title: '关节速度 RMS', unit: 'rad/s', color: '#0891b2', integer: false} : null,
  ].filter(Boolean);

  const primaryChart = hasProgress
    ? {field: 'progress', title: '任务进度 / Q 分随仿真时间', unit: '', color: '#059669', fixedMax: 1, integer: false}
    : {field: 'vel_rms', title: '关节运动速度 RMS 随仿真时间', unit: 'rad/s', color: '#0891b2', fixedMax: null, integer: false};

  const defaultDyn = dynChannels[0] || {key: 'force_rms', label: '力矩 RMS', title: '执行器力矩 RMS', unit: 'N·m', color: '#4f46e5', integer: false};

  const chartsHtml = hasAnyChart ? `<div class="robotics-charts-grid">
    <div class="robotics-chart-card">
      <div class="robotics-chart-head"><strong>${escapeHtml(primaryChart.title)}</strong><span>${intFmt.format(kin.trajectory_frames || series.length)} 帧采样</span></div>
      ${roboticsLineChartMarkup(series, primaryChart)}
    </div>
    <div class="robotics-chart-card" data-dyn-card>
      <div class="robotics-chart-head">
        <strong data-dyn-title>${escapeHtml(defaultDyn.title)}</strong>
        ${dynChannels.length > 1 ? `<div class="robotics-channel-switch" role="group" aria-label="动力学曲线切换">${dynChannels.map((ch, idx) => `<button type="button" data-dyn-ch="${ch.key}" aria-pressed="${idx === 0 ? 'true' : 'false'}">${escapeHtml(ch.label)}</button>`).join('')}</div>` : ''}
      </div>
      <div data-dyn-plot>${roboticsLineChartMarkup(series, {field: defaultDyn.key, title: defaultDyn.title, unit: defaultDyn.unit, color: defaultDyn.color, integer: defaultDyn.integer})}</div>
    </div>
  </div>` : '';

  container.innerHTML = `<div class="robotics-panel-head">
      <div>
        <h3>机器人物理与闭环分析</h3>
        <p class="robotics-diagnosis">${escapeHtml(fail.detail || '基于已归档的物理轨迹与闭环事件自动提取。')}</p>
      </div>
      <span class="robotics-failure-pill" data-tone="${escapeHtml(meta.tone)}">${escapeHtml(fail.label)}</span>
    </div>
    <dl class="robotics-kpi-grid">${kpis.map(item => `<div class="robotics-kpi-card"><dt>${escapeHtml(item.label)}</dt><dd>${escapeHtml(item.value)}</dd><small>${escapeHtml(item.sub)}</small></div>`).join('')}</dl>
    ${breakdownHtml}
    ${chartsHtml}`;

  for (const seg of container.querySelectorAll('[data-bar-width]')) {
    seg.style.width = seg.dataset.barWidth;
  }

  if (dynChannels.length > 1) {
    const map = new Map(dynChannels.map(ch => [ch.key, ch]));
    const plotHost = container.querySelector('[data-dyn-plot]');
    const titleNode = container.querySelector('[data-dyn-title]');
    for (const btn of container.querySelectorAll('[data-dyn-ch]')) {
      btn.addEventListener('click', () => {
        const ch = map.get(btn.dataset.dynCh);
        if (!ch || !plotHost || !titleNode) return;
        for (const peer of container.querySelectorAll('[data-dyn-ch]')) {
          peer.setAttribute('aria-pressed', String(peer === btn));
        }
        titleNode.textContent = ch.title;
        plotHost.innerHTML = roboticsLineChartMarkup(series, {
          field: ch.key, title: ch.title, unit: ch.unit, color: ch.color, integer: ch.integer,
        });
      });
    }
  }
}
