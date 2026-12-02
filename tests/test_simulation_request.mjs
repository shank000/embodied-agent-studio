import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const initial={session_id:'old',generation:4,ready:true,model:'arx_x5',scene_id:'push_T',seed:0,backend:{engine_id:'robodojo'}};
const state=extra=>({...initial,...extra});
function setup(responses,{tick=2000}={}){
  const calls=[],messages=[];let time=1000000;
  const context=vm.createContext({AbortSignal,crypto:{randomUUID:()=> 'fixture-request-001'},Date:{now:()=>time,parse:Date.parse},
    setTimeout:callback=>{time+=tick;queueMicrotask(callback);},
    fetch:async(url,options={})=>{
      calls.push({url,...options});const next=responses.shift();assert.ok(next,'Unexpected request');
      if(next instanceof Error)throw next;
      if(typeof next==='function')return next(url,options);
      return {status:next.status??200,ok:(next.status??200)<400,json:async()=>{
        if(next.html)throw new SyntaxError('HTML gateway response');return structuredClone(next.body);
      }};
    },messages});
  vm.runInContext(readFileSync(new URL('../src/simulation_request.js',import.meta.url),'utf8').replace(/^import .*;\s*$/gm,'').replace(/\bexport /g,''),context);
  const invoke=(path,payload,before=initial)=>context.simulationRequest(path,payload,{before,onPending:message=>messages.push(message)});
  return {calls,messages,invoke,context,cancel:(id,options)=>context.cancelSimulationWait(id,options)};
}

test('524 HTML then successful background commit reconciles without a second POST',async()=>{
  const s=setup([{status:524,html:true},{body:state({backend_switching:true})},
    {body:state({session_id:'new',generation:1000004,backend:{engine_id:'omnigibson'}})}]);
  const result=await s.invoke('/api/simulators/select',{engine_id:'omnigibson'});
  assert.equal(result.reconciled,true);assert.equal(result.session_id,'new');
  assert.equal(s.calls.filter(c=>c.method==='POST').length,1);
  assert.deepEqual(s.calls.slice(1).map(c=>c.url),['/api/state','/api/state']);
  assert.ok(s.messages[0].includes('正在核对'));
});

test('connection loss during reset accepts only a changed matching scene generation',async()=>{
  const s=setup([new TypeError('Failed to fetch'),{body:state({generation:5,seed:1})}]);
  const result=await s.invoke('/api/command',{action:'reset',seed:1});
  assert.equal(result.reconciled,true);assert.equal(s.calls.length,2);
});

test('same-scene load that did not commit is not reported as success',async()=>{
  const s=setup([{status:524,html:true},{body:initial},{body:initial},{body:{backends:[]}}]);
  await assert.rejects(s.invoke('/api/command',{action:'reset'}),/未能确认加载结果/);
  assert.equal(s.calls.filter(c=>c.method==='POST').length,1);
});

test('a different task loaded by another client cannot confirm this command',async()=>{
  const other=state({session_id:'other',generation:6,scene_id:'stack_bowls',seed:1});
  const s=setup([{status:504,body:{}},{body:other},{body:other},{body:{backends:[]}}]);
  await assert.rejects(s.invoke('/api/command',{action:'scene',scene_id:'push_T',seed:1}),/未能确认/);
});

test('failed background candidate retains native diagnostic and never repeats its mutation',async()=>{
  const s=setup([{status:524,html:true},{body:initial},{body:initial},
    {body:{backends:[{id:'omnigibson',runtime_validation:{outcome:'failed',checked_at:new Date(1001000).toISOString(),error:'Camera prim invalid'}}]}}]);
  await assert.rejects(s.invoke('/api/simulators/select',{engine_id:'omnigibson'}),error=>{
    assert.equal(error.status,400);assert.match(error.diagnostic,/Camera prim invalid/);return true;
  });
  assert.equal(s.calls.filter(c=>c.method==='POST').length,1);
});

test('old failure evidence cannot be attributed to this request',async()=>{
  const s=setup([{status:524,html:true},{body:initial},{body:initial},
    {body:{backends:[{id:'omnigibson',runtime_validation:{outcome:'failed',checked_at:new Date(0).toISOString(),error:'old error'}}]}}]);
  await assert.rejects(s.invoke('/api/simulators/select',{engine_id:'omnigibson'}),error=>{
    assert.equal(error.unconfirmed,true);assert.doesNotMatch(error.message,/old error/);return true;
  });
});

test('a still-running initialization times out as unconfirmed, without claiming failure or retry',async()=>{
  const s=setup([{status:524,html:true},{body:state({backend_switching:true})}],{tick:660001});
  await assert.rejects(s.invoke('/api/simulators/select',{engine_id:'omnigibson'}),/服务器仍在初始化/);
  assert.equal(s.calls.length,2);
});

