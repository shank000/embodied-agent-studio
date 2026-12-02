import {attemptSeedLabel} from './lab_repeat_labels.js';

const pageSize = 16;
const number = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 3});
const compact = new Intl.NumberFormat('zh-CN', {notation: 'compact', maximumFractionDigits: 1});
const measured = value => typeof value === 'number' && Number.isFinite(value) && value >= 0;

const metrics = [
  {key: 'duration', title: '任务时间分析图', axis: '耗时（秒）', color: 'blue',
   display: value => number.format(value) + ' 秒'},
  {key: 'tokens', title: '任务 Token 分析图', axis: 'Token 数', color: 'teal',
   display: value => number.format(value) + ' Token'},
];

function scale(maximum) {
  if (maximum === 0) return 4;
  if (maximum < 0.004) return 0.004;
  const base = Math.pow(10, Math.floor(Math.log10(maximum / 4)));
  return 4 * base * [1, 2, 2.5, 5, 10].find(multiplier => multiplier * base >= maximum / 4);
}

function chartRows(attempts, names, tokenFor) {
  return attempts.map(item => {
    const executed = item.status !== 'not_run' &&
      (item.status !== 'blocked' || item.run_id || item.started_at);
    const tokens = executed ? tokenFor(item) : null;
    return {
      order: item.index + 1,
      name: item.name || String(item.task_id || item.key || '未命名任务').replaceAll('_', ' '),
      context: [names.get(item.method_id), attemptSeedLabel(item)].filter(Boolean).join(' · '),
      duration: executed && measured(item.elapsed_s) ? item.elapsed_s : null,
      tokens: measured(tokens?.value) ? tokens.value : null,
      partial: tokens?.partial === true,
      executed: Boolean(executed),
    };
  });
}

