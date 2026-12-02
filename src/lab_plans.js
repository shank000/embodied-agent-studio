import {engineLabel} from './engine_label.js';
import {planMethodList} from './lab_plan_methods.js';
import {createPlanPreflight} from './lab_plan_preflight.js';
import {recommendLabHarness} from './lab_harness_recommendation.js';
import {LIBERO_AGENT,labProtocolLabel,liberoAgentProfile,liberoAgentProfileLabel} from './lab_libero_agent.js';
import {createRepeatSettings,plannedTrials} from './lab_repeats.js';
const planEngineLabel=id=>({robodojo:'RoboDojo',mujoco:'MuJoCo',libero:'LIBERO',behavior:'BEHAVIOR'})[id]||engineLabel(id);
const configurationFields=[
  {key:'max_steps',label:'控制上限',inputLabel:'控制轮次 / 工具交互上限',unit:'次',step:'1'},
  {key:'max_sim_time_s',label:'仿真预算',inputLabel:'仿真时间 / 秒',unit:'秒 / 任务',step:'any',max:7200},
  {key:'max_wall_time_s',label:'执行预算',inputLabel:'墙钟时间 / 秒',unit:'秒 / 任务',step:'any',max:7200},
];
const researchPlan=row=>(row?.spec?.protocol||row?.suite)===LIBERO_AGENT;
const editableConfiguration=row=>!researchPlan(row)&&typeof row?.configuration_revision==='string'&&/^[a-f0-9]{64}$/.test(row.configuration_revision);
const editableTasks=row=>typeof row?.task_selection_revision==='string'&&/^[a-f0-9]{64}$/.test(row.task_selection_revision);

export function createHarnessRecommendation(doc,onChoose){
  const card=doc.createElement('section');
  card.className='lab-harness-recommendation';card.setAttribute('aria-label','Harness 推荐');card.hidden=true;
  const content=doc.createElement('div'),title=doc.createElement('strong'),detail=doc.createElement('p');
  content.append(title,detail);card.append(content);
  const button=doc.createElement('button');
  if(onChoose){
    button.type='button';button.className='secondary';button.textContent='选择方法';
    button.addEventListener('click',onChoose);card.append(button);
  }
  return {card,update(context,methods=[]){
    const suggestion=recommendLabHarness(context);
    card.hidden=!suggestion;
    if(!suggestion)return;
    card.dataset.kind=suggestion.kind;
    title.textContent=suggestion.harness?`推荐 Harness · ${suggestion.title}`:suggestion.title;
    detail.textContent=suggestion.detail;
    // Frozen methods and lightweight library summaries use different shapes.
    const matched=suggestion.harness&&methods.some(method=>
      (method?.recipe?.agent?.harness||method?.harness)===suggestion.harness);
    button.hidden=!suggestion.harness||!!matched;
  }};
}

export function planSummary(row){
  const spec=row.spec||{},methods=Object.values(row.methods||{});
  if(!methods.length&&row.method)methods.push(row.method);
  const names=methods.map(m=>m.recipe?.name||m.name||'已保存的方法');
  const count=row.selected_count??spec.tasks?.length??0;
  const methodCount=spec.method_ids?.length||(spec.method_id?1:methods.length);
  const seeds=spec.seeds||[];
  const trials=spec.tasks?.length===count?plannedTrials(spec,spec.tasks):count*(spec.repeats??1);
  return {id:row.id,created:row.created_at||'',backend:spec.backend||'',robot:spec.robot||'',
    tasks:count,methodCount,seeds:seeds.length,attempts:row.attempts?.length??trials*methodCount*seeds.length,
    names,displayName:row.display_name||null,title:row.display_name||(names.length?names.join('、'):'任务测评计划'),protocol:spec.protocol||row.suite};
}

