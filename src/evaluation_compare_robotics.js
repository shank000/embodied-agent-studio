// Statistical leaderboard, Pareto frontier scatter plot, physical dynamics
// comparison, failure-mode taxonomy, and CSV/JSON/LaTeX export for Batch Compare.
import {FAILURE_META} from './robotics_charts.js';

const SERIES_COLORS = ['#3e63dd', '#0f9d76', '#d97706', '#7c3aed', '#e11d48', '#0891b2', '#4f46e5', '#65a30d'];
const FAILURE_ORDER = [
  'success', 'incomplete_progress', 'grasp_or_stability_loss', 'false_completion',
  'ik_or_control_blocked', 'timeout_or_stall', 'runtime_or_api_error', 'stopped_or_cancelled', 'unverified',
];

const numFmt = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 2});
const intFmt = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 0});
const pctFmt = new Intl.NumberFormat('zh-CN', {style: 'percent', maximumFractionDigits: 1});

function finite(v) {
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}

function median(values) {
  const valid = values.filter(v => finite(v) !== null);
  if (!valid.length) return null;
  const s = [...valid].sort((a, b) => a - b);
  const mid = Math.floor(s.length / 2);
  return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
}

function mean(values) {
  const valid = values.filter(v => finite(v) !== null);
  if (!valid.length) return null;
  return valid.reduce((a, b) => a + b, 0) / valid.length;
}

function escapeHtml(v) {
  return String(v ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

export function seriesColor(index) {
  return SERIES_COLORS[index % SERIES_COLORS.length];
}

// 95% Wilson score confidence interval for binomial proportion k / n
export function wilsonInterval(k, n, z = 1.959963984540054) {
  if (!Number.isInteger(n) || n <= 0 || !Number.isInteger(k) || k < 0 || k > n) return null;
  const p = k / n;
  const z2 = z * z;
  const denom = 1 + z2 / n;
  const center = (p + z2 / (2 * n)) / denom;
  const half = (z * Math.sqrt((p * (1 - p) + z2 / (4 * n)) / n)) / denom;
  return {
    rate: p,
    low: Math.max(0, center - half),
    high: Math.min(1, center + half),
  };
}

// Exact two-sided McNemar binomial p-value for discordant paired counts (b, c)
export function mcnemarExactP(b, c) {
  const n = b + c;
  if (n <= 0) return 1;
  const k = Math.min(b, c);
  if (n > 200) {
    // Continuity-corrected chi-square normal tail approximation for huge n
    const stat = Math.pow(Math.max(0, Math.abs(b - c) - 1), 2) / n;
    const z = Math.sqrt(stat);
    // Complementary error function approximation
    const t = 1 / (1 + 0.3275911 * (z / Math.SQRT2));
    const poly = t * (0.254829592 + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429))));
    return Math.min(1, Math.max(0, poly * Math.exp(-(stat / 2))));
  }
  // Exact log-space binomial tail sum: 2 * sum_{i=0..k} C(n,i) * 0.5^n
  const logFact = [0];
  for (let i = 1; i <= n; i++) logFact.push(logFact[i - 1] + Math.log(i));
  const ln2n = n * Math.log(2);
  let tail = 0;
  for (let i = 0; i <= k; i++) {
    const logProb = logFact[n] - logFact[i] - logFact[n - i] - ln2n;
    tail += Math.exp(logProb);
  }
  return Math.min(1, Math.max(0, 2 * tail));
}

function fallbackFailureCategory(run) {
  if (run.outcome === 'passed') return 'success';
  if (run.outcome === 'timedOut') return 'timeout_or_stall';
  if (run.outcome === 'errors') return 'runtime_or_api_error';
  if (run.outcome === 'skipped') return 'stopped_or_cancelled';
  if (run.outcome === 'unverified') return 'unverified';
  if (run.everSuccess) return 'grasp_or_stability_loss';
  return 'incomplete_progress';
}

