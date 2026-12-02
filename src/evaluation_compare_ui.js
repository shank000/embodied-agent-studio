import {createSectionTabs} from './section_tabs.js';
import {createEvaluationPlanFeatures} from './evaluation_plan_features_ui.js';
import {createPlot, createPlotMark, node, plotScale, recordedValue, renderPlotLegend, showSeriesColor} from './evaluation_plot.js';
import {renderFailuresView, renderLeaderboard, renderParetoView, renderPhysicsView, summarizeMethods} from './evaluation_compare_robotics.js';

const views = [
  ['matrix', '结果矩阵'],
  ['pareto', '帕累托与统计'],
  ['physics', '物理与效率'],
  ['failures', '失败归因'],
  ['tokens', '模型 Token'],
  ['time', '墙钟耗时'],
  ['planning', '规划指令'],
];
const pageSize = 12;
const number = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 2});
const percent = new Intl.NumberFormat('zh-CN', {style: 'percent', maximumFractionDigits: 1});
const outcomeNames = {
  passed: '通过',
  notPassed: '未通过',
  timedOut: '达时限',
  errors: '运行异常',
  unverified: '验收待确认',
  skipped: '未执行',
};
const runOutcomeNames = {
  ...outcomeNames,
  not_passed: '未通过',
  timed_out: '达时限',
  error: '运行异常',
};
const statusNames = {
  aligned: '完全对齐',
  observational: '观察对比',
  incompatible: '执行条件有差异',
  unverified: '关键证据待核验',
};
const compact = new Intl.NumberFormat('zh-CN', {notation: 'compact', maximumFractionDigits: 1});

function sectionHeader(doc, title, description) {
  const heading = node(doc, 'header', 'eval-compare-section-head');
  heading.append(node(doc, 'h3', '', title), node(doc, 'p', '', description));
  return heading;
}

function renderRunLinks(doc, cell, method, task, onOpenRun) {
  const runs = (cell.runs ?? []).filter(run => run.runId);
  if (!runs.length || !onOpenRun) return null;
  const label = (run) => [run.seed == null ? '试验记录' : '种子 ' + run.seed,
    run.repeat == null ? null : '第 ' + run.repeat + ' 次',
    runOutcomeNames[run.outcome]].filter(Boolean).join(' · ');
  function button(run, text) {
    const link = node(doc, 'button', 'eval-compare-run-link', text);
    link.type = 'button';
    link.setAttribute('aria-label', '查看 ' + task.label + ' · ' + method.label + ' · ' + label(run));
    link.addEventListener('click', () => onOpenRun(run.runId));
    return link;
  }
  if (runs.length === 1) return button(runs[0], '查看运行');
  const details = node(doc, 'details', 'eval-compare-run-links');
  details.append(node(doc, 'summary', '', '查看 ' + runs.length + ' 次运行'));
  const list = node(doc, 'ul', 'eval-compare-run-list');
  for (const run of runs) {
    const entry = node(doc, 'li');
    entry.append(button(run, label(run)));
    list.append(entry);
  }
  details.append(list);
  return details;
}

