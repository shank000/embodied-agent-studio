import {renderAttemptInspector,focusAttemptRound,pauseAttemptInspector,refreshAttemptInspector} from './attempt_inspector.js';
import {labJobFor} from './lab_job_state.js';
import {attemptSeedLabel} from './lab_repeat_labels.js';

const activeStatuses=new Set(['running','cancelling','loading','waiting_resource','queued']);
const labels={running:'运行中',cancelling:'停止中',loading:'准备中',waiting_resource:'等待仿真资源',queued:'等待中',not_run:'未开始',completed:'已结束',failed:'失败',blocked:'无法运行',cancelled:'已取消',interrupted:'已中断',timed_out:'达到时限'};
export function labTimelineAttempts(job){
  return (Array.isArray(job?.attempts)?job.attempts:[]).map((attempt,index)=>({
    ...attempt,index,
    title:`${index+1}. ${attempt.name||attempt.task_id||'子任务'} · ${job.methods?.[attempt.method_id]?.recipe?.name||'方法'} · ${attemptSeedLabel(attempt)} · ${labels[attempt.status]||'状态待确认'}`,
    active:activeStatuses.has(attempt.status),
    harness_mode:job.methods?.[attempt.method_id]?.recipe?.agent?.harness_mode
  }));
}

export function createLabTimeline(host,{renderTimeline=renderAttemptInspector}={}){
  const doc=host.ownerDocument;
  const panel=doc.createElement('section');panel.id='lab-execution-timeline';panel.className='lab-execution-timeline';panel.hidden=true;
  panel.innerHTML='<div class="lab-timeline-heading"><h3>执行时间线</h3><label class="lab-timeline-follow"><input type="checkbox" checked>跟随运行中任务</label><button type="button" class="secondary" data-timeline="refresh">刷新记录</button></div><label class="lab-timeline-task">子任务<select data-timeline="attempt" aria-label="查看子任务执行时间线"></select></label><p data-timeline="status" class="lab-timeline-status" role="status"></p><div data-timeline="records"></div>';
  host.append(panel);
  const select=panel.querySelector('select'),follow=panel.querySelector('input'),records=panel.querySelector('[data-timeline=records]'),status=panel.querySelector('[data-timeline=status]');
  let jobId=null,attempts=[],selected=-1,selectedRun=null,optionsKey='',shownRun=null;
  function selectedAttempt(){
    const current=attempts[selected];
    const previous=current?.previous_attempts?.find(attempt=>attempt.run_id===selectedRun);
    return previous?{...current,...previous,active:false,historical:true}:current;
  }
  function visible(){return !doc.hidden&&!panel.closest('[hidden]');}
  function draw(){
    if(!visible())return;
    const attempt=selectedAttempt();
    if(!attempt?.run_id){
      if(shownRun){renderTimeline(records,{run_id:null,active:false},{compact:true});shownRun=null;}
      records.hidden=true;status.textContent=attempt?.active?'子任务正在准备，开始执行后将显示时间线。':attempt?.status==='not_run'?'此子任务尚未开始。':'此子任务没有可用的运行记录。';return;
    }
    if(shownRun!==attempt.run_id){renderTimeline(records,{run_id:null,active:false},{compact:true});shownRun=attempt.run_id;}
    records.hidden=false;
    const text=attempt.historical?'正在查看此子任务的历史尝试。':attempt.active?'实时更新模型推理、工具调用与环境交互。':'查看此子任务已保存的模型推理与工具调用记录。';
    if(status.textContent!==text)status.textContent=text;
    renderTimeline(records,{run_id:attempt.run_id,active:attempt.active,status:attempt.phase||attempt.status,round:attempt.round,harness_mode:attempt.harness_mode},{compact:true});
  }
  function update(job){
    attempts=labTimelineAttempts(job);
    if(!job?.id||!attempts.length){
      panel.hidden=true;if(shownRun)renderTimeline(records,{run_id:null,active:false},{compact:true});shownRun=null;jobId=null;selected=-1;selectedRun=null;optionsKey='';select.replaceChildren();return;
    }
    if(jobId!==job.id){jobId=job.id;selected=-1;selectedRun=null;follow.checked=true;optionsKey='';}
    if(follow.checked){const active=attempts.find(item=>item.active);if(active)selected=active.index;}
    if(!attempts[selected])selected=attempts.find(item=>item.run_id)?.index??0;
    const key=JSON.stringify(attempts.map(item=>item.title));
    if(key!==optionsKey){select.replaceChildren();for(const attempt of attempts){const option=doc.createElement('option');option.value=String(attempt.index);option.textContent=attempt.title;select.append(option);}optionsKey=key;}
    select.value=String(selected);panel.hidden=false;draw();
  }
  function choose(index,round,runId){
    const current=attempts[index];
    if(!current||runId&&current.run_id!==runId&&!current.previous_attempts?.some(attempt=>attempt.run_id===runId))return;
    selected=index;selectedRun=runId||null;follow.checked=false;select.value=String(index);draw();
    if(round!=null)focusAttemptRound(records,selectedAttempt()?.run_id,round);
  }
  select.addEventListener('change',()=>choose(Number(select.value)));
  follow.addEventListener('change',()=>{if(follow.checked){selectedRun=null;const active=attempts.find(item=>item.active);if(active)selected=active.index;select.value=String(selected);}draw();});
  panel.querySelector('[data-timeline=refresh]').addEventListener('click',()=>refreshAttemptInspector(records));
  return {panel,update,draw,choose,pause(){pauseAttemptInspector(records);},destroy(){if(shownRun)renderTimeline(records,{run_id:null,active:false},{compact:true});panel.remove();}};
}

