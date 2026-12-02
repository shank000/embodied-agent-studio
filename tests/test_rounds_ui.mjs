import {dom} from './dom_fixture.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import {roundMarkup,sessionCallMarkup,renderRoundTimeline} from '../src/rounds.js';

test('round shows duration, all returned text, calls, recovery and native evidence safely',()=>{
  const html=roundMarkup({round:7,status:'complete',elapsed_s:4.2,phase_s:{inference:3,execution:1,observation:.2},
    calls:[{model:'routed-model',inference_s:3,status:'error',public_text:'<script>bad</script>',reasoning:{availability:'returned',source:'provider_public_summary',text:'returned summary'},input_tokens:4,output_tokens:2,error:'timeout'}],
    events:[{event:'recovery_retry',data:{attempt:1}},{event:'execution',data:{result:'feedback'}},{event:'completion_verification',data:{accepted:false}}],reward:0},'run');
  assert.match(html,/第 7 轮/);assert.match(html,/4.20 s/);assert.match(html,/执行与核验 1.00 s/);
  assert.match(html,/returned summary/);assert.match(html,/恢复后重试/);assert.match(html,/完成核验/);
  assert.match(html,/&lt;script&gt;/);assert.doesNotMatch(html,/<script>/);
  assert.match(html,/输入 4 \/ 输出 2/);
});

test('failed round without action and legacy missing metrics are still readable',()=>{
  const html=roundMarkup({round:1,status:'error',elapsed_s:null,error:'失败 <retry>',events:[]},'run');
  assert.match(html,/整轮 未记录/);assert.match(html,/失败 &lt;retry&gt;/);
  assert.doesNotMatch(html,/NaN|undefined/);
});

test('Claude CLI aggregate usage is visibly a CLI reference rather than a computed API bill',()=>{
  const html=roundMarkup({round:2,status:'complete',calls:[{harness:'claude_code',provider:'anthropic',model:'route-model',
    status:'complete',input_tokens:1000,output_tokens:100,reasoning_effort:'high',
    cli_num_turns:3,cli_model_usage:{'route-model':{inputTokens:1000,outputTokens:100}},cli_total_cost_usd:.0042,
    cost:{status:'unavailable',amount_usd:null,cli_reported_cost_usd:.0042},public_text:'Action'}]},'fixture');
  assert.match(html,/Claude Code 内部轮次 3/);
  assert.match(html,/用量为 CLI 汇总/);
  assert.match(html,/CLI 费用参考 USD 0\.004200/);
  assert.match(html,/实际费用以模型服务账单为准/);
  assert.match(html,/输入 1,000 \/ 输出 100/);
  assert.match(html,/推理强度 high/);
});

test('missing and invalid CLI fee references never render NaN, fake zero bills or unsafe markup',()=>{
  for(const value of [undefined,null,-1,Infinity,NaN,'<script>bad</script>']){
    const html=roundMarkup({round:1,status:'error',calls:[{harness:'claude_code',cli_total_cost_usd:value}]},'fixture');
    assert.match(html,/用量为 CLI 汇总/);
    assert.doesNotMatch(html,/CLI 费用参考 USD|NaN|Infinity|<script>|undefined/);
  }
  const zero=roundMarkup({round:1,status:'complete',calls:[{harness:'claude_code',cli_num_turns:1,cli_total_cost_usd:0}]},'fixture');
  assert.match(zero,/CLI 费用参考 USD 0\.000000/);
  for(const harness of ['workbench','dsh','codex_cli','http']){
    const html=roundMarkup({round:1,status:'complete',calls:[{harness,cli_total_cost_usd:.0042,reasoning_effort:'off'}]},'fixture');
    assert.doesNotMatch(html,/Claude Code 内部轮次|CLI 费用参考/);
    assert.match(html,/推理强度 off/);
  }
});

test('an empty run timeline shows a zero count without an inverted page range',async()=>{
  const {document}=dom(),root=document.querySelector('main');
  const originalFetch=globalThis.fetch;
  globalThis.fetch=async()=>({ok:true,json:async()=>({total:0,rounds:[]})});
  try{
    renderRoundTimeline(root,{run_id:'empty-run',status:'observing',active:true});
    await new Promise(resolve=>setImmediate(resolve));
    const count=root.querySelector('.round-list-count'),error=root.querySelector('.round-list-error'),buttons=root.querySelectorAll('.round-pagination button');
    assert.equal(count.textContent,'共 0 轮');
    assert.equal(error.textContent,'等待第一轮观察。');
    assert.equal(buttons[0].disabled,true);assert.equal(buttons[1].disabled,true);
  }finally{globalThis.fetch=originalFetch;}
});

