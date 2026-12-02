const budgetLabels = {
  control: '控制消耗',
  simulation: '仿真时间',
  wall: '墙钟时间',
};
const controlLabels = {
  tool_interactions: ['工具交互', '次'],
  rounds: ['控制轮次', '轮'],
  steps: ['环境步数', '步'],
  chunks: ['动作块', '块'],
};
const decimal = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 3});
const known = value => typeof value === 'number' && Number.isFinite(value);
const nonnegative = value => known(value) && value >= 0 ? value : null;
const svgNamespace = 'http://www.w3.org/2000/svg';

const setText = (node, text) => {
  if(node.textContent !== text) node.textContent = text;
};

function meterValue(data, key) {
  const [label, unit] = key === 'control'
    ? Object.hasOwn(controlLabels, data?.unit) ? controlLabels[data.unit] : [budgetLabels.control, '次']
    : [budgetLabels[key], '秒'];
  return {label, unit, used: nonnegative(data?.used), limit: nonnegative(data?.limit) || null,
    approximate: data?.approximate === true};
}

function paintMeter(view, value, reached) {
  const {label, unit, limit, used, approximate} = value;
  const capacity = limit === null ? '—' : decimal.format(limit);
  const consumed = used === null ? '—' : `${approximate ? '约 ' : ''}${decimal.format(used)}`;
  const readable = limit === null && used === null ? '未记录' : `${consumed} / ${capacity} ${unit}`;
  const progress = used !== null && limit !== null ? Math.min(used / limit, 1) : null;
  setText(view.label, label);
  setText(view.value, readable);
  view.value.title = approximate ? '依据控制器运行记录估算' :
    view.row.dataset.budget === 'wall' ? '执行预算从环境就绪后开始计时' : '';
  view.track.dataset.measured = String(progress !== null);
  view.row.dataset.limit = String(reached || (!approximate && progress === 1));
  view.fill.style.width = `${(progress ?? 0) * 100}%`;
  view.track.setAttribute('aria-label', label);
  view.track.setAttribute('aria-valuetext', readable);
  if(progress !== null) {
    view.track.setAttribute('aria-valuemax', String(limit));
    view.track.setAttribute('aria-valuenow', String(Math.min(used, limit)));
  } else {
    view.track.removeAttribute('aria-valuemax');
    view.track.removeAttribute('aria-valuenow');
  }
}

function wallUsedAt(clock, now) {
  const {value, at, running} = clock;
  if(!running || value.used === null) return value.used;
  const estimate = value.used + Math.max(0, now - at) / 1000;
  return value.limit === null || value.approximate ? estimate : Math.max(value.used, Math.min(estimate, value.limit));
}

function wallClock(data, context, now, evidenceAt, prior) {
  const budgets = data?.budgets;
  const evidence = meterValue(budgets?.wall, 'wall');
  const limit = evidence.limit ?? (context?.limit || null);
  const reached = budgets?.limit_reached === 'wall';
  let reading = {value: {...evidence, limit}, at: evidenceAt, source: 'evidence',
    running: evidence.used !== null && data?.status !== 'error' && budgets?.wall_running === true};

  if(context) {
    // A job progress response can already have the runner's budget sample
    // while the evidence endpoint or its compatibility log is still loading.
    if(context.recorded !== null) {
      reading = {value: {...evidence, limit, used: context.recorded, approximate: false},
        at: context.receivedAt, source: 'budget', running: context.running};
    } else if((evidence.used === null || evidence.approximate) && context.running && context.controller !== null) {
      reading = {value: {...evidence, limit, used: context.controller, approximate: true},
        at: context.receivedAt, source: 'controller', running: true};
    } else {
      reading.running = reading.running && context.running;
    }
  }
  reading.identity = context?.identity;
  reading.running = reading.running && !reached;
  reading.reached = reached;
  if(reading.running && prior?.running && reading.identity === prior.identity && reading.source === prior.source) {
    // An older poll sample cannot move the live meter backward within a run.
    reading.value.used = Math.max(wallUsedAt(reading, now), wallUsedAt(prior, now));
    reading.at = now;
  }
  return reading;
}

function metricPoints(samples, selected) {
  return samples.map(sample => {
    const check = (Array.isArray(sample?.checks) ? sample.checks : []).find(item =>
      item?.id === selected.id && (item.unit || '') === (selected.unit || ''));
    return check && known(check.value) ? check : null;
  });
}

function drawSparkline(chart, checks) {
  const points = checks.map(check => check?.value ?? null);
  const measured = points.filter(known);
  if(!measured.length) return;
  const limits = checks.filter(Boolean).map(check => check.threshold);
  const threshold = known(limits[0]) && limits.every(limit => limit === limits[0]) ? limits[0] : null;
  const extent = threshold === null ? measured : [...measured, threshold];
  const lower = Math.min(...extent), upper = Math.max(...extent);
  const position = value => upper === lower ? 14 : 24 - (value-lower)/(upper-lower)*20;
  const x = index => points.length < 2 ? 94 : 3 + index/(points.length-1)*91;
  const segments = [];
  let before = false;
  for(const [index, value] of points.entries()) {
    if(value === null) { before = false; continue; }
    segments.push(`${before ? 'L' : 'M'}${x(index)} ${position(value)}`);
    before = true;
  }
  const last = points.findLastIndex(known);
  chart.line.setAttribute('d', segments.join(' '));
  for(const [index, marker] of chart.markers.entries()) {
    const value = points[index];
    marker.style.display = known(value) ? '' : 'none';
    if(known(value)) {
      marker.setAttribute('d', `M${x(index)} ${position(value)}h.001`);
      marker.dataset.last=String(index===last);
    }
  }
  chart.guide.style.display = threshold === null ? 'none' : '';
  if(threshold !== null) {
    chart.guide.setAttribute('y1', String(position(threshold)));
    chart.guide.setAttribute('y2', String(position(threshold)));
  }
}