function renderMatrix(doc, series, tasks, onOpenRun) {
  const group = node(doc, 'div', 'eval-compare-view');
  group.append(sectionHeader(doc, '方法 × 任务结果矩阵',
    '每格显示通过数与计划数。有效验收与达到预算但未通过的试验列入已判定样本。'));
  const scroll = node(doc, 'div', 'eval-compare-matrix-scroll');
  scroll.tabIndex = 0;
  scroll.setAttribute('role', 'region');
  scroll.setAttribute('aria-label', '方法 × 任务结果矩阵，可横向滚动');
  const table = node(doc, 'table', 'eval-compare-matrix');
  table.setAttribute('aria-label', '方法 × 任务结果矩阵');
  const header = node(doc, 'thead');
  const headerRow = node(doc, 'tr');
  const taskHeading = node(doc, 'th', '', '任务');
  taskHeading.scope = 'col';
  headerRow.append(taskHeading);
  for (const [index, method] of series.entries()) {
    const th = node(doc, 'th', 'eval-compare-method-heading', method.label);
    th.scope = 'col';
    showSeriesColor(th, index);
    headerRow.append(th);
  }
  header.append(headerRow);
  table.append(header);
  const body = node(doc, 'tbody');
  for (const task of tasks) {
    const row = node(doc, 'tr');
    const title = node(doc, 'th', '', task.label);
    title.scope = 'row';
    row.append(title);
    for (const [i, cell] of task.cells.entries()) {
      const column = node(doc, 'td');
      const stats = node(doc, 'div', 'eval-compare-cell');
      stats.append(node(doc, 'strong', 'eval-compare-cell-count',
        number.format(cell.passed) + ' / ' + number.format(cell.planned)));
      const rate = cell.successRate == null ? '缺少共同可判定样本'
        : '共同可判定 ' + number.format(cell.pairedValid ?? cell.valid) + ' 组 · 成功率 ' + percent.format(cell.successRate);
      stats.append(node(doc, 'small', 'eval-compare-cell-valid', rate));
      const outcomes = node(doc, 'ul', 'eval-compare-outcomes');
      for (const [status, name] of Object.entries(outcomeNames)) {
        if (!cell[status]) continue;
        const item = node(doc, 'li', 'eval-compare-outcome', name + ' ' + number.format(cell[status]));
        item.dataset.outcome = status;
        outcomes.append(item);
      }
      if (outcomes.children.length) stats.append(outcomes);
      const links = renderRunLinks(doc, cell, series[i], task, onOpenRun);
      if (links) stats.append(links);
      column.append(stats);
      row.append(column);
    }
    body.append(row);
  }
  table.append(body);
  scroll.append(table);
  group.append(scroll);
  return group;
}

const metricSpecs = {
  tokens: {
    key: 'tokens', title: '任务 Token 对比', unit: 'Token',
    description: '每个方法按任务展示有完整用量记录的试验中位数。',
  },
  time: {
    key: 'wallTimeS', title: '任务墙钟耗时对比', unit: '秒',
    description: '每个方法按任务展示有完整墙钟记录的试验中位数，达时限的记录保留。',
  },
};

function metricValue(metric, showObserved) {
  if (recordedValue(metric?.median)) return {value: metric.median, observed: false};
  if (showObserved && recordedValue(metric?.observedMedian)) {
    return {value: metric.observedMedian, observed: true, complete: metric.observedComplete === true};
  }
  return {value: null, observed: false};
}

function metricDetails(metric, spec, reading) {
  const {value, observed} = reading;
  let label = '缺少记录';
  if (value !== null) label = (observed ? '已记录 ' : '') + number.format(value) + ' ' + spec.unit;
  else if (metric.partial) label = '仅有部分记录';
  const facts = [];
  if (observed && reading.complete) {
    facts.push(metric.partial ? '归档回执齐全 · 会话总量未核验' : '本方法用量齐全 · 缺少完整配对');
  } else if (observed) {
    facts.push('仅已记录，非完整总量');
  }
  if (metric.samples) facts.push(number.format(metric.samples) + ' 项完整');
  if (metric.partial && !reading.complete) facts.push(number.format(metric.partial) + ' 项部分记录');
  if (metric.missing) facts.push(number.format(metric.missing) + ' 项缺失');
  return {label, facts};
}

function plotNumber(value) {
  return value >= 10000 ? compact.format(value) : number.format(value);
}

