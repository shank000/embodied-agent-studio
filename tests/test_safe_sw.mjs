import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {mkdtempSync, rmSync} from 'node:fs';
import {readFile, mkdir, writeFile} from 'node:fs/promises';
import os from 'node:os';
import {createHash, webcrypto} from 'node:crypto';
import {execFileSync} from 'node:child_process';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const root=fileURLToPath(new URL('../',import.meta.url));
const source=await readFile(path.join(root,'public/sw.js'),'utf8');
const origin='https://tieract.invalid', asset='/assets/index-AbCd1234.js';
const body='export const value=1;';
const entry={bytes:Buffer.byteLength(body),sha256:createHash('sha256').update(body).digest('hex'),mime:['application/javascript','text/javascript']};
const build='a'.repeat(64), cacheName='tieract-static-safe-v2-'+build;
function reply(text=body,{status=200,type='basic',redirected=false,url=origin+asset,headers={}}={}) {
  const options={status,type,redirected,url,headers};
  const r=new Response(text,{status,headers:{'Content-Type':'application/javascript','Cache-Control':'public, max-age=3600, immutable','Date':new Date().toUTCString(),...headers}});
  Object.defineProperties(r,{type:{value:type},url:{value:url},redirected:{value:redirected}});
  r.clone=()=>reply(text,options); return r;
}
function harness({assets={[asset]:entry},id=build,fetcher=()=>reply(),stores=new Map(),failStore=false}={}) {
  const handlers={},deleted=[],opened=[];let calls=0,claims=0,skips=0;
  const caches={keys:async()=>[...stores.keys()],delete:async key=>{deleted.push(key);return stores.delete(key)},
    open:async key=>{opened.push(key);if(failStore)throw Error('storage unavailable');if(!stores.has(key))stores.set(key,new Map());const m=stores.get(key);
      return {match:async req=>m.get(req.url)?.clone(),put:async(req,res)=>{m.set(req.url,res.clone())},delete:async req=>m.delete(req.url)};}};
  const self={location:{origin},addEventListener:(name,fn)=>handlers[name]=fn,skipWaiting:async()=>{skips++},clients:{claim:async()=>{claims++}}};
  vm.runInNewContext(source.replace('const BUILD_ID = "disabled";','const BUILD_ID = '+JSON.stringify(id)+';')
    .replace('const BUILD_ASSETS = {};','const BUILD_ASSETS = '+JSON.stringify(assets)+';'),
    {self,caches,URL,Response,Request,Headers,Date,Uint8Array,crypto:webcrypto,fetch:async req=>{calls++;return fetcher(req)}});
  return {stores,deleted,opened,get calls(){return calls},get claims(){return claims},get skips(){return skips},
    async lifecycle(name){let p;handlers[name]({waitUntil:value=>p=value});await p;},
    async get(url=origin+asset,options={}){let p;handlers.fetch({request:new Request(url,{credentials:'omit',...options}),respondWith:value=>p=value});return p?await p:null;}};
}
test('empty build manifest never intercepts a request',async()=>{
  const h=harness({assets:{},id:'disabled'});assert.equal(await h.get(),null);assert.equal(h.calls,0);assert.deepEqual(h.opened,[]);
});
test('public exact build bytes cache only in the current version',async()=>{
  const h=harness();assert.equal(await (await h.get()).text(),body);assert.equal(await (await h.get()).text(),body);
  assert.equal(h.calls,1);assert.deepEqual([...h.stores.keys()],[cacheName]);
});
test('login redirect HTML is never stored and later recovery uses network',async()=>{
  let login=true;const h=harness({fetcher:()=>login?reply('<html>Login</html>',{redirected:true,url:origin+'/login',headers:{'Content-Type':'text/html'}}):reply()});
  assert.match(await (await h.get()).text(),/Login/);assert.equal(h.stores.get(cacheName).size,0);
  login=false;assert.equal(await (await h.get()).text(),body);assert.equal(h.calls,2);
});
test('API, dynamic, unknown assets, queries, encoded paths and other origins bypass SW',async()=>{
  const h=harness();for(const url of ['/api/state','/api/state?x=1','/login','/models/panda-cef539fdba.webp','/login/assets/login.js','/assets/unknown-AbCd1234.js',asset+'?x=1',asset+'?', '/assets/%69ndex-AbCd1234.js','https://other.invalid'+asset])
    assert.equal(await h.get(url.startsWith('https:')?url:origin+url),null,url);
  assert.equal(h.calls,0);
});
test('credentials, authorization, range, mutation and bypass requests never read caches',async()=>{
  const h=harness();for(const options of [{credentials:'include'},{credentials:'same-origin'},{method:'POST'},
    {headers:{Authorization:'Bearer fixture'}},{headers:{Cookie:'session=fixture'}},{headers:{Range:'bytes=0-3'}},
    {cache:'no-store'},{cache:'reload'},{cache:'no-cache'},{headers:{'Cache-Control':'no-cache'}}])assert.equal(await h.get(undefined,options),null);
  assert.deepEqual(h.opened,[]);assert.equal(h.calls,0);
});
test('private, no-store, cookies, Vary, partial and wrong MIME responses never cache',async()=>{
  const cases=[{headers:{'Cache-Control':'private, max-age=3600, immutable'}},{headers:{'Cache-Control':'public, no-store, max-age=3600, immutable'}},
    {headers:{'Cache-Control':'public, no-cache="set-cookie", max-age=3600, immutable'}},{headers:{'Cache-Control':'public, max-age=0, immutable'}},
    {headers:{'Cache-Control':'public, max-age=3600'}},{headers:{'Set-Cookie':'a=fixture'}},{headers:{Vary:'Cookie'}},{headers:{Vary:'*'}},
    {headers:{'Content-Disposition':'attachment'}},{headers:{'Content-Range':'bytes 0-3/4'}},{headers:{'Content-Type':'text/html'}},
    {status:206},{status:401},{status:404},{status:500},{redirected:true},{url:origin+'/login'},{type:'opaque'}];
  for(const opt of cases){const h=harness({fetcher:()=>reply(body,opt)});await h.get();await h.get();assert.equal(h.calls,2,JSON.stringify(opt));assert.equal(h.stores.get(cacheName).size,0);}
});
test('content digest rejects forged JS, wrong length and stale cached bytes',async()=>{
  for(const text of ['export const value=2;','<html>login</html>',body+'extra']){
    const h=harness({fetcher:()=>reply(text)});await h.get();await h.get();assert.equal(h.calls,2);assert.equal(h.stores.get(cacheName).size,0);
  }
  const stores=new Map([[cacheName,new Map([[origin+asset,reply('corrupted')]])]]);
  const h=harness({stores});assert.equal(await (await h.get()).text(),body);assert.equal(h.calls,1);
});
test('expired public response is not reused',async()=>{
  const stores=new Map([[cacheName,new Map([[origin+asset,reply(body,{headers:{Date:new Date(Date.now()-7200_000).toUTCString()}})]])]]);
  const h=harness({stores});await h.get();assert.equal(h.calls,1);
});
test('activation purges only known TierAct caches; v1 poison is never read',async()=>{
  const old='tieract-static-safe-v2-'+'b'.repeat(64), unrelated='another-app-offline', similar='tieract-static-safe-v2-not-our-version';
  const stores=new Map([['tieract-static-v1',new Map([[origin+asset,reply('<html>old</html>')]])],[old,new Map()],[cacheName,new Map()],[unrelated,new Map()],[similar,new Map()]]);
  const h=harness({stores});assert.equal(await (await h.get()).text(),body);assert.ok(!h.opened.includes('tieract-static-v1'));
  await h.lifecycle('install');await h.lifecycle('activate');assert.equal(h.skips,1);assert.equal(h.claims,1);
  assert.deepEqual(h.deleted.sort(),['tieract-static-v1',old].sort());assert.ok(stores.has(unrelated));assert.ok(stores.has(similar));assert.ok(stores.has(cacheName));
});
test('storage failure does not break successful network response',async()=>{
  const h=harness({failStore:true});assert.equal(await (await h.get()).text(),body);assert.equal(h.calls,1);
});
test('generator uses final build bytes and invalidates after content changes',async()=>{
  const dist=mkdtempSync(path.join(os.tmpdir(),'fixture-dist-'));
  try {
    await mkdir(path.join(dist,'assets'));
    await writeFile(path.join(dist,'assets/index-AbCd1234.js'),body);await writeFile(path.join(dist,'assets/unhashed.js'),'ignore');
    await writeFile(path.join(dist,'assets/style-AbCd1234.css'),'body{}');
    const run=()=>JSON.parse(execFileSync(process.execPath,[path.join(root,'tools/build-safe-sw.mjs'),dist],{encoding:'utf8'}));
    const first=run(),generated=await readFile(path.join(dist,'sw.js'),'utf8');assert.equal(first.assets,2);assert.ok(generated.includes(entry.sha256));assert.ok(!generated.includes('"/assets/unhashed.js"'));
    await writeFile(path.join(dist,'assets/index-AbCd1234.js'),body+'// changed');const second=run();assert.notEqual(second.build_id,first.build_id);
  } finally {
    rmSync(dist,{recursive:true,force:true});
  }
});
test('oversize streamed response returns promptly and is not cached',async()=>{
  const h=harness({fetcher:()=>{
    const r=new Response(new ReadableStream({start(c){c.enqueue(new TextEncoder().encode(body+'extra'));c.close();}}),
      {headers:{'Content-Type':'application/javascript','Cache-Control':'public, max-age=3600, immutable','Date':new Date().toUTCString()}});
    Object.defineProperties(r,{type:{value:'basic'},url:{value:origin+asset}});return r;
  }});
  const r=await h.get();assert.equal(await r.text(),body+'extra');assert.equal(h.stores.get(cacheName).size,0);
});
