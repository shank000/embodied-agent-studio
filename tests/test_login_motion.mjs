import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {parseHTML} from 'linkedom';
import vm from 'node:vm';
test('login decoration follows system motion settings without a visible control or service calls',()=>{
  const {document}=parseHTML(readFileSync('web/login/index.html','utf8'));
  let onChange;
  const media={matches:false,addEventListener:(_,fn)=>onChange=fn};
  vm.runInNewContext(readFileSync('web/login/login-motion.js','utf8'),{document,window:{matchMedia:()=>media}});
  assert.equal(document.querySelector('#motion-toggle'),null);assert.equal(document.body.dataset.motion,'running');
  media.matches=true;onChange();assert.equal(document.body.dataset.motion,'paused');
  media.matches=false;onChange();assert.equal(document.body.dataset.motion,'running');
  assert.equal(document.querySelector('#login-form').getAttribute('action'),'/login/session');
});