function renderChart(doc, series, tasks, allTasks, view, observational) {
  const spec = metricSpecs[view];
  const showObserved = view === 'tokens' && observational;
  const description = showObserved
    ? '实色柱表示完整配对用量或齐全的归档回执，斜纹柱表示已记录的部分用量。用量缺少配对时仅供观察。'
    : spec.description;
  const group = node(doc, 'div', 'eval-compare-view');
  group.append(sectionHeader(doc, spec.title, description));
  const figure = node(doc, 'figure', 'eval-compare-figure');
  figure.setAttribute('aria-label', spec.title);
  const scaleValues = allTasks.flatMap(task => task.cells.map(cell => metricValue(cell[spec.key], showObserved).value));
  const scale = plotScale(scaleValues);
  if (!scaleValues.some(recordedValue)) scale.ticks = [];
  const {plot, groups} = createPlot(doc, scale, plotNumber);
  const ordinals = new Map(allTasks.map((task, i) => [task.id, String(i + 1).padStart(2, '0')]));
  const scroll = node(doc, 'div', 'eval-compare-chart');
  scroll.tabIndex = 0;
  scroll.setAttribute('role', 'region');
  scroll.setAttribute('aria-label', spec.title + '，可横向滚动');
  scroll.style.setProperty('--paper-group-min', Math.max(68, series.length * 38) + 'px');
  scroll.style.setProperty('--paper-groups', String(tasks.length));

  const data = node(doc, 'details', 'eval-compare-chart-data');
  data.append(node(doc, 'summary', '', view === 'tokens' ? '查看任务数值与用量来源' : '查看任务数值与样本覆盖'));
  const tableScroll = node(doc, 'div', 'eval-compare-matrix-scroll');
  tableScroll.tabIndex = 0;
  tableScroll.setAttribute('role', 'region');
  tableScroll.setAttribute('aria-label', spec.title + '数据表，可横向滚动');
  const table = node(doc, 'table', 'eval-compare-matrix');
  table.setAttribute('aria-label', spec.title + '数据表');
  const head = node(doc, 'thead');
  const header = node(doc, 'tr');
  for (const label of ['任务', ...series.map(method => method.label)]) {
    const heading = node(doc, 'th', '', label);
    heading.scope = 'col';
    header.append(heading);
  }
  head.append(header);
  const body = node(doc, 'tbody');

  for (const task of tasks) {
    const ordinal = ordinals.get(task.id);
    const block = node(doc, 'div', 'evaluation-paper-group');
    const columns = node(doc, 'div', 'evaluation-paper-columns');
    const row = node(doc, 'tr');
    row.tabIndex = -1;
    const heading = node(doc, 'th', '', ordinal + ' · ' + task.label);
    heading.scope = 'row';
    row.append(heading);
    const category = node(doc, 'button', 'evaluation-paper-category', ordinal);
    category.type = 'button';
    category.title = task.label;
    category.setAttribute('aria-label', '查看任务 ' + ordinal + ' · ' + task.label + ' 的数据');
    category.addEventListener('click', () => {
      data.open = true;
      row.focus({preventScroll: true});
      row.scrollIntoView?.({block: 'nearest'});
    });
    for (const [index, cell] of task.cells.entries()) {
      const metric = cell[spec.key] ?? {};
      const reading = metricValue(metric, showObserved);
      const {label, facts} = metricDetails(metric, spec, reading);
      if (cell.errors) facts.push(number.format(cell.errors) + ' 次运行异常，消耗统计至中断时');
      columns.append(createPlotMark(doc, {
        index, value: reading.value, maximum: scale.maximum,
        label: reading.value === null ? '' : plotNumber(reading.value),
        accessibleLabel: [task.label, series[index].label, label, ...facts].join(' · '),
        partial: reading.observed && !reading.complete,
      }));
      const column = node(doc, 'td');
      const values = node(doc, 'div', 'eval-compare-bar-values');
      values.append(node(doc, 'strong', 'eval-compare-bar-value', label));
      if (facts.length) values.append(node(doc, 'small', '', facts.join(' · ')));
      if (view === 'tokens' && metric.evidenceNotes?.length) {
        const notes = node(doc, 'ul', 'eval-compare-evidence-notes');
        for (const note of metric.evidenceNotes) notes.append(node(doc, 'li', '', note));
        values.append(notes);
      }
      column.append(values);
      row.append(column);
    }
    block.append(columns, category);
    groups.append(block);
    body.append(row);
  }
  table.append(head, body);
  tableScroll.append(table);
  data.append(tableScroll);
  scroll.append(plot);
  figure.append(renderPlotLegend(doc, series), node(doc, 'p', 'evaluation-paper-unit', spec.unit),
    scroll, node(doc, 'figcaption', 'evaluation-paper-caption', '横轴为任务编号。点击编号可查看任务名称、数值与样本覆盖，柱位的短横线表示缺少记录。'));
  group.append(figure, data);
  return group;
}

