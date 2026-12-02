import {isEvaluationJob,labJobName} from './job_card.js';
import {engineLabel} from './engine_label.js';

const favoritePrefix = 'tieract.lab.job-favorite.v1.';
const recordGroups = [
  ['live', '执行中'],
  ['completed', '已结束'],
  ['stopped', '已停止 / 中断'],
  ['failed', '失败 / 受阻'],
  ['unknown', '待确认'],
];
const statusFilters = [['all', '全部状态'], ...recordGroups];
const statusGroup = new Map([
  ...['loading', 'waiting_resource', 'running', 'submitting', 'cancelling'].map(status => [status, 'live']),
  ['queued', 'queued'],
  ['completed', 'completed'],
  ...['cancelled', 'canceled', 'interrupted', 'paused', 'stopped'].map(status => [status, 'stopped']),
  ...['failed', 'blocked', 'timed_out', 'invalid'].map(status => [status, 'failed']),
]);

export const labRecordStatusGroup = status => statusGroup.get(status) || 'unknown';

// The scheduler can promote a row before the archived list has refreshed.
export function reconcileRecordQueue(rows, scheduler) {
  if (!scheduler?.job_id || labRecordStatusGroup(scheduler.status) !== 'live') return rows;
  return rows.map(job => job.id === scheduler.job_id && job.status === 'queued' &&
    isEvaluationJob(job) ? {...job, status: scheduler.status, queue_position: null} : job);
}
const normalize = value => String(value ?? '').normalize('NFKC').toLowerCase().trim();

export function createJobFavorites(getStorage) {
  const session = new Map();
  return {
    has(id) {
      if (session.has(id)) return session.get(id);
      try { return getStorage().getItem(favoritePrefix + id) === '1'; }
      catch { return false; }
    },
    set(id, favorite) {
      try {
        const storage = getStorage(), key = favoritePrefix + id;
        if (favorite) storage.setItem(key, '1');
        else storage.removeItem(key);
        session.delete(id);
        return true;
      } catch {
        session.set(id, favorite);
        return false;
      }
    },
    matchesStorageEvent(event) {
      return event.key === null || event.key?.startsWith(favoritePrefix) === true;
    },
  };
}

function searchText(job) {
  const plan = job.frozen_plan || job;
  const spec = job.spec || plan.spec || {};
  const engine = spec.backend || plan.spec?.backend;
  const methods = Object.values(plan.methods || job.methods || {});
  const engineName = typeof engine === 'string' ? engineLabel(engine, engine.replaceAll('_', '-')) : '';
  return normalize([labJobName(job), plan.display_name, engine, engineName, spec.model,
    ...methods.map(method => method?.recipe?.name || method?.name),
    job.suite].filter(Boolean).join(' '));
}

export function filterLabRecords(rows, {view, query, status}, favorites) {
  const words = normalize(query).split(/\s+/u).filter(Boolean);
  const buckets = new Map(recordGroups.map(([key]) => [key, {starred: [], other: []}]));
  const totals = {};
  let favoriteCount = 0;
  for (const job of rows) {
    const key = labRecordStatusGroup(job.status);
    // Queue jobs have their own list and are never counted in history groups.
    if (key === 'queued') continue;
    const favorite = favorites.has(job.id);
    if (favorite) favoriteCount++;
    if (view === 'favorites' && !favorite) continue;
    if (words.length) {
      const searchable = searchText(job);
      if (!words.every(word => searchable.includes(word))) continue;
    }
    totals[key] = (totals[key] || 0) + 1;
    if (status !== 'all' && status !== key) continue;
    const bucket = buckets.get(key);
    (favorite ? bucket.starred : bucket.other).push(job);
  }
  const groups = recordGroups.map(([key, label]) => {
    const {starred, other} = buckets.get(key);
    return {key, label, rows: [...starred, ...other]};
  }).filter(group => group.rows.length);
  return {rows: groups.flatMap(group => group.rows), groups, favoriteCount, totals};
}

