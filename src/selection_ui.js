import {labJobFor} from './lab_job_state.js';

// Presentation adapter: original checkboxes still own submitted values, plan
// invalidation and delete guards. Browsing a record never selects it for deletion.
export function installSelectionUI(doc=document){
  const installed=new Map(),cleanups=[];
  const attr=(node,name,value)=>{if(value===null){if(node.hasAttribute(name))node.removeAttribute(name);}else if(node.getAttribute(name)!==value)node.setAttribute(name,value);};
  const specs=[
    {id:'lab-method-list',kind:'methods',scope:'.lab-methods',toolbar:'.lab-method-toolbar',input:'input[name=method_ids]',row:'.lab-method-card'},
    {id:'lab-jobs',kind:'jobs',scope:'.lab-history-side',toolbar:'.lab-jobs-toolbar',input:'input[data-job-select]',row:'.lab-job-row'},
    {id:'run-list',kind:'results',scope:'.log-list-panel',toolbar:'#result-batch-controls',input:'.run-select-control input',row:'.run-select-row'}
  ];
  function attach(spec,list){
    const scope=list.closest(spec.scope)||list.parentElement,oldToolbar=scope.querySelector(spec.toolbar);
    if(!oldToolbar)return;
    scope.classList.add('selection-scope',`selection-${spec.kind}`);scope.dataset.selectionMode='single';
    const toolbar=doc.createElement('div');toolbar.className='selection-toolbar';
    const count=doc.createElement('span');count.className='selection-count';count.setAttribute('role','status');
    const toggle=doc.createElement('button');toggle.type='button';toggle.className='secondary selection-toggle';toggle.setAttribute('aria-controls',spec.id);toggle.setAttribute('aria-expanded','false');toggle.textContent={methods:'管理方法',jobs:'批量管理',results:'批量选择'}[spec.kind];
    toolbar.append(count,toggle);oldToolbar.before(toolbar);
    const inputs=()=>[...list.querySelectorAll(spec.input)];
    const batch=()=>scope.dataset.selectionMode==='batch';
    function paint(){
      const controls=inputs(),selected=controls.filter(input=>input.checked).length;
      const text=spec.kind==='methods'?(selected?`已选 ${selected} 个方法`:'选择一个方法'):(batch()?`已选 ${selected} 条`:'');
      if(count.textContent!==text)count.textContent=text;
      const hidden=spec.kind==='results'&&oldToolbar.hidden;
      if(toolbar.hidden!==hidden)toolbar.hidden=hidden;
      toggle.disabled=!controls.length&&!(spec.kind==='jobs'&&batch());
      for(const input of controls){
        const row=input.closest(spec.row);if(!row)continue;
        if(spec.kind==='methods'){
          const label=input.closest('label');
          const selected=String(!!input.checked);if(row.dataset.selected!==selected)row.dataset.selected=selected;
          if(batch()){attr(label,'role',null);attr(label,'tabindex',null);attr(label,'aria-pressed',null);}
          else{attr(label,'role','button');attr(label,'tabindex','0');attr(label,'aria-pressed',selected);}
        }
      }
      if(spec.kind==='jobs'){
        const activeId=labJobFor(doc)?.id;
        for(const button of list.querySelectorAll('[data-job-id]')){
          const active=button.dataset.jobId===activeId;
          attr(button,'aria-current',active?'true':null);
          if(!button.querySelector('.record-title')){
            const parts=button.textContent.split(' / ');
            if(parts.length>=3){
              const title=doc.createElement('span'),state=doc.createElement('strong'),kind=doc.createElement('span'),meta=doc.createElement('span');title.className='record-title';meta.className='record-meta';
              state.textContent=parts[0];kind.textContent=parts.at(-2);title.append(state,kind);
              const progress=parts[1]?.startsWith('已处理')&&parts.length>=5?`${parts[1]} / ${parts[2]}`:'';
              meta.textContent=[parts.at(-1),progress].filter(Boolean).join(' · ');
              button.replaceChildren(title,meta);
            }
          }
        }
      }
    }
    function change(input,checked){if(!!input.checked===checked||input.disabled)return;input.checked=checked;input.dispatchEvent(new doc.defaultView.Event('change',{bubbles:true}));}
    function setMode(value){
      scope.dataset.selectionMode=value;
      toggle.textContent=value==='batch'?(spec.kind==='results'?'完成选择':'完成管理'):{methods:'管理方法',jobs:'批量管理',results:'批量选择'}[spec.kind];
      toggle.setAttribute('aria-expanded',String(value==='batch'));
      // Delete selections are temporary; method choices remain the experiment's
      // actual input after finishing a multiple-method selection.
      if(value==='single'&&spec.kind!=='methods')for(const input of inputs())change(input,false);
      paint();
    }
    toggle.addEventListener('click',()=>setMode(batch()?'single':'batch'));
    function chooseMethod(input){
      if(!input||input.disabled)return;
      if(scope.dataset.evaluationMode==='multi')change(input,!input.checked);
      else {
        // Publish only the final selection, so observers never see a transient
        // two-method state and mistake a single selection for multi-method mode.
        const changed=inputs().filter(other=>!other.disabled&&!!other.checked!==(other===input));
        for(const other of changed)other.checked=other===input;
        for(const other of changed)other.dispatchEvent(new doc.defaultView.Event('change',{bubbles:true}));
      }
      paint();
    }
    function onClick(event){
      const target=event.target.closest?.(spec.row);if(!target||!list.contains(target))return;
      const input=target.querySelector(spec.input);if(!input)return;
      if(spec.kind==='methods'){
        const action=event.target.closest('button,a,details');
        if(batch()||(action&&target.contains(action)))return;
        event.preventDefault();event.stopImmediatePropagation();chooseMethod(input);
      }else if(batch()&&event.target.closest('button')){
        event.preventDefault();event.stopImmediatePropagation();if(!input.disabled)change(input,!input.checked);paint();
      }
    }
    function onKey(event){
      if(spec.kind!=='methods'||batch()||!['Enter',' '].includes(event.key))return;
      const label=event.target.closest('label[role=button]');if(!label||!list.contains(label))return;
      event.preventDefault();chooseMethod(label.querySelector(spec.input));
    }
    list.addEventListener('click',onClick,true);list.addEventListener('keydown',onKey);
    // The original select-all buttons update checked properties without a change
    // event, so refresh after their handlers as well as checkbox changes.
    const refresh=()=>queueMicrotask(paint);
    scope.addEventListener('change',refresh);oldToolbar.addEventListener('click',refresh);
    const observer=new doc.defaultView.MutationObserver(paint);
    observer.observe(list,{childList:true,subtree:true});
    observer.observe(oldToolbar,{childList:true,subtree:true,attributes:true,attributeFilter:['hidden']});
    observer.observe(scope,{attributes:true,attributeFilter:['data-evaluation-mode']});
    if(spec.kind==='jobs')doc.addEventListener('tieract:lab-job-state',paint);
    paint();installed.set(list,{paint});
    cleanups.push(()=>{observer.disconnect();doc.removeEventListener('tieract:lab-job-state',paint);list.removeEventListener('click',onClick,true);list.removeEventListener('keydown',onKey);scope.removeEventListener('change',refresh);oldToolbar.removeEventListener('click',refresh);toolbar.remove();});
  }
  function scan(){for(const spec of specs){const list=doc.getElementById(spec.id);if(list&&!installed.has(list))attach(spec,list);}}
  const observer=new doc.defaultView.MutationObserver(scan);observer.observe(doc.body,{childList:true,subtree:true});scan();
  return ()=>{observer.disconnect();for(const cleanup of cleanups)cleanup();};
}
