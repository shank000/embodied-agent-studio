import {createRepeatSettings,plannedTrials} from './lab_repeats.js';

// The checkboxes remain the source of truth; order is an explicit plan input.
export function parseSeedList(value){
  const text=String(value??'').trim();
  if(!text||/^[,，;；]|[,，;；]$|[,，;；]\s*[,，;；]/.test(text))throw Error('请填写种子，用逗号或空格分隔。');
  const parts=text.split(/[,，;；\s]+/);
  if(parts.some(item=>!/^\d+$/.test(item)))throw Error('种子须为 0 至 4294967295 的整数。');
  const seeds=parts.map(Number);
  if(seeds.length>20)throw Error('每份计划最多设置 20 个种子。');
  if(seeds.some(seed=>!Number.isSafeInteger(seed)||seed>4294967295))throw Error('种子须为 0 至 4294967295 的整数。');
  if(new Set(seeds).size!==seeds.length)throw Error('种子不能重复。');
  return seeds;
}

export function createEvaluationSetup({form,onChange=()=>{}}){
  const doc=form.ownerDocument,scope=form.querySelector('.lab-methods'),list=form.querySelector('#lab-method-list');
  const el=(tag,text,cls)=>{const n=doc.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
  const button=(text,handler)=>{const n=el('button',text);n.type='button';n.addEventListener('click',handler);return n;};
  let order=[],mode='single',queueSignature='';scope.dataset.evaluationMode=mode;
  const modeBar=el('div',undefined,'lab-eval-mode'),segments=el('div',undefined,'lab-eval-segments');segments.setAttribute('aria-label','方法测评方式');
  const single=button('单方法',()=>setMode('single')),multi=button('多方法串行',()=>setMode('multi'));
  segments.append(single,multi);modeBar.append(segments,el('span','同一环境、任务与种子，依次测评不同配置。'));
  scope.querySelector('legend').after(modeBar);
  const queue=el('section',undefined,'lab-method-queue');queue.setAttribute('aria-label','方法执行顺序');list.after(queue);
  const seedInput=form.querySelector('[name=seeds]'),seedLabel=seedInput.closest('label');
  const seedPanel=el('section',undefined,'lab-seed-panel'),seedHead=el('div',undefined,'lab-eval-section-head');
  seedHead.append(el('strong','随机种子'),el('span','每个方法均使用相同的种子列表'));
  const seedControls=el('div',undefined,'lab-seed-controls'),presets=el('div',undefined,'lab-seed-presets');
  seedInput.placeholder='例如 42, 43, 44';seedInput.setAttribute('aria-describedby','lab-seed-feedback');seedInput.autocomplete='off';
  for(const n of [1,3,5])presets.append(button(n===1?'单个种子':`${n} 个连续种子`,()=>{
    let first;try{first=parseSeedList(seedInput.value)[0];}catch{first=Number(seedInput.value.trim());}
    if(!Number.isSafeInteger(first)||first<0||first+n-1>4294967295){feedback.textContent='请先填写有效的起始种子。';feedback.dataset.error='true';return;}
    seedInput.value=Array.from({length:n},(_,i)=>first+i).join(', ');onChange();
  }));
  const feedback=el('p');feedback.id='lab-seed-feedback';feedback.setAttribute('aria-live','polite');
  const chips=el('div',undefined,'lab-seed-chips');chips.setAttribute('aria-label','已设置的种子');
  seedControls.append(seedLabel,presets);seedPanel.append(seedHead,seedControls,chips,feedback);
  form.querySelector('.lab-environment-fields').after(seedPanel);
  const repetitions=createRepeatSettings(doc,{onChange});
  (form.querySelector('#lab-task-list')||seedPanel).after(repetitions.root);
  const summary=el('section',undefined,'lab-eval-summary');summary.setAttribute('aria-label','测评规模预览');form.querySelector('.lab-plan-actions').before(summary);
  function inputs(){return [...list.querySelectorAll('[name=method_ids]')].filter(input=>!input.disabled);}
  function reconcile(){const selected=inputs().filter(n=>n.checked).map(n=>n.value);order=order.filter(id=>selected.includes(id));for(const id of selected)if(!order.includes(id))order.push(id);if(order.length>1)mode='multi';scope.dataset.evaluationMode=mode;return order;}
  function setMode(value){reconcile();mode=value;if(mode==='single'){const first=order[0];for(const input of inputs())input.checked=input.value===first;order=first?[first]:[];}scope.dataset.evaluationMode=mode;queueSignature='';onChange();}
  function changeOrder(id,delta){const index=order.indexOf(id),next=index+delta;if(index<0||next<0||next>=order.length)return;[order[index],order[next]]=[order[next],order[index]];onChange();queue.querySelector(`[data-move-id="${id}"][data-delta="${delta}"]`)?.focus({preventScroll:true});}
  function refresh({tasks=0,selectedTasks=[],totalTasks=tasks,lockedSeed=null,singleMethod=false,protocolWarning='',official=false,repeatEnabled=true}={}){
    seedInput.readOnly=lockedSeed!==null;presets.hidden=seedInput.readOnly;
    if(seedInput.readOnly)seedInput.value=String(lockedSeed);
    multi.disabled=singleMethod;
    reconcile();single.setAttribute('aria-pressed',String(mode==='single'));multi.setAttribute('aria-pressed',String(mode==='multi'));
    const names=new Map(inputs().map(input=>[input.value,input.closest('label')?.querySelector('strong')?.textContent||'未命名方法']));
    const signature=JSON.stringify([mode,order.map(id=>[id,names.get(id)])]);
    if(signature!==queueSignature){
      queueSignature=signature;queue.replaceChildren();queue.hidden=mode==='single';
      const head=el('div',undefined,'lab-eval-section-head');head.append(el('strong','执行队列'),el('span','完成当前方法的全部任务后，进入下一个方法'));queue.append(head);
      if(!order.length)queue.append(el('p','点击上方方法卡片，添加到执行队列。'));
      const rows=el('ol');for(const [index,id] of order.entries()){
        const row=el('li'),rank=el('span',String(index+1).padStart(2,'0'),'lab-method-rank'),name=el('strong',names.get(id)),meta=el('span',`${tasks} 项任务`,'lab-method-queue-meta'),actions=el('div',undefined,'lab-method-queue-actions');
        for(const [delta,label,icon] of [[-1,'上移','↑'],[1,'下移','↓']]){const move=button(icon,()=>changeOrder(id,delta));move.setAttribute('aria-label',`${label} ${names.get(id)}`);move.title=label;move.dataset.moveId=id;move.dataset.delta=String(delta);move.disabled=delta<0?index===0:index===order.length-1;actions.append(move);}
        const remove=button('×',()=>{const input=inputs().find(n=>n.value===id);if(input)input.checked=false;onChange();});remove.setAttribute('aria-label',`移除 ${names.get(id)}`);remove.title='移出执行队列';actions.append(remove);
        row.append(rank,name,meta,actions);rows.append(row);
      }queue.append(rows);
    }
    // Task counts can change while method identity/order stays the same.
    for(const meta of queue.querySelectorAll('.lab-method-queue-meta'))meta.textContent=`${tasks} 项任务`;
    let seeds=[],error='';try{seeds=parseSeedList(seedInput.value);}catch(e){error=e.message;}
    seedInput.setCustomValidity?.(error);seedInput.setAttribute('aria-invalid',String(!!error));
    feedback.textContent=error||(seedInput.readOnly?'种子由研究协议固定。':`已设置 ${seeds.length} 个种子 · 最多 20 个`);feedback.dataset.error=String(!!error);
    chips.replaceChildren(...seeds.map(seed=>el('span',String(seed))));
    repetitions.root.hidden=!repeatEnabled;
    repetitions.setBusy(!repeatEnabled);
    if(repeatEnabled)repetitions.update(selectedTasks);
    let repeatSpec={repeats:1,task_repeats:{}},repeatError='';
    try { if(repeatEnabled)repeatSpec=repetitions.read(); } catch (failure) { repeatError=failure.message; }
    const customized=Object.keys(repeatSpec.task_repeats).length;
    const trials=customized?plannedTrials(repeatSpec,selectedTasks.map(task=>task.key)):tasks*repeatSpec.repeats;
    const total=trials*order.length*seeds.length;
    const warning=protocolWarning||error||repeatError||(singleMethod&&order.length!==1?'请选择一份 Qwen Code 测评方法。':!order.length?'请选择至少一个方法。':order.length>16?'每份计划最多选择 16 个方法。':!tasks?'请选择至少一项任务。':total>10000?'单份计划最多执行 10,000 次，请减少任务、方法、种子或重复次数。':'');
    const count=el('div',undefined,'lab-eval-equation');
    count.append(el('span',`${order.length} 个方法`),el('b','×'),el('span',customized?`每个种子 ${trials} 次任务执行`:`${tasks} 项任务`),el('b','×'),el('span',`${seeds.length} 个种子`));
    if(!customized&&repeatSpec.repeats>1)count.append(el('b','×'),el('span',`重复 ${repeatSpec.repeats} 次`));
    count.append(el('b','='),el('strong',repeatError?'—':`${total.toLocaleString()} 次执行`));
    summary.replaceChildren(count,el('p',warning||`串行执行 · 已选 ${tasks} / ${totalTasks} 项任务${official?' · 每次执行沿用官方协议的原生回合设置':''}`));summary.dataset.invalid=String(!!warning);
    const generate=form.querySelector('#lab-generate-plan');generate.disabled=!!warning;generate.title=warning;
    return {methodIds:[...order],seeds,total,valid:!warning};
  }
  return {refresh,methodIds:()=>[...reconcile()],repeats:()=>repetitions.read()};
}