export function summarizeMethods(report, roboticsByRun = null) {
  const series = Array.isArray(report?.series) ? report.series : [];
  const tasks = Array.isArray(report?.tasks) ? report.tasks : [];
  const knownOutcome = new Set(['passed', 'notPassed', 'timedOut']);

  const rows = series.map((method, index) => {
    let pairedPasses = 0, pairedValid = 0, totalPassed = 0, totalPlanned = 0;
    let wins = 0, ties = 0, losses = 0;
    const wallTimes = [], simTimes = [], tokenVals = [], costVals = [], qVals = [];
    const pathVals = [], jerkVals = [], peakForceVals = [], peakContactVals = [], infShareVals = [], hzVals = [];
    let ikRejections = 0, replanCount = 0, falseClaims = 0, selfRecovered = 0, roboticsSamples = 0;
    const failureCounts = Object.fromEntries(FAILURE_ORDER.map(k => [k, 0]));
    const failedRuns = [];

    for (const task of tasks) {
      const cell = task.cells?.[index];
      const baseCell = task.cells?.[0];
      if (!cell) continue;
      pairedPasses += cell.pairedPasses || 0;
      pairedValid += cell.pairedValid || 0;
      totalPassed += cell.passed || 0;
      totalPlanned += cell.planned || 0;

      const runs = Array.isArray(cell.runs) ? cell.runs : [];
      const baseRuns = Array.isArray(baseCell?.runs) ? baseCell.runs : [];

      runs.forEach((run, rIdx) => {
        if (index > 0 && baseRuns[rIdx]) {
          const a = run.outcome, b = baseRuns[rIdx].outcome;
          if (knownOutcome.has(a) && knownOutcome.has(b)) {
            const aPass = a === 'passed', bPass = b === 'passed';
            if (aPass && !bPass) wins++;
            else if (!aPass && bPass) losses++;
            else ties++;
          }
        }
        if (finite(run.wallTimeS) !== null) wallTimes.push(run.wallTimeS);
        if (finite(run.tokens) !== null && !run.partialTokens) tokenVals.push(run.tokens);
        if (finite(run.costUsd) !== null) costVals.push(run.costUsd);

        const rob = roboticsByRun && run.runId && Object.hasOwn(roboticsByRun, run.runId) ? roboticsByRun[run.runId] : null;
        const simS = finite(rob?.timing?.sim_time_s) ?? finite(run.simTimeS);
        if (simS !== null) simTimes.push(simS);
        const qVal = finite(rob?.task?.q_score) ?? finite(run.qScore);
        if (qVal !== null) qVals.push(qVal);

        let category = rob?.failure?.category || fallbackFailureCategory(run);
        if (!(category in failureCounts)) category = 'unverified';
        failureCounts[category]++;
        if (category !== 'success') {
          failedRuns.push({
            runId: run.runId,
            taskLabel: task.label,
            seed: run.seed,
            repeat: run.repeat,
            category,
            detail: rob?.failure?.detail || run.error || (FAILURE_META[category]?.label || ''),
          });
        }

        if (rob) {
          roboticsSamples++;
          if (finite(rob.kinematics?.joint_path_length_rad) !== null) pathVals.push(rob.kinematics.joint_path_length_rad);
          if (finite(rob.kinematics?.smoothness_jerk_rms) !== null) jerkVals.push(rob.kinematics.smoothness_jerk_rms);
          if (finite(rob.safety?.peak_actuator_force) !== null) peakForceVals.push(rob.safety.peak_actuator_force);
          if (finite(rob.safety?.peak_contacts) !== null) peakContactVals.push(rob.safety.peak_contacts);
          if (finite(rob.timing?.inference_share) !== null) infShareVals.push(rob.timing.inference_share);
          if (finite(rob.timing?.effective_control_hz) !== null) hzVals.push(rob.timing.effective_control_hz);
          ikRejections += Number(rob.reliability?.ik_rejections) || 0;
          replanCount += Number(rob.reliability?.replan_count) || 0;
          falseClaims += Number(rob.task?.false_completion_claims) || 0;
          if (rob.reliability?.self_recovered) selfRecovered++;
        }
      });
    }

    const ci = wilsonInterval(pairedPasses, pairedValid);
    const costComplete = totalPlanned > 0 && costVals.length === totalPlanned;
    const tokenComplete = totalPlanned > 0 && tokenVals.length === totalPlanned;
    const totalKnownCost = costVals.length ? costVals.reduce((a, b) => a + b, 0) : null;
    const totalKnownTokens = tokenVals.length ? tokenVals.reduce((a, b) => a + b, 0) : null;
    const costPerSuccess = costComplete && totalKnownCost !== null && totalPassed > 0 ? totalKnownCost / totalPassed : null;
    const tokensPerSuccess = tokenComplete && totalKnownTokens !== null && totalPassed > 0 ? totalKnownTokens / totalPassed : null;

    return {
      index,
      id: method.id,
      label: method.label,
      color: seriesColor(index),
      pairedPasses,
      pairedValid,
      successRate: ci ? ci.rate : null,
      ci,
      totalPassed,
      totalPlanned,
      wins,
      ties,
      losses,
      mcnemarP: index > 0 && (wins + losses > 0) ? mcnemarExactP(wins, losses) : null,
      medianWallS: median(wallTimes),
      medianSimS: median(simTimes),
      medianTokens: median(tokenVals),
      totalKnownCost,
      costPerSuccess,
      tokensPerSuccess,
      meanQScore: mean(qVals),
      roboticsSamples,
      medianPathRad: median(pathVals),
      medianJerk: median(jerkVals),
      medianPeakForce: median(peakForceVals),
      medianPeakContacts: median(peakContactVals),
      medianInferenceShare: median(infShareVals),
      medianControlHz: median(hzVals),
      ikRejections,
      replanCount,
      falseClaims,
      selfRecovered,
      failureCounts,
      failedRuns,
    };
  });

  // Assign rank (1 = highest paired SR, ties broken by lower median wall time)
  const ranked = [...rows].sort((a, b) =>
    (b.successRate ?? -1) - (a.successRate ?? -1)
    || (a.medianWallS ?? Infinity) - (b.medianWallS ?? Infinity)
  );
  ranked.forEach((row, idx) => { row.rank = idx + 1; });
  return rows;
}