test('preparation and session calls remain visible before any tool round',async()=>{
  const {document}=dom(),root=document.querySelector('main');
  const originalFetch=globalThis.fetch;
  globalThis.fetch=async()=>({ok:true,json:async()=>({total:0,rounds:[],preparation_calls:[
    {call_id:'first-dsh',harness_mode:'autonomous',round:0,usage_scope:'request',model:'dsh fixture',inference_s:.2,public_text:'First planning request'}],session_calls:[
    {call_id:'codex-aggregate',round:0,usage_scope:'harness_session',model:'codex fixture',inference_s:null,public_text:'Whole session summary',output_tokens:42}]})});
  try{
    renderRoundTimeline(root,{run_id:'session-only',status:'unverified',active:false});
    await new Promise(resolve=>setImmediate(resolve));
    const section=root.querySelector('.session-call-section'),sessions=root.querySelector('.session-call-list'),sessionCount=root.querySelector('.session-call-count'),error=root.querySelector('.round-list-error'),list=root.querySelector('.round-list');
    assert.equal(section.hidden,false);assert.equal(sessions.children.length,2);assert.equal(sessionCount.textContent,'共 2 条');
    assert.match(sessions.children[0].innerHTML,/Harness 会话汇总/);assert.match(sessions.children[0].innerHTML,/Whole session summary/);
    assert.match(sessions.children[1].innerHTML,/准备阶段模型请求/);assert.match(sessions.children[1].innerHTML,/First planning request/);assert.match(sessions.children[1].innerHTML,/0\.20 s/);
    assert.match(error.textContent,/尚无工具交互/);assert.equal(list.children.length,0);
  }finally{globalThis.fetch=originalFetch;}
});

test('an active aggregate never substitutes session elapsed time for model inference time',()=>{
  const html=sessionCallMarkup({usage_scope:'harness_session',status:'running',current_session_s:45,current_wait_s:45,inference_s:null});
  assert.match(html,/会话已运行 45\.00 s/);assert.match(html,/<span>未返回<\/span>/);
  assert.doesNotMatch(html,/等待 45\.00 s|0\.00 s/);
});

test('slow timeline pagination cannot advance the page label beyond the response being displayed',async()=>{
  const {document}=dom(),root=document.querySelector('main'),requests=[];
  const oldFetch=globalThis.fetch;
  globalThis.fetch=url=>new Promise(resolve=>requests.push({url,resolve}));
  const finish=async(index,round)=>{requests[index].resolve({ok:true,json:async()=>({total:100,rounds:[{round,status:'complete'}]})});await new Promise(resolve=>setImmediate(resolve));};
  try{
    renderRoundTimeline(root,{run_id:'pagination-fixture',status:'complete',active:false});await finish(0,100);
    const buttons=root.querySelectorAll('.round-pagination button'),count=root.querySelector('.round-list-count'),list=root.querySelector('.round-list');
    buttons[1].onclick();assert.equal(buttons[0].disabled,true);assert.equal(buttons[1].disabled,true);
    buttons[1].onclick();await finish(1,80);
    assert.equal(requests.length,2);assert.match(requests[1].url,/offset=20$/);
    assert.equal(count.textContent,'共 100 轮 / 21–40');assert.equal(list.children[0].dataset.round,'80');
    assert.equal(buttons[0].disabled,false);assert.equal(buttons[1].disabled,false);
    buttons[0].onclick();await finish(2,100);assert.equal(count.textContent,'共 100 轮 / 1–20');
  }finally{globalThis.fetch=oldFetch;}
});

test('terminal missing output is explicit, running calls still wait, and actual partial output is never replaced',()=>{
  const call={status:'running',model:'test',current_wait_s:12,public_text:null};
  const active=roundMarkup({round:3,status:'running',calls:[call]},'run');assert.match(active,/等待服务返回公开输出/);assert.match(active,/等待 12\.00 s/);
  for(const status of ['error','failed','cancelled','interrupted','complete']){
    const row={round:3,status,calls:[call]},before=JSON.stringify(row);const html=roundMarkup(row,'run');
    assert.match(html,/本次调用已结束，未返回公开输出/);assert.match(html,/本次调用已结束，未返回推理摘要/);assert.doesNotMatch(html,/等待服务|尚未返回|等待 12/);assert.equal(JSON.stringify(row),before);
  }
  const partial=roundMarkup({round:3,status:'error',calls:[{...call,public_text:'实际部分输出 · 不改',reasoning:{availability:'returned',source:'provider_public_summary',text:'公开摘要 <literal>'}}]},'run');
  assert.match(partial,/实际部分输出 · 不改/);assert.match(partial,/公开摘要 &lt;literal&gt;/);
});

