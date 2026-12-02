export const maximumRepeats = 50;

export function parseRepeatCount(value) {
  const text = String(value ?? '').trim();
  const count = Number(text);
  if (!/^\d+$/.test(text) || !Number.isInteger(count) || count < 1 || count > maximumRepeats) {
    throw Error(`重复次数须为 1 到 ${maximumRepeats} 的整数。`);
  }
  return count;
}

export function plannedTrials(spec, keys) {
  const fallback = spec.repeats ?? 1;
  return keys.reduce((sum, key) => sum + (spec.task_repeats?.[key] ?? fallback), 0);
}

function numberField(doc, value) {
  const field = doc.createElement('input');
  field.type = 'number';
  field.min = '1';
  field.max = String(maximumRepeats);
  field.step = '1';
  field.value = String(value);
  field.dataset.labRepeat = '';
  return field;
}

export function createRepeatSettings(doc, {initial = {}, onChange = () => {}} = {}) {
  const el = (tag, value) => {
    const node = doc.createElement(tag);
    if (value !== undefined) node.textContent = value;
    return node;
  };
  const root = el('section');
  root.className = 'lab-repeat-settings';
  root.setAttribute('aria-label', '重复测评设置');
  const label = el('label', '默认重复次数');
  const count = numberField(doc, initial.repeats ?? 1);
  count.required = true;
  label.append(count);
  const header = el('div');
  header.className = 'lab-repeat-header';
  header.append(label, el('p', '同一任务、方法和种子按此次数独立执行。'));
  const details = el('details');
  const summary = el('summary', '为指定任务设置次数');
  const list = el('div');
  list.className = 'lab-repeat-overrides';
  details.append(summary, list);
  root.append(header, details);
  let tasks = [], signature = '', busy = false;
  const overrides = new Map(Object.entries(initial.task_repeats ?? {}).map(([key, value]) => [key, String(value)]));

  function changed() {
    const custom = tasks.filter(({key}) => overrides.has(key)).length;
    summary.textContent = custom ? `为指定任务设置次数 · 已单独设置 ${custom} 项` : '为指定任务设置次数';
    for (const field of list.querySelectorAll('input')) field.placeholder = count.value || '默认';
    onChange();
  }

  function render() {
    if (!details.open) return;
    list.replaceChildren();
    for (const task of tasks) {
      const row = el('label');
      const taskName = task.name || task.task_id || task.key;
      const field = numberField(doc, overrides.get(task.key) ?? '');
      field.placeholder = count.value || '默认';
      field.disabled = busy;
      field.setAttribute('aria-label', `${taskName}的重复次数（留空沿用默认）`);
      field.addEventListener('input', () => {
        if (field.value === '' && !field.validity?.badInput) overrides.delete(task.key);
        else overrides.set(task.key, field.value);
        changed();
      });
      row.append(el('span', taskName), field);
      list.append(row);
    }
  }

  details.addEventListener('toggle', render);
  count.addEventListener('input', changed);
  return {
    root,
    update(nextTasks) {
      const next = JSON.stringify(nextTasks.map(task => [task.key, task.name || task.task_id]));
      if (signature === next) return;
      tasks = nextTasks;
      signature = next;
      details.hidden = !tasks.length;
      if (tasks.length) render();
      const custom = tasks.filter(({key}) => overrides.has(key)).length;
      summary.textContent = custom ? `为指定任务设置次数 · 已单独设置 ${custom} 项` : '为指定任务设置次数';
    },
    setBusy(value) {
      busy = value;
      count.disabled = busy;
      for (const field of list.querySelectorAll('input')) field.disabled = busy;
    },
    read() {
      const repeats = parseRepeatCount(count.value);
      const task_repeats = Object.fromEntries(tasks.filter(({key}) => overrides.has(key))
        .map(({key}) => [key, parseRepeatCount(overrides.get(key))]));
      return {repeats, task_repeats};
    },
  };
}

export function openRepeatRetest(doc, {title, scope, fixedCount=false, onSubmit}) {
  if (doc.querySelector('#lab-repeat-dialog')) return;
  const dialog = doc.createElement('dialog');
  dialog.id = 'lab-repeat-dialog';
  dialog.setAttribute('aria-labelledby', 'lab-repeat-dialog-title');
  dialog.innerHTML = '<form method="dialog"><h3 id="lab-repeat-dialog-title">设置重测次数</h3><p class="lab-repeat-dialog-task"></p><p class="lab-repeat-dialog-scope"></p><label>每个种子执行次数</label><div class="lab-actions"><button type="button" class="secondary">取消</button><button type="submit">开始重测</button></div></form>';
  const form = dialog.querySelector('form');
  const field = numberField(doc, 1);
  field.required = true;
  const label = dialog.querySelector('label');
  label.hidden = fixedCount;
  if (fixedCount) dialog.querySelector('h3').textContent = '重测此任务';
  else label.append(field);
  dialog.querySelector('.lab-repeat-dialog-task').textContent = title;
  dialog.querySelector('.lab-repeat-dialog-scope').textContent = scope;
  dialog.querySelector('button[type=button]').addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', () => dialog.remove(), {once:true});
  form.addEventListener('submit', event => {
    event.preventDefault();
    if (fixedCount) { dialog.close(); onSubmit(); return; }
    let times;
    try { times = parseRepeatCount(field.value); }
    catch (error) { field.setCustomValidity(error.message); field.reportValidity(); return; }
    dialog.close();
    onSubmit(times);
  });
  field.addEventListener('input', () => field.setCustomValidity(''));
  doc.body.append(dialog);
  dialog.showModal();
  (fixedCount ? dialog.querySelector('[type=submit]') : field).focus();
}