export function createCurrentTaskAnalysis(doc) {
  const root = doc.createElement('div');
  root.className = 'monitor-task-analysis';
  root.hidden = true;
  root.innerHTML = `<section class="monitor-budget-block" aria-label="单任务预算消耗">
    <h4>单任务预算消耗</h4><div class="monitor-budget-rows"></div></section>
    <section class="monitor-acceptance-summary" aria-label="验收条件变化">
    <h4>验收条件变化</h4><div class="monitor-acceptance-verdict"></div>
    <div class="monitor-acceptance-mini"><span></span><strong></strong><div class="monitor-acceptance-events"></div></div></section>`;
  const meters = {};
  for(const key of Object.keys(budgetLabels)) {
    const row = doc.createElement('div');
    row.className = 'monitor-budget-row';
    row.dataset.budget = key;
    row.innerHTML = '<div class="monitor-budget-stats"><span></span><strong></strong></div><div class="monitor-budget-track" role="progressbar" aria-valuemin="0"><i></i></div>';
    meters[key] = {row, label: row.querySelector('span'), value: row.querySelector('strong'),
      track: row.querySelector('[role=progressbar]'), fill: row.querySelector('i')};
    root.querySelector('.monitor-budget-rows').append(row);
  }
  const verdict = root.querySelector('.monitor-acceptance-verdict'), mini = root.querySelector('.monitor-acceptance-mini');
  const metricLabel = mini.querySelector('span'), metricValue = mini.querySelector('strong');
  const events = mini.querySelector('.monitor-acceptance-events');
  const dots = Array.from({length: 12}, () => doc.createElement('i'));
  events.append(...dots);
  const graph = doc.createElementNS(svgNamespace, 'svg');
  graph.setAttribute('viewBox', '0 0 100 28');
  graph.setAttribute('preserveAspectRatio', 'none');
  graph.setAttribute('aria-hidden', 'true');
  const chart = {line: doc.createElementNS(svgNamespace,'path'), markers: Array.from({length: 12}, () => {
    const marker=doc.createElementNS(svgNamespace,'path');marker.setAttribute('class','monitor-acceptance-point');return marker;
  }), guide: doc.createElementNS(svgNamespace,'line')};
  chart.guide.setAttribute('x1', '0');chart.guide.setAttribute('x2', '100');
  graph.append(chart.guide, chart.line, ...chart.markers);
  mini.append(graph);

  let snapshot = null, wall = null, evidenceAt = 0;
  function tick(now) {
    if(!wall?.running) return;
    paintMeter(meters.wall, {...wall.value, used: Math.floor(wallUsedAt(wall, now) * 10) / 10}, wall.reached);
  }
  function paintAcceptance(samples, status) {
    const recent = (Array.isArray(samples) ? samples : []).slice(-12).filter(sample => sample && typeof sample === 'object');
    const latest = recent.at(-1);
    const checks = Array.isArray(latest?.checks) ? latest.checks : [];
    const judged = checks.filter(check => typeof check?.passed === 'boolean');
    const met = judged.filter(check => check.passed).length;
    const confirmed = latest?.success === true;
    const empty = status === 'error' ? '验收记录暂不可用' : status === 'ready' ? '尚未记录环境验收' : '等待环境验收记录';
    setText(verdict, confirmed ? '环境验收已通过' : judged.length ? `已满足 ${met} / ${judged.length} 项已判定条件` :
      latest?.success === false ? '环境暂未确认通过' : empty);
    verdict.dataset.passed = String(confirmed);

    const measurable = checks.filter(check => check?.id && known(check.value)).map(check => ({check, points: metricPoints(recent, check)}));
    const hasTrend = metric => metric.points.filter(Boolean).length > 1;
    const metric = measurable.find(metric => metric.check.passed === false && hasTrend(metric)) || measurable.find(hasTrend) || measurable[0];
    const selected = metric?.check;
    const results = recent.filter(sample => typeof sample.success === 'boolean');
    graph.style.display = selected ? '' : 'none';
    events.hidden = Boolean(selected) || !results.length;
    setText(metricLabel, selected?.label || selected?.id || (results.length ? `最近 ${results.length} 次验收` : ''));
    metricLabel.title = selected ? `${metricLabel.textContent} · 最近 ${recent.length} 次环境记录` : metricLabel.textContent;
    setText(metricValue, selected ? `${decimal.format(selected.value)}${selected.unit ? ` ${selected.unit}` : ''}` : '');
    if(metric) drawSparkline(chart, metric.points);
    else for(const [index, dot] of dots.entries()) {
      const result = results[index];
      dot.hidden = !result;
      if(result) {
        const label = result.success ? '已通过' : '暂未通过';
        dot.dataset.passed = String(result.success);
        dot.title = known(result.round) ? `第 ${result.round} 轮 · ${label}` : label;
      }
    }
  }
  function update(data, now, active, context = null) {
    root.hidden = !active;
    if(!active) {snapshot = null;wall = null;return;}
    if(data !== snapshot || data === null) {
      snapshot = data;
      evidenceAt = now;
      const budgets = data?.budgets;
      for(const key of ['control', 'simulation']) {
        paintMeter(meters[key], meterValue(budgets?.[key], key), budgets?.limit_reached === key);
      }
      paintAcceptance(data?.acceptance?.samples, data?.status);
    }
    wall = wallClock(data, context, now, evidenceAt, wall);
    if(wall.running) tick(now);
    else paintMeter(meters.wall, wall.value, wall.reached);
  }
  return {root, update, tick, get wallTicking(){return wall?.running === true;}};
}