// Non-dominated points: maximize y (SR), minimize x (cost/time/tokens)
export function paretoFrontierIndices(points) {
  const optimal = new Set();
  for (const p of points) {
    if (finite(p.x) === null || finite(p.y) === null) continue;
    const dominated = points.some(other =>
      other !== p && finite(other.x) !== null && finite(other.y) !== null
      && other.y >= p.y && other.x <= p.x
      && (other.y > p.y || other.x < p.x)
    );
    if (!dominated) optimal.add(p.index);
  }
  return optimal;
}

function fmtUsd(v) {
  if (finite(v) === null) return '未记录';
  return '$' + v.toFixed(v >= 1 ? 2 : 4);
}

function fmtSec(v) {
  if (finite(v) === null) return '未记录';
  return `${v.toFixed(v >= 10 ? 1 : 2)} s`;
}

function fmtTokens(v) {
  if (finite(v) === null) return '未记录';
  return v >= 10000 ? `${(v / 1000).toFixed(1)}k` : intFmt.format(Math.round(v));
}

export function buildComparisonCsv(report, rows) {
  const esc = v => {
    const s = String(v ?? '');
    return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const header = [
    'Method', 'Rank', 'Paired_Passed', 'Paired_Valid', 'Success_Rate',
    'CI95_Low', 'CI95_High', 'Wins_vs_Base', 'Ties_vs_Base', 'Losses_vs_Base', 'McNemar_p',
    'Median_Wall_s', 'Median_Sim_s', 'Median_Tokens', 'Cost_Per_Success_USD', 'Mean_Q_Score',
    'Median_Path_rad', 'Median_Jerk', 'Median_Peak_Force', 'Median_Peak_Contacts', 'IK_Rejections', 'False_Claims',
  ];
  const lines = [header.map(esc).join(',')];
  for (const r of rows) {
    lines.push([
      r.label, r.rank, r.pairedPasses, r.pairedValid,
      r.successRate != null ? (r.successRate * 100).toFixed(2) + '%' : '',
      r.ci ? (r.ci.low * 100).toFixed(2) + '%' : '',
      r.ci ? (r.ci.high * 100).toFixed(2) + '%' : '',
      r.index === 0 ? '' : r.wins,
      r.index === 0 ? '' : r.ties,
      r.index === 0 ? '' : r.losses,
      r.mcnemarP != null ? r.mcnemarP.toFixed(4) : '',
      r.medianWallS ?? '', r.medianSimS ?? '', r.medianTokens ?? '',
      r.costPerSuccess != null ? r.costPerSuccess.toFixed(6) : '',
      r.meanQScore != null ? r.meanQScore.toFixed(4) : '',
      r.medianPathRad ?? '', r.medianJerk ?? '', r.medianPeakForce ?? '',
      r.medianPeakContacts ?? '', r.roboticsSamples ? r.ikRejections : '',
      r.roboticsSamples ? r.falseClaims : '',
    ].map(esc).join(','));
  }
  return '\uFEFF' + lines.join('\r\n') + '\r\n';
}

export function buildComparisonLatex(rows) {
  const escTex = s => String(s ?? '').replace(/([%&_#$^{}~\\])/g, '\\$1');
  const body = rows.map(r => {
    const sr = r.successRate != null
      ? `${(r.successRate * 100).toFixed(1)}\\%` + (r.ci ? ` \\small{[${(r.ci.low * 100).toFixed(1)}, ${(r.ci.high * 100).toFixed(1)}]}` : '')
      : '--';
    const sim = r.medianSimS != null ? `${r.medianSimS.toFixed(1)}s` : '--';
    const wall = r.medianWallS != null ? `${r.medianWallS.toFixed(1)}s` : '--';
    const tok = r.medianTokens != null ? fmtTokens(r.medianTokens) : '--';
    const cps = r.costPerSuccess != null ? `\\$${r.costPerSuccess.toFixed(3)}` : '--';
    return `${escTex(r.label)} & ${sr} & ${sim} & ${wall} & ${tok} & ${cps} \\\\`;
  }).join('\n');
  return [
    '\\begin{table}[t]',
    '\\centering',
    '\\caption{TierAct Paired Evaluation Summary (95\\% Wilson CI)}',
    '\\begin{tabular}{lccccc}',
    '\\toprule',
    'Method & SR (95\\% CI) & Sim Time & Wall Time & Tokens & Cost/Succ \\\\',
    '\\midrule',
    body,
    '\\bottomrule',
    '\\end{tabular}',
    '\\end{table}',
  ].join('\n');
}

function triggerDownload(doc, filename, content, mime) {
  const view = doc.defaultView;
  if (!view?.Blob || !view?.URL?.createObjectURL) return false;
  const blob = new view.Blob([content], {type: mime});
  const url = view.URL.createObjectURL(blob);
  const a = doc.createElement('a');
  a.href = url;
  a.download = filename;
  doc.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => view.URL.revokeObjectURL(url), 1000);
  return true;
}

function applyDynamicStyles(root) {
  for (const el of root.querySelectorAll('[data-bar-width]')) {
    el.style.width = el.dataset.barWidth;
  }
  for (const el of root.querySelectorAll('[data-swatch-bg]')) {
    el.style.backgroundColor = el.dataset.swatchBg;
  }
}

// Executive Leaderboard Cards ABOVE the tab bar (uses <article>/<dl>, NO <table>)
export function renderLeaderboard(doc, report, rows) {
  const section = doc.createElement('section');
  section.className = 'eval-compare-leaderboard';
  section.setAttribute('aria-label', '方法综合对比总览');

  const head = doc.createElement('div');
  head.className = 'eval-compare-leaderboard-head';
  const title = doc.createElement('h3');
  title.textContent = '方法综合对比总览（95% Wilson 置信区间 · 配对统计）';

  const exportBar = doc.createElement('div');
  exportBar.className = 'eval-compare-export-bar';
  const exportStatus = doc.createElement('span');
  exportStatus.className = 'eval-compare-export-status';
  exportStatus.setAttribute('role', 'status');

  const stamp = new Date().toISOString().slice(0, 10);
  const makeExportBtn = (label, handler) => {
    const b = doc.createElement('button');
    b.type = 'button';
    b.textContent = label;
    b.addEventListener('click', handler);
    return b;
  };
  exportBar.append(
    makeExportBtn('导出 CSV', () => {
      triggerDownload(doc, `tieract-compare-${stamp}.csv`, buildComparisonCsv(report, rows), 'text/csv;charset=utf-8');
      exportStatus.textContent = '已导出 CSV';
    }),
    makeExportBtn('导出 JSON', () => {
      const payload = JSON.stringify({status: report.status, scope: report.scope, summary: rows, tasks: report.tasks}, null, 2);
      triggerDownload(doc, `tieract-compare-${stamp}.json`, payload, 'application/json;charset=utf-8');
      exportStatus.textContent = '已导出 JSON';
    }),
    makeExportBtn('复制 LaTeX 表格', async () => {
      const tex = buildComparisonLatex(rows);
      try {
        if (doc.defaultView?.navigator?.clipboard?.writeText) {
          await doc.defaultView.navigator.clipboard.writeText(tex);
          exportStatus.textContent = '已复制 LaTeX';
          return;
        }
      } catch { /* fallback below */ }
      triggerDownload(doc, `tieract-compare-${stamp}.tex`, tex, 'text/plain;charset=utf-8');
      exportStatus.textContent = '已下载 .tex';
    }),
    exportStatus,
  );
  head.append(title, exportBar);
  section.append(head);

  const grid = doc.createElement('div');
  grid.className = 'eval-compare-cards';
  for (const r of rows) {
    const card = doc.createElement('article');
    card.className = 'eval-compare-method-card';
    card.style.setProperty('--paper-series', r.color);

    const srText = r.successRate != null ? pctFmt.format(r.successRate) : '—';
    const ciText = r.ci
      ? `95% CI [${(r.ci.low * 100).toFixed(1)}%–${(r.ci.high * 100).toFixed(1)}%]`
      : '缺少共同可判定样本';
    const vsText = r.index === 0
      ? '配对基线方法'
      : `胜 ${r.wins} / 平 ${r.ties} / 负 ${r.losses}` + (r.mcnemarP != null ? ` (p=${r.mcnemarP < 0.001 ? '<0.001' : r.mcnemarP.toFixed(3)})` : '');

    card.innerHTML = `<div class="eval-compare-method-card-head">
        <strong>${escapeHtml(r.label)}</strong>
        <span class="eval-compare-rank-badge" data-best="${r.rank === 1 && r.successRate != null ? 'true' : 'false'}">${r.rank === 1 && r.successRate != null ? '#1 领先' : '#' + r.rank}</span>
      </div>
      <div class="eval-compare-sr-hero">
        <strong>${escapeHtml(srText)}</strong>
        <span>${escapeHtml(ciText)}</span>
      </div>
      <div class="eval-compare-sr-track"><span class="eval-compare-sr-fill" data-bar-width="${r.successRate != null ? (r.successRate * 100).toFixed(1) : 0}%"></span></div>
      <dl class="eval-compare-method-stats">
        <div><dt>配对胜负 / 显著性</dt><dd>${escapeHtml(vsText)}</dd></div>
        <div><dt>中位墙钟 / 仿真</dt><dd>${escapeHtml(fmtSec(r.medianWallS))} / ${escapeHtml(fmtSec(r.medianSimS))}</dd></div>
        <div><dt>单次成功成本</dt><dd>${escapeHtml(fmtUsd(r.costPerSuccess))}</dd></div>
        <div><dt>中位 Token / Q 分</dt><dd>${escapeHtml(fmtTokens(r.medianTokens))}${r.meanQScore != null ? ' · Q ' + r.meanQScore.toFixed(3) : ''}</dd></div>
      </dl>`;
    applyDynamicStyles(card);
    grid.append(card);
  }
  section.append(grid);
  return section;
}

// 2D Pareto Frontier Scatter + Statistical Comparison Table
export function renderParetoView(doc, report, rows) {
  const wrap = doc.createElement('div');
  wrap.className = 'eval-compare-view eval-pareto-wrap';

  const axes = [
    {key: 'wall', label: '墙钟耗时 (s)', read: r => r.medianWallS, fmt: fmtSec, unit: 's'},
    {key: 'sim', label: '仿真时长 (s)', read: r => r.medianSimS, fmt: fmtSec, unit: 's'},
    {key: 'tokens', label: '中位 Token', read: r => r.medianTokens, fmt: fmtTokens, unit: 'tokens'},
    {key: 'cost', label: '单次成功费用 (USD)', read: r => r.costPerSuccess, fmt: fmtUsd, unit: 'USD'},
  ];
  let currentAxis = axes.find(a => rows.some(r => finite(a.read(r)) !== null)) || axes[0];

  const controls = doc.createElement('div');
  controls.className = 'eval-pareto-controls';
  const head = doc.createElement('div');
  head.className = 'eval-compare-section-head';
  head.innerHTML = '<h3>帕累托前沿与配对统计</h3><p>越靠左上角（成功率更高、代价更低）越优；图内使用编号圆点配右侧图例，避免长方法名互相遮挡。</p>';

  const axisSwitch = doc.createElement('div');
  axisSwitch.className = 'eval-pareto-axis-switch';
  axisSwitch.setAttribute('role', 'group');
  axisSwitch.setAttribute('aria-label', '帕累托横轴指标');

  const body = doc.createElement('div');
  body.className = 'eval-pareto-layout';

  function paintScatter() {
    for (const btn of axisSwitch.querySelectorAll('button')) {
      btn.setAttribute('aria-pressed', String(btn.dataset.axis === currentAxis.key));
    }
    const pts = rows.map(r => ({index: r.index, row: r, x: currentAxis.read(r), y: r.successRate}));
    const valid = pts.filter(p => finite(p.x) !== null && finite(p.y) !== null);
    const frontier = paretoFrontierIndices(valid);

    const W = 520, H = 264;
    const pad = {top: 22, right: 24, bottom: 40, left: 60};
    const plotW = W - pad.left - pad.right;
    const plotH = H - pad.top - pad.bottom;

    let svgMarkup;
    if (!valid.length) {
      svgMarkup = `<div class="robotics-chart-empty">当前所选方法缺少「${escapeHtml(currentAxis.label)}」或配对成功率数据，可切换其他横轴指标。</div>`;
    } else {
      const xMaxRaw = Math.max(...valid.map(p => p.x));
      const xMinRaw = Math.min(...valid.map(p => p.x));
      const xSpan = Math.max(xMaxRaw - xMinRaw, xMaxRaw * 0.25, 0.001);
      const xLo = Math.max(0, xMinRaw - xSpan * 0.12);
      const xHi = xMaxRaw + xSpan * 0.15;

      const xOf = x => pad.left + ((x - xLo) / (xHi - xLo)) * plotW;
      const yOf = y => pad.top + plotH - y * plotH;

      const yGrid = [0, 0.5, 1].map(v => {
        const y = yOf(v);
        return `<line x1="${pad.left}" y1="${y.toFixed(1)}" x2="${W - pad.right}" y2="${y.toFixed(1)}" class="robotics-grid-line" />`
          + `<text x="${pad.left - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" stroke="none" class="robotics-axis-label">${Math.round(v * 100)}%</text>`;
      }).join('');

      const xGrid = [0, 0.5, 1].map((frac, idx) => {
        const val = xLo + (xHi - xLo) * frac;
        const x = xOf(val);
        const anchor = idx === 0 ? 'start' : idx === 2 ? 'end' : 'middle';
        return `<line x1="${x.toFixed(1)}" y1="${pad.top}" x2="${x.toFixed(1)}" y2="${(pad.top + plotH).toFixed(1)}" class="robotics-grid-line" />`
          + `<text x="${x.toFixed(1)}" y="${H - 12}" text-anchor="${anchor}" stroke="none" class="robotics-axis-label">${escapeHtml(currentAxis.fmt(val))}</text>`;
      }).join('');

      const frontierPts = valid.filter(p => frontier.has(p.index)).sort((a, b) => a.x - b.x);
      const frontierLine = frontierPts.length >= 2
        ? `<path d="${frontierPts.map((p, i) => `${i === 0 ? 'M' : 'L'}${xOf(p.x).toFixed(1)},${yOf(p.y).toFixed(1)}`).join(' ')}" fill="none" stroke="#10b981" stroke-width="2" stroke-dasharray="6 4" />`
        : '';

      const markers = valid.map(p => {
        const cx = xOf(p.x), cy = yOf(p.y), opt = frontier.has(p.index);
        return `<g>
          ${opt ? `<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="14" fill="${p.row.color}" fill-opacity="0.16" stroke="none" />` : ''}
          <circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="10.5" fill="${p.row.color}" stroke="#ffffff" stroke-width="2">
            <title>${escapeHtml(p.row.label)} · SR ${pctFmt.format(p.y)} · ${escapeHtml(currentAxis.label)}: ${escapeHtml(currentAxis.fmt(p.x))}${opt ? '（帕累托前沿）' : ''}</title>
          </circle>
          <text x="${cx.toFixed(1)}" y="${(cy + 4).toFixed(1)}" text-anchor="middle" fill="#ffffff" stroke="none" font-size="11" font-weight="700">${p.index + 1}</text>
        </g>`;
      }).join('');

      svgMarkup = `<svg class="robotics-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet" role="img" aria-label="帕累托前沿：配对成功率 vs ${escapeHtml(currentAxis.label)}">
        ${yGrid}${xGrid}${frontierLine}${markers}
        <text x="${pad.left}" y="13" stroke="none" class="robotics-axis-label" font-weight="600">← 越靠左上越优（高成功率 · 低代价）</text>
      </svg>`;
    }

    const legendItems = rows.map(r => {
      const opt = frontier.has(r.index);
      const xVal = currentAxis.read(r);
      return `<li>
        <span class="eval-pareto-marker" data-swatch-bg="${r.color}">${r.index + 1}</span>
        <div>
          <strong>${escapeHtml(r.label)}${opt ? '<span class="eval-pareto-badge">帕累托前沿</span>' : ''}</strong>
          <small>SR ${r.successRate != null ? pctFmt.format(r.successRate) : '未记录'}${r.ci ? ` [${(r.ci.low * 100).toFixed(1)}%–${(r.ci.high * 100).toFixed(1)}%]` : ''} · ${escapeHtml(currentAxis.label)} ${escapeHtml(currentAxis.fmt(xVal))}</small>
        </div>
      </li>`;
    }).join('');

    body.innerHTML = `<div class="eval-pareto-stage">${svgMarkup}</div><ul class="eval-pareto-legend">${legendItems}</ul>`;
    applyDynamicStyles(body);
  }

  for (const ax of axes) {
    const b = doc.createElement('button');
    b.type = 'button';
    b.dataset.axis = ax.key;
    b.textContent = ax.label;
    b.addEventListener('click', () => {
      currentAxis = ax;
      paintScatter();
    });
    axisSwitch.append(b);
  }
  controls.append(head, axisSwitch);
  wrap.append(controls, body);
  paintScatter();

  // Structured statistical comparison table below Pareto
  const scroll = doc.createElement('div');
  scroll.className = 'eval-compare-matrix-scroll';
  const tbl = doc.createElement('table');
  tbl.className = 'eval-compare-matrix';
  tbl.setAttribute('aria-label', '方法配对统计汇总表');
  tbl.innerHTML = `<thead><tr>
      <th scope="col">方法</th>
      <th scope="col">配对成功率 (95% CI)</th>
      <th scope="col">相对基线 胜/平/负 (McNemar p)</th>
      <th scope="col">中位仿真 / 墙钟</th>
      <th scope="col">中位 Token / 单次成功成本</th>
      <th scope="col">平均进度 Q</th>
    </tr></thead>
    <tbody>${rows.map(r => `<tr>
      <th scope="row">${escapeHtml(r.label)}</th>
      <td><strong>${r.successRate != null ? pctFmt.format(r.successRate) : '—'}</strong><br><small>${r.ci ? `[${(r.ci.low * 100).toFixed(1)}% – ${(r.ci.high * 100).toFixed(1)}%] (${r.pairedPasses}/${r.pairedValid})` : '无共同样本'}</small></td>
      <td>${r.index === 0 ? '基准方法' : `胜 ${r.wins} / 平 ${r.ties} / 负 ${r.losses}`}${r.mcnemarP != null ? `<br><small>p = ${r.mcnemarP < 0.001 ? '<0.001' : r.mcnemarP.toFixed(4)}</small>` : ''}</td>
      <td>${escapeHtml(fmtSec(r.medianSimS))} / ${escapeHtml(fmtSec(r.medianWallS))}</td>
      <td>${escapeHtml(fmtTokens(r.medianTokens))}<br><small>${escapeHtml(fmtUsd(r.costPerSuccess))}</small></td>
      <td>${r.meanQScore != null ? r.meanQScore.toFixed(3) : '未记录'}</td>
    </tr>`).join('')}</tbody>`;
  scroll.append(tbl);
  wrap.append(scroll);
  return wrap;
}

// Physics & Control Efficiency Comparison Tab
export function renderPhysicsView(doc, report, rows, roboticsState) {
  const wrap = doc.createElement('div');
  wrap.className = 'eval-compare-view';
  const head = doc.createElement('header');
  head.className = 'eval-compare-section-head';
  head.innerHTML = '<h3>物理轨迹与控制效率对比</h3><p>基于各运行归档的 trajectory.jsonl 与事件流计算中位数；未记录轨迹的试验严格保留为“未记录”，不按零补算。</p>';
  wrap.append(head);

  if (roboticsState?.loading) {
    const p = doc.createElement('p');
    p.className = 'eval-compare-empty';
    p.textContent = '正在读取各试验的物理轨迹与闭环可靠性证据…';
    wrap.append(p);
    return wrap;
  }
  if (roboticsState?.error) {
    const p = doc.createElement('p');
    p.className = 'eval-compare-empty';
    p.textContent = '物理指标读取失败：' + roboticsState.error;
    wrap.append(p);
    return wrap;
  }

  const scroll = doc.createElement('div');
  scroll.className = 'eval-compare-matrix-scroll';
  const tbl = doc.createElement('table');
  tbl.className = 'eval-compare-matrix';
  tbl.setAttribute('aria-label', '物理轨迹与控制效率对比表');
  tbl.innerHTML = `<thead><tr>
      <th scope="col">方法</th>
      <th scope="col">仿真时长 (中位)</th>
      <th scope="col">推理耗时占比 / 频率</th>
      <th scope="col">关节行程 (rad)</th>
      <th scope="col">平滑度 Jerk (rad/s³)</th>
      <th scope="col">峰值力矩 (N·m)</th>
      <th scope="col">峰值接触数</th>
      <th scope="col">IK阻 / 重规划 / 误报</th>
    </tr></thead>
    <tbody>${rows.map(r => `<tr>
      <th scope="row">${escapeHtml(r.label)}<br><small>已解析 ${r.roboticsSamples} 项归档</small></th>
      <td>${escapeHtml(fmtSec(r.medianSimS))}</td>
      <td>${r.medianInferenceShare != null ? pctFmt.format(r.medianInferenceShare) : '未记录'}${r.medianControlHz != null ? `<br><small>${r.medianControlHz.toFixed(2)} Hz</small>` : ''}</td>
      <td>${r.medianPathRad != null ? numFmt.format(r.medianPathRad) : '未记录'}</td>
      <td>${r.medianJerk != null ? numFmt.format(r.medianJerk) : '未记录'}</td>
      <td>${r.medianPeakForce != null ? numFmt.format(r.medianPeakForce) : '未记录'}</td>
      <td>${r.medianPeakContacts != null ? intFmt.format(Math.round(r.medianPeakContacts)) : '未记录'}</td>
      <td>${r.roboticsSamples ? `${r.ikRejections} / ${r.replanCount} / ${r.falseClaims}` : '未记录'}${r.selfRecovered ? `<br><small>自恢复成功 ${r.selfRecovered} 次</small>` : ''}</td>
    </tr>`).join('')}</tbody>`;
  scroll.append(tbl);
  wrap.append(scroll);
  return wrap;
}

// Structured Failure Taxonomy Tab with Clickable Drilldown
export function renderFailuresView(doc, report, rows, roboticsState, onOpenRun) {
  const wrap = doc.createElement('div');
  wrap.className = 'eval-compare-view';
  const head = doc.createElement('header');
  head.className = 'eval-compare-section-head';
  head.innerHTML = '<h3>失败归因分布与案例下钻</h3><p>自动区分目标未达成、达标后失稳、误报完成、IK 受阻、超时停滞与服务异常；点击任一失败案例可直接跳转查看详情与轨迹视频。</p>';
  wrap.append(head);

  if (roboticsState?.loading) {
    const note = doc.createElement('p');
    note.className = 'eval-compare-empty';
    note.textContent = '正在补充轨迹与验收事件以细化失败归因（以下先展示基于任务终态的初版分布）…';
    wrap.append(note);
  }

  const list = doc.createElement('div');
  list.className = 'eval-failure-list';

  for (const r of rows) {
    const card = doc.createElement('article');
    card.className = 'eval-failure-method';
    const total = Math.max(1, Object.values(r.failureCounts).reduce((a, b) => a + b, 0));
    const nonZero = FAILURE_ORDER.filter(cat => (r.failureCounts[cat] || 0) > 0);

    const barSegs = nonZero.map(cat => {
      const count = r.failureCounts[cat];
      const pct = (count / total) * 100;
      const meta = FAILURE_META[cat] || FAILURE_META.unverified;
      return `<span class="eval-failure-seg" data-bar-width="${pct.toFixed(2)}%" data-swatch-bg="${meta.color}" title="${escapeHtml(meta.label)}: ${count} (${pct.toFixed(1)}%)"></span>`;
    }).join('');

    const chips = nonZero.map(cat => {
      const count = r.failureCounts[cat];
      const pct = ((count / total) * 100).toFixed(1);
      const meta = FAILURE_META[cat] || FAILURE_META.unverified;
      return `<span class="eval-failure-chip"><i data-swatch-bg="${meta.color}"></i>${escapeHtml(meta.label)} <strong>${count}</strong> (${pct}%)</span>`;
    }).join('');

    card.innerHTML = `<div class="eval-failure-head">
        <strong>${escapeHtml(r.label)}</strong>
        <span>共 ${total} 项试验 · 未通过 / 异常 ${r.failedRuns.length} 项</span>
      </div>
      <div class="eval-failure-bar" role="img" aria-label="${escapeHtml(r.label)} 结局分布">${barSegs}</div>
      <div class="eval-failure-chips">${chips}</div>`;
    applyDynamicStyles(card);

    if (r.failedRuns.length) {
      const details = doc.createElement('details');
      details.className = 'eval-compare-chart-data';
      const summary = doc.createElement('summary');
      summary.textContent = `展开 ${r.failedRuns.length} 条未通过案例明细`;
      details.append(summary);

      const tblScroll = doc.createElement('div');
      tblScroll.className = 'eval-compare-matrix-scroll';
      const tbl = doc.createElement('table');
      tbl.className = 'eval-compare-matrix';
      tbl.innerHTML = '<thead><tr><th scope="col">任务 / 种子</th><th scope="col">归因分类</th><th scope="col">诊断摘要</th><th scope="col">操作</th></tr></thead>';
      const tb = doc.createElement('tbody');
      for (const item of r.failedRuns.slice(0, 60)) {
        const tr = doc.createElement('tr');
        const meta = FAILURE_META[item.category] || FAILURE_META.unverified;
        const th = doc.createElement('th');
        th.scope = 'row';
        th.textContent = `${item.taskLabel}${item.seed != null ? ` · seed ${item.seed}` : ''}`;
        const tdCat = doc.createElement('td');
        tdCat.innerHTML = `<span class="eval-failure-chip"><i data-swatch-bg="${meta.color}"></i>${escapeHtml(meta.label)}</span>`;
        applyDynamicStyles(tdCat);
        const tdDetail = doc.createElement('td');
        tdDetail.textContent = item.detail || '—';
        const tdAct = doc.createElement('td');
        if (item.runId && onOpenRun) {
          const btn = doc.createElement('button');
          btn.type = 'button';
          btn.className = 'eval-compare-run-link';
          btn.textContent = '查看运行';
          btn.addEventListener('click', () => onOpenRun(item.runId));
          tdAct.append(btn);
        } else {
          tdAct.textContent = '—';
        }
        tr.append(th, tdCat, tdDetail, tdAct);
        tb.append(tr);
      }
      tbl.append(tb);
      tblScroll.append(tbl);
      details.append(tblScroll);
      card.append(details);
    }

    list.append(card);
  }
  wrap.append(list);
  return wrap;
}
