// HTML style attributes are blocked by the deployed style-src 'self' policy.
// Apply validated geometry through CSSOM, including already shipped renderers.
const positioned=new WeakSet();
function geometry(block){
  if(block.hasAttribute('data-trace-left')&&block.hasAttribute('data-trace-width'))return [Number(block.dataset.traceLeft),Number(block.dataset.traceWidth)];
  const inline=block.getAttribute('style')||'';
  const read=name=>inline.match(new RegExp(`(?:^|;)\\s*${name}\\s*:\\s*([+-]?[\\d.]+(?:e[+-]?\\d+)?)%\\s*(?:;|$)`,'i'))?.[1];
  const left=read('left'),width=read('width');
  return left!==undefined&&width!==undefined?[Number(left),Number(width)]:null;
}
export function applyTraceGeometry(root){
  const blocks=[...(root.matches?.('.trace-block')?[root]:[]),...(root.querySelectorAll?.('.trace-block')||[])];
  for(const block of blocks){
    if(positioned.has(block))continue;
    const values=geometry(block);if(!values||!values.every(Number.isFinite))continue;
    const left=Math.min(99.85,Math.max(0,values[0])),width=Math.min(100-left,Math.max(.15,values[1]));
    // Clear the legacy attribute first so an identical blocked declaration is
    // not mistaken for an already applied property by the browser.
    block.removeAttribute('style');block.style.left=`${left}%`;block.style.width=`${width}%`;
    positioned.add(block);
  }
}
export function installTraceLayout(doc=document){
  applyTraceGeometry(doc);
  const observer=new doc.defaultView.MutationObserver(records=>{
    for(const record of records)for(const node of record.addedNodes)if(node.nodeType===1)applyTraceGeometry(node);
  });
  observer.observe(doc.body,{childList:true,subtree:true});
  return ()=>observer.disconnect();
}