test('explicit native rejection and authentication failures are returned directly',async()=>{
  for(const status of [400,401,403,503]){
    const s=setup([{status,body:{detail:'original reason'}}]);
    await assert.rejects(s.invoke('/api/simulators/select',{engine_id:'omnigibson'}),/original reason/);
    assert.equal(s.calls.length,1);
  }
});

test('physical controls are never replayed or inferred successful after a lost response',async()=>{
  const s=setup([{status:524,html:true}]);
  await assert.rejects(s.invoke('/api/command',{action:'control',index:0,value:.2}),/524/);
  assert.equal(s.calls.length,1);assert.equal(s.messages.length,0);
});

test('matching native operation exposes its original failure after transport loss',async()=>{
  const s=setup([{status:504,body:{}},{body:state({load_operation:{id:'fixture-request-001',status:'failed',error:'UnStableError: original layout'}})}]);
  await assert.rejects(s.invoke('/api/command',{action:'reset'}),error=>{
    assert.equal(error.status,400);assert.equal(error.diagnostic,'UnStableError: original layout');return true;
  });
  assert.equal(s.calls.length,2);assert.equal(s.calls.filter(c=>c.method==='POST').length,1);
});

test('a matching in-progress operation waits for its terminal evidence even without a changed generation',async()=>{
  const s=setup([{status:504,body:{}},
    {body:state({load_operation:{id:'fixture-request-001',status:'running'}})},
    {body:state({load_operation:{id:'fixture-request-001',status:'succeeded'}})}]);
  const result=await s.invoke('/api/command',{action:'reset'});
  assert.equal(result.reconciled,true);assert.equal(s.calls.filter(c=>c.method==='POST').length,1);
});

const waitState=(elapsed_s=0,extra={})=>state({load_operation:null,backend_switching:false,
  resource_wait:{status:'waiting',request_id:'fixture-request-001',target:{engine_id:'omnigibson'},reason:'等待原生容量',elapsed_s,...extra}});
const terminalCancel=()=>state({resource_wait:null,load_operation:{id:'fixture-request-001',status:'failed',cancelled:true,resource_cancel_requested:true,error:'用户取消资源等待，SDK未启动。'}});

test('matching resource queue keeps old ready state pending for 1800s plus a separate initialization budget',async()=>{
  const s=setup([{status:524,html:true},...([0,600,1200].map(seconds=>({body:waitState(seconds)}))),
    {body:state({backend_switching:true,load_operation:{id:'fixture-request-001',status:'running',resource_wait_s:1800}})},
    {body:state({session_id:'new',backend:{engine_id:'omnigibson'},load_operation:{id:'fixture-request-001',status:'succeeded',resource_wait_s:1800}})}],{tick:600000});
  const result=await s.invoke('/api/simulators/select',{engine_id:'omnigibson'});
  assert.equal(result.reconciled,true);assert.equal(s.calls.filter(c=>c.method==='POST').length,1);
  assert.equal(s.calls.filter(c=>c.url==='/api/state').length,5);assert.ok(s.messages.includes('等待原生容量'));
});

test('another request resource wait does not confirm or prolong this unchanged scene request',async()=>{
  const other=waitState(0,{request_id:'other-request'});
  const s=setup([{status:524,html:true},{body:other},{body:other},{body:{backends:[]}}]);
  await assert.rejects(s.invoke('/api/simulators/select',{engine_id:'omnigibson'}),/未能确认加载结果/);
  assert.equal(s.calls.filter(c=>c.method==='POST').length,1);
});

test('queue budget exhaustion stays unconfirmed rather than inventing a load failure',async()=>{
  const s=setup([{status:524,html:true},{body:waitState(1800)}]);
  await assert.rejects(s.invoke('/api/simulators/select',{engine_id:'omnigibson'}),error=>{
    assert.equal(error.unconfirmed,true);assert.match(error.message,/等待仿真资源/);return true;
  });
});

test('a cancelled queued selection retains cancellation cause and is not a native failure',async()=>{
  const s=setup([{status:524,html:true},{body:waitState()},{body:terminalCancel()}]);
  await assert.rejects(s.invoke('/api/simulators/select',{engine_id:'omnigibson'}),error=>{
    assert.equal(error.cancelled,true);assert.equal(error.status,409);assert.match(error.diagnostic,/SDK未启动/);return true;
  });
});

