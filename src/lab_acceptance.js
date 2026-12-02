const finite = value => typeof value === 'number' && Number.isFinite(value) ? value : null;
const judgment = value => typeof value === 'boolean' ? value : null;
const overallKey = 'overall';
const operators = new Map(Object.entries({lt:'<',lte:'≤',le:'≤',gt:'>',gte:'≥',ge:'≥',eq:'=', '<':'<','<=':'≤','≤':'≤','>':'>','>=':'≥','≥':'≥','==':'=','=':'='}));
const numberFormat = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 6, useGrouping: false});

function formatNumber(value) {
  const magnitude = Math.abs(value);
  return magnitude && (magnitude < 0.000001 || magnitude >= 1e9) ? value.toExponential(3) : numberFormat.format(value);
}

function statusLabel(passed) {
  return passed === true ? '通过' : passed === false ? '未通过' : '未记录结果';
}

function thresholdLabel(point, unit) {
  if (point.threshold === null) return '—';
  const operator = operators.get(point.operator);
  return `${operator ? `${operator} ` : ''}${formatNumber(point.threshold)}${unit ? ` ${unit}` : ''}`;
}

function sampleLabel(sample, index) {
  const labels = [];
  if (sample.round !== null) labels.push(`第 ${sample.round} 轮`);
  if (sample.elapsed !== null) labels.push(`${formatNumber(sample.elapsed)} 秒`);
  return labels.join(' · ') || `第 ${index + 1} 条记录`;
}

export function acceptanceSeries(raw) {
  const samples = [];
  const checks = new Map();
  const overall = {key: overallKey, label: '整体验收', unit: '', numeric: false, threshold: false, points: new Map()};
  for (const rawSample of Array.isArray(raw) ? raw : []) {
    if (!rawSample || typeof rawSample !== 'object') continue;
    const sample = {elapsed: finite(rawSample.elapsed_s), round: finite(rawSample.round), success: judgment(rawSample.success)};
    const index = samples.length;
    const pending = [];
    for (const check of Array.isArray(rawSample.checks) ? rawSample.checks : []) {
      if (!check || typeof check.id !== 'string' || !check.id.trim()) continue;
      const unit = typeof check.unit === 'string' ? check.unit : '';
      const point = {value: finite(check.value), threshold: finite(check.threshold), passed: judgment(check.passed), operator: check.operator};
      if (point.value === null && point.passed === null) continue;
      const key = JSON.stringify([check.id, unit]);
      let series = checks.get(key);
      if (!series) {
        series = {key, label: typeof check.label === 'string' && check.label.trim() ? check.label : check.id, unit, numeric: false, threshold: false, points: new Map()};
        checks.set(key, series);
      }
      pending.push([series, point]);
    }
    if (!pending.length && sample.success === null) continue;
    samples.push(sample);
    if (sample.success !== null) overall.points.set(index, {value:null, threshold:null, passed:sample.success});
    for (const [series, point] of pending) {
      if (series.points.has(index)) continue;
      series.numeric ||= point.value !== null;
      series.threshold ||= point.threshold !== null;
      series.points.set(index, point);
    }
  }
  const results = [...checks.values()];
  if (overall.points.size) results.push(overall);
  return {samples, results, preferred: results.find(series => series.numeric)?.key || (overall.points.size ? overallKey : results[0]?.key)};
}

