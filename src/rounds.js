import {taskGraphMarkup,routingMarkup} from './task_graph.js';
import {renderExecutionTrace} from './execution_trace.js';
import {callOutputState,publicJournalEvent,roundPublicEvidence} from './call_output.js';
import {evidenceMarkup,evidenceMessage,toolEvidenceMarkup} from './evidence_values.js';
const views=new WeakMap();
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const secs=n=>Number.isFinite(n)?`${n.toFixed(2)} s`:'未记录';
const number=n=>Number.isFinite(n)?n.toLocaleString('zh-CN'):'未返回';
const callDuration=(call,ended=false)=>Number.isFinite(call.inference_s)?secs(call.inference_s):call.usage_scope!=='harness_session'&&call.status==='running'&&!ended&&!call.ended_at&&Number.isFinite(call.current_wait_s)?`等待 ${secs(call.current_wait_s)}`:'未返回';
const phases={agent_inference:'Agent 推理',policy_inference:'策略推理',repair_diagnosis:'故障诊断',observation:'观察',inference:'推理与恢复',planning:'规划',agent:'Agent',policy:'策略',decision_aggregation:'组合决策',execution:'执行与核验',feedback:'执行后观察'};
const statuses={running:'进行中',complete:'本轮结束',verified:'环境确认成功',failed:'环境判定任务失败',blocked:'无法继续',limit:'达到预算',replan:'重新决策',error:'失败',cancelled:'已停止',interrupted:'服务中断',unmeasured:'历史记录未测量轮次时间'};
const labels={task_evaluation:'最终任务评价',observation:'本轮输入与观察',observation_after:'执行后观察',action:'模型动作',policy_action:'策略动作块',selection:'最终动作选择',execution:'执行反馈',execution_error:'动作执行失败',recovery_observation:'停止后的新观察',recovery_replan:'诊断后重新规划',recovery_complete:'恢复确认',recovery_skipped:'未启动恢复的原因',transition:'状态转移',completion_verification:'完成核验',recoverable_error:'触发恢复',recovery_retry:'恢复后重试',recovery_exhausted:'恢复预算耗尽',decision:'决策结果',plan:'子目标',agent_action:'Agent 输出',candidates:'候选动作',decision_result:'决策器反馈',replan_trigger:'重新规划原因',error:'错误',phase:'阶段耗时'};

function errorMarkup(error,download){
  if(!error)return '';
  const message=evidenceMessage(error);
  const summary=`<p class="config-error">${esc(message)}</p>`;
  if(message===error)return summary;
  return `${summary}<details class="round-event round-error"><summary>查看错误详情</summary>${evidenceMarkup(error,{download,prose:true})}</details>`;
}

function cliUsageMarkup(call){
  if(call.harness!=='claude_code')return '';
  const cost=call.cli_total_cost_usd;
  return `<p>Claude Code 内部轮次 ${number(call.cli_num_turns)} / 用量为 CLI 汇总${Number.isFinite(cost)&&cost>=0?` / CLI 费用参考 USD ${cost.toFixed(6)}`:''}；实际费用以模型服务账单为准。</p>`;
}

const terminal=status=>['complete','completed','verified','failed','blocked','limit','error','cancelled','interrupted','stopped','unverified','model_done','round_complete'].includes(status);
function callMarkup(call,{ended=false,download=''}={}){
  const finished=ended||Boolean(call.ended_at)||terminal(call.status),waiting=!finished&&call.status==='running';
  const output=callOutputState(call,{ended:finished}),{publicMissing,reasoningMissing}=output;
  const status=finished&&call.status==='running'?'调用已结束（明细未更新）':call.status==='complete'?'调用完成':statuses[call.status]||call.status;
  return `<section class="round-call" data-call-id="${esc(call.call_id)}" tabindex="-1"><h4>${esc(call.model||'模型未记录')} / ${esc(phases[call.phase]||call.phase||'调用')} / ${callDuration(call,finished)}</h4><p>${esc(call.provider)} / ${esc(status)} / 推理强度 ${esc(['provider_default','not_requested'].includes(call.reasoning_effort)?'服务默认':call.reasoning_effort||'服务默认')} / 尝试 ${number((call.attempt??0)+1)}</p><p>输入 ${number(call.input_tokens)} / 输出 ${number(call.output_tokens)} / 推理 ${number(call.reasoning_tokens)} tokens</p>${cliUsageMarkup(call)}${routingMarkup(call)}<h5>公开输出</h5>${evidenceMarkup(output.text||publicMissing,{download,prose:true})}<h5>公开推理摘要</h5>${evidenceMarkup(output.reasoning||reasoningMissing,{download,prose:true})}${output.tools.length?`<h5>模型发起的工具请求</h5>${toolEvidenceMarkup(output.tools,download)}`:""}${output.truncated?"<p class=\"trace-note\">响应较长，展示已保存的部分。</p>":""}${errorMarkup(call.error,download)}</section>`;}

