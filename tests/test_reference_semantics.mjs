import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import postcss from 'postcss';
import {dom} from './dom_fixture.mjs';
import {roundMarkup,renderRoundTimeline} from '../src/rounds.js';

test('decision rounds and autonomous tool interactions retain different units and actual feedback',()=>{
  const row={round:3,status:'model_done',elapsed_s:null,events:[{event:'action',data:{explanation:'抓取 <原始> · 指令'}}]};
  const before=JSON.stringify(row);
  const action=roundMarkup(row,'run',{compact:true}),tool=roundMarkup(row,'run',{toolInteractions:true,compact:true});
  assert.match(action,/第 3 轮/);assert.match(tool,/第 3 次工具交互/);
  assert.match(tool,/模型自报完成（非验收）/);assert.match(tool,/交互 未记录/);
  assert.match(tool,/抓取 &lt;原始&gt; · 指令/);
  assert.doesNotMatch(action,/评价器确认成功/);
  assert.match(roundMarkup({...row,status:'round_complete'},'run',{compact:true}),/本轮结束/);
  assert.match(roundMarkup({...row,status:'verified',after:{evaluation_valid:true,success:true,evaluation:{success:true}}},'run',{compact:true}),/评价器确认成功/);
  assert.match(roundMarkup({...row,after:{evaluation_valid:true,success:true,evaluation:{success:true}}},'run',{compact:true}),/评价器确认成功/);
  assert.match(roundMarkup({...row,after:{evaluation_valid:true,success:false,evaluation:{success:false}}},'run',{compact:true}),/模型自报完成（非验收） \/ 环境尚未通过/);
  assert.equal(JSON.stringify(row),before);
});

function compactRecord(row,options={}) {
  const {document}=dom(),root=document.querySelector('main');
  root.innerHTML=roundMarkup(row,'fixture',{compact:true,...options});
  return root;
}

test('disconnected snapshots never promote stale nested success into a trusted verdict',()=>{
  const error='worker disconnected\nTraceback: native process exited';
  const row={round:7,status:'error',error,after:{evaluation_valid:false,success:null,evaluation:{success:true,task_id:'prior-task'}},events:[]};
  const before=JSON.stringify(row),root=compactRecord(row),feedback=root.querySelector('.round-feedback');
  assert.match(feedback.textContent,/失败/);assert.match(feedback.title,/worker disconnected/);assert.doesNotMatch(feedback.textContent,/worker disconnected/);assert.match(feedback.textContent,/评价未知/);
  assert.doesNotMatch(feedback.textContent,/评价器确认成功|环境尚未通过/);
  const evidence=[...root.querySelectorAll('.round-event')].find(section=>section.firstElementChild.textContent==='原生任务评价与奖励证据');
  const facts=[...evidence.querySelectorAll('dt')].map(label=>[label.textContent,label.nextElementSibling.textContent]);
  assert.ok(facts.some(([key,value])=>key==='评价有效'&&value==='否'));
  assert.deepEqual(facts.filter(([key])=>key==='任务成功').map(([,value])=>value),['未记录','是']);
  assert.ok(facts.some(([key,value])=>key==='任务'&&value==='prior-task'),'stale evaluator evidence remains available separately');
  assert.equal(root.querySelector('.config-error').textContent,'worker disconnected');
  assert.equal(root.querySelector('.round-error .ev-prose').textContent,error);
  assert.equal(JSON.stringify(row),before);
});

test('compact verdict requires explicit validity and normalized boolean success, including legacy and inconsistent records',()=>{
  for(const after of [undefined,{}, {evaluation:{success:true}}, {success:true,evaluation:{success:true}},
    {evaluation_valid:false,success:true,evaluation:{success:true}}, {evaluation_valid:'true',success:true},
    {evaluation_valid:true,success:null,evaluation:{success:true}}, {evaluation_valid:true,evaluation:{success:false}},
    {evaluation_valid:true,success:'true'}, {evaluation_valid:true,success:0}]) {
    const feedback=compactRecord({round:1,status:'complete',after}).querySelector('.round-feedback').textContent;
    assert.match(feedback,/评价未知/);assert.doesNotMatch(feedback,/评价器确认成功|环境尚未通过/);
  }
  const unconfirmed=compactRecord({round:1,status:'verified',after:{evaluation_valid:false,success:null,evaluation:{success:true}}}).querySelector('.round-feedback').textContent;
  assert.match(unconfirmed,/评价未知/);assert.doesNotMatch(unconfirmed,/评价器确认成功/);
  for(const [success,nested,label,absent] of [[true,false,'评价器确认成功','环境尚未通过'],[false,true,'环境尚未通过','评价器确认成功']]) {
    const feedback=compactRecord({round:2,status:'complete',after:{evaluation_valid:true,success,evaluation:{success:nested}}}).querySelector('.round-feedback').textContent;
    assert.ok(feedback.includes(label));assert.ok(!feedback.includes(absent),'normalized after.success owns the verdict, not nested evaluation.success');
  }
});

