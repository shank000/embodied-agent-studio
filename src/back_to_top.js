const installations=new WeakMap();

export function installBackToTop(doc=document){
  if(installations.has(doc))return installations.get(doc);
  const win=doc.defaultView,button=doc.createElement('button');
  button.type='button';button.className='tieract-back-to-top';button.hidden=true;
  button.setAttribute('aria-label','回到顶部');
  button.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 5h14M12 19V9m-5 5 5-5 5 5"/></svg><span class="back-to-top-label" aria-hidden="true">回到顶部</span>';
  doc.body.append(button);
  let target=null,frame=0;
  const page=()=>doc.scrollingElement||doc.documentElement;
  const normalize=node=>node===doc||node===win||node===doc.body||node===doc.documentElement?page():node;
  const modal=()=>[...doc.querySelectorAll('dialog[open]')].at(-1)||null;
  const excluded=node=>node?.matches?.('input,textarea,select,pre,code,[contenteditable=true]')||node?.closest?.('.rail,[contenteditable=true]');
  function usable(node,dialog){
    if(!node||!node.isConnected||excluded(node))return false;
    if(dialog&&!dialog.contains(node))return false;
    if(node===page())return !dialog;
    if(!node.getClientRects().length||node.closest('[hidden]'))return false;
    const rect=node.getBoundingClientRect();
    return rect.width>=Math.min(260,win.innerWidth-32)&&node.clientHeight>=160&&/auto|scroll|overlay/.test(win.getComputedStyle(node).overflowY);
  }
  function render(){
    frame=0;const dialog=modal();
    if(!usable(target,dialog))target=dialog?.querySelector('.tieract-config-fields,.surface-dialog-fields')||dialog||page();
    const height=target?.clientHeight||win.innerHeight,overflow=(target?.scrollHeight||0)-height;
    const visible=usable(target,dialog)&&overflow>Math.max(360,height*.65)&&(target.scrollTop||0)>Math.max(240,height*.5);
    if(!visible){if(!button.hidden)button.hidden=true;return;}
    const host=dialog||doc.body;if(button.parentElement!==host)host.append(button);
    const rect=target===page()?{right:win.innerWidth,bottom:win.innerHeight,top:0}:target.getBoundingClientRect();
    if(rect.bottom<=64||rect.top>=win.innerHeight-64){button.hidden=true;return;}
    // Match the active scroll pane, including a dialog's top layer. Values use
    // CSSOM so strict style-src policies do not discard dynamic positioning.
    const right=Math.max(16,win.innerWidth-Math.min(rect.right,win.innerWidth)+16);
    const bottom=Math.max(24,win.innerHeight-Math.min(rect.bottom,win.innerHeight)+16);
    button.style.right=`${right}px`;button.style.bottom=`${bottom}px`;
    if(button.hidden)button.hidden=false;
  }
  const schedule=()=>{if(!frame)frame=win.requestAnimationFrame(render);};
  const onScroll=event=>{const next=normalize(event.target);if(next!==button&&!excluded(next)&&next?.scrollHeight>next?.clientHeight)target=next;schedule();};
  const onClick=event=>{
    if(!usable(target,modal()))return;
    const destination=target,behavior=win.matchMedia?.('(prefers-reduced-motion: reduce)').matches?'instant':'smooth';
    if(event.detail===0){
      const temporary=!destination.hasAttribute('tabindex');
      if(temporary){destination.setAttribute('tabindex','-1');destination.addEventListener('blur',()=>destination.removeAttribute('tabindex'),{once:true});}
      destination.focus?.({preventScroll:true});
    }
    if(destination===page())win.scrollTo({top:0,left:win.scrollX,behavior});
    else destination.scrollTo({top:0,left:destination.scrollLeft,behavior});
  };
  button.addEventListener('click',onClick);
  doc.addEventListener('scroll',onScroll,{capture:true,passive:true});
  win.addEventListener('resize',schedule,{passive:true});
  // Page switches, shorter replacement results and open/closed dialogs may
  // change eligibility without producing a scroll event.
  const observer=new win.MutationObserver(schedule);
  observer.observe(doc.body,{subtree:true,childList:true,attributes:true,attributeFilter:['hidden','open']});
  schedule();
  const dispose=()=>{observer.disconnect();doc.removeEventListener('scroll',onScroll,true);win.removeEventListener('resize',schedule);if(frame)win.cancelAnimationFrame(frame);button.remove();installations.delete(doc);};
  installations.set(doc,dispose);return dispose;
}
