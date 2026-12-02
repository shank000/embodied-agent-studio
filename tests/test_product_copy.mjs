import test from 'node:test';
import assert from 'node:assert/strict';
import {parseHTML} from 'linkedom';
import {productText,installProductCopy} from '../web/login/product-copy.js';

test('technical status codes are replaced with actionable, distinct messages',()=>{
  assert.equal(productText('HTTP 401'),'登录或访问凭据已失效，请重新验证');
  assert.equal(productText('HTTP 403'),'当前账号没有此操作的权限');
  assert.equal(productText('HTTP 429'),'请求较多，请稍后重试');
  assert.equal(productText('HTTP 422'),'提交内容未通过校验');
  assert.equal(productText('请求失败 HTTP 422：max_steps：too large'),'提交内容未通过校验：max_steps：too large');
  assert.match(productText('请求失败 HTTP 502'),/服务暂时无法连接/);
  assert.equal(productText('HTTP 200 / SHA-256 5db290846788'),'连接正常');
  assert.equal(productText('服务未返回 JSON（HTTP 200）'),'服务返回的内容暂时无法读取');
  assert.doesNotMatch(productText('Traceback (most recent call last):\n  File "/private/module.py"\nRuntimeError: failure'),/Traceback|File|RuntimeError/);
  assert.equal(productText('关节 2：0.25 rad；成功率 50%；MuJoCo 3.13.0'),'关节 2：0.25 rad；成功率 50%；MuJoCo 3.13.0');
});
test('method references remain distinguishable and displayed names are idempotent',()=>{
  const a=productText('method-'+'a'.repeat(24)),b=productText('method-'+'b'.repeat(24));
  assert.notEqual(a,b);assert.equal(productText(a),a);assert.equal(productText('method-'+'a'.repeat(24)),a);
});
test('presentation keeps credential values, method values, artifact URLs and handlers intact',async()=>{
  const id='method-'+'c'.repeat(24),url='/api/runs/20261114T120000-abcdef0123/download';
  const {document}=parseHTML(`<html><body><p id="notice" role="status">HTTP 503</p><a href="${url}" data-run="${id}">${id}</a><select><option value="${id}">${id}</option></select><textarea>HTTP 502 SHA-256 5db290846788</textarea><input value="${id}"><button>查看结果</button></body></html>`);
  let clicks=0;document.querySelector('button').addEventListener('click',()=>clicks++);
  const stop=installProductCopy(document);
  assert.equal(document.querySelector('a').getAttribute('href'),url);
  assert.equal(document.querySelector('a').dataset.run,id);
  assert.equal(document.querySelector('option').value,id);
  assert.equal(document.querySelector('input').value,id);
  assert.equal(document.querySelector('textarea').textContent,'HTTP 502 SHA-256 5db290846788');
  assert.doesNotMatch(document.querySelector('a').textContent,/method-/);
  document.querySelector('button').click();assert.equal(clicks,1);
  const notice=document.querySelector('#notice');notice.textContent='HTTP 429';
  await new Promise(resolve=>setTimeout(resolve,0));
  assert.match(notice.textContent,/请求较多/);assert.doesNotMatch(notice.textContent,/429/);
  stop();
});
