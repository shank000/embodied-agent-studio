import {createPlot, createPlotMark, node, plotScale, plotSeriesKey, recordedValue as isValue, renderPlotLegend} from './evaluation_plot.js';

const count = new Intl.NumberFormat('zh-CN');
const number = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 2});
const percent = new Intl.NumberFormat('zh-CN', {style: 'percent', maximumFractionDigits: 1});
const evidencePageSize = 8;
const specs = [
  {key: 'length', title: '指令长度', unit: '词/条', caption: '每条实际生效指令的平均分词数。'},
  {key: 'switches', title: '切换频率', unit: '次/试验', caption: '每项试验中，相邻生效指令发生变化的平均次数。'},
  {key: 'specificity', title: '具体性', ratio: true, caption: '含具体动作限定的生效指令所占比例。'},
  {key: 'vocabulary', title: '词汇丰富度', ratio: true, caption: '不同词数除以总词数，随样本文本长度变化。'},
];

function asList(value) {
  return Array.isArray(value) ? value : [];
}

function measurement(value, spec) {
  return spec.ratio ? percent.format(value) : number.format(value) + ' ' + spec.unit;
}

function sourceCount(value, unit) {
  return isValue(value) ? count.format(value) + ' ' + unit : '';
}

function coveringText(coverage = {}) {
  const facts = [];
  if (isValue(coverage.withPlan) && isValue(coverage.planned)) {
    facts.push(count.format(coverage.withPlan) + ' / ' + count.format(coverage.planned) + ' 项有生效计划');
  }
  if (isValue(coverage.activeInstructions)) facts.push(sourceCount(coverage.activeInstructions, '条生效指令'));
  if (coverage.missing) facts.push(sourceCount(coverage.missing, '项无生效计划'));
  if (coverage.unreadable) facts.push(sourceCount(coverage.unreadable, '项记录未能读取'));
  if (coverage.partial) facts.push(sourceCount(coverage.partial, '项记录不完整'));
  return facts.join(' · ') || '覆盖待确认';
}

function metricBasis(metric, spec, observed) {
  const numerator = observed ? metric.observedNumerator : metric.numerator;
  const denominator = observed ? metric.observedDenominator : metric.denominator;
  if (!isValue(denominator)) return '';
  if (spec.key === 'specificity' && isValue(numerator)) {
    return count.format(numerator) + ' / ' + count.format(denominator) + ' 条含可执行细节';
  }
  if (spec.key === 'vocabulary' && isValue(numerator)) {
    return count.format(numerator) + ' 个不同词 / ' + count.format(denominator) + ' 个词';
  }
  return sourceCount(denominator, spec.key === 'switches' ? '项试验' : '条指令');
}

function metricText(metric, spec, strict, observed, planned) {
  if (!strict && !observed) return '暂无可比较的配对证据';
  const basis = metricBasis(metric, spec, observed);
  if (observed) return ['仅有已记录样本，暂无配对', basis].filter(Boolean).join(' · ');
  const coverage = isValue(metric.pairedRuns) && isValue(planned)
    ? count.format(metric.pairedRuns) + ' / ' + count.format(planned) + ' 项配对试验' : '';
  return [coverage, basis].filter(Boolean).join(' · ');
}

function canOpenRound(source) {
  return typeof source.runId === 'string' && source.runId.trim().length > 0 &&
    Number.isInteger(source.round) && source.round >= 0;
}

function taskContext(source) {
  const meta = [
    typeof source.taskLabel === 'string' && source.taskLabel ? source.taskLabel : '试验记录',
    source.seed == null ? '' : '种子 ' + source.seed,
    source.repeat == null ? '' : '第 ' + source.repeat + ' 次',
  ];
  return meta.filter(Boolean).join(' · ');
}

function evidenceFacts(source, spec) {
  if (spec.key === 'length') return sourceCount(source.words, '词');
  if (spec.key === 'switches') {
    if (source.changed === true) return Number.isInteger(source.priorRound)
      ? '相对第 ' + source.priorRound + ' 轮切换' : '记录到指令切换';
    if (source.changed === false) return '当轮未切换';
  }
  if (spec.key === 'specificity') {
    if (source.specific === true) {
      const reasons = asList(source.reasons).filter(reason => typeof reason === 'string' && reason);
      return reasons.length ? reasons.join(' · ') : '含可执行细节';
    }
    if (source.specific === false) return '未记录具体动作限定';
  }
  return '';
}

