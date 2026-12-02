// DOM/handler checks only; this does not replace real browser acceptance.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import vm from 'node:vm';
import {parseHTML} from 'linkedom';

const loginRoot=process.env.TIERACT_LOGIN_UI_ROOT || fileURLToPath(new URL('../web/login/',import.meta.url));
function login(fetchImpl=async()=>({ok:false,status:401,json:async()=>({detail:'测试：账号或密码不正确'})})) {
  const {document,window}=parseHTML(readFileSync(resolve(loginRoot,'index.html'),'utf8'));
  const form=document.querySelector('#login-form'),password=document.querySelector('#password');
  const submit=form.querySelector('[type=submit]');
  const calls=[],locations=[];
  let onSubmit,valid=true;
  const original=form.addEventListener.bind(form);
  form.addEventListener=(name,handler,...args)=>{if(name==='submit')onSubmit=handler;else original(name,handler,...args);};
  form.reportValidity=()=>valid;
  Object.defineProperty(form,'elements',{value:{username:document.querySelector('#username')}});
  password.value='dummy-ui-test-only';
  vm.runInNewContext(readFileSync(resolve(loginRoot,'login.js'),'utf8'),{
    document,window:{location:{assign:url=>locations.push(url)}},AbortSignal,
    fetch:async(...args)=>{calls.push(args);return fetchImpl(...args);},
  });
  return {document,window,form,password,submit,calls,locations,
    send:()=>onSubmit({preventDefault(){}}),invalidate:()=>{valid=false;}};
}

test('login keeps native form, credential fields, autocomplete and gateway endpoints',()=>{
  const {document,form,password,submit}=login();
  assert.equal(form.getAttribute('action'),'/login/session');
  assert.equal(form.getAttribute('method'),'post');
  assert.equal(document.querySelector('#username').name,'username');
  assert.equal(document.querySelector('#username').getAttribute('autocomplete'),'username');
  assert.equal(password.name,'password');assert.equal(password.type,'password');
  assert.equal(password.getAttribute('autocomplete'),'current-password');
  assert.ok(password.hasAttribute('required'));assert.equal(submit.type,'submit');
  assert.equal(document.querySelector('.password-toggle').type,'button');
  assert.equal(document.querySelector('#form-message').getAttribute('aria-live'),'polite');
  assert.equal(document.querySelector('script').src,'/login/assets/login.js');
});

test('password and help controls retain their existing keyboard-native button handlers',()=>{
  const {document,password,calls}=login();const toggle=document.querySelector('.password-toggle');
  toggle.click();assert.equal(password.type,'text');assert.equal(toggle.getAttribute('aria-pressed'),'true');
  assert.equal(toggle.getAttribute('aria-label'),'隐藏密码');
  toggle.click();assert.equal(password.type,'password');assert.equal(toggle.getAttribute('aria-pressed'),'false');
  const help=document.querySelector('#help-button');help.click();
  assert.equal(document.querySelector('#access-help').hidden,false);assert.equal(help.getAttribute('aria-expanded'),'true');
  help.click();assert.equal(document.querySelector('#access-help').hidden,true);
  assert.equal(calls.length,0);
});

test('pending login displays progress and prevents repeat submission; errors remain actionable',async()=>{
  let finish;const pending=new Promise(resolve=>{finish=resolve;});
  const ui=login(()=>pending);const first=ui.send();
  assert.equal(ui.submit.disabled,true);assert.ok(ui.submit.classList.contains('is-loading'));
  assert.match(ui.submit.textContent,/正在验证/);await ui.send();assert.equal(ui.calls.length,1);
  finish({ok:false,status:401,json:async()=>({detail:'测试错误'})});await first;
  assert.equal(ui.submit.disabled,false);assert.equal(ui.password.getAttribute('aria-invalid'),'true');
  assert.equal(ui.document.querySelector('#form-message').textContent,'测试错误');
  ui.password.dispatchEvent(new ui.window.Event('input'));
  assert.equal(ui.password.hasAttribute('aria-invalid'),false);
  assert.equal(ui.document.querySelector('#form-message').textContent,'');
});

test('successful login retains the same payload contract and redirect',async()=>{
  const ui=login(async()=>({ok:true,json:async()=>({ok:true})}));await ui.send();
  assert.equal(ui.calls[0][0],'/login/session');assert.equal(ui.calls[0][1].method,'POST');
  assert.equal(ui.calls[0][1].credentials,'same-origin');
  assert.deepEqual(Object.keys(JSON.parse(ui.calls[0][1].body)).sort(),['password','username']);
  assert.deepEqual(ui.locations,['/']);assert.equal(ui.password.value,'');
  assert.equal(ui.submit.disabled,true);assert.match(ui.submit.textContent,/已登录/);
});

test('invalid forms issue no request; network failure restores the submit control',async()=>{
  const invalid=login();invalid.invalidate();await invalid.send();assert.equal(invalid.calls.length,0);
  const ui=login(async()=>{throw new Error('test-only connection failure');});await ui.send();
  assert.equal(ui.submit.disabled,false);assert.match(ui.document.querySelector('#form-message').textContent,/无法连接/);
});

test('login styling includes focus, invalid, pressed, loading and reduced-motion states',()=>{
  const css=readFileSync(resolve(loginRoot,'login.css'),'utf8');
  for(const selector of [':focus-visible',':focus-within','[aria-invalid=true]','[aria-pressed=true]',':active',':disabled','.is-loading','prefers-reduced-motion: reduce'])assert.ok(css.includes(selector),selector);
  for(const token of ['var(--indigo-9)','var(--slate-12)','var(--white)'])assert.ok(css.includes(token));
  assert.ok(login().document.querySelector('link[href="/login/assets/radix.css"]'));
  assert.match(css,/outline:\s*2px solid var\(--indigo-11\)/);
  assert.match(css,/\.password-toggle\s*\{[^}]*width:\s*44px;\s*height:\s*44px/);
});