test('same-round recovery summarizes the most recent actual action and retains the failed first action',()=>{
  const row={round:4,status:'complete',events:[
    {event:'action',data:{explanation:'动作 A <first>'}},
    {event:'execution_error',data:{error:'A failed'}},
    {event:'recovery_retry',data:{attempt:1}},
    {event:'agent_action',data:{action:{explanation:'动作 B <recovered>'}}},
    {event:'execution',data:{result:'B completed'}}]};
  const before=JSON.stringify(row),root=compactRecord(row);
  assert.equal(root.querySelector('.round-action').textContent,'动作 B <recovered>');
  assert.equal(root.querySelector('.round-action').title,'动作 B <recovered>');
  assert.match(root.textContent,/动作 A <first>/);assert.match(root.textContent,/A failed/);assert.match(root.textContent,/B completed/);
  assert.equal(JSON.stringify(row),before);
});

test('genuine autonomous tool-call rows summarize their latest name without inventing action or request counts',()=>{
  for(const name of ['observe','update_plan','verify','finish']){
    // RobotToolSession.call writes this name/arguments record before dispatch.
    const row={round:9,status:'complete',events:[{event:'tool_call',data:{round:9,name,arguments:{task:'原始任务'}}}]};
    const before=JSON.stringify(row),root=compactRecord(row,{toolInteractions:true});
    assert.equal(root.querySelector('.round-action').textContent,name);
    assert.equal(root.querySelector('.round-summary strong').textContent,'第 9 次工具交互');
    assert.match(root.textContent,/原始任务/);assert.equal(JSON.stringify(row),before);
  }
  const row={round:10,status:'complete',events:[{event:'tool_call',data:{name:'observe',arguments:{}}},{event:'tool_call',data:{name:'update_plan',arguments:{steps:['next']}}}]};
  assert.equal(compactRecord(row,{toolInteractions:true}).querySelector('.round-action').textContent,'update_plan');
  assert.equal(compactRecord({round:1,events:[]},{toolInteractions:true}).querySelector('.round-action').textContent,'未记录');
});

test('compact error stays brief and the full error is available on demand; interaction units cannot be ellipsized',()=>{
  const error='signal timed out <native>\n'+Array.from({length:40},(_,i)=>`frame ${i}: 原始错误`).join('\n');
  const root=compactRecord({round:12345,status:'error',error,after:{evaluation_valid:false,success:null}},{toolInteractions:true});
  const feedback=root.querySelector('.round-feedback');
  assert.match(feedback.title,/signal timed out <native>/);
  assert.doesNotMatch(feedback.title,/frame 0/);
  assert.equal(root.querySelector('.config-error').textContent,'signal timed out <native>');
  const fullError=root.querySelector('.round-error');
  assert.equal(fullError.hasAttribute('open'),false);
  assert.equal(fullError.querySelector('.ev-prose').textContent,error);
  assert.equal(fullError.querySelector('native'),null,'stored error content is escaped');
  const css=postcss.parse(readFileSync(new URL('../src/workbench_reference.css',import.meta.url),'utf8'));
  const rules=selector=>{const out={};css.walkRules(selector,r=>{if(r.parent.type==='root')for(const d of r.nodes)if(d.type==='decl')out[d.prop]=d.value;});return out;};
  const scope='body.studio-ui[data-studio-page=workspace]';
  const clamp=rules(scope+' .round-summary .round-feedback');
  assert.equal(clamp.display,'-webkit-box');assert.equal(clamp['-webkit-line-clamp'],'2');assert.equal(clamp['-webkit-box-orient'],'vertical');
  assert.equal(clamp['line-height'],'20px');assert.equal(clamp['max-height'],'40px');assert.equal(clamp.overflow,'hidden');
  const unit=rules(scope+' .round-summary>strong');assert.equal(unit['white-space'],'normal');assert.equal(unit.overflow,'visible');
  assert.match(rules(scope+' .round-record>summary.round-summary')['grid-template-columns'],/^100px /);
  assert.equal(root.querySelector('.round-summary strong').textContent,'第 12,345 次工具交互');
});