export function sessionCallMarkup(call,{ended=false,download=''}={}){
  const aggregate=call.usage_scope==='harness_session';
  const preparation=!aggregate&&call.round===0;
  return `<summary><strong>${aggregate?'Harness 会话汇总':preparation?'准备阶段模型请求':'模型请求'} / ${esc(call.model||'模型未记录')}</strong><span>${callDuration(call,ended)}</span></summary><p>${aggregate?'Token 为完整 CLI 会话汇总；模型请求耗时仅使用 CLI 单独上报的 API 计时，未提供时保留未知。':preparation?'首个工具交互前的规划请求，独立计时并计入调用图。':'自主 Harness 的逐请求调用，独立计时并归入对应工具交互。'}${Number.isFinite(call.current_session_s)?` 会话已运行 ${secs(call.current_session_s)}，包含工具和物理执行。`:''}</p>${callMarkup(call,{ended,download})}`;
}

export function roundMarkup(row,runId,{ended=false,toolInteractions=false,compact=false,waitingAction=false}={}){
  const actionEvent=(row.events||[]).findLast(event=>['action','policy_action','agent_action'].includes(event.event));
  const toolEvent=toolInteractions?(row.events||[]).findLast(event=>event.event==='tool_call'&&typeof event.data?.name==='string'&&event.data.name):null;
  const payload=actionEvent?.data, action=payload?.action;
  const actionText=[payload?.explanation,action?.explanation,action].find(value=>typeof value==='string'&&value)||toolEvent?.data.name||(actionEvent?labels[actionEvent.event]:compact&&waitingAction&&!ended&&!terminal(row.status)?'等待动作':'未记录');
  // evaluation_snapshot can retain a stale evaluator after a worker disconnect.
  // Only its explicit validity and normalized success authorize a verdict.
  const evaluated=row.after?.evaluation_valid===true?row.after.success:null;
  const status=({model_done:'模型自报完成（非验收）',round_complete:'本轮结束',unverified:'未通过环境验收',verified:evaluated===true?'评价器确认成功':'核验状态未确认'})[row.status]||statuses[row.status]||row.status||'未记录';
  const verdict=evaluated===true?'评价器确认成功':evaluated===false?'环境尚未通过':'评价未知';
  const download=runId?`/api/runs/${encodeURIComponent(runId)}/download`:'';
  const feedback=[status,row.error?evidenceMessage(row.error):null,verdict!==status?verdict:null].filter(Boolean).join(' / ');
  const unit=toolInteractions?'次工具交互':'轮', durationLabel=toolInteractions?'交互':'整轮';
  const timing=Object.entries(row.phase_s||{}).map(([name,n])=>`${phases[name]||name} ${secs(n)}`).join(' / ');
  const recordedEvents=Array.isArray(row.events)?row.events:[];
  const {calls:requests,unassigned}=roundPublicEvidence(row);
  const calls=requests.map(call=>callMarkup(call,{ended:ended||Boolean(row.ended_at)||terminal(row.status),download})).join('');
  const roundOutput=unassigned.length?`<section class="round-public-output" aria-label="本轮公开输出">
    <h5>本轮公开输出</h5><p class="round-list-note">文字按轮次保存，未记录与这段输出对应的独立模型请求。</p>
    ${unassigned.map(text=>evidenceMarkup(text,{download,prose:true})).join('')}</section>`:'';
  const events=recordedEvents.slice(-12).map(publicJournalEvent).map((event,index)=>{
    const observation=event.data?.observation;
    const cameras=(observation?.cameras||[]).filter(camera=>camera.image_ref).map(camera=>`<figure><img loading="lazy" alt="${esc(camera.name)}" src="/api/runs/${encodeURIComponent(runId)}/artifact/${camera.image_ref.split('/').map(encodeURIComponent).join('/')}"><figcaption>${esc(camera.name)}</figcaption></figure>`).join('');
    return `<details class="round-event" data-event-key="${esc(event.event)}-${recordedEvents.length-Math.min(recordedEvents.length,12)+index}"><summary>${esc(labels[event.event]||event.event)}</summary>${cameras?`<div class="round-cameras">${cameras}</div>`:''}${evidenceMarkup(event.data,{download})}</details>`;
  }).join('');
  const summary=compact?`<summary class="round-summary"><strong>第 ${number(row.round)} ${unit}</strong><span class="round-action" title="${esc(actionText)}">${esc(actionText)}</span><span class="round-feedback" title="${esc(feedback)}">${esc(status)}${verdict!==status?`<span class="round-verdict">${esc(verdict)}</span>`:''}</span><span>${durationLabel} ${secs(row.elapsed_s)}</span></summary>`:`<summary><strong>第 ${number(row.round)} 轮 / ${esc(statuses[row.status]||row.status)}</strong><span>整轮 ${secs(row.elapsed_s)}</span></summary>`;
  const noCall=recordedEvents.some(event=>['tool_call','tool_result','tool_error'].includes(event?.event))?'本轮记录了工具调用或回执。':'此轮尚无模型调用记录。';
  return `${summary}<p class="round-phase-times">${esc(timing||'历史记录缺少完整轮次计时；已有调用仍可查看。')}</p>${row.started_at?`<p>开始 ${esc(new Date(row.started_at).toLocaleString('zh-CN',{hour12:false}))}${row.ended_at?` / 结束 ${esc(new Date(row.ended_at).toLocaleTimeString('zh-CN',{hour12:false}))}`:''}</p>`:''}${errorMarkup(row.error,download)}${roundOutput}${calls||(!roundOutput?`<p>${noCall}</p>`:'')}${taskGraphMarkup(row.after?.evaluation?.task_graph)}${row.feedback_error?`<p class="config-error">执行后观察未保存：${esc(row.feedback_error)}</p>`:''}<details class="round-event"><summary>原生任务评价与奖励证据</summary>${evidenceMarkup({reward:row.reward,terminated:row.terminated,termination_reason:row.termination_reason,reward_version:row.reward_version,clock_mode:row.clock_mode,reward_components:row.reward_components,before:row.before,after:row.after},{download})}</details>${events}${recordedEvents.length>12?`<p class="ev-muted">展示最近 12 / ${recordedEvents.length} 个阶段事件${download?` · <a download href="${esc(download)}">下载完整记录</a>`:''}</p>`:''}`;
}