// Use the selected record without issuing another request or sharing display text.
export function installLabTimeline(doc=document,{renderTimeline=renderAttemptInspector}={}){
  const lab=doc.getElementById('lab-view');if(!lab||lab.dataset.timelineInstalled)return ()=>{};
  lab.dataset.timelineInstalled='true';
  let view=null,summary=null,row;
  function attachButtons(){
    for(const [index,card] of [...(lab.querySelectorAll('.lab-attempt')||[])].entries()){
      if(card.querySelector('[data-open-timeline]')||!row?.attempts?.[index]?.run_id)continue;
      const button=doc.createElement('button');button.type='button';button.className='secondary';button.dataset.openTimeline=String(index);button.textContent='查看执行时间线';
      button.addEventListener('click',()=>{view.choose(index);view.panel.scrollIntoView?.({behavior:'smooth',block:'start'});});
      card.append(button);
    }
  }
  function refresh(){
    const next=doc.getElementById('lab-job-summary');
    if(!next)return;
    if(next!==summary){view?.destroy();summary=next;view=createLabTimeline(summary.parentElement,{renderTimeline});summary.after(view.panel);row=undefined;}
    const selected=labJobFor(doc);
    if(selected!==row){row=selected;view.update(row);}
    attachButtons();
  }
  const observer=new doc.defaultView.MutationObserver(changes=>{
    if(changes.some(change=>change.type==='attributes'&&(change.target===lab||change.target.matches?.('[data-lab-pane=history]'))))view?.draw();
    // Ignore mutations produced by this component or the existing round renderer.
    if(changes.some(change=>!(change.target.nodeType===3?change.target.parentElement:change.target).closest?.('#lab-execution-timeline')&&change.type!=='attributes'))refresh();
  });
  observer.observe(lab,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:['hidden']});
  const onVisibility=()=>view?.draw();doc.addEventListener('visibilitychange',onVisibility);
  doc.addEventListener('tieract:lab-job-state',refresh);
  const onInspect=event=>{const index=Number(event.detail?.index);if(!Number.isInteger(index)||!view)return;view.choose(index,event.detail?.round,event.detail?.runId);if(event.detail?.scroll!==false)view.panel.scrollIntoView?.({behavior:'smooth',block:'start'});};
  const onClose=()=>view?.pause();
  doc.addEventListener('tieract:inspect-attempt',onInspect);
  doc.addEventListener('tieract:close-attempt',onClose);
  refresh();
  return ()=>{observer.disconnect();doc.removeEventListener('visibilitychange',onVisibility);doc.removeEventListener('tieract:lab-job-state',refresh);doc.removeEventListener('tieract:inspect-attempt',onInspect);doc.removeEventListener('tieract:close-attempt',onClose);view?.destroy();};
}