function appendReasons(doc, host, items) {
  if (!items?.length) return;
  const reasons = node(doc, 'ul', 'eval-compare-reasons');
  for (const item of items) {
    const count = item.count > 1 ? ' · 涉及 ' + number.format(item.count) + ' 项' : '';
    reasons.append(node(doc, 'li', '', item.message + count));
  }
  host.append(reasons);
}

function compareAction(doc, className, label, handler) {
  const action = node(doc, 'button', className, label);
  action.type = 'button';
  action.addEventListener('click', handler);
  return action;
}

function renderObservationBudget(doc, notice, observation) {
  const box = node(doc, 'div', 'eval-compare-observation-budget');
  box.append(node(doc, 'h4', '', '预算差异'),
    node(doc, 'p', '', '已核验 ' + number.format(observation.checkedTrials)
      + ' 项配对试验，均未因这些预算差异达到限制。'
      + ' 预算设置可能影响模型决策，解读差异时需考虑这一条件。'));
  if (Number.isFinite(observation.maxObservedRound)
      && observation.maxObservedRound < observation.lowestRoundCap) {
    box.append(node(doc, 'p', '', '实际轮次最高 ' + number.format(observation.maxObservedRound)
      + ' 轮，低于最低配置上限 ' + number.format(observation.lowestRoundCap) + ' 轮。'));
  }
  if (observation.simTimeControlledTrials > 0) {
    box.append(node(doc, 'p', '', number.format(observation.simTimeControlledTrials)
      + ' 项配对试验涉及按仿真时长限停的连续控制。控制步上限在对应运行中未参与限停。'));
  }
  if (observation.trialsWithRunErrors > 0) {
    box.append(node(doc, 'p', '', '共同成功率样本 ' + number.format(observation.trials - observation.trialsWithRunErrors)
      + ' / ' + number.format(observation.trials) + ' 组。另有 ' + number.format(observation.trialsWithRunErrors)
      + ' 组含已归档的运行异常，可查看各方法的结果、实际耗时和已记录的 Token。'));
  }
  appendReasons(doc, box, observation.budgetDifferences);
  notice.append(box);
  if (observation.registrationDifferences?.length) {
    const registration = node(doc, 'details', 'eval-compare-registration');
    registration.append(node(doc, 'summary', '', '查看运行时登记差异'));
    appendReasons(doc, registration, observation.registrationDifferences);
    notice.append(registration);
  }
}

function rendersResults(report) {
  return report?.status === 'aligned' || report?.status === 'observational';
}