test('compact rows retain full evidence, disclosure state and independent session usage without fake request counts',async()=>{
  const {document}=dom(),root=document.querySelector('main');root.id='agent-history';const old=globalThis.fetch;
  const rows=[{round:4,status:'running',events:[{event:'observation',data:{raw:'原始观察'}},{event:'execution_error',data:{error:'真实失败'}}]},
    {round:3,status:'complete',events:[],calls:[]}];
  globalThis.fetch=async()=>({ok:true,json:async()=>({total:4,rounds:rows,session_calls:[{call_id:'cli',usage_scope:'harness_session',status:'running',current_session_s:99,inference_s:null}]})});
  try {
    renderRoundTimeline(root,{run_id:'test',active:true,status:'executing',round:4,harness_mode:'autonomous'});
    await new Promise(resolve=>setImmediate(resolve));
    assert.match(root.querySelector('.round-list-count').textContent,/共 4 次工具交互/);
    const card=root.querySelector('[data-round="4"]');assert.equal(card.dataset.current,'true');assert.equal(card.open,false);
    assert.equal(root.querySelector('[data-round="3"]').dataset.current,'false');
    assert.match(card.textContent,/原始观察/);assert.match(card.textContent,/真实失败/);
    assert.match(root.querySelector('.session-call-list').textContent,/Harness 会话汇总/);
    assert.doesNotMatch(root.querySelector('.session-call-list').textContent,/等待 99|0.00 s/);
    const trace=root.querySelector('.run-execution-inspector');assert.equal(trace.tagName,'DETAILS');assert.ok(trace.querySelector('summary'));assert.equal(trace.hasAttribute('open'),false);
    // linkedom does not reflect the HTMLDetailsElement.open property into its attribute.
    card.setAttribute('open','');card.open=true;renderRoundTimeline(root,{run_id:'test',active:false,status:'error',round:4,harness_mode:'autonomous'});
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(root.querySelector('[data-round="4"]').open,true);assert.equal(root.querySelector('[data-round="4"]').dataset.current,'false');
    assert.equal(rows[0].status,'running','presentation must not rewrite archived records');
  } finally {globalThis.fetch=old;}
});

