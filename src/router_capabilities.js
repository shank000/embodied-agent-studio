import {capabilityReadNote, capabilitySettingText, documentedReasoning, reasoningSourceLink} from './model_reasoning.js';

export function installRouterCapabilities(root, buttonGroup, targets, fetchProfiles) {
  const doc = root.ownerDocument;
  const button = doc.createElement('button');
  button.type = 'button';
  button.className = 'secondary';
  button.dataset.routerLegacyCapabilities='';
  button.textContent = '读取推理档位';
  buttonGroup.prepend(button);
  const panel = doc.createElement('div');
  panel.className = 'connection-validation router-reasoning-results';
  panel.setAttribute('aria-live', 'polite');
  panel.hidden = true;
  buttonGroup.after(panel);
  let sequence = 0;
  const field = (row, key) => row.querySelector('[data-field="' + key + '"]');

  function reset() {
    sequence++;
    button.textContent = '读取推理档位';
    button.disabled = !fetchProfiles;
    panel.replaceChildren();
    panel.hidden = true;
  }
  reset();
  function show(row, report, position) {
    const line = doc.createElement('section');
    const heading = doc.createElement('strong');
    heading.textContent = '模型 ' + position + ' · ' + field(row, 'model').value;
    heading.title = row.dataset.id;
    line.append(heading);
    const profile = documentedReasoning({provider:field(row,'provider').value,
      model:field(row,'model').value.trim(),base_url:field(row,'base_url').value.trim()}, report);
    const levels = report.levels ?? profile?.levels;
    const description = doc.createElement('p');
    description.textContent = capabilitySettingText(report, profile) || capabilityReadNote(report);
    line.append(description);
    if (levels?.length) {
      const current = field(row, 'reasoning');
      const select = doc.createElement('select');
      select.setAttribute('aria-label', row.dataset.id + ' 推理强度');
      const append = (value, label) => {
        const option = doc.createElement('option');
        option.value = value;
        option.textContent = label;
        select.append(option);
      };
      const defaultLevel = report.default_level ?? profile?.defaultLevel;
      append('', defaultLevel ? '服务默认（' + defaultLevel + '）' : '服务默认');
      levels.forEach(level => append(level, level));
      if (current.value && !levels.includes(current.value)) append(current.value, '沿用当前值（' + current.value + '）');
      select.value = current.value;
      select.addEventListener('change', () => {
        current.value = select.value;
        current.dispatchEvent(new doc.defaultView.Event('change', {bubbles:true}));
      });
      current.addEventListener('change', () => { select.value = current.value; }, {signal: listeners.signal});
      line.append(select);
    }
    const source = reasoningSourceLink(report, profile);
    if (source) {
      const link = doc.createElement('a');
      link.href = source.url;
      link.textContent = source.label;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      line.append(link);
    }
    if (report.metadata_status && report.metadata_status !== 'read' &&
        capabilityReadNote(report) !== description.textContent) {
      const issue = doc.createElement('small');
      issue.textContent = capabilityReadNote(report);
      line.append(issue);
    }
    panel.append(line);
  }
  let listeners = new doc.defaultView.AbortController();
  function invalidate() {
    listeners.abort();
    listeners = new doc.defaultView.AbortController();
    reset();
  }
  for (const event of ['input','change']) root.addEventListener(event, ev => {
    if (ev.target.matches('[data-field=model],[data-field=base_url],[data-field=provider],[data-field=api_key],[data-field=weight],[data-router=enabled]')) invalidate();
  });
  button.addEventListener('click', async () => {
    invalidate();
    const rows = Array.from(targets.children).filter(row=>!row.hasAttribute('data-catalog-managed'));
    if (!rows.some(row => Number(field(row,'weight').value) > 0)) return;
    const ticket = sequence;
    button.disabled = true;
    button.textContent = '正在读取…';
    try {
      const result = await fetchProfiles();
      if (ticket !== sequence) return;
      if (!Array.isArray(result.models)) throw Error('模型能力未返回，请重试。');
      for (const [index, row] of rows.entries()) {
        if (!(Number(field(row, 'weight').value) > 0)) continue;
        const report = result.models.find(item => item.target_id === row.dataset.id);
        if (report) show(row, report, index + 1);
      }
      if (!panel.children.length) panel.textContent = '当前目标的推理档位尚未公布。';
    } catch (error) {
      if (ticket === sequence) panel.textContent = error.message || '暂时无法读取模型能力。';
    } finally {
      if (ticket === sequence) {
        button.textContent = '读取推理档位';
        button.disabled = false;
        panel.hidden = false;
      }
    }
  });
  return invalidate;
}