export function paintLabRecordGroups(list, groups, renderCard) {
  const document = list.ownerDocument;
  const focused = list.contains(document.activeElement) ? document.activeElement : null;
  const nodeKey = node => node.dataset.jobRow ? 'job/' + node.dataset.jobRow : 'group/' + node.dataset.recordGroup;
  const previous = new Map([...list.children].map(node => [nodeKey(node), node]));
  const next = [];
  for (const group of groups) {
    if (group.key) {
      const key = 'group/' + group.key;
      let heading = previous.get(key);
      if (!heading) {
        heading = document.createElement('h4');
        heading.className = 'lab-record-section';
        heading.dataset.recordGroup = group.key;
        heading.append(document.createElement('span'), document.createElement('small'));
      }
      const [name, count] = heading.children;
      if (name.textContent !== group.label) name.textContent = group.label;
      if (count.textContent !== String(group.rows.length)) count.textContent = String(group.rows.length);
      previous.delete(key);
      next.push(heading);
    }
    for (const job of group.rows) {
      const key = 'job/' + job.id;
      next.push(renderCard(job, previous.get(key)));
      previous.delete(key);
    }
  }
  for (const obsolete of previous.values()) obsolete.remove();
  next.forEach((node, index) => {
    if (list.children[index] !== node) list.insertBefore(node, list.children[index] || null);
  });
  if (focused?.isConnected && document.activeElement !== focused) focused.focus({preventScroll: true});
}

export function createLabRecordTools(doc, onChange) {
  const root = doc.createElement('div');
  root.className = 'lab-record-tools';
  root.innerHTML = `<div class="lab-record-search">
    <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4 4"/></svg>
    <input type="search" aria-label="搜索测评记录" placeholder="名称、方法或仿真环境" autocomplete="off">
    <button type="button" class="lab-record-clear" aria-label="清空搜索" hidden>×</button>
  </div>
  <div class="lab-record-filter-row">
    <div class="lab-record-views" role="group" aria-label="测评记录范围">
      <button type="button" data-record-view="all" aria-pressed="true">全部 <span>0</span></button>
      <button type="button" data-record-view="favorites" aria-pressed="false" title="收藏保存在当前浏览器">收藏 <span>0</span></button>
    </div>
    <select class="lab-record-status" aria-label="测评状态筛选">${statusFilters.map(
      ([key, label]) => `<option value="${key}">${label}</option>`).join('')}</select>
  </div>
  <p class="lab-record-count" role="status"></p>`;
  const search = root.querySelector('input'), clear = root.querySelector('.lab-record-clear');
  const status = root.querySelector('select'), count = root.querySelector('.lab-record-count');
  const buttons = [...root.querySelectorAll('[data-record-view]')];
  let view = 'all', query = '';
  function change() {
    query = search.value.trim();
    clear.hidden = !search.value;
    for (const button of buttons) button.setAttribute('aria-pressed', String(button.dataset.recordView === view));
    onChange();
  }
  search.addEventListener('input', event => { if (!event.isComposing) change(); });
  search.addEventListener('compositionend', change);
  clear.addEventListener('click', () => { search.value = ''; change(); search.focus(); });
  status.addEventListener('change', change);
  for (const button of buttons) button.addEventListener('click', () => {
    if (view !== button.dataset.recordView) { view = button.dataset.recordView; change(); }
  });
  return {
    root,
    filter: () => ({view, query, status: status.value}),
    filtered: () => view !== 'all' || Boolean(query) || status.value !== 'all',
    focusView: () => buttons.find(button => button.dataset.recordView === view)?.focus(),
    reset() { view = 'all'; search.value = ''; status.value = 'all'; change(); buttons[0].focus(); },
    paint({total, visible, favorites, outside, totals = {}}) {
      for (const option of status.options) {
        if (option.value === 'all') continue;
        const label = statusFilters.find(([key]) => key === option.value)?.[1];
        const text = `${label} · ${totals[option.value] || 0}`;
        if (option.textContent !== text) option.textContent = text;
      }
      for (const [index, value] of [total, favorites].entries()) {
        const target = buttons[index].querySelector('span');
        if (target.textContent !== String(value)) target.textContent = value;
      }
      const message = outside ? `显示 ${visible} 条 · 当前详情不在筛选结果中` : `显示 ${visible} 条记录`;
      if (count.textContent !== message) count.textContent = message;
    },
  };
}