export function createPlanLibrary({root,loadList,loadPlan,onSelect,onCreate,startButton,renamePlan,deletePlans,onOpen=()=>{},manageCredentials=null,editMethod=null,saveConfiguration=null,loadTaskCatalog=null,saveTasks=null,loadPreflight=null,onPreflightChange=()=>{}}){
  const doc=root.ownerDocument;
  const el=(tag,value,cls)=>{const n=doc.createElement(tag);if(value!==undefined)n.textContent=value;if(cls)n.className=cls;return n;};
  const button=(label,fn,cls='secondary')=>{const b=el('button',label,cls);b.type='button';b.addEventListener('click',fn);return b;};
  let rows=[],selected=null,selectedId=null,page=0,request=0,listRequest=0,loading=false,launchDescription='先选择一份已生成计划。';
  let batchMode=false,editing=null,mutating=false,confirming=false,configuration=null;
  let preflight=null;
  const checked=new Set();
  root.className='lab-plan-library';root.setAttribute('aria-label','已生成测评计划');
  const header=el('div',undefined,'lab-plan-library-head'),intro=el('div',undefined,'lab-plan-library-intro');
  intro.append(el('h3','测评计划'),el('p','选择已生成的计划，核对后开始测评。'));
  const actions=el('div',undefined,'lab-plan-library-actions');
  const create=button('＋ 新建计划',onCreate),refresh=button('刷新计划',()=>load());actions.append(refresh,create);header.append(intro,actions);
  const notice=el('p','', 'lab-plan-notice');notice.hidden=true;notice.setAttribute('role','status');
  const body=el('div',undefined,'lab-plan-library-body'),listColumn=el('div',undefined,'lab-plan-list-column');
  const listLabel=el('div',undefined,'lab-plan-list-label'),savedCount=el('span','0 份');
  const listTitle=el('div',undefined,'lab-plan-list-title');listTitle.append(el('strong','已保存'),savedCount);
  const manage=button('批量管理',()=>setBatch(!batchMode),'lab-plan-text-button');manage.hidden=!deletePlans;listLabel.append(listTitle,manage);
  const bulk=el('div',undefined,'lab-plan-bulk'),selectionCount=el('strong');
  const selectPage=button('全选计划',()=>{const visible=rows.slice(0,100);const all=visible.every(r=>checked.has(r.id));checked.clear();if(!all)for(const r of visible)checked.add(r.id);confirming=false;renderList();},'lab-plan-text-button');
  const remove=button('删除所选',()=>{confirming=true;paintBulk();},'lab-plan-delete');
  bulk.append(selectionCount,selectPage,remove);bulk.hidden=true;
  const confirm=el('div',undefined,'lab-plan-delete-confirm');confirm.hidden=true;
  const confirmText=el('strong'),confirmNote=el('p'),confirmActions=el('div');
  const cancelDelete=button('取消',()=>{confirming=false;paintBulk();}),confirmDelete=button('确认删除',()=>removeSelected(),'lab-plan-delete');
  confirmActions.append(cancelDelete,confirmDelete);confirm.append(confirmText,confirmNote,confirmActions);
  const list=el('div',undefined,'lab-plan-list');list.setAttribute('aria-label','计划列表');
  const paging=el('div',undefined,'lab-plan-paging');
  const prev=button('上一页',()=>{page--;renderList();}),next=button('下一页',()=>{page++;renderList();}),pageLabel=el('span');
  paging.append(prev,pageLabel,next);listColumn.append(listLabel,bulk,confirm,list,paging);
  const detail=el('div',undefined,'lab-plan-detail');detail.setAttribute('aria-live','polite');
  const footer=el('div',undefined,'lab-plan-launch'),launchHint=el('p','先选择一份已生成计划。');
  const nameLabel=el('label',undefined,'lab-plan-run-name'),launchName=el('input');
  launchName.type='text';launchName.maxLength=80;launchName.autocomplete='off';
  nameLabel.append(el('span','测评任务名称（可选）'),launchName);
  nameLabel.hidden=true;
  startButton.textContent='开始测评';startButton.disabled=true;footer.append(launchHint,nameLabel,startButton);
  let draftNameFor=null;
  body.append(listColumn,detail);root.append(header,notice,body,footer);
  const date=value=>value?new Date(value).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}):'刚刚生成';
  function announce(message,error=false){notice.textContent=message;notice.hidden=!message;notice.dataset.error=String(error);}
  function setBatch(value){if(mutating||configuration)return;batchMode=value;editing=null;confirming=false;checked.clear();onSelect(value?null:selected);renderList();}
  function paintBulk(){
    bulk.hidden=!batchMode;manage.textContent=batchMode?'完成管理':'批量管理';manage.disabled=mutating||!!configuration||!rows.length;
    selectionCount.textContent=`已选 ${checked.size} 份`;remove.disabled=mutating||!checked.size;selectPage.disabled=mutating||!rows.length;
    const visible=rows.slice(0,100);selectPage.textContent=visible.length&&visible.every(r=>checked.has(r.id))?'取消全选':rows.length>100?'选择前 100 份':'全选计划';
    confirm.hidden=!confirming||!checked.size;confirmText.textContent=`删除所选 ${checked.size} 份计划？`;
    confirmNote.textContent='已有测评记录与结果会保留，删除的计划无法恢复。';confirmDelete.disabled=mutating;cancelDelete.disabled=mutating;
    confirmDelete.textContent=mutating?'正在删除…':'确认删除';
    create.disabled=mutating||!!configuration;refresh.disabled=mutating||loading;root.dataset.batch=String(batchMode);
    for(const editButton of detail.querySelectorAll('.lab-plan-config-edit,.lab-plan-task-edit')){
      editButton.disabled=batchMode||mutating||!!editing||!!configuration;
    }
  }
  function toggle(id){if(mutating)return;if(checked.has(id))checked.delete(id);else if(checked.size<100)checked.add(id);else announce('一次最多选择 100 份计划。',true);confirming=false;renderList();}
  function editor(row,entry){
    const form=el('form',undefined,'lab-plan-rename'),label=el('label','计划名称'),input=el('input');
    input.type='text';input.value=row.title;input.maxLength=80;input.required=true;input.setAttribute('aria-label','新的计划名称');
    label.append(input);const controls=el('div'),save=button('保存',()=>{}),cancel=button('取消',()=>{editing=null;renderList();});save.type='submit';
    save.disabled=cancel.disabled=input.disabled=mutating;controls.append(cancel,save);form.append(label,controls);entry.append(form);
    form.addEventListener('submit',async event=>{
      event.preventDefault();if(mutating)return;const name=input.value.trim();if(!name){announce('请输入计划名称。',true);input.focus();return;}
      mutating=true;listRequest++;request++;save.disabled=cancel.disabled=input.disabled=true;paintBulk();announce('');
      try{
        const value=await renamePlan(row.id,name,row.displayName);
        if(value?.id!==row.id||typeof value.display_name!=='string')throw Error('名称保存结果未确认，请刷新列表核对。');
        rows=rows.map(r=>r.id===row.id?{...r,displayName:value.display_name,title:value.display_name}:r);
        if(selected?.id===row.id){selected={...selected,display_name:value.display_name};renderDetail(selected);onSelect(batchMode?null:selected);}
        editing=null;announce('计划名称已更新。');
      }catch(error){announce(error.message||'重命名失败，请重试。',true);}
      finally{mutating=false;renderList();if(selectedId&&!selected)await select(selectedId);}
    });
    queueMicrotask(()=>{if(input.isConnected&&!mutating){input.focus({preventScroll:true});input.select?.();}});
  }
  async function removeSelected(){
    if(mutating||!checked.size)return;const ids=[...checked];mutating=true;listRequest++;request++;paintBulk();announce('');
    try{
      const result=await deletePlans(ids);
      if(!Array.isArray(result?.deleted)||result.deleted.some(id=>!ids.includes(id)))throw Error('删除结果未确认，请刷新列表核对。');
      const deleted=new Set(result.deleted);rows=rows.filter(row=>!deleted.has(row.id));for(const id of deleted)checked.delete(id);
      if(deleted.has(selectedId))clearSelection();
      else if(selectedId&&!selected){selectedId=null;onSelect(null);blank();}
      const blocked=result.blocked||[];
      announce(blocked.length?`已删除 ${deleted.size} 份，${blocked.length} 份保留。${blocked[0].message||'请稍后重试。'}`:`已删除 ${deleted.size} 份计划，测评记录已保留。`,!!blocked.length);
      confirming=false;if(!checked.size)batchMode=false;
      onSelect(batchMode?null:selected);
    }catch(error){announce(error.message||'删除失败，请重试。',true);}
    finally{mutating=false;renderList();}
  }
  function renderList(){
    savedCount.textContent=`${rows.length} 份`;
    list.replaceChildren();page=Math.max(0,Math.min(page,Math.ceil(rows.length/4)-1));
    for(const row of rows.slice(page*4,page*4+4)){
      const entry=el('div',undefined,'lab-plan-entry');
      const b=button('',()=>batchMode?toggle(row.id):select(row.id).then(value=>{if(value)onOpen(value);}),'lab-plan-card');b.dataset.planId=row.id;b.setAttribute('aria-pressed',String(batchMode?checked.has(row.id):row.id===selectedId));b.disabled=mutating||(!!configuration&&row.id!==selectedId);
      const scope=row.protocol===LIBERO_AGENT?labProtocolLabel(row.protocol):planEngineLabel(row.backend);
      b.append(el('strong',row.title),el('span',`${scope} · ${row.tasks} 项任务 · ${row.attempts} 次执行`),el('small',date(row.created)));
      entry.append(b);
      if(batchMode){
        const check=el('input');check.type='checkbox';check.checked=checked.has(row.id);check.disabled=mutating;check.dataset.planSelect=row.id;check.setAttribute('aria-label',`选择计划：${row.title}`);
        check.addEventListener('change',()=>toggle(row.id));entry.prepend(check);
      }else if(renamePlan){
        const menu=el('details',undefined,'lab-plan-menu'),trigger=el('summary','⋯');trigger.setAttribute('aria-label',`管理计划：${row.title}`);
        const rename=button('重命名',()=>{if(mutating||configuration)return;editing=row.id;renderList();},'lab-plan-menu-item');rename.disabled=mutating||!!configuration;menu.append(trigger,rename);entry.append(menu);
      }
      if(editing===row.id)editor(row,entry);
      list.append(entry);
    }
    if(!rows.length)list.append(el('p',loading?'正在读取计划…':'暂无已生成计划。先配置任务并生成计划。','lab-plan-empty'));
    paging.hidden=rows.length<=4;prev.disabled=page===0;next.disabled=(page+1)*4>=rows.length;
    pageLabel.textContent=`${page+1} / ${Math.max(1,Math.ceil(rows.length/4))}`;
    prev.disabled=prev.disabled||mutating||!!configuration;next.disabled=next.disabled||mutating||!!configuration;paintBulk();
  }
  function blank(message='选择左侧计划，查看任务、方法与执行预算。'){
    preflight?.dispose();preflight=null;
    detail.replaceChildren(el('div',message,'lab-plan-empty'));launchDescription='先选择一份已生成计划。';launchHint.textContent=launchDescription;
    nameLabel.hidden=true;
  }
  function configSection(row,savedMessage){
    const spec=row.spec||{},section=el('section',undefined,'lab-plan-configuration');
    section.setAttribute('aria-label','执行配置');
    const head=el('div',undefined,'lab-plan-config-head');
    head.append(el('h5','执行配置'));section.append(head);
    const budgets=el('dl',undefined,'lab-plan-budgets');
    const values=configurationFields.filter(({key})=>!researchPlan(row)||key!=='max_sim_time_s')
      .map(({key,label,unit})=>[label,spec[key]==null?'未记录':`${spec[key]} ${unit}`]);
    values.push(['视频记录',spec.record_video===true?'开启':spec.record_video===false?'关闭':'未记录']);
    for(const [label,value] of values){const cell=el('div');cell.append(el('dt',label),el('dd',value));budgets.append(cell);}
    section.append(budgets);
    const feedback=el('p',savedMessage,'lab-plan-config-feedback');feedback.hidden=!savedMessage;feedback.setAttribute('role','status');section.append(feedback);
    if(!saveConfiguration||!editableConfiguration(row))return section;

    const edit=button('编辑配置',open,'secondary lab-plan-config-edit');
    edit.disabled=batchMode||mutating||!!editing;head.append(edit);
    function open(){
      if(batchMode||mutating||editing||configuration)return;
      const draft={id:row.id};configuration=draft;
      edit.hidden=budgets.hidden=feedback.hidden=true;
      const form=el('form',undefined,'lab-plan-config-form');form.noValidate=true;
      const fields=el('div',undefined,'lab-plan-config-fields'),numericInputs=[];
      for(const field of configurationFields){
        const label=el('label',field.inputLabel),input=el('input');
        input.name=field.key;input.type='number';input.min='1';input.step=field.step;input.required=true;
        if(field.max)input.max=String(field.max);
        input.value=spec[field.key]==null?'':String(spec[field.key]);
        numericInputs.push({field,input});label.append(input);fields.append(label);
      }
      const record=el('input');record.name='record_video';record.type='checkbox';record.checked=spec.record_video===true;
      const recordLabel=el('label',undefined,'lab-plan-config-checkbox');recordLabel.append(record,el('span','记录视频'));fields.append(recordLabel);
      const hint=el('p','保存后用于此计划新启动的测评。已有测评和历史结果仍使用原配置。','lab-plan-config-hint');
      const error=el('p',undefined,'lab-plan-config-feedback');error.dataset.error='true';error.hidden=true;error.setAttribute('role','alert');
      const controls=el('div',undefined,'lab-plan-config-actions');
      const cancel=button('取消',()=>close()),save=el('button','保存配置');save.type='submit';
      const reload=button('载入最新配置',()=>{close({restoreFocus:false});void select(row.id);});reload.hidden=true;
      controls.append(reload,cancel,save);form.append(fields,hint,error,controls);section.append(form);
      onSelect(selected);renderList();numericInputs[0].input.focus({preventScroll:true});

      function close({restoreFocus=true}={}){
        if(mutating)return;
        configuration=null;form.remove();edit.hidden=budgets.hidden=false;
        onSelect(selected);renderList();if(restoreFocus)edit.focus({preventScroll:true});
      }
      form.addEventListener('keydown',event=>{if(event.key==='Escape'&&!mutating){event.preventDefault();event.stopPropagation();close();}});
      form.addEventListener('submit',async event=>{
        event.preventDefault();if(mutating||configuration!==draft)return;
        const payload={expected_revision:row.configuration_revision,record_video:record.checked};
        for(const {field,input} of numericInputs){
          input.removeAttribute('aria-invalid');const value=Number(input.value);
          if(!Number.isFinite(value)||value<1||(field.max?value>field.max:!Number.isSafeInteger(value))){
            error.hidden=false;error.textContent=field.max?`${field.inputLabel}须为 1 到 ${field.max} 之间的数字。`:'控制轮次 / 工具交互上限须为大于或等于 1 的整数。';
            input.setAttribute('aria-invalid','true');input.focus();return;
          }
          payload[field.key]=value;
        }
        const inputs=[...numericInputs.map(({input})=>input),record,cancel,reload,save];
        mutating=true;listRequest++;request++;loading=false;renderList();form.setAttribute('aria-busy','true');
        for(const input of inputs)input.disabled=true;
        save.textContent='正在保存…';error.hidden=reload.hidden=true;
        let saved=false;
        try{
          const result=await saveConfiguration(row.id,payload);
          if(result?.id!==row.id||!editableConfiguration(result)||!Array.isArray(result.attempts)||
            [...configurationFields.map(({key})=>key),'record_video'].some(key=>result.spec?.[key]!==payload[key])){
            throw Error('配置保存结果未确认，请重新打开计划核对。');
          }
          rows=rows.map(existing=>existing.id===row.id?planSummary(result):existing);
          if(configuration!==draft)return;
          configuration=null;selected=result;renderDetail(result,'执行配置已保存。');onSelect(selected);
          saved=true;
        }catch(failure){
          if(configuration!==draft)return;
          error.hidden=false;error.textContent=failure.message||'配置保存失败，请重试。';
          reload.hidden=failure.status!==409&&failure.name!=='LabRequestError';
        }finally{
          mutating=false;renderList();form.removeAttribute('aria-busy');
          for(const input of inputs)input.disabled=false;
          save.textContent='保存配置';
          if(saved)detail.querySelector('.lab-plan-config-edit')?.focus({preventScroll:true});
        }
      });
    }
    return section;
  }
  function taskSection(row,{savedMessage='',expanded=false}={}){
    const tasks=[...new Map((row.attempts||[]).map(item=>[item.key,item])).values()];
    const spec=row.spec||{},research=researchPlan(row),repeatEnabled=row.features?.task_repeats===true;
    const section=el('section',undefined,'lab-plan-task-section');
    const taskDetails=el('details',undefined,'lab-plan-tasks');taskDetails.open=expanded;
    taskDetails.append(el('summary',`任务清单 · ${tasks.length} 项`));
    const taskList=el('ul'),taskPages=el('div',undefined,'lab-plan-paging');let taskPage=0;
    const taskPrev=button('上一页',()=>{taskPage--;paintTasks();}),taskNext=button('下一页',()=>{taskPage++;paintTasks();}),taskCount=el('span');
    function paintTasks(){
      taskList.replaceChildren();
      for(const item of tasks.slice(taskPage*8,taskPage*8+8)){
        const li=el('li');
        const times=spec.task_repeats?.[item.key]??spec.repeats??1;
        const status=item.supported===false?'运行条件不足':`每个种子执行 ${times} 次`;
        li.append(el('span',item.name||item.task_id||item.key),el('small',status));
        taskList.append(li);
      }
      taskPages.hidden=tasks.length<=8;
      taskPrev.disabled=taskPage===0;taskNext.disabled=(taskPage+1)*8>=tasks.length;
      taskCount.textContent=`${taskPage+1} / ${Math.max(1,Math.ceil(tasks.length/8))}`;
    }
    taskPages.append(taskPrev,taskCount,taskNext);taskDetails.append(taskList,taskPages);
    paintTasks();section.append(taskDetails);
    if(savedMessage){
      const notice=el('p',savedMessage,'lab-plan-task-success');notice.setAttribute('role','status');
      section.append(notice);
    }
    if(!loadTaskCatalog||!saveTasks||!editableTasks(row))return section;

    const edit=button(research?'编辑重复次数':'编辑任务清单',open,'secondary lab-plan-task-edit');
    edit.disabled=batchMode||mutating||!!editing||!!configuration;section.append(edit);
    function open(){
      if(batchMode||mutating||editing||configuration)return;
      const draft={id:row.id};configuration=draft;
      const original=new Set(tasks.map(task=>task.key)),chosen=new Set(original);
      let options=null,visible=[],selectedOnly=false,revisionChanged=false;
      section.dataset.editing='true';taskDetails.hidden=edit.hidden=true;
      const form=el('form',undefined,'lab-plan-task-form');
      const heading=el('div',undefined,'lab-plan-task-editor-head'),count=el('strong');
      count.setAttribute('role','status');heading.append(el('h5',research?'编辑重复次数':'编辑任务清单'),count);
      const fields=el('div',undefined,'lab-plan-task-filters');
      const suiteLabel=el('label','按套件筛选'),suite=el('select');
      const searchLabel=el('label','搜索任务'),search=el('input');
      search.type='search';search.placeholder='任务名称或编号';search.autocomplete='off';
      suiteLabel.append(suite);searchLabel.append(search);fields.append(suiteLabel,searchLabel);
      const actions=el('div',undefined,'lab-plan-task-tools');
      const filtered=button('全选筛选结果',()=>{
        const all=visible.length&&visible.every(task=>chosen.has(task.key));
        for(const task of visible){
          if(all)chosen.delete(task.key);
          else if(!task.retired)chosen.add(task.key);
        }
        renderOptions();
      });
      const clear=button('清空所选',()=>{chosen.clear();renderOptions();});
      const selectedFilter=button('仅看已选',()=>{selectedOnly=!selectedOnly;renderOptions();});
      selectedFilter.setAttribute('aria-pressed','false');actions.append(filtered,clear,selectedFilter);
      const choices=el('div',undefined,'lab-plan-task-choices');
      choices.setAttribute('role','group');choices.setAttribute('aria-label','任务清单勾选');
      const error=el('p',undefined,'lab-plan-task-error');error.setAttribute('role','alert');error.hidden=true;
      const reload=button('重试读取目录',()=>void readCatalog());reload.hidden=true;
      const reloadPlan=button('载入最新计划',()=>{close({focus:false});void select(row.id);});reloadPlan.hidden=true;
      const saveLabel=research?'保存重复次数':'保存任务清单';
      const cancel=button('取消',()=>close()),save=el('button',saveLabel);save.type='submit';
      const controls=el('div',undefined,'lab-plan-config-actions');controls.append(reload,reloadPlan,cancel,save);
      const repetitionNote=el('p',undefined,'lab-plan-task-hint');repetitionNote.setAttribute('role','status');
      const repetitions=createRepeatSettings(doc,{initial:spec,onChange:paintControls});
      form.append(heading);
      if(!research)form.append(fields,actions,choices);
      if(repeatEnabled)form.append(repetitions.root,repetitionNote);
      form.append(error,controls);
      section.append(form);onSelect(selected);renderList();
      if(research){options=tasks;paintControls();}else void readCatalog();

      function close({focus=true}={}){
        if(mutating||configuration!==draft)return;
        configuration=null;delete section.dataset.editing;form.remove();
        edit.hidden=taskDetails.hidden=false;
        onSelect(selected);renderList();
        if(focus)edit.focus({preventScroll:true});
      }
      function setError(message){
        error.textContent=message;error.hidden=!message;
      }
      function paintControls(){
        const chosenTasks=options?.filter(task=>chosen.has(task.key))||[];
        repetitions.update(chosenTasks);
        const scopeCount=visible.filter(task=>chosen.has(task.key)).length;
        count.textContent=options?`已选 ${chosen.size} 项 · 当前筛选 ${scopeCount} / ${visible.length}`:`已选 ${chosen.size} 项`;
        const all=visible.length>0&&scopeCount===visible.length;
        filtered.textContent=all?'取消选中筛选结果':'全选筛选结果';
        filtered.disabled=mutating||!visible.length||(!all&&!visible.some(task=>!task.retired&&!chosen.has(task.key)));
        clear.disabled=mutating||!options||!chosen.size;
        selectedFilter.disabled=mutating||!options;
        selectedFilter.setAttribute('aria-pressed',String(selectedOnly));
        let repeatConfig,repeatError='';
        try { repeatConfig=repetitions.read(); } catch (failure) { repeatError=failure.message; }
        const changed=chosen.size!==original.size||[...chosen].some(key=>!original.has(key));
        const updated=repeatConfig&&(repeatConfig.repeats!==(spec.repeats??1)||
          chosenTasks.some(({key})=>repeatConfig.task_repeats[key]!==spec.task_repeats?.[key]));
        const total=repeatConfig?plannedTrials(repeatConfig,chosenTasks.map(({key})=>key))*planSummary(row).methodCount*(spec.seeds?.length||1):0;
        if(total>10000)repeatError='单份计划最多执行 10,000 次，请调整重复次数或减少任务。';
        repetitionNote.textContent=repeatError||(options?`保存后，新启动的测评将执行 ${total.toLocaleString()} 次。`:'正在核对任务清单…');
        repetitionNote.dataset.error=String(!!repeatError);
        save.disabled=mutating||revisionChanged||!options||!(changed||updated)||!chosen.size||!!repeatError||options.some(task=>task.retired&&chosen.has(task.key));
      }
      function renderOptions(){
        const query=search.value.trim().normalize('NFKC').toLocaleLowerCase();
        visible=options?.filter(task=>(!suite.value||task.suite===suite.value)&&(!selectedOnly||chosen.has(task.key))
          &&(!query||task.searchText.includes(query)))||[];
        const position=choices.scrollTop;
        choices.replaceChildren();
        if(!visible.length)choices.append(el('p','当前筛选没有任务。','lab-plan-task-empty'));
        for(const task of visible){
          const label=el('label',undefined,'lab-plan-task-option'),input=el('input'),text=el('span');
          input.type='checkbox';input.checked=chosen.has(task.key);input.disabled=mutating||(task.retired&&!input.checked);
          text.append(el('strong',task.name),el('small',task.retired?'任务已移出当前目录，保存前请取消勾选':task.sceneName+(task.supported===false?' · 运行条件不足':'')));
          if(task.reason)label.title=task.reason;
          input.addEventListener('change',()=>{
            if(input.checked)chosen.add(task.key);else chosen.delete(task.key);
            if(task.retired)input.disabled=!input.checked;
            if(selectedOnly&&!input.checked){
              const replacement=label.nextElementSibling||label.previousElementSibling;
              visible=visible.filter(item=>item.key!==task.key);label.remove();
              if(!visible.length)choices.append(el('p','当前筛选没有任务。','lab-plan-task-empty'));
              (replacement?.querySelector('input')||selectedFilter).focus({preventScroll:true});
            }
            paintControls();
          });
          label.append(input,text);choices.append(label);
        }
        choices.scrollTop=position;paintControls();
      }
      async function readCatalog(){
        setError('');reload.hidden=true;suite.disabled=search.disabled=true;paintControls();
        choices.setAttribute('aria-busy','true');choices.replaceChildren(el('p','正在读取当前仿真任务目录…','lab-plan-task-empty'));
        try{
          const catalog=await loadTaskCatalog(row);
          if(configuration!==draft)return;
          if(!Array.isArray(catalog?.items)||(catalog.backend&&catalog.backend!==row.spec?.backend)
              ||catalog.items.some(item=>typeof item?.key!=='string'||!item.key)){
            throw Error('读取的任务目录与当前计划不一致，请重试。');
          }
          const present=new Set(catalog.items.map(item=>item.key));
          if(present.size!==catalog.items.length)throw Error('任务目录包含重复任务，请重试。');
          options=[...catalog.items,...tasks.filter(item=>!present.has(item.key)).map(item=>({...item,retired:true}))]
            .map(item=>{
              const id=item.suite||item.scene_id||'',name=item.name||item.task_id||item.key,sceneName=item.scene_name||id;
              return {...item,suite:id,name,sceneName,searchText:[name,sceneName,item.task_id,item.key]
                .join(' ').normalize('NFKC').toLocaleLowerCase()};
            });
          const all=el('option','全部套件');all.value='';suite.replaceChildren(all);
          const labels=new Map();
          for(const task of options)if(task.suite&&!labels.has(task.suite))labels.set(task.suite,task.sceneName);
          for(const [id,name] of labels){const option=el('option',name);option.value=id;suite.append(option);}
          suite.disabled=search.disabled=false;
          renderOptions();search.focus({preventScroll:true});
        }catch(failure){
          if(configuration!==draft)return;
          choices.replaceChildren();setError(failure.message||'任务目录读取失败，请重试。');reload.hidden=false;
        }finally{choices.removeAttribute('aria-busy');}
      }
      suite.addEventListener('change',()=>{choices.scrollTop=0;renderOptions();});
      search.addEventListener('input',()=>{choices.scrollTop=0;renderOptions();});
      form.addEventListener('keydown',event=>{
        if(event.key==='Escape'&&!mutating){event.preventDefault();event.stopPropagation();close();}
        if(event.key==='Enter'&&event.target===search)event.preventDefault();
      });
      form.addEventListener('submit',async event=>{
        event.preventDefault();if(mutating||configuration!==draft||save.disabled)return;
        const tasks=options.filter(task=>chosen.has(task.key)).map(task=>task.key);
        const payload={expected_revision:row.task_selection_revision,tasks,...(repeatEnabled?repetitions.read():{})};
        mutating=true;listRequest++;request++;loading=false;renderList();form.setAttribute('aria-busy','true');
        const inputs=[suite,search,cancel,reloadPlan];
        for(const input of inputs)input.disabled=true;
        for(const input of choices.querySelectorAll('input'))input.disabled=true;
        repetitions.setBusy(true);
        paintControls();save.textContent='正在保存…';setError('');reloadPlan.hidden=true;
        let saved=false;
        try{
          const result=await saveTasks(row.id,payload);
          const keys=new Set(result?.attempts?.map(attempt=>attempt.key)||[]);
          if(result?.id!==row.id||!editableTasks(result)||keys.size!==tasks.length||tasks.some(key=>!keys.has(key))||
            (repeatEnabled&&((result.spec?.repeats??1)!==payload.repeats||tasks.some(key=>result.spec?.task_repeats?.[key]!==payload.task_repeats[key])))){
            throw Error('任务清单保存结果未确认，请重新打开计划核对。');
          }
          rows=rows.map(existing=>existing.id===row.id?planSummary(result):existing);
          if(configuration!==draft)return;
          configuration=null;selected=result;
          renderDetail(result,'',{savedMessage:research?'重复次数已保存。':repeatEnabled?'任务清单和重复次数已保存。':'任务清单已保存。',expanded:true});saved=true;
        }catch(failure){
          if(configuration!==draft)return;
          setError(failure.message||'任务清单保存失败，请重试。');
          revisionChanged=failure.status===409;
          reloadPlan.hidden=failure.status!==409&&failure.name!=='LabRequestError';
        }finally{
          mutating=false;renderList();form.removeAttribute('aria-busy');
          if(saved){detail.querySelector('.lab-plan-task-edit')?.focus({preventScroll:true});}
          else{
            for(const input of inputs)input.disabled=false;
            repetitions.setBusy(false);
            save.textContent=saveLabel;
            if(research)paintControls();else renderOptions();
          }
          onSelect(batchMode?null:selected);
        }
      });
    }
    return section;
  }
  function renderDetail(row,savedMessage='',taskState){
    const summary=planSummary(row),spec=row.spec||{},attempts=row.attempts||[];
    if(draftNameFor!==row.id){launchName.value='';draftNameFor=row.id;}
    launchName.placeholder=(summary.displayName||summary.title).slice(0,80);
    nameLabel.hidden=false;
    const blocked=attempts.filter(item=>item.supported===false),runnable=attempts.length-blocked.length;
    preflight?.dispose();preflight=null;
    detail.replaceChildren();
    const heading=el('div',undefined,'lab-plan-detail-head');heading.append(el('h4',summary.title),el('span',runnable?'已选中':'运行条件不足',runnable?'lab-plan-ready':'lab-plan-blocked'));detail.append(heading);
    const research=summary.protocol===LIBERO_AGENT,profile=research?liberoAgentProfile(row):null;
    detail.append(el('p',`${planEngineLabel(summary.backend)} · ${summary.robot} · ${labProtocolLabel(summary.protocol)}${research?' · 非官方等价':''}`,'lab-plan-context'));
    if(profile)detail.append(el('p',liberoAgentProfileLabel(profile),'lab-plan-context'));
    const metrics=el('dl',undefined,'lab-plan-metrics');
    for(const [label,value] of [['任务',summary.tasks],['方法',summary.methodCount],['种子',summary.seeds],['执行次数',summary.attempts]]){const n=el('div');n.append(el('dt',label),el('dd',String(value)));metrics.append(n);}detail.append(metrics);
    if(loadPreflight){
      preflight=createPlanPreflight(doc,{load:signal=>loadPreflight(row.id,signal),onChange:onPreflightChange});
      detail.append(preflight.section);
      void preflight.refresh();
    }
    const schedule=el('section',undefined,'lab-plan-schedule');
    const ids=spec.method_ids||(spec.method_id?[spec.method_id]:[]);
    const names=ids.map(id=>row.methods?.[id]?.recipe?.name||row.methods?.[id]?.name||row.method?.recipe?.name||'已保存的方法');
    const scheduleHead=el('div',undefined,'plan-method-section-head');scheduleHead.append(el('strong','测评方法'),el('span',spec.execution_order==='method_first'?'按方法串行执行':'按任务串行执行'));
    const trainingSource=attempts[0]?.training_provenance;
    const paired=trainingSource?.schema==='tieract-training-plan-source-v1';
    schedule.append(scheduleHead);
    if(paired){
      const evidence=el('div',undefined,'lab-plan-warning');
      const source=el('a','查看冻结数据集');
      source.href='#/lab/training/projects/'+trainingSource.project_id+'/datasets/'+trainingSource.dataset_id;
      evidence.append(el('strong',trainingSource.split_role==='development'?'开发分区 · 同初态配对':'验证分区 · 同初态配对'),
        el('p','两种方法共享初态和预算。'+(trainingSource.allow_feedback?'开发任务未通过时可生成补采草稿。':'验证结果用于独立评测。')),source);
      schedule.append(evidence);
    }else{
      const recommendation=createHarnessRecommendation(doc);
      recommendation.update({backend:spec.backend,robot:spec.robot,protocol:summary.protocol,
        catalog:{backend:spec.backend,runtime:row.runtime,protocols:row.protocols,features:row.features}});
      schedule.append(recommendation.card);
    }
    const customRepeats=Object.keys(spec.task_repeats||{}).length;
    schedule.append(planMethodList(doc,row,paired?null:editMethod),
      el('p',`种子 ${(spec.seeds||[]).join('、')||'未记录'} · 每项默认执行 ${spec.repeats??1} 次${customRepeats?` · ${customRepeats} 项已单独设置`:''}`));detail.append(schedule);
    if(!paired&&manageCredentials&&ids.length&&summary.protocol!=='official-protocol'){
      const keys=el('details',undefined,'lab-plan-credentials'),options=el('div',undefined,'lab-method-actions');
      keys.append(el('summary','测评方法密钥'),el('p','密钥按方法单独绑定。历史计划首次使用时，可在这里补充。'));
      const slot=el('div');let credentialRequest=0;
      ids.forEach((id,i)=>options.append(button(names[i],async()=>{
        const ticket=++credentialRequest;slot.textContent='读取中…';
        try{const editor=await manageCredentials(id,row.id);
          if(ticket===credentialRequest&&slot.isConnected)slot.replaceChildren(editor);
        }catch(error){if(ticket===credentialRequest)slot.textContent=error.message;}
      },'secondary')));
      keys.append(options,slot);detail.append(keys);
    }
    detail.append(configSection(row,savedMessage));
    if(blocked.length){
      const warning=el('div',undefined,'lab-plan-warning');
      warning.append(el('strong',`${blocked.length} 次执行的运行条件不足`),el('p',runnable?`可执行 ${runnable} 次；不满足条件的任务会保留为未执行记录。`:'当前计划无法启动，请修正运行条件后重新生成。'));
      const reasons=el('details');reasons.append(el('summary','查看任务与原因'));
      const seen=new Set();for(const item of blocked){const key=item.key+'|'+item.reason;if(seen.has(key))continue;seen.add(key);reasons.append(el('p',`${item.name||item.task_id||item.key}：${item.reason||'当前环境不支持此任务。'}`));}warning.append(reasons);detail.append(warning);
    }
    detail.append(taskSection(row,taskState));
    launchDescription=`按所选计划执行 ${summary.attempts} 次测评，使用已保存的方法版本。`;launchHint.textContent=launchDescription;
  }
  async function select(id){
    if(mutating)return null;
    if(configuration)return configuration.id===id?selected:null;
    editing=null;
    const ticket=++request;selectedId=id;selected=null;onSelect(null);renderList();blank('正在读取所选计划…');
    try{
      const stored=await loadPlan(id);if(ticket!==request)return null;
      // Older workspace APIs omit the storage key from record details. The
      // selected endpoint supplies that identity, but must never mask a conflict.
      if(stored?.id!=null&&stored.id!==id)throw Error('读取的计划与所选计划不一致，请刷新后重试。');
      if(!Array.isArray(stored?.attempts))throw Error('计划内容不完整，请重新生成。');
      const value={...stored,id};
      rows=rows.map(row=>row.id===id?planSummary(value):row);
      renderList();
      selected=value;renderDetail(value);onSelect(batchMode?null:value);return value;
    }catch(error){if(ticket===request){selectedId=null;renderList();blank(error.message||'计划读取失败，请重试。');}return null;}
  }
  async function load(){
    if(mutating)return;
    const ticket=++listRequest;loading=true;refresh.disabled=true;renderList();
    try{
      const data=await loadList();if(ticket!==listRequest)return;
      if(!Array.isArray(data))throw Error('计划列表格式无效。');
      rows=data.map(planSummary);for(const id of checked)if(!rows.some(r=>r.id===id))checked.delete(id);loading=false;renderList();
      if(selectedId&&!rows.some(row=>row.id===selectedId))clearSelection();
      if(!rows.length)onCreate({empty:true});
    }catch(error){if(ticket===listRequest){list.replaceChildren(el('p',error.message||'计划列表读取失败，请刷新重试。','lab-plan-empty'));}}
    finally{if(ticket===listRequest){loading=false;refresh.disabled=false;}}
  }
  function clearSelection(){request++;configuration=null;selected=null;selectedId=null;onSelect(null);renderList();blank();}
  function add(value,{select:shouldSelect=true}={}){
    if(!value?.id)return;
    listRequest++;loading=false;refresh.disabled=false;
    rows=[planSummary(value),...rows.filter(row=>row.id!==value.id)];page=0;
    if(shouldSelect&&!configuration){request++;selected=value;selectedId=value.id;renderDetail(value);onSelect(batchMode?null:value);}
    renderList();
  }
  root.addEventListener('keydown',event=>{if(event.key==='Escape'&&!mutating){editing=null;confirming=false;for(const menu of root.querySelectorAll('.lab-plan-menu'))menu.open=false;renderList();}});
  renderList();blank();
  return {load,select,add,clearSelection,getSelected:()=>selected,editingConfiguration:()=>!!configuration,launchName:()=>launchName.value.trim(),
    preflightBlocker:()=>preflight?.blocker()||'',
    refreshPreflight:id=>{if(selected?.id===id)void preflight?.refresh(true);},
    revealPreflight:(id,report)=>selected?.id===id&&preflight?.show(report),
    setLaunchHint:message=>{launchHint.textContent=message||launchDescription;nameLabel.hidden=!selected||batchMode;}};
}
