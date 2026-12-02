// DOM event contracts only, not actual browser acceptance.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {parseHTML} from 'linkedom';

const root=process.env.TIERACT_LOGIN_UI_ROOT||'web/login';
function login(fetch){
  const {document}=parseHTML(fs.readFileSync(path.join(root,'index.html'),'utf8'));
  const listeners={},locations=[];
  vm.runInNewContext(fs.readFileSync(path.join(root,'login.js'),'utf8'),{
    document,fetch,AbortSignal,window:{addEventListener:(name,handler)=>listeners[name]=handler,location:{assign:value=>locations.push(value)}}});
  return {document,listeners,locations};
}

test('returning guest restores the primary action and an expired identity cannot enter',async()=>{
  let state={available:true,restorable:true};
  const ui=login(async()=>({ok:true,json:async()=>state}));
  await ui.listeners.DOMContentLoaded();
  assert.equal(ui.document.querySelector('#guest-enter span').textContent,'进入工作区');
  state={available:false};await ui.listeners.DOMContentLoaded();
  assert.equal(ui.document.querySelector('#guest-enter').disabled,true);
  assert.match(ui.document.querySelector('#guest-message').textContent,/访问已结束/);
});

test('guest entry has one pending POST and preserves the original failure without a second request',async()=>{
  let finish;const calls=[],pending=new Promise(resolve=>finish=resolve);
  const ui=login(async(...args)=>{calls.push(args);return pending;});
  const button=ui.document.querySelector('#guest-enter');button.click();button.click();
  assert.equal(calls.length,1);assert.equal(calls[0][0],'/login/guest');assert.equal(calls[0][1].method,'POST');
  finish({ok:false,json:async()=>({detail:'隔离运行容量已满'})});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(button.disabled,false);assert.equal(ui.document.querySelector('#guest-message').textContent,'隔离运行容量已满');
  assert.deepEqual(ui.locations,[]);
});

test('successful guest entry redirects only after server confirmation; maintenance remains secondary',async()=>{
  const ui=login(async()=>({ok:true,json:async()=>({ok:true,restored:false})}));
  ui.document.querySelector('#guest-enter').click();await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(ui.locations,['/']);
  assert.ok(ui.document.querySelector('.maintainer-entry summary'));
  assert.equal(ui.document.querySelector('.maintainer-entry').hasAttribute('open'),false);
  assert.equal(ui.document.querySelector('#login-form').getAttribute('action'),'/login/session');
});
