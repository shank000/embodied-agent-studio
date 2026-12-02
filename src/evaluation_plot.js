const palette = ['#416d92', '#c17e3e', '#7c91a9', '#4c8579', '#9d7296', '#7d6a53'];

export function node(doc, tag, className = '', text = '') {
  const element = doc.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}

export function recordedValue(value) {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0;
}

export function plotSeriesKey(index) {
  return index < 26 ? String.fromCharCode(65 + index) : String(index + 1);
}

export function showSeriesColor(element, index) {
  element.style.setProperty('--paper-series', palette[index % palette.length]);
}

export function renderPlotLegend(doc, series, coverageFor) {
  const legend = node(doc, 'ul', 'evaluation-paper-legend');
  legend.setAttribute('aria-label', coverageFor ? '各方法的规划覆盖' : '图例：测评方法');
  series.forEach((method, index) => {
    const item = node(doc, 'li');
    showSeriesColor(item, index);
    const label = node(doc, 'div', 'evaluation-legend-label');
    label.append(node(doc, 'span', 'evaluation-legend-swatch', plotSeriesKey(index)),
      node(doc, 'strong', '', method.label));
    item.append(label);
    if (coverageFor) item.append(node(doc, 'small', '', coverageFor(method)));
    legend.append(item);
  });
  return legend;
}

export function plotScale(values, ceiling = Infinity) {
  const peak = values.filter(recordedValue).reduce((max, value) => Math.max(max, value), 0);
  const target = Math.min(ceiling, peak ? peak * 1.1 : Math.min(ceiling, 1));
  const rawStep = target / 4;
  const magnitude = 10 ** Math.floor(Math.log10(rawStep));
  const basis = [1, 1.25, 2, 2.5, 5, 10].find(value => value * magnitude >= rawStep) ?? 10;
  const step = basis * magnitude;
  const intervals = Math.ceil(target / step);
  const maximum = Math.min(ceiling, intervals * step);
  const ticks = Array.from({length: intervals + 1}, (_, index) => Math.min(index * step, maximum));
  return {maximum, ticks};
}

export function createPlot(doc, scale, formatTick) {
  const plot = node(doc, 'div', 'evaluation-paper-plot');
  const axis = node(doc, 'div', 'evaluation-paper-axis');
  const body = node(doc, 'div', 'evaluation-paper-body');
  const grid = node(doc, 'div', 'evaluation-paper-grid');
  const groups = node(doc, 'div', 'evaluation-paper-groups');
  axis.setAttribute('aria-hidden', 'true');
  grid.setAttribute('aria-hidden', 'true');
  const labels = scale.ticks.map(formatTick);
  axis.style.minWidth = Math.max(25, ...labels.map(label => 7 * label.length + 6)) + 'px';
  for (const [index, tick] of scale.ticks.entries()) {
    const label = node(doc, 'span', 'evaluation-paper-tick', labels[index]);
    const rule = node(doc, 'span', 'evaluation-paper-rule');
    label.style.bottom = rule.style.bottom = 100 * tick / scale.maximum + '%';
    if (tick === 0) rule.classList.add('evaluation-paper-baseline');
    axis.append(label);
    grid.append(rule);
  }
  body.append(grid, groups);
  plot.append(axis, body);
  return {plot, groups};
}

export function createPlotMark(doc, {
  index, value, maximum, label, accessibleLabel, partial = false, button = false,
}) {
  const mark = node(doc, button ? 'button' : 'div', 'evaluation-paper-mark');
  if (button) mark.type = 'button';
  else mark.setAttribute('role', 'img');
  mark.setAttribute('aria-label', accessibleLabel);
  mark.title = accessibleLabel;
  const known = recordedValue(value);
  mark.dataset.recorded = String(known);
  showSeriesColor(mark, index);
  const shape = node(doc, 'span', 'evaluation-paper-shape');
  shape.setAttribute('aria-hidden', 'true');
  shape.style.setProperty('--paper-value', String(known ? Math.min(100, 100 * value / maximum) : 0));
  if (known) {
    const fill = node(doc, 'span', 'evaluation-paper-fill');
    if (partial) fill.dataset.observed = 'true';
    if (value === 0) fill.dataset.zero = 'true';
    shape.append(fill);
  }
  const number = node(doc, 'strong', 'evaluation-paper-number', known ? label : '—');
  shape.append(number);
  const key = node(doc, 'span', 'evaluation-paper-key', plotSeriesKey(index));
  key.setAttribute('aria-hidden', 'true');
  mark.append(shape, key);
  return mark;
}