test('a terminal controller refreshes stale running call presentation even if the archived row is unchanged',async()=>{
  const {document}=dom(),root=document.querySelector('main'),oldFetch=globalThis.fetch;
  const row={round:3,status:'running',calls:[{status:'running',public_text:null}]};
  globalThis.fetch=async()=>({ok:true,json:async()=>({total:1,rounds:[row]})});
  try{
    renderRoundTimeline(root,{run_id:'same-row',status:'executing',active:true});await new Promise(resolve=>setImmediate(resolve));
    assert.match(root.querySelector('.round-list').textContent,/等待服务/);
    renderRoundTimeline(root,{run_id:'same-row',status:'error',active:false});await new Promise(resolve=>setImmediate(resolve));
    assert.doesNotMatch(root.querySelector('.round-list').textContent,/等待服务|尚未返回/);assert.match(root.querySelector('.round-list').textContent,/未返回公开输出/);
    assert.equal(row.calls[0].status,'running');
  }finally{globalThis.fetch=oldFetch;}
});

test('compact workbench trace keeps real event/filter/details but one title and no permanent instructional block',async()=>{
  const {renderExecutionTrace,traceMarkup}=await import('../src/execution_trace.js');
  const {document}=dom('<main><div id="compact"></div><div id="full"></div></main>');
  const trace={duration_s:3,phase_timing_available:false,spans:[
    {id:'model',round:1,label:'真实请求',lane:'model',status:'cancelled',start_s:0,end_s:2,duration_s:2,error:'CancelledError: 原始原因'},
    {id:'environment',round:1,label:'observe',lane:'environment',status:'complete',start_s:2,end_s:3,duration_s:1}]};
  const data={execution_trace:trace},before=JSON.stringify(data),compact=document.querySelector('#compact'),full=document.querySelector('#full');
  renderExecutionTrace(compact,data,{compact:true});renderExecutionTrace(full,data);
  assert.equal(compact.querySelector('h4'),null);assert.equal(full.querySelector('h4').textContent,'模型—工具调用时间线');
  assert.equal(compact.querySelector('.trace-note'),null);assert.match(compact.querySelector('.trace-axis').title,/含网络与排队.*未采集环境阶段/);
  assert.equal(compact.querySelector('.trace-detail').hidden,true);assert.equal(compact.querySelector('.trace-detail').textContent,'');assert.match(full.querySelector('.trace-detail').textContent,/选择一条调用/);
  assert.deepEqual([...compact.querySelectorAll('.trace-block')].map(n=>n.getAttribute('style')),[...full.querySelectorAll('.trace-block')].map(n=>n.getAttribute('style')),'time positions are untouched');
  assert.equal(compact.querySelector('.trace-round').closest('summary'),null,'the filter must not toggle its containing disclosure');
  const select=compact.querySelector('.trace-round');select.value='1';select.onchange();compact.querySelector('[data-span="model"]').click();
  assert.equal(compact.querySelector('.trace-detail').hidden,false);assert.match(compact.querySelector('.trace-detail').textContent,/CancelledError: 原始原因/);assert.match(compact.querySelector('.trace-detail').textContent,/2.00 s/);
  renderExecutionTrace(compact,data,{compact:true});assert.equal(compact.querySelector('.trace-round'),select);assert.equal(select.value,'1');assert.match(compact.querySelector('.trace-detail').textContent,/CancelledError/);
  assert.match(traceMarkup({spans:[]},{compact:true}),/暂无可用的调用时间记录/);assert.equal(JSON.stringify(data),before);
});

test('workbench columns and first record precede session aggregates, with a direction-neutral empty-tools message',async()=>{
  const {document}=dom(),root=document.querySelector('main');root.id='agent-history';const original=globalThis.fetch;
  const response={total:1,rounds:[{round:1,status:'cancelled',error:'CancelledError',elapsed_s:77.04}],session_calls:[{call_id:'session',usage_scope:'harness_session',status:'complete',public_text:'真实完整汇总'}]};
  globalThis.fetch=async()=>({ok:true,json:async()=>response});
  try{
    renderRoundTimeline(root,{run_id:'columns',round:1,active:false,status:'stopped'});await new Promise(r=>setImmediate(r));
    assert.deepEqual([...root.querySelectorAll('.round-columns>span')].map(n=>n.textContent),['轮次','动作摘要','执行反馈','耗时']);
    const list=root.querySelector('.round-list');assert.equal(list.nextElementSibling,root.querySelector('.session-call-section'));assert.equal(list.previousElementSibling.className,'round-columns');
    assert.ok(root.querySelector('.round-pagination').contains(root.querySelector('.round-list-count')));assert.match(root.textContent,/真实完整汇总|CancelledError/);
    response.total=0;response.rounds=[];renderRoundTimeline(root,{run_id:'empty-tools',round:0,harness_mode:'autonomous',active:false,status:'stopped'});await new Promise(r=>setImmediate(r));
    assert.equal(root.querySelector('.round-columns>span').textContent,'工具交互');assert.match(root.querySelector('.round-list-error').textContent,/查看模型调用记录/);assert.doesNotMatch(root.querySelector('.round-list-error').textContent,/上方|下方/);
  }finally{globalThis.fetch=original;}
});

