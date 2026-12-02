const labels={pass:'通过',warning:'提醒',blocked:'阻塞',unchecked:'未实测'};
const priority={blocked:0,warning:1,unchecked:2,pass:3};
const scopeNotes=new Set(['model-connectivity','runtime-execution']);

export function createPlanPreflight(doc,{load,onChange}){
  const el=(tag,text,cls)=>{
    const node=doc.createElement(tag);
    if(text!==undefined)node.textContent=text;
    if(cls)node.className=cls;
    return node;
  };
  const section=el('section',undefined,'lab-plan-preflight');
  const head=el('div',undefined,'lab-preflight-head'),title=el('h5','测评前检查');
  const heading=el('div',undefined,'lab-preflight-heading');
  const badge=el('span',undefined,'lab-preflight-badge');
  const status=el('p',undefined,'lab-preflight-status');
  status.setAttribute('role','status');
  heading.append(title,badge,status);
  const action=el('button','检查计划','secondary lab-preflight-refresh');
  action.type='button';
  head.append(heading,action);
  const details=el('details',undefined,'lab-preflight-details');
  const summary=el('summary','查看检查项');
  const list=el('ul');
  details.append(summary,list);
  const note=el('p','模型连通性和额度需另行确认，仿真执行以实跑为准。','lab-preflight-note');
  section.append(head,details,note);
  let controller=null,report=null,readError=false,unsupported=false,disposed=false;

  function render(){
    if(unsupported){
      section.hidden=true;
      section.dataset.state='unsupported';
      onChange();
      return;
    }
    section.hidden=false;
    const running=controller!==null;
    const checks=(report?.checks??[]).filter(check=>check.status!=='unchecked'||!scopeNotes.has(check.id));
    const blocked=checks.filter(check=>check.status==='blocked');
    const warnings=checks.filter(check=>check.status==='warning');
    const state=running?'pending':readError?'error':!report?'idle':!report.ready?'blocked':warnings.length?'warning':'pass';
    section.dataset.state=state;
    badge.textContent={pending:'检查中',error:'读取失败',idle:'待检查',blocked:'有阻塞',warning:'可启动 · 有提醒',pass:'静态检查通过'}[state];
    const firstIssue=blocked[0]||warnings[0];
    status.textContent={
      pending:'正在核对当前计划与运行条件…',
      error:'暂时无法读取检查结果，可以重新检查。',
      idle:'核对环境、方法和任务的运行条件。',
      blocked:firstIssue?.message||'请展开检查项，处理阻塞后重新检查。',
      warning:firstIssue?.message||'可启动，部分条件需要留意。',
      pass:`${report?.runnable_attempts??0} / ${report?.total_attempts??0} 次执行具备运行条件。`,
    }[state];
    action.textContent=running?'正在检查…':report||readError?'重新检查':'检查计划';
    action.disabled=running;
    details.hidden=!checks.length;
    summary.textContent=`查看检查项（${checks.length}）`;
    list.replaceChildren();
    for(const check of [...checks].sort((a,b)=>priority[a.status]-priority[b.status])){
      const item=el('li');
      item.dataset.status=check.status;
      const label=el('span',labels[check.status],'lab-preflight-result');
      const body=el('div');
      body.append(el('strong',check.method?`${check.title} · ${check.method}`:check.title),el('p',check.message));
      item.append(label,body);
      list.append(item);
    }
    onChange();
  }

  function valid(value){
    return typeof value?.ready==='boolean'&&Array.isArray(value.checks)&&value.checks.every(check=>
      check&&Object.hasOwn(labels,check.status)&&typeof check.title==='string'&&typeof check.message==='string');
  }

  async function refresh(replace=false){
    if(disposed||controller&&!replace)return;
    controller?.abort();
    const request=new AbortController();
    controller=request;
    readError=false;
    unsupported=false;
    render();
    try{
      const value=await load(request.signal);
      if(disposed||controller!==request)return;
      if(!valid(value))throw Error('检查结果格式无效');
      report=value;
    }catch(error){
      if(!disposed&&controller===request){
        if(error?.unsupported===true||error?.routeMissing===true){unsupported=true;readError=false;}
        else readError=true;
      }
    }finally{
      if(!disposed&&controller===request){
        controller=null;
        render();
      }
    }
  }

  action.addEventListener('click',()=>void refresh());
  return {section,refresh,
    show(value){
      if(disposed||!valid(value))return false;
      controller?.abort();controller=null;
      report=value;readError=false;unsupported=false;
      render();
      details.open=true;
      return true;
    },
    blocker(){
      if(controller)return '测评前检查进行中。';
      if(report?.ready===false)return '测评前检查发现阻塞，请修正后重新检查。';
      return '';
    },
    dispose(){disposed=true;controller?.abort();controller=null;},
  };
}