function restoreDisclosures(from,to){
  const path=node=>{
    const names=[];
    for(let fold=node;fold&&fold!==from&&fold!==to;fold=fold.parentElement?.closest('details')){
      names.unshift(fold.dataset.eventKey??fold.querySelector(':scope > summary')?.textContent??'');
    }
    return JSON.stringify(names);
  };
  const opened=new Set([...from.querySelectorAll('details[open]')].map(path));
  for(const fold of to.querySelectorAll('details'))if(opened.has(path(fold)))fold.setAttribute('open','');
}
function reconcileRecords(list,nodes){
  const retained=new Set(nodes);
  for(const old of [...list.children])if(!retained.has(old))old.remove();
  nodes.forEach((node,i)=>{if(list.children[i]!==node)list.insertBefore(node,list.children[i]||null);});
}

function revealTraceTarget(root,span){
  const call=span.call_id&&[...root.querySelectorAll('.round-call[data-call-id]')].find(node=>node.dataset.callId===span.call_id);
  const target=call||(!span.call_id&&[...root.querySelectorAll('.round-record[data-round]')].find(node=>Number(node.dataset.round)===span.round));
  if(!target)return false;
  for(let node=target;node&&root.contains(node);node=node.parentElement)if(node.tagName==='DETAILS'){node.open=true;node.setAttribute('open','');}
  for(const node of root.querySelectorAll('[data-trace-target]'))delete node.dataset.traceTarget;
  target.dataset.traceTarget='true';target.setAttribute('tabindex','-1');
  target.focus?.({preventScroll:true});
  const reduced=root.ownerDocument.defaultView.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  target.scrollIntoView?.({behavior:reduced?'auto':'smooth',block:'center'});
  return true;
}