export function createLabTaskCharts(host) {
  const doc = host.ownerDocument;
  function element(tag, className, content) {
    const node = doc.createElement(tag);
    if (className) node.className = className;
    if (content) node.textContent = content;
    return node;
  }

  const root = element('section', 'statistics-task-charts');
  root.hidden = true;
  root.setAttribute('aria-label', '子任务分析');
  const navigation = element('div', 'statistics-pagination task-stat-navigation');
  const range = element('span');
  range.setAttribute('aria-live', 'polite');
  const prev = element('button', '', '上一组');
  const next = element('button', '', '下一组');
  prev.type = next.type = 'button';
  navigation.append(range, prev, next);
  const figures = metrics.map(metric => {
    const figure = element('figure', 'task-stat-card');
    figure.dataset.metric = metric.key;
    figure.dataset.color = metric.color;
    figure.setAttribute('aria-label', metric.title);
    const heading = element('div', 'task-stat-heading');
    const labels = element('div');
    labels.append(element('h4', '', metric.title), element('p', '', metric.axis));
    const coverage = element('span', 'task-stat-coverage');
    heading.append(labels, coverage);
    const chart = element('div', 'task-stat-chart');
    const ticks = element('div', 'task-stat-ticks');
    ticks.setAttribute('aria-hidden', 'true');
    const viewport = element('div', 'task-stat-viewport');
    viewport.tabIndex = 0;
    viewport.setAttribute('role', 'region');
    viewport.setAttribute('aria-label', metric.title);
    const plot = element('div', 'task-stat-plot');
    viewport.append(plot);
    chart.append(ticks, viewport);
    const detail = element('div', 'task-stat-detail');
    const detailLabels = element('div');
    const detailName = element('strong'), detailContext = element('small'), detailValue = element('span');
    detailLabels.append(detailName, detailContext);
    detail.append(detailLabels, detailValue);
    figure.append(heading, chart, element('p', 'task-stat-axis-label', '子任务序号'), detail);
    root.append(figure);
    return {metric, coverage, ticks, viewport, plot, detailName, detailContext, detailValue};
  });
  const legend = element('ul', 'task-stat-legend');
  for (const [state, label] of [['partial', '部分 Token 已记录'], ['missing', '没有记录']]) {
    const item = element('li', '', label);
    item.dataset.state = state;
    legend.append(item);
  }
  root.prepend(navigation);
  root.append(legend);
  host.append(root);

  let id, signature, rows = [], page = 0, selected;
  let domains = [];

  function pointLabel(row, metric) {
    const value = row[metric.key];
    if (value === null) return row.executed ? '未记录' : '未执行';
    const prefix = metric.key === 'tokens' && row.partial ? '已记录 ' : '';
    return prefix + metric.display(value);
  }

  function choose(row) {
    selected = row.order;
    for (const view of figures) {
      view.detailName.textContent = String(row.order).padStart(2, '0') + ' · ' + row.name;
      view.detailContext.textContent = row.context;
      view.detailValue.textContent = pointLabel(row, view.metric);
      for (const column of view.plot.children) {
        column.setAttribute('aria-pressed', String(Number(column.dataset.order) === selected));
      }
    }
  }

  function draw() {
    const visible = rows.slice(page * pageSize, (page + 1) * pageSize);
    if (!visible.length) return;
    navigation.hidden = rows.length <= pageSize;
    range.textContent = visible[0].order + '–' + visible.at(-1).order + ' / ' + rows.length + ' 个子任务';
    prev.disabled = page === 0;
    next.disabled = (page + 1) * pageSize >= rows.length;
    for (const [index, view] of figures.entries()) {
      const {metric, coverage, ticks, viewport, plot} = view;
      const {limit, known} = domains[index];
      coverage.textContent = known + ' / ' + rows.length + ' 有记录';
      ticks.replaceChildren();
      for (const ratio of [1, 0.75, 0.5, 0.25, 0]) {
        const tick = element('span', '', limit >= 1000 ? compact.format(limit * ratio) : number.format(limit * ratio));
        tick.style.top = (1 - ratio) * 100 + '%';
        ticks.append(tick);
      }

      const current = plot.contains(doc.activeElement) ? doc.activeElement.dataset.order : undefined;
      const left = viewport.scrollLeft;
      plot.style.setProperty('--task-columns', String(visible.length));
      const columns = visible.map(row => {
        const value = row[metric.key];
        const column = element('button', 'task-stat-column');
        column.type = 'button';
        column.dataset.order = String(row.order);
        column.dataset.state = value === null ? 'missing' : metric.key === 'tokens' && row.partial ? 'partial' : 'recorded';
        column.style.setProperty('--task-height', (value === null ? 0 : value / limit) * 100 + '%');
        column.setAttribute('aria-label', [row.order + '号 ' + row.name, row.context, metric.axis + ' ' + pointLabel(row, metric)].join('，'));
        column.title = row.name + ' · ' + pointLabel(row, metric);
        const bar = element('span', 'task-stat-bar');
        bar.setAttribute('aria-hidden', 'true');
        bar.append(element('i'));
        column.append(bar, element('span', 'task-stat-order', String(row.order).padStart(2, '0')));
        for (const event of ['click', 'focus', 'pointerenter']) column.addEventListener(event, () => choose(row));
        return column;
      });
      plot.replaceChildren(...columns);
      if (current) columns.find(column => column.dataset.order === current)?.focus({preventScroll: true});
      viewport.scrollLeft = left;
    }
    choose(visible.find(row => row.order === selected) || visible[0]);
  }

  function go(pageIndex) {
    page = pageIndex;
    for (const view of figures) view.viewport.scrollLeft = 0;
    draw();
  }
  prev.addEventListener('click', () => go(page - 1));
  next.addEventListener('click', () => go(page + 1));

  return {
    update(jobId, attempts, methods, tokenFor) {
      root.hidden = !jobId || !attempts.length;
      if (root.hidden) return;
      const nextRows = chartRows(attempts, new Map(methods.map(method => [method.id, method.name])), tokenFor);
      const nextSignature = JSON.stringify(nextRows);
      if (id === jobId && signature === nextSignature) return;
      if (id !== jobId) {
        id = jobId;
        page = 0;
        selected = undefined;
        for (const view of figures) view.viewport.scrollLeft = 0;
      }
      signature = nextSignature;
      rows = nextRows;
      page = Math.min(page, Math.ceil(rows.length / pageSize) - 1);
      domains = metrics.map(metric => {
        let maximum = 0, known = 0;
        for (const row of rows) if (row[metric.key] !== null) {
          maximum = Math.max(maximum, row[metric.key]);
          known++;
        }
        return {limit: scale(maximum), known};
      });
      legend.children[0].hidden = !rows.some(row => row.tokens !== null && row.partial);
      legend.children[1].hidden = !rows.some(row => row.duration === null || row.tokens === null);
      legend.hidden = [...legend.children].every(item => item.hidden);
      draw();
    },
  };
}
