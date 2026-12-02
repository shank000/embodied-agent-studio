const terminal=new Set(['completed','failed','timed_out','blocked','cancelled','interrupted']);
const kinds={training:'选择策略训练',selector_training:'选择策略训练',evaluation:'任务测评',benchmark:'任务测评',vla_remote:'远程训练'};
export const isEvaluationJob = job => ['evaluation','benchmark'].includes(job?.kind);

export function labJobName(job) {
  if (typeof job.display_name==='string'&&job.display_name.trim()) return job.display_name.trim();
  if (!isEvaluationJob(job)) {
    const trainingType=kinds[job.kind]||'训练记录';
    return job.spec?.model ? trainingType+' · '+job.spec.model : trainingType;
  }
  const plan=job.frozen_plan||job;
  if (typeof plan.display_name==='string'&&plan.display_name.trim()) return plan.display_name.trim();
  const methods=Object.values(plan.methods||job.methods||{});
  if (!methods.length&&plan.method) methods.push(plan.method);
  const names=methods.map(method=>method?.recipe?.name||method?.name).filter(name=>typeof name==='string'&&name.trim());
  if (names.length) return names[0]+(names.length>1?' 等 '+names.length+' 种方法':' · 测评');
  const engine=job.spec?.backend||plan.spec?.backend;
  const engines={robodojo:'RoboDojo',mujoco:'MuJoCo',mujoco4:'MuJoCo 4',libero:'LIBERO',libero_pro:'LIBERO-Pro',
    robocasa365:'RoboCasa365',omnigibson:'BEHAVIOR'};
  return Object.hasOwn(engines,engine)?engines[engine]+' 测评':'任务测评';
}

export function renderLabJobCard(button,job,statusLabel,accessibleLabel){
  if(!button.querySelector('.record-job-name'))button.innerHTML='<span class="record-title"><strong class="record-job-name"></strong></span><span class="record-status-row"><span class="record-state"><i aria-hidden="true"></i><span></span></span><span class="record-kind"></span></span><span class="record-meta"><time></time><span class="record-count"></span></span><span class="record-progress" aria-hidden="true"><span></span></span>';
  button.dataset.state=job.status||'unknown';button.setAttribute('aria-label',accessibleLabel);
  const text=(selector,value)=>{const node=button.querySelector(selector);if(node.textContent!==value)node.textContent=value;};
  const name = labJobName(job);
  text('.record-job-name',name);
  button.querySelector('.record-job-name').title=name;
  text('.record-state>span',statusLabel);text('.record-kind',isEvaluationJob(job)?'':kinds[job.kind]||'训练记录');
  const date=new Date(job.created_at),valid=Number.isFinite(date.getTime());
  text('time',valid?date.toLocaleString('zh-CN',{hour12:false,month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}):'时间未记录');
  if(valid)button.querySelector('time').dateTime=date.toISOString();
  const aggregate=job.aggregate,total=aggregate?.planned,counts=aggregate?.statuses;
  const done=counts?Object.entries(counts).reduce((sum,[state,value])=>sum+(terminal.has(state)&&Number.isFinite(value)?value:0),0):null;
  const measured=Number.isFinite(total)&&total>0&&done!==null;
  text('.record-count',measured?`已处理 ${done} / ${total}`:'');
  const bar=button.querySelector('.record-progress');bar.hidden=!measured;
  if(measured)bar.firstElementChild.style.width=`${Math.min(100,Math.max(0,done/total*100))}%`;
}