export function focusTimelineRound(root, runId, round){
  const view=views.get(root);
  if(!view||view.id!==runId||!Number.isInteger(round)||round<1)return false;
  view.pendingSpan=view.selectedSpan={round};
  locateTraceTarget(root,view);
  return true;
}

async function locateTraceTarget(root,view){
  if(view.busy||view.locating||!view.pendingSpan||views.get(root)!==view)return;
  const span=view.pendingSpan;
  if(revealTraceTarget(root,span)){view.pendingSpan=null;return;}
  view.locating=true;
  try{
    let index=view.roundNumbers?.indexOf(span.round)??-1;
    // Older backends do not return the round index. Read the actual numbered
    // records; round IDs are not necessarily consecutive or equal to page ranks.
    if(index<0&&span.round>0){
      for(let offset=0;offset<(view.total||1);offset+=200){
        const response=await fetch(`/api/runs/${encodeURIComponent(view.id)}/rounds?limit=200&offset=${offset}`);
        if(!response.ok)throw new Error('对应轮次读取失败，请重试。');
        const page=await response.json();
        if(views.get(root)!==view||view.pendingSpan!==span)return;
        const found=page.rounds.findIndex(row=>row.round===span.round);
        if(found>=0){index=offset+found;break;}
        if(offset+200>=page.total)break;
      }
    }
    if(views.get(root)!==view||view.pendingSpan!==span)return;
    const offset=index<0?view.offset:Math.floor(index/20)*20;
    if(index<0||offset===view.offset){
      view.pendingSpan=null;root.querySelector('.round-list-error').textContent='对应记录尚未保存，请稍后重试。';return;
    }
    view.offset=offset;view.last=0;
  }catch(error){if(views.get(root)===view&&view.pendingSpan===span){view.pendingSpan=null;root.querySelector('.round-list-error').textContent=error.message;}}
  finally{
    view.locating=false;
    if(views.get(root)===view&&view.pendingSpan){
      if(view.pendingSpan!==span)locateTraceTarget(root,view);
      else renderRoundTimeline(root,view.controller);
    }
  }
}

export function refreshRoundTimeline(root){
  const controller=views.get(root)?.controller;
  if(controller)renderRoundTimeline(root,controller);
}

