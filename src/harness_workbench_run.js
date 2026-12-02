const running=report=>['running','stopping'].includes(report?.status);
const phaseText={
  preparing:'准备独立仿真', loading:'加载仿真', observing:'采集相机与本体观测',
  thinking:'等待模型决策', planning:'等待模型决策', executing:'仿真执行动作',
  verifying:'检验环境状态', evaluating:'检验环境状态', recording:'保存运行证据',
  finishing:'保存运行证据', stopping:'正在停止',
};

export function createWorkbenchRunDialog({make,button,api,go}){
  const dialog=make('dialog','rh-workbench-run');
  const title=make('h3','','运行工作台视觉闭环');
  title.id='rh-workbench-run-title';
  dialog.setAttribute('aria-labelledby',title.id);
  const form=make('form','rh-workbench-fields');
  const model=make('select'),scene=make('select'),task=make('select'),seed=make('input');
  seed.type='number';seed.min='0';seed.max='4294967295';seed.step='1';seed.required=true;
  for(const [text,input] of [['模型连接',model],['场景',scene],['任务',task],['种子',seed]]){
    const label=make('label',input===model?'rh-field rh-workbench-model':'rh-field');
    label.append(make('span','',text),input);form.append(label);
  }
  const notice=make('p','rh-muted','独立 MuJoCo 仿真 · Franka Panda');
  const status=make('p','rh-workbench-status');
  status.setAttribute('role','status');
  const tools=make('div','rh-controls');
  const settings=button('去工作台配置模型',()=>{dialog.close();go('workspace');},'rh-text-button');
  const close=button('关闭',()=>dialog.close());
  const evidence=button('查看运行证据',()=>{
    const runId=latest?.result?.run_id||latest?.progress?.run_id;
    if(runId){dialog.close();go('logs/run/'+encodeURIComponent(runId)+'/evidence');}
  });
  const stop=button('停止本次运行',()=>void stopRun(),'rh-button rh-danger');
  const start=make('button','rh-button primary-button','开始运行');start.type='submit';
  start.setAttribute('form','rh-workbench-run-form');form.id='rh-workbench-run-form';
  tools.append(settings,close,evidence,stop,start);
  dialog.append(title,form,notice,status,tools);

  let context=null,latest=null,submitting=false,timer=null,revision=0;
  const modelRows=()=>context?.model_choices||(context?[{...context,id:'selected'}]:[]);
  const chosenModel=()=>modelRows().find(row=>row.id===model.value);
  function fillSelect(select,rows,chosen){
    select.replaceChildren(...rows.map(row=>new Option(row.name,row.id)));
    if(rows.some(row=>row.id===chosen))select.value=chosen;
  }
  function updateTasks(chosen){
    const options=context?.options?.find(row=>row.id===scene.value)?.tasks||[];
    fillSelect(task,options,chosen);
  }
  function controls(){
    const active=running(latest);
    const blocked=submitting||active;
    model.disabled=blocked||!context;
    for(const input of [scene,task,seed])input.disabled=blocked||!context;
    start.disabled=blocked||!chosenModel()?.available||Boolean(context?.busy)||!scene.value||!task.value;
    stop.hidden=!active;stop.disabled=submitting||latest?.status==='stopping';
    evidence.hidden=!latest?.result?.run_id;
  }
  function message(text,tone=''){
    status.textContent=text;status.dataset.tone=tone;
  }
  function paintReport(report){
    latest=report;controls();
    const progress=report.progress||{},result=report.result||{};
    if(running(report)){
      const phase=phaseText[progress.phase]||'仿真运行中';
      message(phase+(progress.round? ' · 第 '+progress.round+' 轮':''),'active');return;
    }
    if(report.status==='stopped'){message('本次运行已停止。');return;}
    if(result.evaluation_valid&&typeof result.success==='boolean'){
      message(result.success?'环境验收通过。':'环境验收未通过。',result.success?'success':'attention');return;
    }
    const detail=result.message||progress.message;
    if(detail&&/invalid_api_key|incorrect api key|\b401\b.*(api key|auth|credential)/i.test(detail)){
      message('模型服务拒绝了本次使用的凭据。可选择其他已配置的连接，或到工作台更新凭据。','attention');
      return;
    }
    message(detail||'运行已结束，环境验收结果待确认。','attention');
  }
  const getReport=id=>api('reports/'+encodeURIComponent(id));
  function poll(id,ticket){
    clearTimeout(timer);
    if(!dialog.open||ticket!==revision)return;
    timer=setTimeout(async()=>{
      if(ticket!==revision)return;
      try{
        const report=await getReport(id);
        if(ticket!==revision)return;
        paintReport(report);
        if(running(report))poll(id,ticket);
        else{context.busy=false;controls();}
      }catch(error){
        if(ticket!==revision)return;
        message('暂时无法读取运行状态，正在重新确认。','attention');poll(id,ticket);
      }
    },1250);
  }
  async function refresh(ticket,{keepSelection=false}={}){
    const next=await api('workbench');
    if(ticket!==revision)return;
    const previousModel=model.value,previousScene=scene.value,previousTask=task.value;
    context=next;
    const choices=modelRows().map(row=>({id:row.id,
      name:(row.id==='selected'?'当前设置 · ':'备用连接 · ')+(row.model?.router_enabled?'Router':row.model?.name||'尚未配置')
        +(row.available?'':'（待配置）')}));
    fillSelect(model,choices,keepSelection?previousModel:'selected');
    fillSelect(scene,context.options||[],keepSelection?previousScene:context.selection?.scene);
    updateTasks(keepSelection?previousTask:context.selection?.task);
    if(!keepSelection)seed.value=String(context.selection?.seed??42);
    const id=context.active_report||context.recent_report;
    if(id){
      const report=await getReport(id);
      if(ticket!==revision)return;
      paintReport(report);
      if(running(report))poll(id,ticket);
    }else{latest=null;message(chosenModel()?.reason||(context.busy?'当前有其他工作流运行。':''),'');}
    controls();
  }
  async function open(){
    if(dialog.open)return;
    const ticket=++revision;
    context=null;latest=null;submitting=false;fillSelect(model,[{id:'',name:'正在读取工作台配置…'}]);
    scene.replaceChildren();task.replaceChildren();controls();message('');
    dialog.showModal();
    try{await refresh(ticket);}
    catch(error){if(ticket===revision)message(error.message,'attention');}
  }
  async function startRun(event){
    event.preventDefault();
    if(start.disabled||!form.reportValidity())return;
    const ticket=revision;
    submitting=true;controls();message('正在提交独立仿真任务…','active');
    try{
      const chosen=chosenModel();
      const report=await api('workbench',{configuration_id:chosen.configuration_id,model_choice:chosen.id,
        scene:scene.value,task:task.value,seed:Number(seed.value)});
      if(ticket!==revision)return;
      paintReport(report);
      if(running(report))poll(report.id,ticket);
    }catch(error){
      if(ticket===revision){
        try{await refresh(ticket,{keepSelection:true});}catch{/* Keep the original submission error. */}
        if(ticket===revision&&!running(latest))message(error.message,'attention');
      }
    }finally{if(ticket===revision){submitting=false;controls();}}
  }
  async function stopRun(){
    if(stop.disabled||!running(latest))return;
    const ticket=revision,id=latest.id;
    submitting=true;controls();
    try{
      await api('workbench/'+encodeURIComponent(id)+'/stop',{});
      if(ticket===revision)poll(id,ticket);
    }catch(error){if(ticket===revision)message(error.message,'attention');}
    finally{if(ticket===revision){submitting=false;controls();}}
  }
  model.addEventListener('change',()=>{
    if(!latest)message(chosenModel()?.reason||'');
    controls();
  });
  scene.addEventListener('change',()=>{updateTasks();controls();});
  task.addEventListener('change',controls);
  form.addEventListener('submit',event=>void startRun(event));
  dialog.addEventListener('close',()=>{++revision;clearTimeout(timer);});
  return {dialog,open};
}