test('normal polls retain manual tab and stage labels while their tooltips retain native action distinctions',()=>{
  const source=readFileSync(new URL('../src/main.js',import.meta.url),'utf8');
  assert.match(source,/\$\('#joints-tab'\)\.textContent='手动'/);
  assert.doesNotMatch(source,/\[data-stage=.*?\.textContent=/);
  assert.match(source,/\[data-stage="executing"\]'\)\.title=discrete\|\|state\.backend\?\.action_mode==='native'\?'原生控制':'IK 执行'/);
  assert.match(source,/el\.classList\.toggle\('active',el\.dataset\.stage===agent\.status\)/);
  assert.match(source,/autonomous\?'次工具交互':'轮'/);
  assert.match(source,/model_done:'模型自报完成（非验收）'/);
  assert.match(source,/verified:'评价器确认成功'/);
});


test('shared results keep their original summary, initially open row and full trace; only workbench is compact',async()=>{
 const row={round:2,status:'complete',elapsed_s:2,events:[{event:'execution',data:{raw:'完整物理反馈'}}],calls:[{public_text:'完整公开输出',model:'existing'}]};
 const regular=roundMarkup(row,'existing'),compact=roundMarkup(row,'existing',{compact:true});
 assert.match(regular,/<summary><strong>第 2 轮 \/ 本轮结束/);assert.doesNotMatch(regular,/round-summary/);
 assert.equal(regular.slice(regular.indexOf('</summary>')+10),compact.slice(compact.indexOf('</summary>')+10),'expanded evidence is identical');
 const {document}=dom(),root=document.querySelector('main');root.id='result-round-timeline';const old=globalThis.fetch;
 globalThis.fetch=async()=>({ok:true,json:async()=>({total:1,rounds:[row]})});
 try{
  renderRoundTimeline(root,{run_id:'existing',status:'complete',active:false});await new Promise(resolve=>setImmediate(resolve));
  assert.equal(root.querySelector('.run-execution-inspector').tagName,'DIV');
  assert.equal(root.querySelector('[data-round="2"]').open,true);assert.equal(root.querySelector('.round-summary'),null);
  assert.match(root.textContent,/完整物理反馈/);assert.match(root.textContent,/完整公开输出/);
 }finally{globalThis.fetch=old;}
});

test('compact stopped feedback separates controller state from evaluator and keeps technical cancellation in full evidence',()=>{
 const row={round:1,status:'cancelled',error:'CancelledError: explicit stop\n原始堆栈',after:{evaluation_valid:true,success:false,evaluation:{success:false}}};
 const before=JSON.stringify(row),root=compactRecord(row),feedback=root.querySelector('.round-feedback');
 assert.equal(feedback.firstChild.textContent,'已停止');assert.equal(feedback.querySelector('.round-verdict').textContent,'环境尚未通过');
 assert.doesNotMatch(feedback.textContent,/CancelledError/);assert.match(feedback.title,/CancelledError/);
 assert.equal(root.querySelector('.config-error').textContent,'CancelledError: explicit stop');
 assert.equal(root.querySelector('.round-error .ev-prose').textContent,row.error);
 assert.equal(JSON.stringify(row),before);
});

test('waiting action is limited to explicitly current thinking and never substitutes a real tool or archived missing action',()=>{
 const row={round:2,status:'running',events:[]};
 assert.equal(compactRecord(row,{waitingAction:true}).querySelector('.round-action').textContent,'等待动作');
 for(const options of [{waitingAction:false},{waitingAction:true,ended:true}])assert.equal(compactRecord(row,options).querySelector('.round-action').textContent,'未记录');
 assert.equal(compactRecord({...row,status:'cancelled'},{waitingAction:true}).querySelector('.round-action').textContent,'未记录');
 assert.equal(compactRecord({...row,events:[{event:'tool_call',data:{name:'observe'}}]},{waitingAction:true,toolInteractions:true}).querySelector('.round-action').textContent,'observe');
});

test('workbench defaults to one visible real trace; explicit collapse, filter and selected event survive refresh',async()=>{
 const {document,window}=dom(),root=document.querySelector('main');root.id='agent-history';const original=globalThis.fetch;
 const response={total:1,rounds:[{round:2,status:'running',events:[]}],execution_trace:{spans:[],duration_s:3,phase_timing_available:true}};
 const controller={run_id:'trace-r9',active:true,status:'observing',round:2};let requests=0;
 globalThis.fetch=async()=>{requests++;return {ok:true,json:async()=>response};};
 const refresh=async status=>{renderRoundTimeline(root,{...controller,status});await new Promise(resolve=>setImmediate(resolve));};
 try{
  await refresh('observing');const trace=root.querySelector('.run-execution-inspector');assert.equal(trace.open,true);assert.equal(root.querySelectorAll('.trace-block').length,0);
  response.execution_trace.spans.push({id:'actual-call',label:'real model request',lane:'model',round:2,status:'complete',start_s:0,end_s:2,duration_s:2});
  await refresh('thinking');assert.equal(trace.open,true);assert.equal(root.querySelectorAll('.trace-block').length,1);
  assert.ok(trace.previousElementSibling===root.querySelector('.round-timeline-records'),'original trace is next to the records, not duplicated');
  assert.equal(root.querySelector('.round-action').textContent,'等待动作');
  const select=trace.querySelector('.trace-round');select.value='2';select.onchange();trace.querySelector('.trace-block').click();assert.equal(trace.querySelector('.run-execution-trace-body').dataset.selected,'actual-call');
  trace.querySelector('summary').dispatchEvent(new window.Event('click'));trace.open=false; // Native details default toggling, absent in LinkeDOM.
  await refresh('executing');assert.equal(trace.open,false);assert.equal(select.value,'2');assert.equal(root.querySelector('.round-action').textContent,'未记录');assert.match(trace.querySelector('.trace-detail').textContent,/real model request/);
  response.execution_trace.spans.push({id:'real-tool',label:'observe',lane:'tool',round:2,status:'complete',start_s:2,end_s:3,duration_s:1});
  await refresh('verifying');assert.equal(trace.open,false);assert.equal(root.querySelectorAll('.trace-block').length,2);
  trace.querySelector('summary').dispatchEvent(new window.Event('click'));trace.open=true;await refresh('thinking');assert.equal(trace.open,true);assert.equal(requests,5);
 }finally{globalThis.fetch=original;}
});

test('r14 original timeline nodes retain pagination, full evidence and user expansion in the new workbench shell',async()=>{
 const {document}=dom(),root=document.querySelector('main');root.id='agent-history';const original=globalThis.fetch,urls=[];
 // LinkeDOM omits native HTMLDetailsElement.open reflection; match that DOM contract.
 const reflect=()=>root.querySelectorAll('details').forEach(el=>{
  const initial=el.open===true||el.hasAttribute('open');
  Object.defineProperty(el,'open',{configurable:true,get(){return this.hasAttribute('open');},set(v){this.toggleAttribute('open',!!v);}});el.open=initial;
 });
 const controller={run_id:'r14-real-records',active:true,status:'thinking',round:2};
 const data={total:21,rounds:[{round:2,status:'running',elapsed_s:3,events:[{event:'tool_call',data:{name:'observe',arguments:{source:'retained'}}}],after:{evaluation_valid:false,success:null,evaluation:{success:true}}}],session_calls:[{call_id:'session',model:'原始模型',status:'running',public_text:'完整会话输出'}],execution_trace:{duration_s:10,phase_timing_available:true,spans:[{id:'call',label:'real request',lane:'model',round:2,status:'running',start_s:1,end_s:5,duration_s:4}]}};
 const before=JSON.stringify(data);
 globalThis.fetch=async url=>{urls.push(url);return {ok:true,json:async()=>data};};
 const refresh=async status=>{renderRoundTimeline(root,{...controller,status});await new Promise(resolve=>setImmediate(resolve));reflect();};
 try{
  await refresh('thinking');
  const shell=root.querySelector('.round-timeline-body'),records=root.querySelector('.round-timeline-records'),trace=root.querySelector('.run-execution-inspector');
  assert.deepEqual([...shell.children],[records,trace]);assert.equal(root.querySelectorAll('.execution-trace').length,1);assert.equal(root.querySelectorAll('.round-list').length,1);
  assert.equal(trace.open,true);assert.equal(trace.querySelector('.run-execution-trace-body').firstElementChild.className,'execution-trace','actual plot precedes optional router accounting');
  const filter=trace.querySelector('.trace-round');filter.value='2';filter.onchange();trace.querySelector('[data-span=call]').click();
  assert.equal(trace.querySelector('[data-span=call]').style.left,'0%');assert.equal(trace.querySelector('[data-span=call]').style.width,'100%','actual selected time range, no fabricated positions');
  const row=root.querySelector('[data-round="2"]');row.open=true;
  assert.ok(!shell.matches(':not(:has(.round-record[open]))'),'a user-expanded round gets the full available width');
  assert.match(row.textContent,/原生任务评价与奖励证据/);assert.doesNotMatch(row.querySelector('summary').textContent,/评价器确认成功/);
  trace.open=false;await refresh('executing');
  assert.equal(root.querySelector('.round-timeline-body'),shell);assert.equal(root.querySelector('.run-execution-inspector'),trace);assert.equal(trace.open,false);assert.equal(trace.querySelector('.trace-round'),filter);assert.equal(filter.value,'2');
  assert.equal(root.querySelector('[data-round="2"]').open,true);assert.match(trace.querySelector('.trace-detail').textContent,/real request/);
  root.querySelector('[data-round="2"]').open=false;assert.ok(shell.matches(':not(:has(.round-record[open]))'));
  const session=root.querySelector('[data-call="session"]');session.open=true;assert.ok(!shell.matches(':not(:has(.round-record[open]))'));assert.match(session.textContent,/完整会话输出/);session.open=false;
  const paging=root.querySelectorAll('.round-pagination button');paging[1].click();await new Promise(resolve=>setImmediate(resolve));assert.match(urls.at(-1),/offset=20$/);assert.equal(urls.length,3,'same existing fetches, none added by composition');
  assert.equal(root.querySelectorAll('.execution-trace').length,1);assert.equal(JSON.stringify(data),before,'raw data is not mutated');
  renderRoundTimeline(root,{...controller,run_id:null});assert.equal(root.querySelector('.round-timeline-body'),null,'new empty run removes the prior evidence shell');
 }finally{globalThis.fetch=original;}
});