export function renderRoundTimeline(root,controller){
  if(!root)return;
  const document=root.ownerDocument;
  const compact=['agent-history','policy-history'].includes(root.id);
  let view=views.get(root);
  if(!view||view.id!==controller?.run_id){
    // A new run replaces record nodes, never the shared original phase row.
    if(compact){const stages=root.querySelector('.loop-stages');if(stages)root.before(stages);}
    view={id:controller?.run_id,offset:0,last:0,busy:false,status:null};views.set(root,view);root.replaceChildren();
    if(!view.id){root.textContent='开始任务后，这里按轮次记录完整输入、公开输出、执行反馈与耗时。';return;}
    root.innerHTML='<section class="session-call-section" hidden><div class="round-list-heading"><strong>准备阶段与会话</strong><span class="session-call-count"></span></div><div class="session-call-list"></div></section><div class="round-list-heading"><strong>逐轮记录</strong><span class="round-list-count"></span></div><div class="round-list"></div><div class="round-pagination"><button type="button" class="secondary small">较新轮次</button><button type="button" class="secondary small">较早轮次</button></div><p class="round-list-error" role="status"></p>';
    if(compact){
      delete root.dataset.observedKey;
      const count=root.querySelector('.round-list-count'),heading=count.parentElement,columns=document.createElement('div');
      columns.className='round-columns';columns.innerHTML='<span>轮次</span><span>动作摘要</span><span>执行反馈</span><span>耗时</span>';
      const pagination=root.querySelector('.round-pagination'),paging=document.createElement('span');
      paging.className='round-pagination-actions';paging.setAttribute('role','group');paging.setAttribute('aria-label','轮次翻页');
      paging.append(...pagination.querySelectorAll('button'));pagination.append(paging,count);heading.replaceWith(columns);
      root.querySelector('.round-list').after(root.querySelector('.session-call-section'));
      // Reuse every record/paging node; only the workbench gets a two-column shell.
      const records=document.createElement('div'),body=document.createElement('div');
      records.className='round-timeline-records';body.className='round-timeline-body';
      records.append(...root.children);body.append(records);root.append(body);
    }
    const buttons=root.querySelectorAll('button');
    buttons[0].onclick=()=>{if(view.busy)return;view.pendingSpan=null;view.offset=Math.max(0,view.offset-20);view.last=0;renderRoundTimeline(root,view.controller);};
    buttons[1].onclick=()=>{if(view.busy)return;view.pendingSpan=null;view.offset+=20;view.last=0;renderRoundTimeline(root,view.controller);};
  }
  view.controller=controller;
  if(!view.id||view.busy||view.locating||root.closest('[hidden]'))return;
  if(Date.now()-view.last<1500&&view.status===controller.status)return;
  if(view.last&&view.status===controller.status&&!controller.active)return;
  view.busy=true;view.last=Date.now();view.status=controller.status;
  for(const button of root.querySelectorAll('.round-pagination button'))button.disabled=true;
  fetch(`/api/runs/${encodeURIComponent(view.id)}/rounds?limit=20&offset=${view.offset}`).then(async response=>{const data=await response.json();if(!response.ok)throw new Error(data.detail||'轮次记录读取失败');return data;}).then(data=>{
    if(views.get(root)!==view)return;
    let trace=root.querySelector('.run-execution-inspector');
    if(!trace){
      trace=document.createElement(compact?'details':'div');trace.className='run-execution-inspector';
      if(compact){const title=document.createElement('summary');title.textContent='调用与工具时间轴';const body=document.createElement('div');body.className='run-execution-trace-body';trace.append(title,body);trace.open=true;}
      if(compact)root.querySelector('.round-timeline-body').append(trace);else root.prepend(trace);
    }
    view.roundNumbers=data.round_numbers;
    renderExecutionTrace(compact?trace.querySelector('.run-execution-trace-body'):trace,data,{compact,onActivate:span=>{view.selectedSpan=span;view.pendingSpan=span;locateTraceTarget(root,view);}});
    if(compact){
      // Keep the original time plot ahead of the optional full Router accounting.
      const body=trace.querySelector('.run-execution-trace-body'),router=body.querySelector('.router-trace-summary');
      if(body.lastElementChild!==router)body.append(router);
    }
    if(compact){
      // Only a saved successful observation from THIS run/interaction is proof.
      // A phase-start, cancelled inference or stale evaluator is not evidence.
      const current=data.rounds?.find(row=>row.round===view.controller.round);
      const observed=current?.events?.some(event=>{
        const observation=event.data?.observation,cameras=observation?.cameras;
        return event.event==='observation'&&!observation?.error&&Number.isFinite(observation?.time)&&Array.isArray(cameras)&&
          (cameras.length>0&&cameras.every(camera=>typeof camera.image_ref==='string'&&camera.image_ref)||observation?.backend?.action_mode==='text'&&cameras.length===0);
      });
      if(current){if(observed)root.dataset.observedKey=JSON.stringify([view.id,current.round]);else delete root.dataset.observedKey;}
    }
    const sessionRows=[...(data.preparation_calls||[]),...(data.session_calls||[])],sessionSection=root.querySelector('.session-call-section');
    if(sessionSection){
      sessionSection.hidden=!sessionRows.length;
      const sessionList=root.querySelector('.session-call-list'),prior=new Map([...sessionList.querySelectorAll('details')].map(node=>[node.dataset.call,node]));
      const cards=[...sessionRows].reverse().map(call=>{
        const id=String(call.call_id),old=prior.get(id),key=JSON.stringify([call,view.controller.active===false]);if(old?._contentKey===key)return old;
        const card=document.createElement('details');card.className='round-record round-complete';card.dataset.call=id;card.open=old?.open??false;card.innerHTML=sessionCallMarkup(call,{ended:view.controller.active===false,download:`/api/runs/${encodeURIComponent(view.id)}/download`});card._contentKey=key;
        if(old){restoreDisclosures(old,card);const previous=[...old.querySelectorAll('pre')];card.querySelectorAll('pre').forEach((node,index)=>{if(previous[index]){node.scrollTop=previous[index].scrollTop;node.scrollLeft=previous[index].scrollLeft;}});}
        return card;
      });
      reconcileRecords(sessionList,cards);root.querySelector('.session-call-count').textContent=`共 ${sessionRows.length} 条`;
    }
    const list=root.querySelector('.round-list');const opened=new Set([...list.querySelectorAll('details[open][data-round]')].map(el=>el.dataset.round));
    const wasEmpty=!list.children.length;const nodes=[];
    for(const [index,row] of data.rounds.entries()){
      const waitingAction=view.controller.active===true&&view.controller.status==='thinking'&&row.round===view.controller.round;
      const old=list.querySelector(`[data-round="${row.round}"]`);const key=JSON.stringify([row,view.controller.active===false,view.controller.harness_mode,view.controller.round,waitingAction]);
      if(old?._contentKey===key){nodes.push(old);continue;}
      const node=document.createElement('details');node.className='round-record round-complete';node.dataset.round=String(row.round);if(compact)node.dataset.current=String(view.controller.active===true&&row.round===view.controller.round);node.open=opened.has(String(row.round))||(!compact&&wasEmpty&&index===0);node.innerHTML=roundMarkup(row,view.id,{ended:view.controller.active===false,toolInteractions:view.controller.harness_mode==='autonomous',compact,waitingAction});node._contentKey=key;
      if(old){const previousText=[...old.querySelectorAll('pre')];node.querySelectorAll('pre').forEach((el,i)=>{const prev=previousText[i];if(prev&&el.textContent.startsWith(prev.textContent)){el.scrollTop=prev.scrollTop;el.scrollLeft=prev.scrollLeft;}});restoreDisclosures(old,node);}
      nodes.push(node);
    }
    reconcileRecords(list,nodes);
    if(view.selectedSpan){const span=view.selectedSpan;const selected=span.call_id?[...root.querySelectorAll('.round-call[data-call-id]')].find(node=>node.dataset.callId===span.call_id):[...list.children].find(node=>Number(node.dataset.round)===span.round);if(selected)selected.dataset.traceTarget='true';}
    const unit=compact&&view.controller.harness_mode==='autonomous'?'次工具交互':'轮';
    if(compact)root.querySelector('.round-columns>span').textContent=unit==='轮'?'轮次':'工具交互';
    root.querySelector('.round-list-count').textContent=data.total?`共 ${data.total} ${unit} / ${view.offset+1}–${Math.min(view.offset+20,data.total)}`:`共 0 ${unit}`;
    view.total=data.total;view.totalConfirmed=Number.isInteger(data.total)&&data.total>=0;
    root.querySelector('.round-list-error').textContent=data.issues?.join('；')||(!data.total?(sessionRows.length?(compact?'尚无工具交互；查看模型调用记录。':'尚无工具交互；模型调用记录见上方。'):view.controller.active===false?'本次实验已结束，未记录轮次。':'等待第一轮观察。'):'');
  }).catch(error=>{if(views.get(root)===view){root.querySelector('.round-list-error').textContent=error.message;view.last=0;view.status=null;view.totalConfirmed=false;view.pendingSpan=null;}}).finally(()=>{
    view.busy=false;if(views.get(root)!==view)return;
    const buttons=root.querySelectorAll('.round-pagination button');buttons[0].disabled=view.offset===0;buttons[1].disabled=view.offset+20>=(view.total??0);
    if(compact)root.querySelector('.round-pagination-actions').hidden=view.totalConfirmed===true&&buttons[0].disabled&&buttons[1].disabled;
    if(view.pendingSpan)locateTraceTarget(root,view);
  });
}
