// Model identity comes from recorded requests, never the Router's configured weights.
export const traceModel = span => String(span.model || span.label || '模型未记录');
export function traceModels(spans = []) {
  const models = new Map();
  for (const span of [...spans].sort((a,b)=>a.start_s-b.start_s || String(a.id).localeCompare(String(b.id)))) {
    if (span.lane !== 'model') continue;
    const name = traceModel(span);
    if (!models.has(name)) models.set(name, {name, count:0, tone:models.size % 4});
    models.get(name).count++;
  }
  return [...models.values()];
}
export function traceGroups(spans = [], models = traceModels(spans)) {
  return [
    ...models.map(model=>({...model, lane:'model', label:model.name, spans:spans.filter(s=>s.lane==='model' && traceModel(s)===model.name)})),
    ...[['tool','工具调用'],['environment','环境交互'],['session','Harness 会话']].map(([lane,label])=>({lane,label,spans:spans.filter(s=>s.lane===lane)})).filter(group=>group.spans.length)
  ];
}