test('cancel is single-flight and accepted is not complete until matching failed-cancelled terminal evidence',async()=>{
  const snapshots=[];
  const s=setup([{body:{request_id:'fixture-request-001',cancel_requested:true}},
    {body:waitState(2,{cancel_requested:true})},{body:terminalCancel()}]);
  const first=s.cancel('fixture-request-001',{onState:current=>snapshots.push(current)});
  const second=s.cancel('fixture-request-001');assert.equal(first,second);
  const result=await first;assert.equal(result.cancelled,true);assert.equal(snapshots.length,2);
  assert.equal(s.calls.filter(c=>c.method==='POST').length,1);
  assert.deepEqual(JSON.parse(s.calls[0].body),{request_id:'fixture-request-001'});
  assert.ok(s.calls.slice(1).every(c=>c.url==='/api/state'&&!c.method));
  await s.cancel('fixture-request-001');assert.equal(s.calls.length,3,'same request cannot send a second cancel');
});

test('lost cancel response only reads state, and original native errors are not converted to cancellation',async()=>{
  const s=setup([new TypeError('lost cancel response'),{body:waitState()},
    {body:state({load_operation:{id:'fixture-request-001',status:'failed',error:'Native original error'}})}]);
  await assert.rejects(s.cancel('fixture-request-001'),error=>{
    assert.equal(error.cancelled,false);assert.equal(error.diagnostic,'Native original error');return true;
  });
  assert.equal(s.calls.filter(c=>c.method==='POST').length,1);
});

test('launch-winning 409 remains loading rather than cancellation success',async()=>{
  const s=setup([{status:409,body:{detail:'已经进入加载'}},
    {body:state({backend_switching:true,load_operation:{id:'fixture-request-001',status:'running'}})}]);
  const result=await s.cancel('fixture-request-001');
  assert.equal(result.cancelled,false);assert.equal(result.launch_won,true);assert.equal(result.operation.status,'running');
  assert.equal(s.calls.filter(c=>c.method==='POST').length,1);
});

test('cancel authentication failures are explicit and never retried',async()=>{
  for(const status of [401,403]){
    const s=setup([{status,body:{detail:'original auth failure'}}]);
    await assert.rejects(s.cancel('fixture-request-001'),error=>error.status===status&&error.message==='original auth failure');
    assert.equal(s.calls.length,1);
  }
});

test('explicit cancellation metadata from the original mutation retains its real cause',async()=>{
  const s=setup([{status:400,body:{detail:{message:'用户已取消等待',request_id:'fixture-request-001',cancelled:true}}}]);
  await assert.rejects(s.invoke('/api/simulators/select',{engine_id:'omnigibson'}),error=>error.cancelled===true&&error.message==='用户已取消等待'&&/用户已取消等待/.test(error.diagnostic));
  assert.equal(s.calls.length,1);
});

test('unmatched or missing cancellation ID is not accepted as this selection cancellation',async()=>{
  for(const request_id of ['other-request',undefined]){
    const s=setup([{status:400,body:{detail:{message:'another request cancellation',request_id,cancelled:true}}}]);
    await assert.rejects(s.invoke('/api/simulators/select',{engine_id:'omnigibson'}),error=>error.cancelled===false&&error.status===400);
    assert.equal(s.calls.length,1);
  }
});

test('original POST failure after a concurrent cancel is classified by terminal state, not as SDK failure',async()=>{
  let finishLoad;
  const s=setup([()=>new Promise(resolve=>finishLoad=resolve),
    {body:{request_id:'fixture-request-001',cancel_requested:true}},{body:terminalCancel()},{body:terminalCancel()}]);
  const load=s.invoke('/api/simulators/select',{engine_id:'omnigibson'});
  const cancelled=await s.cancel('fixture-request-001');assert.equal(cancelled.cancelled,true);
  finishLoad({status:400,ok:false,json:async()=>({detail:'用户取消资源等待'})});
  await assert.rejects(load,error=>{
    assert.equal(error.cancelled,true);assert.match(error.diagnostic,/SDK未启动/);return true;
  });
  assert.equal(s.calls.filter(c=>c.method==='POST').length,2,'one load and one cancel, neither repeated');
  assert.equal(s.calls[3].url,'/api/state');
});

test('unavailable reads after an uncertain cancel preserve uncertainty with only one POST',async()=>{
  const s=setup([new TypeError('transport lost'),...Array.from({length:3},()=>new TypeError('state timeout'))]);
  await assert.rejects(s.cancel('fixture-request-001'),error=>error.unconfirmed===true&&/state timeout/.test(error.diagnostic));
  await assert.rejects(s.cancel('fixture-request-001'),/取消结果尚未确认/);
  assert.equal(s.calls.length,4);assert.equal(s.calls.filter(c=>c.method==='POST').length,1);
});
