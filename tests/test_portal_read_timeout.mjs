import assert from 'node:assert/strict';
import test from 'node:test';
import fs from 'node:fs';
import vm from 'node:vm';
import {parseHTML} from 'linkedom';
function fixture(fetch){
 const {document}=parseHTML(fs.readFileSync(new URL('../web/portal/account.html',import.meta.url),'utf8'));
 const timeouts=[];
 const context=vm.createContext({document,createPresenceTab:()=>({id:'test'}),window:{location:{assign(){}}},fetch,
 AbortSignal:{timeout(ms){timeouts.push(ms);return new AbortController().signal;}},recordDisplayName:r=>r.name});
 const source=fs.readFileSync(new URL('../web/portal/portal.js',import.meta.url),'utf8').replace(/^import .*;$/gm,'');
 vm.runInContext(source.slice(0,source.indexOf('session().then')),context);
 return {document,context,timeouts};
}
test('GET timeout leaves loading state and exposes a read-only refresh',async()=>{
 let reads=0;
 const f=fixture(async()=>{reads++;throw new DOMException('timeout','TimeoutError');});
 await vm.runInContext('refresh()',f.context);
 assert.equal(reads,1);assert.deepEqual(f.timeouts,[15000]);
 assert.equal(f.document.querySelector('#workspace-status').textContent,'待确认');
 assert.match(f.document.querySelector('#page-message').textContent,/不会重复提交操作/);
 const button=f.document.querySelector('#page-message button');assert.equal(button.textContent,'重新读取');
 button.click();await new Promise(r=>setImmediate(r));assert.equal(reads,2);
});
test('POST failure is not retried or given a read timeout',async()=>{
 let calls=0;const f=fixture(async()=>{calls++;throw new Error('transport');});
 await assert.rejects(vm.runInContext("api('/api/session/name',{method:'POST',body:'{}'})",f.context),/transport/);
 assert.equal(calls,1);assert.equal(f.timeouts.length,0);
});
test('explicit startup GET signal remains unchanged',async()=>{
 let signal;const f=fixture(async(_p,o)=>{signal=o.signal;return {ok:true,json:async()=>({})};});
 f.context.given=new AbortController().signal;
 await vm.runInContext("api('/api/session',{signal:given})",f.context);
 assert.equal(signal,f.context.given);assert.equal(f.timeouts.length,0);
});

test('response body timeout is not swallowed as a successful empty state',async()=>{
 const f=fixture(async()=>({ok:true,json:async()=>{throw new DOMException('timeout','TimeoutError');}}));
 await vm.runInContext('refresh()',f.context);
 assert.match(f.document.querySelector('#page-message').textContent,/超过 15 秒/);
 assert.equal(f.document.querySelector('#workspace-status').textContent,'待确认');
});
