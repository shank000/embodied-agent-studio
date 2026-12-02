const noteRules=[
  ['#camera-description','相机与采样说明'],
  ['#agent-contract-text','模型执行说明'],
  ['#rsi-agent-provider-help','模型接入说明'],
  ['.cost-provenance','费用来源'],
];

// Fold secondary explanations while preserving the original nodes, IDs and text.
// Task instructions, warnings, live status, results and authorizations stay visible.
export function installInformationDesign(doc=document){
  if(!doc.body||doc.body.dataset.informationDesign)return ()=>{};
  doc.body.dataset.informationDesign='ready';
  const wrapped=new WeakMap();
  function enhance(root){
    if(root.nodeType!==1)return;
    for(const [selector,label] of noteRules){
      const notes=[...(root.matches(selector)?[root]:[]),...root.querySelectorAll(selector)];
      for(const note of notes){
        const old=wrapped.get(note);
        if(old){const hidden=note.hidden||!note.textContent.trim();if(old.hidden!==hidden)old.hidden=hidden;continue;}
        if(note.closest('details,[role=status],[role=alert],pre,code')||note.hasAttribute('aria-live')||note.textContent.trim().length<45)continue;
        const fold=doc.createElement('details');fold.className='context-explanation';
        const summary=doc.createElement('summary');summary.textContent=label;fold.append(summary);
        note.before(fold);fold.append(note);fold.hidden=note.hidden;wrapped.set(note,fold);
      }
    }
  }
  enhance(doc.body);
  const observer=new doc.defaultView.MutationObserver(records=>{
    const nodes=new Set();
    for(const record of records){
      if(record.type==='childList'){nodes.add(record.target);for(const node of record.addedNodes)nodes.add(node);}
      else nodes.add(record.target.nodeType===3?record.target.parentElement:record.target);
    }
    for(const node of nodes)if(node?.isConnected)enhance(node);
  });
  observer.observe(doc.body,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['hidden']});
  return ()=>observer.disconnect();
}