export function createJobFavoriteButton(doc) {
  const button = doc.createElement('button');
  button.type = 'button';
  button.className = 'lab-job-favorite';
  button.dataset.jobFavorite = '';
  button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3 2.8 5.7 6.3.9-4.5 4.4 1.1 6.3-5.7-3-5.7 3 1.1-6.3-4.5-4.4 6.3-.9z"/></svg>';
  return button;
}


export function queuedEvaluations(rows, pendingJobs = []) {
  const positions = new Map((Array.isArray(pendingJobs) ? pendingJobs : []).map(
    ({id, queue_position}) => [id, queue_position]));
  const validPosition = value => Number.isInteger(value) && value > 0;
  return rows.filter(job => isEvaluationJob(job) && job.status === 'queued')
    .map(job => {
      const position = positions.get(job.id) ?? job.queue_position;
      return {job, position: validPosition(position) ? position : null};
    })
    .sort((first, second) =>
      (first.position ?? Infinity) - (second.position ?? Infinity) ||
      (Date.parse(first.job.created_at) || 0) - (Date.parse(second.job.created_at) || 0));
}

export function createLabEvaluationQueue(doc, select) {
  const root = doc.createElement('details');
  root.className = 'lab-evaluation-queue';
  root.innerHTML = '<summary><span class="lab-queue-title">测评队列</span><span class="lab-queue-count"></span></summary>' +
    '<ol class="lab-queue-list" aria-label="排队中的测评"></ol><p class="lab-queue-empty">暂无排队测评</p>';
  const list = root.querySelector('ol'), count = root.querySelector('.lab-queue-count');
  const empty = root.querySelector('.lab-queue-empty');
  const putText = (node, value) => { if (node.textContent !== value) node.textContent = value; };

  function queueRow(id) {
    const row = doc.createElement('li'), button = doc.createElement('button');
    row.dataset.queueJob = id;
    button.type = 'button';
    button.innerHTML = '<span class="lab-queue-position"></span><span class="lab-queue-name"></span>' +
      '<span class="lab-queue-arrow" aria-hidden="true">›</span>';
    button.addEventListener('click', () => select(id));
    row.append(button);
    return row;
  }

  let previousCount = 0;
  return {
    root,
    paint(entries, selectedId) {
      putText(count, entries.length ? `${entries.length} 项等待` : '无排队');
      if (entries.length && !previousCount) root.open = true;
      if (!entries.length && previousCount) root.open = false;
      previousCount = entries.length;
      list.hidden = !entries.length;
      empty.hidden = !!entries.length;
      const existing = new Map([...list.children].map(row => [row.dataset.queueJob, row]));
      entries.forEach(({job, position}, index) => {
        const row = existing.get(job.id) || queueRow(job.id), button = row.firstElementChild;
        existing.delete(job.id);
        putText(button.querySelector('.lab-queue-position'), position == null ? '排队' : `第 ${position} 位`);
        const label = button.querySelector('.lab-queue-name'), name = labJobName(job);
        putText(label, name);
        label.title = name;
        if (job.id === selectedId) button.setAttribute('aria-current', 'true');
        else button.removeAttribute('aria-current');
        if (list.children[index] !== row) list.insertBefore(row, list.children[index] || null);
      });
      for (const row of existing.values()) row.remove();
    },
  };
}