export function createEvaluationPlanFeatures(host, {onOpenRound} = {}) {
  const doc = host.ownerDocument;
  const root = node(doc, 'section', 'eval-plan-features');
  root.setAttribute('aria-label', '规划指令特征');

  const intro = node(doc, 'header', 'plan-feature-intro');
  const description = node(doc, 'p');
  intro.append(node(doc, 'h3', '', '规划指令特征'), description);

  const status = node(doc, 'div', 'plan-feature-status');
  status.setAttribute('role', 'status');
  const figure = node(doc, 'figure', 'plan-feature-figure');
  const legendHost = node(doc, 'div');
  const grid = node(doc, 'div', 'plan-feature-grid');
  const caption = node(doc, 'figcaption', 'plan-feature-caption',
    '每栏使用独立的纵轴。斜纹表示仅有已记录样本，柱位的短横线表示缺少记录。点击柱可查看原始指令和轮次。');
  figure.append(legendHost, grid, caption);

  const evidence = node(doc, 'section', 'plan-feature-evidence');
  evidence.setAttribute('aria-label', '规划指令轮次证据');
  evidence.hidden = true;

  root.append(intro, status, figure, evidence);
  host.replaceChildren(root);

  let selected = null;
  let page = 0;
  let lastTrigger = null;

  function hideEvidence(restoreFocus = false) {
    const trigger = lastTrigger;
    trigger?.setAttribute('aria-pressed', 'false');
    lastTrigger = null;
    selected = null;
    evidence.hidden = true;
    evidence.replaceChildren();
    if (restoreFocus) trigger?.focus();
  }

  function drawEvidence() {
    if (!selected) return;
    const {spec, method, sources, observed} = selected;
    const title = node(doc, 'h4', '', spec.title + ' · ' + method.label);
    title.tabIndex = -1;
    const heading = node(doc, 'header', 'plan-feature-evidence-head');
    heading.append(title, action('收起证据', () => hideEvidence(true)));
    const caption = node(doc, 'p', 'plan-feature-caption',
      (observed ? '已记录试验' : '参与指标的配对试验') + ' · ' + count.format(sources.length) + ' 条生效指令');
    const list = node(doc, 'ol', 'plan-feature-evidence-list');
    const start = page * evidencePageSize;
    const end = Math.min(start + evidencePageSize, sources.length);
    for (const source of sources.slice(start, end)) {
      const row = node(doc, 'li');
      const body = node(doc, 'div', 'plan-feature-evidence-body');
      const task = node(doc, 'strong', 'plan-feature-evidence-task', taskContext(source));
      const directive = node(doc, 'div', 'plan-feature-directive', source.directive);
      body.append(task, directive);
      const facts = evidenceFacts(source, spec);
      if (facts) body.append(node(doc, 'small', 'plan-feature-observation', facts));
      row.append(body);
      if (onOpenRound && canOpenRound(source)) {
        const button = action('查看第 ' + source.round + ' 轮', () => onOpenRound(source));
        button.setAttribute('aria-label', '查看 ' + taskContext(source) + ' 的第 ' + source.round + ' 轮');
        row.append(button);
      } else {
        row.append(node(doc, 'small', 'plan-feature-observation',
          Number.isInteger(source.round) ? '第 ' + source.round + ' 轮' : '轮次待确认'));
      }
      list.append(row);
    }
    evidence.replaceChildren(heading, caption, list);
    if (sources.length > evidencePageSize) {
      const pager = node(doc, 'nav', 'plan-feature-evidence-pager');
      pager.setAttribute('aria-label', '规划证据分页');
      const pageNote = node(doc, 'small', 'plan-feature-observation', (start + 1) + '–' + end + ' / ' + sources.length);
      pageNote.setAttribute('role', 'status');
      const previous = action('上一页', () => changeEvidencePage(-1));
      previous.disabled = start === 0;
      const next = action('下一页', () => changeEvidencePage(1));
      next.disabled = end >= sources.length;
      pager.append(previous, pageNote, next);
      evidence.append(pager);
    }
    evidence.hidden = false;
    title.focus({preventScroll: true});
    evidence.scrollIntoView?.({block: 'nearest'});
  }

  function changeEvidencePage(offset) {
    page += offset;
    drawEvidence();
  }

  function action(label, handler) {
    const button = node(doc, 'button', 'plan-feature-action', label);
    button.type = 'button';
    button.addEventListener('click', handler);
    return button;
  }

  function renderMetric(series, spec, planned) {
    const card = node(doc, 'section', 'plan-feature-card');
    card.dataset.metric = spec.key;
    card.setAttribute('aria-label', spec.title);
    const top = node(doc, 'header', 'plan-feature-heading');
    top.append(node(doc, 'h4', '', spec.title), node(doc, 'span', '', spec.ratio ? '%' : spec.unit));
    const values = series.map(method => {
      const metric = method.metrics?.[spec.key] ?? {};
      return isValue(metric.value) ? metric.value : metric.observedValue;
    });
    const scale = plotScale(values, spec.ratio ? 1 : Infinity);
    if (!values.some(isValue)) scale.ticks = [];
    const {plot, groups} = createPlot(doc, scale, spec.ratio ? percent.format : number.format);
    const frame = node(doc, 'div', 'plan-feature-plot-scroll');
    frame.style.setProperty('--paper-group-min', Math.max(108, 34 * series.length) + 'px');
    const columns = node(doc, 'div', 'evaluation-paper-columns');
    const pairing = node(doc, 'p', 'plan-feature-pairing');
    const coverage = [];
    for (const [i, method] of series.entries()) {
      const metric = method.metrics?.[spec.key] ?? {};
      const paired = isValue(metric.value);
      const observed = !paired && isValue(metric.observedValue);
      const sources = asList(metric.sources).filter(source => source && (!paired || source.paired === true));
      const value = values[i];
      const fact = metricText(metric, spec, paired, observed, planned);
      const measurementLabel = paired ? measurement(value, spec)
        : observed ? '观察 ' + measurement(value, spec) : '暂无数据';
      const mark = createPlotMark(doc, {
        index: i, value, maximum: scale.maximum, label: isValue(value) ? (spec.ratio ? percent : number).format(value) : '',
        accessibleLabel: [method.label, measurementLabel, fact].join(' · '), partial: observed, button: sources.length > 0,
      });
      mark.classList.add('plan-feature-bar');
      const coverageLabel = paired && isValue(metric.pairedRuns) && isValue(planned)
        ? count.format(metric.pairedRuns) + '/' + count.format(planned) : paired ? '配对' : observed ? '观察' : '缺失';
      coverage.push(plotSeriesKey(i) + ' ' + coverageLabel);
      if (sources.length) {
        mark.setAttribute('aria-pressed', 'false');
        mark.addEventListener('click', () => {
          if (lastTrigger === mark) {
            hideEvidence(true);
            return;
          }
          lastTrigger?.setAttribute('aria-pressed', 'false');
          lastTrigger = mark;
          mark.setAttribute('aria-pressed', 'true');
          selected = {spec, method, sources, observed};
          page = 0;
          drawEvidence();
        });
      }
      columns.append(mark);
    }
    pairing.textContent = '配对样本 ' + coverage.join(' · ');
    groups.append(columns);
    frame.append(plot);
    card.append(top, frame, pairing, node(doc, 'p', 'plan-feature-caption', spec.caption));
    return card;
  }

  function update({data, loading, error} = {}) {
    hideEvidence();
    legendHost.replaceChildren();
    grid.replaceChildren();
    const series = asList(data?.series);
    const populated = !loading && !error && series.length > 0;
    figure.hidden = !populated;
    status.hidden = populated;

    description.textContent = populated
      ? '从生效计划中提取四项指标，按配对试验比较。'
      : '';
    if (!populated) {
      status.textContent = loading ? '正在读取生效计划…'
        : error ? '无法读取规划记录。' + String(error.message ?? error)
          : '等待载入可比试验的生效计划。';
      return;
    }
    const legend = renderPlotLegend(doc, series, method => coveringText(method.coverage ?? {}));
    legend.classList.add('plan-feature-coverage');
    legendHost.append(legend);
    for (const spec of specs) grid.append(renderMetric(series, spec, data.matchedTrials));
  }

  update();
  return {update};
}