test('successful saved observation evidence is scoped to current run/round; cancelled calls and phase starts are never completion proof',async()=>{
  const {document}=dom(),root=document.querySelector('main');root.id='agent-history';const original=globalThis.fetch;
  let row={round:1,status:'cancelled',calls:[{status:'cancelled'}],events:[{event:'phase',data:{phase:'observation',status:'running'}}]},run=0;
  globalThis.fetch=async()=>({ok:true,json:async()=>({total:1,rounds:[row]})});
  const refresh=async(round=1)=>{const id=`stage-${++run}`;renderRoundTimeline(root,{run_id:id,round,active:false,status:'stopped'});await new Promise(r=>setImmediate(r));return id;};
  try{
    await refresh();assert.equal(root.dataset.observedKey,undefined);
    const observation={time:.202,backend:{action_mode:'native'},cameras:[{name:'front',image_ref:'steps/000001/front.jpg'}]};
    row.events=[{event:'observation',data:{round:1,observation}}];let id=await refresh();assert.equal(root.dataset.observedKey,JSON.stringify([id,1]));assert.equal(row.calls[0].status,'cancelled');
    await refresh(2);assert.equal(root.dataset.observedKey,undefined,'older round cannot mark the current phase complete');
    for(const data of [{observation:{}},{observation:{...observation,error:'native failed'}},{observation:{...observation,cameras:[{name:'front'}]}}]){
      row.events=[{event:'observation',data}];await refresh();assert.equal(root.dataset.observedKey,undefined);
    }
    row.events=[{event:'tool_call',data:{name:'observe',arguments:{}}}];await refresh();assert.equal(root.dataset.observedKey,undefined,'a requested tool is not a successful observation');
    row.events=[{event:'observation',data:{observation:{time:0,backend:{action_mode:'text'},cameras:[]}}}];id=await refresh();assert.equal(root.dataset.observedKey,JSON.stringify([id,1]));
    row.events=[];await refresh();assert.equal(root.dataset.observedKey,undefined,'new run clears old proof');
  }finally{globalThis.fetch=original;}
});

test('r12 single-page compact history hides only confirmed disabled paging; multi-page/error/unknown stay actionable',async()=>{
 const {document}=dom(),root=document.querySelector('main');root.id='agent-history';const original=globalThis.fetch;
 let failure=false,data={total:1,rounds:[{round:1,status:'stopped',events:[]}]};const urls=[];
 globalThis.fetch=async url=>{urls.push(url);if(failure)throw new Error('actual read failure');return {ok:true,json:async()=>data};};
 const settle=()=>new Promise(resolve=>setImmediate(resolve)),render=async status=>{renderRoundTimeline(root,{run_id:'real-page',round:1,active:true,status});await settle();};
 try{
  await render('observing');const group=root.querySelector('.round-pagination-actions'),buttons=[...group.querySelectorAll('button')],count=root.querySelector('.round-list-count');
  assert.equal(group.hidden,true);assert.ok(buttons.every(b=>b.disabled));assert.match(count.textContent,/共 1 轮/);assert.equal(count.hidden,false);assert.ok(group.nextElementSibling===count);
  data={...data,total:41};await render('thinking');assert.equal(group.hidden,false);assert.equal(buttons[0].disabled,true);assert.equal(buttons[1].disabled,false);
  data={...data,rounds:[{round:21,status:'stopped',events:[]}]};buttons[1].onclick();await settle();assert.match(urls.at(-1),/offset=20$/);assert.equal(urls.length,3);assert.equal(group.hidden,false);assert.ok(buttons.every(b=>!b.disabled));
  failure=true;buttons[0].onclick();await settle();assert.equal(group.hidden,false);assert.match(root.querySelector('.round-list-error').textContent,/actual read failure/);
  failure=false;data={...data,total:undefined};await render('verifying');assert.equal(group.hidden,false,'unknown count is not a confirmed single page');
  data={...data,total:1,rounds:[{round:1,status:'stopped',events:[]}]};await render('stopped');assert.equal(group.hidden,true);assert.ok(root.querySelector('.round-pagination-actions')===group);assert.ok(group.querySelectorAll('button')[0]===buttons[0]);
  const full=document.createElement('section');document.body.append(full);renderRoundTimeline(full,{run_id:'shared-result',active:false,status:'stopped'});await settle();assert.equal(full.querySelector('.round-pagination-actions'),null,'shared results keep their prior pagination structure');assert.equal(full.querySelectorAll('.round-pagination button').length,2);
 }finally{globalThis.fetch=original;}
});
