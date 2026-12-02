export function createHarnessRuntimeDialog({make,button,api}){
  const dialog=make('dialog','rh-runtime-dialog');
  const title=make('h3','','更新 Harness');
  title.id='rh-runtime-dialog-title';dialog.setAttribute('aria-labelledby',title.id);
  const heading=make('div');
  heading.append(title,make('p','rh-muted','按工作区管理执行框架。新版通过运行检查后才会切换。'));
  const close=button('关闭',()=>dialog.close());
  const header=make('header','rh-runtime-header');header.append(heading,close);
  const status=make('p','rh-runtime-status rh-muted');status.setAttribute('role','status');
  const list=make('ul','rh-runtime-list');
  const body=make('div','rh-runtime-body');body.append(status,list);
  const refresh=button('刷新版本',()=>void request());
  const footer=make('footer');footer.append(refresh);
  dialog.append(header,body,footer);
  let report=null,busy=false,requestId=0,timer=null;

  function schedule(){
    clearTimeout(timer);
    if(dialog.open&&report?.operation?.status==='running')timer=setTimeout(()=>void request(),2400);
    else if(dialog.open&&report?.busy)timer=setTimeout(()=>void request(),8000);
  }

  function paint(){
    const operation=report?.operation,updating=operation?.status==='running';
    refresh.disabled=busy;
    status.textContent=operation?.message||(report?.busy?'工作区当前有运行任务。任务结束后可更新。':busy?'正在读取版本…':'');
    status.dataset.error=String(operation?.status==='failed');
    if(!report)return;
    const next=report.runtimes.map(row=>{
      const item=make('li'),copy=make('div','rh-runtime-copy');
      copy.append(make('strong','',row.label));
      if(row.detail)copy.append(make('p','rh-muted',row.detail));
      const versions=make('div','rh-runtime-versions');
      if(row.installed_version)versions.append(make('span','',`当前 ${row.installed_version}`));
      if(row.target_version&&row.target_version!==row.installed_version)versions.append(make('span','rh-runtime-target',`目标 ${row.target_version}`));
      item.append(copy,versions);
      if(row.can_update&&row.update_available){
        const install=button(row.installed_version?'更新':'安装',()=>void request(row.id));
        install.disabled=busy||updating||Boolean(report.busy);
        install.setAttribute('aria-label',`${install.textContent} ${row.label}`);
        item.append(install);
      }
      return item;
    });
    list.replaceChildren(...next);
  }

  async function request(update){
    if(busy||!dialog.open)return;
    clearTimeout(timer);
    const id=++requestId;busy=true;
    if(update){
      refresh.disabled=true;
      for(const element of list.querySelectorAll('button'))element.disabled=true;
      status.textContent='正在提交更新…';status.dataset.error='false';
    }else{
      refresh.disabled=true;
      if(!report)paint();
    }
    try{
      const result=await api(update?`runtimes/${encodeURIComponent(update)}/update`:'runtimes',update?{}:undefined);
      if(id!==requestId)return;
      if(!Array.isArray(result?.runtimes))throw new Error('读取的版本信息不完整。');
      report=result;busy=false;paint();schedule();
    }catch(error){
      if(id!==requestId)return;
      busy=false;paint();
      if(error?.status===404||error?.unsupported===true){
        refresh.disabled=true;
        status.textContent='当前工作区暂不支持在线更新 Harness 运行时。';
        status.dataset.error='false';
        return;
      }
      status.textContent=update&&error.status===undefined?'更新状态待确认。请刷新版本查看进度。':(error.message||'暂时无法读取版本。');
      status.dataset.error='true';
      if(update)for(const element of list.querySelectorAll('button'))element.disabled=true;
      schedule();
    }
  }

  dialog.addEventListener('close',()=>{requestId++;busy=false;clearTimeout(timer);});
  return {dialog,open(){
    if(dialog.open)return;
    report=null;list.replaceChildren();status.textContent='';
    dialog.showModal();void request();
  }};
}