export function createEvaluationComparison(host, {
  onOpenRun, onCompareMatched, onCompareObservation, onCompareStrict, onOpenRound, onPlanning, onRobotics,
} = {}) {
  const doc = host.ownerDocument;
  host.classList.add('evaluation-compare');
  const notice = node(doc, 'section', 'eval-compare-notice');
  notice.setAttribute('role', 'status');
  notice.setAttribute('aria-atomic', 'true');
  const results = node(doc, 'section', 'eval-compare-results');
  const leaderboardHost = node(doc, 'div', 'eval-compare-leaderboard-host');
  const viewHost = node(doc, 'div', 'eval-compare-views');
  const tabs = createSectionTabs(viewHost, 'eval-compare', views);
  tabs.nav.setAttribute('aria-label', '测评对比视图');
  const planningPanel = tabs.panels.get('planning');
  const planning = createEvaluationPlanFeatures(planningPanel, {onOpenRound});
  const tools = node(doc, 'div', 'eval-compare-tools');
  const search = node(doc, 'input', 'eval-compare-search');
  search.type = 'search';
  search.placeholder = '搜索对比任务';
  search.setAttribute('aria-label', '搜索对比任务');
  tools.append(search);
  tabs.nav.after(tools);
  const pager = node(doc, 'nav', 'eval-compare-pager');
  pager.setAttribute('aria-label', '对比任务分页');
  const previous = node(doc, 'button', '', '上一页');
  const next = node(doc, 'button', '', '下一页');
  const pageText = node(doc, 'span', 'eval-compare-page-count');
  pageText.setAttribute('role', 'status');
  previous.type = next.type = 'button';
  pager.append(previous, pageText, next);
  results.append(leaderboardHost, viewHost, pager);
  host.replaceChildren(notice, results);

  let report = null;
  let roboticsState = {};
  let page = 0;
  let view = 'matrix';

  function drawLeaderboard() {
    if (!rendersResults(report)) {
      leaderboardHost.replaceChildren();
      return;
    }
    const rows = summarizeMethods(report, roboticsState.data || null);
    leaderboardHost.replaceChildren(renderLeaderboard(doc, report, rows));
  }

  function draw() {
    if (!rendersResults(report)) return;
    const summaryView = view === 'planning' || view === 'pareto' || view === 'physics' || view === 'failures';
    tools.hidden = summaryView;
    if (view === 'planning') {
      pager.hidden = true;
      onPlanning?.(report);
      return;
    }
    if (view === 'pareto' || view === 'physics' || view === 'failures') {
      pager.hidden = true;
      if ((view === 'physics' || view === 'failures') && !roboticsState.data && !roboticsState.loading && !roboticsState.error) {
        onRobotics?.(report);
      }
      const rows = summarizeMethods(report, roboticsState.data || null);
      const target = tabs.panels.get(view);
      if (view === 'pareto') target.replaceChildren(renderParetoView(doc, report, rows));
      else if (view === 'physics') target.replaceChildren(renderPhysicsView(doc, report, rows, roboticsState));
      else target.replaceChildren(renderFailuresView(doc, report, rows, roboticsState, onOpenRun));
      return;
    }
    const query = search.value.trim().toLocaleLowerCase();
    const matching = report.tasks.filter(task => task.label.toLocaleLowerCase().includes(query));
    const pageCount = Math.ceil(matching.length / pageSize);
    page = Math.min(page, Math.max(0, pageCount - 1));
    const start = page * pageSize;
    const tasks = matching.slice(start, start + pageSize);
    const target = tabs.panels.get(view);
    pageText.textContent = matching.length
      ? (start + 1) + '–' + (start + tasks.length) + ' / ' + matching.length + ' 项任务'
      : '没有匹配的对比任务';
    previous.disabled = page === 0;
    next.disabled = page + 1 >= pageCount;
    pager.hidden = pageCount < 2;
    if (!tasks.length) {
      target.replaceChildren(node(doc, 'p', 'eval-compare-empty', '没有匹配的对比任务。'));
    } else if (view === 'matrix') {
      target.replaceChildren(renderMatrix(doc, report.series, tasks, onOpenRun));
    } else {
      target.replaceChildren(renderChart(doc, report.series, tasks, report.tasks, view,
        report.status === 'observational'));
    }
  }

  for (const [key, button] of tabs.buttons) {
    button.addEventListener('click', () => {
      view = key;
      draw();
    });
  }
  search.addEventListener('input', () => {
    page = 0;
    draw();
  });
  previous.addEventListener('click', () => {
    page = Math.max(0, page - 1);
    draw();
  });
  next.addEventListener('click', () => {
    page++;
    draw();
  });

  function update(state = {}) {
    const oldReport = report;
    report = state.report ?? null;
    if (oldReport !== report) {
      planning.update({});
      roboticsState = {};
    }
    const showResults = !state.loading && !state.error && rendersResults(report);
    const strict = showResults && report.status === 'aligned';
    const observational = showResults && report.status === 'observational';
    results.hidden = !showResults;
    delete notice.dataset.compatibility;

    if (!showResults) {
      leaderboardHost.replaceChildren();
      for (const panel of tabs.panels.values()) if (panel !== planningPanel) panel.replaceChildren();
      if (state.loading) {
        notice.replaceChildren(node(doc, 'p', '', '正在核对测评数据与执行条件…'));
        return;
      }
      if (state.error) {
        notice.dataset.compatibility = 'unverified';
        notice.replaceChildren(node(doc, 'h3', '', '暂时无法核对可比性'), node(doc, 'p', '', String(state.error)));
        return;
      }
      if (!report) {
        notice.replaceChildren(node(doc, 'p', '', '选择至少两种方法的测评结果以核对可比性。'));
        return;
      }
    }

    const header = node(doc, 'div', 'eval-compare-notice-head');
    const matched = strict && report.scope === 'matched';
    const verdict = matched ? '共同样本对比' : (statusNames[report.status] ?? statusNames.unverified);
    header.append(node(doc, 'h3', '', '可比性校验'), node(doc, 'strong', 'eval-compare-verdict', verdict));
    notice.dataset.compatibility = matched ? 'matched' : report.status;
    notice.replaceChildren(header);
    if (showResults) {
      results.setAttribute('aria-label', observational ? '观察对比结果' : '严格对比结果');
      const trialCount = observational ? report.observation.trials : report.matchedTrials;
      const description = '已配对 ' + number.format(trialCount) + ' 项试验 · '
        + number.format(report.series.length) + ' 种方法';
      const coverage = matched ? ' · 另有 ' + number.format(report.excludedTrials) + ' 项超出对比范围' : '';
      notice.append(node(doc, 'p', '', description + coverage));
    }
    if (!strict && report.archiveEvidence?.paired) {
      const evidence = report.archiveEvidence;
      const facts = [];
      if (evidence.initial) facts.push(number.format(evidence.initial) + ' 项初始检查点一致');
      if (evidence.environment) facts.push(number.format(evidence.environment) + ' 项记录的仿真、控制与验收配置一致');
      if (facts.length) notice.append(node(doc, 'p', '', '已查阅 ' + number.format(evidence.paired)
        + ' 项配对归档 · ' + facts.join(' · ')));
    }
    if (observational) {
      renderObservationBudget(doc, notice, report.observation);
      if (onCompareStrict) notice.append(compareAction(doc, 'eval-compare-match', '返回严格校验', onCompareStrict));
    } else {
      appendReasons(doc, notice, report.reasons);
      if (!strict) {
        if (report.observationBlocked) {
          notice.append(node(doc, 'p', 'eval-compare-observation-blocked', report.observationBlocked));
        }
        const actions = node(doc, 'div', 'eval-compare-actions');
        if (report.observation && onCompareObservation) {
          if (report.observation.trialsWithRunErrors > 0) {
            notice.append(node(doc, 'p', '', number.format(report.observation.trialsWithRunErrors)
              + ' 组含已归档的运行异常，可在观察对比中查看。'));
          }
          const action = report.observation.checkedTrials > 0 ? '观察对比' : '核验并观察对比';
          actions.append(compareAction(doc, 'eval-compare-observe',
            action + ' ' + number.format(report.observation.trials) + ' 项', onCompareObservation));
        }
        if (report.matchedTrials > 0 && onCompareMatched) {
          actions.append(compareAction(doc, 'eval-compare-match',
            '仅对比 ' + number.format(report.matchedTrials) + ' 项已核验的共同样本', onCompareMatched));
        }
        if (actions.children.length) notice.append(actions);
      }
    }
    if (showResults) {
      drawLeaderboard();
      if (oldReport !== report) page = 0;
      draw();
    }
  }

  update();
  return {
    update,
    updatePlanning(next, source) {
      if (source === report && rendersResults(report)) planning.update(next);
    },
    updateRobotics(next, source) {
      if (source !== report || !rendersResults(report)) return;
      roboticsState = next || {};
      drawLeaderboard();
      if (view === 'physics' || view === 'failures' || view === 'pareto') draw();
    },
  };
}
