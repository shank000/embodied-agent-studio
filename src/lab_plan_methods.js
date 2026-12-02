import {createLabMethodEditor,labMethodOverview} from './lab_method_editor.js';

const methodIds=plan=>plan.spec?.method_ids?.length?plan.spec.method_ids:
  plan.spec?.method_id?[plan.spec.method_id]:Object.keys(plan.methods||{});
const frozenMethod=(plan,id)=>plan.methods?.[id]||(id===(plan.spec?.method_id||plan.method?.id)?plan.method:null);

export function revisedPlanSpec(plan,source,replacement){
  const ids=methodIds(plan);
  if(!ids.includes(source)||!replacement)throw Error('无法确认要替换的方法版本。');
  const methods=ids.map(id=>id===source?replacement:id);
  if(new Set(methods).size!==methods.length)throw Error('新版本已在本计划中，请选择不同的方法配置。');
  const spec={...plan.spec,method_ids:methods,method_id:methods[0]};
  // When an old plan selected the whole catalog, preserve its actual task set.
  const keys=[...new Set((plan.attempts||[]).map(a=>a.key).filter(Boolean))];
  if(!spec.tasks?.length&&keys.length)spec.tasks=keys;
  if(spec.official_adapters&&source!==replacement){spec.official_adapters={...spec.official_adapters};delete spec.official_adapters[source];}
  return spec;
}

export function planMethodList(doc,plan,openEditor){
  const node=(tag,text,cls)=>{const n=doc.createElement(tag);if(text)n.textContent=text;if(cls)n.className=cls;return n;};
  const list=node('ol',null,'plan-method-cards');
  for(const [i,id] of methodIds(plan).entries()){
    const saved=frozenMethod(plan,id),recipe=saved?.recipe||{},agent=recipe.agent;
    const name=recipe.name||saved?.name||'已保存的方法';
    const card=node('li',null,'plan-method-card'),main=node('div',null,'plan-method-main'),head=node('div',null,'plan-method-heading');
    head.append(node('span',String(i+1).padStart(2,'0'),'plan-method-order'),node('strong',name));
    const info=node('div',null,'plan-method-facts');
    const router=agent?.router?.enabled,targets=(agent?.router?.targets||[]).filter(t=>t.weight>0);
    const chips=[agent?.harness?.replaceAll('_','-')||(!agent&&recipe.policy?'策略模型':''),router?'Router':null,
      agent?.harness==='uni_robot_agent'?(agent.autonomy_actor_enabled?'Hybrid':'Direct'):null];
    for(const chip of chips.filter(Boolean))info.append(node('span',chip));
    const models=router?targets.map(t=>`${t.model} · 权重 ${t.weight}`).join('  /  '):agent?.model||recipe.policy?.model;
    const brief=node('p',[models,agent?.timeout_s&&!router?`单次请求 ${agent.timeout_s} 秒`:null].filter(Boolean).join(' · '));
    main.append(head);if(info.children.length)main.append(info);if(brief.textContent)main.append(brief);
    const actions=node('div',null,'plan-method-actions');
    const more=node('button','查看配置','lab-plan-text-button');more.type='button';more.setAttribute('aria-expanded','false');
    const preview=node('div',null,'plan-method-preview');preview.hidden=true;
    preview.id='plan-method-preview-'+i;more.setAttribute('aria-controls',preview.id);
    more.addEventListener('click',()=>{preview.hidden=!preview.hidden;more.setAttribute('aria-expanded',String(!preview.hidden));more.textContent=preview.hidden?'查看配置':'收起配置';if(!preview.hidden&&!preview.firstChild)preview.append(saved?.recipe?labMethodOverview(saved.recipe):node('p','这份旧计划没有保存方法配置详情。'));});
    actions.append(more);
    if(openEditor&&saved?.recipe){const edit=node('button','编辑方法','secondary');edit.type='button';edit.setAttribute('aria-haspopup','dialog');edit.addEventListener('click',()=>openEditor(plan,id,edit));actions.append(edit);}
    card.append(main,actions,preview);list.append(card);
  }
  return list;
}

