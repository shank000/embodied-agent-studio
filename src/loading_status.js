// Local request feedback only. This does not own requests, retries, or job state.
// An unknown duration has no numeric value; time elapsed is not completion.
export function createLoadingStatus(node, {region = null} = {}) {
  const regions = Array.isArray(region) ? region : region ? [region] : [];
  let generation = 0;
  node.setAttribute('role', 'status');
  node.setAttribute('aria-live', 'polite');
  node.setAttribute('aria-atomic', 'true');
  node.hidden = true;
  const clear = () => {
    node.hidden = true;
    node.replaceChildren();
    node.removeAttribute('data-state');
    for (const target of regions) target.removeAttribute('aria-busy');
  };
  return {
    begin(label = '正在读取，请稍候…') {
      const ticket = ++generation;
      const progress = node.ownerDocument.createElement('progress');
      // Deliberately omit value/max: no measurable total was reported.
      progress.setAttribute('aria-label', '处理中，完成时间未知');
      const text = node.ownerDocument.createElement('span');
      text.textContent = label;
      node.replaceChildren(progress, text);
      node.dataset.state = 'loading';
      node.hidden = false;
      for (const target of regions) target.setAttribute('aria-busy', 'true');
      return {
        update(label) { if (ticket === generation) text.textContent = label; },
        finish() { if (ticket === generation) { ++generation; clear(); } },
      };
    },
    // Dismisses local feedback only, never claims a server operation was stopped.
    clear() { ++generation; clear(); },
  };
}