export function createAcceptanceDetail(host) {
  const doc = host.ownerDocument;
  host.innerHTML = `<header class="acceptance-heading"><div><h4>环境验收</h4><p class="acceptance-status"></p></div>
    <label class="acceptance-choice"><span>验收条件</span><select aria-label="验收条件"></select></label></header>
    <div class="acceptance-empty" hidden></div>
    <div class="acceptance-data" hidden><div class="acceptance-readout"><strong></strong><p></p></div>
      <details class="acceptance-records"><summary>查看验收记录</summary><table><thead><tr><th scope="col">记录</th><th scope="col">实际值</th><th scope="col">验收阈值</th><th scope="col">结果</th></tr></thead><tbody></tbody></table></details>
    </div>`;
  const choice = host.querySelector('label');
  const select = host.querySelector('select');
  const status = host.querySelector('.acceptance-status');
  const empty = host.querySelector('.acceptance-empty');
  const data = host.querySelector('.acceptance-data');
  const records = host.querySelector('details');
  const readout = host.querySelector('.acceptance-readout');
  const tbody = records.querySelector('tbody');
  let identity = null, serialized = '', selected = '', optionsKey = '', series = acceptanceSeries([]);
  let tableMeasure = '', tableRows = new Map();

  function paintRecords(measure, unit) {
    if (tableMeasure !== measure.key) {
      tableMeasure = measure.key;
      tableRows = new Map();
      tbody.replaceChildren();
    }
    const invisible = [false,!measure.numeric,!measure.threshold,![...measure.points.values()].some(point=>point.passed!==null)];
    [...records.querySelectorAll('th')].forEach((heading,index)=>{heading.hidden=invisible[index];});
    const previous = new Map(tableRows);
    let next = tbody.firstElementChild;
    for (const [index,point] of measure.points) {
      let row = tableRows.get(index);
      if (!row) {
        row = doc.createElement('tr');
        for (let column=0; column<4; column++) row.append(doc.createElement('td'));
        tableRows.set(index,row);
      }
      const cells = [sampleLabel(series.samples[index],index),point.value === null?'—':`${formatNumber(point.value)}${unit}`,thresholdLabel(point,measure.unit),statusLabel(point.passed)];
      cells.forEach((value,column)=>{
        const cell = row.children[column];
        if (cell.textContent !== value) cell.textContent = value;
        cell.hidden = invisible[column];
      });
      if (row !== next) tbody.insertBefore(row,next);
      next = row.nextElementSibling;
      previous.delete(index);
    }
    for (const [index,row] of previous) { row.remove();tableRows.delete(index); }
  }

  function paint() {
    const measure = series.results.find(entry => entry.key === selected);
    if (!measure) return;
    const [index, point] = [...measure.points.entries()].at(-1);
    const unit = measure.unit ? ` ${measure.unit}` : '';
    const hasValue = point.value !== null;
    const outcome = statusLabel(point.passed);
    readout.querySelector('strong').textContent = hasValue ? `${formatNumber(point.value)}${unit}` : outcome;
    readout.querySelector('p').textContent = [sampleLabel(series.samples[index],index), hasValue && point.passed !== null ? outcome : '', point.threshold !== null ? `验收阈值 ${thresholdLabel(point,measure.unit)}` : ''].filter(Boolean).join(' · ');
    readout.dataset.judgment = point.passed === true ? 'pass' : point.passed === false ? 'miss' : 'unknown';
    if(records.open)paintRecords(measure,unit);
  }

  select.addEventListener('change', () => { selected = select.value; paint(); });
  records.addEventListener('toggle',()=>{if(records.open)paint();});

  return {update({key, evidence, active, runId} = {}) {
    if (identity !== key) {
      identity = key;serialized = '';selected = '';records.open = false;series = acceptanceSeries([]);
      tableMeasure = '';
    }
    const raw = evidence?.acceptance?.samples;
    const signature = Array.isArray(raw) ? JSON.stringify(raw) : '';
    if (serialized !== signature && Array.isArray(raw)) {
      serialized = signature;
      series = acceptanceSeries(raw);
      if (!series.results.some(entry => entry.key === selected)) selected = series.preferred || '';
      const nextOptions = JSON.stringify(series.results.map(entry => [entry.key,entry.label,entry.unit]));
      if (nextOptions !== optionsKey) {
        optionsKey = nextOptions;
        select.replaceChildren(...series.results.map(({key,label,unit})=>{
          const option = doc.createElement('option');option.value=key;option.textContent=unit?`${label}（${unit}）`:label;return option;
        }));
      }
      if (select.value !== selected) select.value = selected;
      paint();
    }
    const available = series.results.length > 0;
    select.disabled = series.results.length < 2;
    choice.hidden = series.results.length < 2;
    empty.hidden = available;
    data.hidden = !available;
    const waiting = evidence?.status === 'loading' || evidence?.status === 'pending';
    const error = evidence?.status === 'error';
    const partial = evidence?.acceptance?.partial === true;
    const description = ['环境实际记录', available ? `${series.samples.length} 条验收记录` : '', partial ? '当前仅有部分记录' : ''].filter(Boolean).join(' · ');
    if (status.textContent !== description) status.textContent = description;
    const emptyText = error ? '暂时读取不到环境验收记录。' : waiting ? '正在读取已记录的验收数据…' : active ? '等待环境返回首条验收记录。' : runId ? '此子任务暂无可显示的环境验收记录。' : '此子任务尚无可用的验收记录。';
    if (empty.textContent !== emptyText) empty.textContent = emptyText;
  }};
}
