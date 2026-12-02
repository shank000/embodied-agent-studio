import test from 'node:test';
import assert from 'node:assert/strict';
import {createStatePoller} from '../src/connection_state.js';
import {stateResponseTiming,stateErrorMessage,validStateRequestId} from '../src/state_diagnostics.js';
const id='a'.repeat(32);
const response=(headers={})=>({ok:true,status:200,headers:{get:k=>headers[k]},json:async()=>({ready:true})});
test('diagnostics correlate a request without user data and do not alter state',async()=>{
  let options;const rows=[],states=[];
  const p=createStatePoller({makeRequestId:()=>id,read:async o=>{options=o;return response({
    'x-tieract-request-id':id,'x-tieract-backend-ms':'1.25','x-tieract-gateway-ms':'3.5'});},
    onDiagnostic:d=>rows.push(d),onState:s=>states.push(s)});
  await p.poll();
  assert.equal(options.headers['X-TierAct-Request-Id'],id);
  assert.equal(rows[0].responseRequestId,id);
  assert.equal(rows[0].backendHeadersMs,1.25);
  assert.equal(rows[0].gatewayHeadersMs,3.5);
  assert.equal(rows[0].outcome,'complete');
  assert.equal(rows[0].requestPhase,'body');
  assert.deepEqual(states,[{ready:true}]);
  assert.deepEqual(Object.keys(rows[0]).sort(),['requestId','responseRequestId','outcome','requestPhase','httpStatus','elapsedMs','failureKind','backendHeadersMs','gatewayHeadersMs'].sort());
});
test('header and body timeouts are distinguished, friendly and nonfatal',async()=>{
  for(const phase of ['headers','body']){
    const rows=[],unavailable=[];
    const timeout=()=>{throw new DOMException('signal timed out','TimeoutError');};
    const p=createStatePoller({makeRequestId:()=>id,
      read:async()=>phase==='headers'?timeout():{...response(),json:async()=>timeout()},
      onDiagnostic:d=>rows.push(d),onUnavailable:d=>unavailable.push(d)});
    await p.poll();
    assert.equal(rows[0].requestPhase,phase);assert.equal(rows[0].failureKind,'timeout');
    assert.match(unavailable[0].error,/10 秒/);assert.doesNotMatch(unavailable[0].error,/signal/);
    assert.match(unavailable[0].error,/不会重发操作/);
    assert.equal(unavailable[0].phase,'timeout');
    assert.equal(p.status().phase,'timeout');
    assert.equal(p.status().pending,false);
  }
});
test('telemetry callbacks cannot break a successful request',async()=>{
  let calls=0;
  const p=createStatePoller({read:async()=>response(),onState:()=>calls++,
    onDiagnostic:()=>{throw Error('broken diagnostic observer');}});
  await p.poll();assert.equal(calls,1);assert.equal(p.status().phase,'confirmed');
});
test('diagnostic headers and IDs are strictly bounded',()=>{
  assert.equal(validStateRequestId('private-secret'),'');
  const result=stateResponseTiming(response({'x-tieract-request-id':'secret','x-tieract-backend-ms':'Infinity','x-tieract-gateway-ms':'private-detail'}));
  assert.deepEqual(result,{responseRequestId:'',backendHeadersMs:null,gatewayHeadersMs:null});
  assert.equal(stateErrorMessage(new Error('signal timed out')),'状态读取超过 10 秒，正在自动重新确认；不会重发操作。');
  assert.equal(stateErrorMessage(new Error('fixture permission 401')),'fixture permission 401');
});

test('unavailable request ID generator does not prevent state reads',async()=>{let calls=0;const p=createStatePoller({makeRequestId:()=>{throw Error('crypto unavailable');},read:async()=>{calls++;return response();}});await p.poll();assert.equal(calls,1);assert.equal(p.status().phase,'confirmed');});