export function createPlanMethodDialog(doc,{getMethod,derive,createPlan,selectPlan,onSaved,check,qwenRouterAvailable=method=>method.features?.qwen_code_router===true,
  routerStrategiesAvailable=method=>method.features?.model_router_strategies===true,directTokenPriceAvailable=method=>method.features?.direct_token_price===true}){
  const modal=doc.createElement('dialog');modal.className='plan-method-dialog';modal.setAttribute('aria-labelledby','plan-method-dialog-title');
  modal.innerHTML='<header><div><h3 id="plan-method-dialog-title">编辑测评方法</h3><p></p></div><button type="button" aria-label="关闭">×</button></header><div class="plan-method-dialog-body"></div><footer><p role="status"></p><button type="button" class="secondary">取消</button><button type="button">保存新版本</button></footer>';
  doc.body.append(modal);
  const body=modal.querySelector('.plan-method-dialog-body'),note=modal.querySelector('[role=status]'),save=modal.querySelector('footer button:last-child');
  let editor=null,ticket=0,opener=null,original,source,saved=null,nameInput=null,busy=false;
  function close(){if(busy)return;if(modal.open)modal.close();else modal.removeAttribute('open');}
  modal.querySelector('header button').addEventListener('click',close);modal.querySelector('footer button').addEventListener('click',close);
  modal.addEventListener('cancel',e=>{if(busy)e.preventDefault();});
  modal.addEventListener('close',()=>{ticket++;editor?.destroy();editor=null;body.replaceChildren();if(opener?.isConnected)opener.focus({preventScroll:true});});
  save.addEventListener('click',async()=>{
    if(busy||!editor&&!saved)return;
    busy=true;save.disabled=true;note.textContent='';
    try{
      if(!saved){
        const name=nameInput.value.trim();if(!name)throw Error('请填写方法名称。');
        saved=await derive(original.id,source,editor.read(name));
        editor.destroy();editor=null;body.replaceChildren(labMethodOverview(saved.recipe));
        modal.querySelector('h3').textContent='方法新版本已保存';modal.querySelector('header p').textContent=saved.name||name;
        save.textContent='用新版本生成计划';modal.querySelector('footer .secondary').textContent='完成';
        note.textContent=original.spec?.protocol==='official-protocol'?'新方法需重新确认官方适配条件。':'沿用这份计划的任务、种子、运行顺序和预算。';
        onSaved?.();
      }else{
        const created=await createPlan(revisedPlanSpec(original,source,saved.id),original.id);
        busy=false;close();selectPlan(created);
      }
    }catch(e){note.textContent=e.message||'保存失败，请重试。';}
    finally{busy=false;save.disabled=false;}
  });
  return async(plan,id,button)=>{
    if(modal.open||busy)return;
    original=plan;source=id;saved=null;opener=button;const current=++ticket;
    modal.querySelector('h3').textContent='编辑测评方法';modal.querySelector('header p').textContent=frozenMethod(plan,id)?.recipe?.name||'已保存的方法';
    modal.querySelector('footer .secondary').textContent='取消';save.textContent='保存新版本';save.disabled=true;
    note.textContent='改动将保存为独立的方法版本。';body.textContent='正在读取方法…';modal.showModal();
    try{
      const method=await getMethod(id,plan.id);if(ticket!==current||!modal.open)return;
      const recipe=frozenMethod(plan,id)?.recipe||method.recipe;
      editor=createLabMethodEditor({recipe,flags:method.credential_flags,sourceId:id,onCheck:(kind,body)=>check(kind,body,plan.id),
        allowLibero:plan.features?.uni_robot_agent_libero===true,allowDirectTokenPrice:directTokenPriceAvailable(method),
        allowQwenRouter:qwenRouterAvailable(method),allowRouterStrategies:routerStrategiesAvailable(method),planProtocol:plan.spec?.protocol||plan.suite});
      const field=doc.createElement('label');field.textContent='新版本名称';nameInput=doc.createElement('input');nameInput.value=recipe.name||method.name;nameInput.maxLength=120;field.append(nameInput);
      body.replaceChildren(field,editor.root);save.disabled=false;
    }catch(e){if(current===ticket)body.textContent=e.message||'读取失败，请重新打开。';}
  };
}
