import assert from 'node:assert/strict';
import http from 'node:http';
import {readFile,writeFile} from 'node:fs/promises';
import {resolve,join,extname,relative,isAbsolute,sep} from 'node:path';
import {pathToFileURL} from 'node:url';
const {chromium}=await import(process.env.PLAYWRIGHT_MODULE
 ? pathToFileURL(process.env.PLAYWRIGHT_MODULE) : 'playwright-core');
const root=resolve(process.cwd()),release=process.env.PORTAL_TEST_BUNDLE==='1';
const skill={id:'existing',title:'Existing skill',summary:'Original summary',content:'Original content',kind:'prompt',license:'private',tags:[],model:'',environment:'',task:'',source_url:'',revision:3,mine:true,published:false,archived:false,author:{name:'Fixture',public_id:'fixture'},comments:[],updated:'2026-11-11T00:00:00Z'};
let saves=[],saveGate=null,saveFail=false,listGate=null;
const gates=[];function gate(){let done;const promise=new Promise(r=>done=r);const g={promise,done};gates.push(g);return g;}
const json=(res,body,status=200)=>{res.writeHead(status,{'Content-Type':'application/json'});res.end(JSON.stringify(body));};
const server=http.createServer(async(req,res)=>{
 try{
  const url=new URL(req.url,'http://localhost'),path=url.pathname;
  if(path==='/api/presence')return json(res,{});
  if(path==='/api/skills'&&req.method==='GET'){if(listGate)await listGate.promise;return json(res,{items:[skill],total:1});}
  if(path==='/api/skills/existing'&&req.method==='GET')return json(res,skill);
  if(['/api/skills','/api/skills/existing'].includes(path)&&['POST','PUT'].includes(req.method)){
   let body='';for await(const chunk of req)body+=chunk;
   saves.push({method:req.method,path,body:JSON.parse(body)});
   if(saveGate)await saveGate.promise;
   if(saveFail)return json(res,{detail:'Fixture save failed'},422);
   return json(res,{...skill,...JSON.parse(body),id:path.endsWith('/existing')?'existing':'new',revision:4});
  }
  if(path.startsWith('/api/'))return json(res,{detail:'Unexpected fixture request'},404);
  if(path==='/loading'){
   res.writeHead(200,{'Content-Type':'text/html'});
   return res.end('<!doctype html><meta charset="UTF-8"><style>:root{--indigo-9:#4263eb;--slate-5:#eee}</style><link rel="stylesheet" href="/src/workspace_portal.css"><section id="tieract-context"></section><aside id="studio-library"></aside><script type="module">import {initLoadingProgress,renderLoadingProgress} from "/src/loading_progress.js";window.fixture={state:{},calls:[],cancels:0};initLoadingProgress({getState:()=>fixture.state,request:async(...a)=>fixture.calls.push(a),cancelWait:async()=>{fixture.cancels++;return new Promise(done=>fixture.cancelDone=done);}});fixture.render=state=>{fixture.state=state;renderLoadingProgress(state);};</script>');
  }
  let file;
  if(path==='/skills')file=release?join(root,'staged-release/portal/skills.html'):join(root,'web/portal/skills.html');
  else if(path.startsWith('/portal/assets/'))file=join(root,release?'staged-release/portal':'web/portal',path.slice('/portal/assets/'.length));
  else if(path.startsWith('/login/assets/'))file=join(root,release?'staged-release/login':'web/login',path.slice('/login/assets/'.length));
  else if(path.startsWith('/src/'))file=join(root,path.slice(1));
  const relativeFile=file?relative(root,file):'';
  if(!relativeFile||relativeFile==='..'||relativeFile.startsWith('..'+sep)||isAbsolute(relativeFile)){res.writeHead(404);return res.end();}
  const data=await readFile(file);
  const type={'.html':'text/html','.js':'text/javascript','.css':'text/css','.svg':'image/svg+xml'}[extname(file)]||'application/octet-stream';
  res.writeHead(200,{'Content-Type':type});res.end(data);
 }catch(error){res.writeHead(404);res.end('Fixture file not found');}
});
await new Promise(r=>server.listen(0,'127.0.0.1',r));
const origin='http://127.0.0.1:'+server.address().port;
let browser;let count=0;const errors=[],results=[];
async function check(name,action){await action();count++;results.push(name);console.log('PASS '+name);}
const pause=ms=>new Promise(r=>setTimeout(r,ms));
async function waitForSave(){const deadline=Date.now()+5000;while(saves.length<1){assert.ok(Date.now()<deadline,'Fixture save request timed out');await pause(10);}}
try{
 const launch=process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{channel:'chrome'};
 browser=await chromium.launch({...launch,headless:true,chromiumSandbox:true});
 console.log('Browser '+browser.version()+'; mode '+(release?'staged bundled release':'source'));
 const context=await browser.newContext({viewport:{width:1280,height:900}});
 await context.route('**/*',route=>route.request().url().startsWith(origin+'/')?route.continue():route.abort());
 const page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));
 const open=async(edit=false)=>{if(edit){await page.locator('.skill-title').click();await page.getByRole('button',{name:'编辑草稿',exact:true}).click();}else await page.locator('#new-skill').click();await page.waitForFunction(()=>document.querySelector('#skill-editor').open);};
 const isOpen=()=>page.locator('#skill-editor').evaluate(e=>e.open);
 const close=()=>page.locator('[data-close="skill-editor"]').click();
 const esc=()=>page.keyboard.press('Escape');
 const fill=async()=>{await page.locator('#skill-title').fill('Draft title');await page.locator('#skill-content').fill('Draft content');};
 async function confirmDismiss(action,accept){const dialog=page.waitForEvent('dialog');const call=action();const d=await dialog;assert.equal(d.type(),'confirm');assert.match(d.message(),/未保存/);await (accept?d.accept():d.dismiss());await call;await pause(30);}
 async function fresh(){saveGate=null;listGate=null;saveFail=false;saves=[];await page.goto(origin+'/skills');await page.waitForFunction(()=>document.querySelectorAll('.skill-title').length===1);}
 for(const existing of [false,true])for(const [method,dismiss]of [['Escape',esc],['close',close]]){
  await check((existing?'existing':'new')+' clean '+method,async()=>{await fresh();await open(existing);await dismiss();assert.equal(await isOpen(),false);if(existing)assert.equal(await page.locator('#skill-detail').evaluate(e=>e.open),true);});
  await check((existing?'existing':'new')+' dirty '+method+' cancel preserves, accept discards',async()=>{await fresh();await open(existing);await fill();await confirmDismiss(dismiss,false);assert.equal(await isOpen(),true);assert.equal(await page.locator('#skill-content').inputValue(),'Draft content');await confirmDismiss(dismiss,true);assert.equal(await isOpen(),false);assert.equal(saves.length,0);});
 }
 await check('edit then revert is clean, including select baseline',async()=>{await fresh();await open();await page.locator('#skill-kind').selectOption('controller');await page.locator('#skill-kind').selectOption('prompt');await page.locator('#skill-title').fill('temporary');await page.locator('#skill-title').fill('');await esc();assert.equal(await isOpen(),false);});
 await check('dirty select prompts and retains native value',async()=>{await fresh();await open();await page.locator('#skill-kind').selectOption('controller');await confirmDismiss(esc,false);assert.equal(await page.locator('#skill-kind').inputValue(),'controller');await confirmDismiss(close,true);});
 await check('native validation stops empty save without locking editor',async()=>{await fresh();await open();await page.locator('#skill-form button[type=submit]').click();assert.equal(saves.length,0);assert.equal(await page.locator('#skill-title').isEnabled(),true);assert.equal(await isOpen(),true);await esc();});
 await check('pending native Enter saves once; fields and closing locked; failure restores draft',async()=>{
  await fresh();await open();await fill();saveGate=gate();saveFail=true;
  await page.locator('#skill-title').press('Enter');
  await waitForSave();
  assert.equal(saves.length,1);assert.equal(saves[0].body.content,'Draft content');
  assert.equal(await page.locator('#skill-content').isDisabled(),true);
  assert.equal(await page.locator('[data-close="skill-editor"]').isDisabled(),true);
  assert.equal(await page.locator('#skill-form').getAttribute('aria-busy'),'true');
  await page.evaluate(()=>{document.querySelector('#skill-form').dispatchEvent(new SubmitEvent('submit',{bubbles:true,cancelable:true}));document.querySelector('[data-close="skill-editor"]').click();});
  await esc();assert.equal(await isOpen(),true);await pause(50);assert.equal(saves.length,1);
  saveGate.done();saveGate=null;
  await page.waitForFunction(()=>document.querySelector('#editor-message').textContent==='Fixture save failed');
  assert.equal(await page.locator('#skill-content').inputValue(),'Draft content');
  assert.equal(await page.locator('#skill-content').isEnabled(),true);
  assert.equal(await page.locator('#skill-form').getAttribute('aria-busy'),null);
  await confirmDismiss(esc,false);
  saveFail=false;await page.locator('#skill-form button[type=submit]').click();
  await page.waitForFunction(()=>!document.querySelector('#skill-editor').open);
  assert.equal(saves.length,2);await open();assert.equal(await page.locator('#skill-content').inputValue(),'');await esc();
 });
 await check('submit without submitter works and pending list refresh does not lock a reopened draft',async()=>{
  await fresh();await open();await fill();saveGate=gate();
  await page.evaluate(()=>document.querySelector('#skill-form').requestSubmit());
  await waitForSave();
  listGate=gate();saveGate.done();saveGate=null;
  await page.waitForFunction(()=>!document.querySelector('#skill-editor').open);
  await open();await fill();
  assert.equal(await page.locator('#skill-content').isEnabled(),true);
  await confirmDismiss(esc,false);assert.equal(await isOpen(),true);
  listGate.done();listGate=null;await pause(50);
  assert.equal(await page.locator('#skill-content').inputValue(),'Draft content');
  await confirmDismiss(close,true);assert.equal(saves.length,1);
 });
 await check('existing draft saves PUT with revision and updates open detail',async()=>{
  await fresh();await open(true);await fill();await page.locator('#skill-form button[type=submit]').click();
  await page.waitForFunction(()=>!document.querySelector('#skill-editor').open);
  assert.equal(saves.length,1);assert.equal(saves[0].method,'PUT');assert.equal(saves[0].body.revision,3);
  assert.equal(await page.locator('#detail-content').textContent(),'Draft content');
 });
 await check('native modal keeps background controls inert and restores opener focus',async()=>{
  await fresh();await page.locator('#new-skill').focus();await page.keyboard.press('Enter');
  assert.equal(await page.locator('#skill-title').evaluate(e=>e===document.activeElement),true);
  for(let i=0;i<16;i++){await page.keyboard.press('Tab');const focus=await page.evaluate(()=>({inside:document.querySelector('#skill-editor').contains(document.activeElement),tag:document.activeElement.tagName,id:document.activeElement.id}));assert.ok(focus.inside||focus.tag==='BODY',JSON.stringify(focus));}
  await esc();assert.equal(await page.locator('#new-skill').evaluate(e=>e===document.activeElement),true);
 });
 await page.goto(origin+'/loading');await page.waitForFunction(()=>window.fixture?.render);
 const operation=(extra={})=>({id:'op',status:'running',stage:'scene',started_at:10,elapsed_s:7,history:[{stage:'runtime'},{stage:'scene'}],...extra});
 const render=op=>page.evaluate(op=>fixture.render({load_operation:op}),op);
 async function meter(){return page.locator('.loading-meter').evaluate(e=>({hidden:e.hidden,display:getComputedStyle(e).display,now:e.getAttribute('aria-valuenow'),mode:e.dataset.mode,text:e.getAttribute('aria-valuetext'),animation:getComputedStyle(e.firstElementChild).animationName,width:e.firstElementChild.style.width,label:document.querySelector('.loading-label').textContent,cancelHidden:document.querySelector('.loading-cancel').hidden}));}
 await check('all unfinished stages are genuinely animated with no numeric progress',async()=>{
  for(const stage of ['queued','backend','dependencies','runtime','scene','frame','validation','commit','succeeded','unknown']){
   await render(operation({stage}));const m=await meter();assert.equal(m.now,null);assert.equal(m.mode,'indeterminate');assert.equal(m.animation,'loading-meter-run');assert.notEqual(m.display,'none');assert.match(m.text,/进度未知/);
   if(stage==='succeeded')assert.equal(m.label,'正在核对加载结果');
  }
  const before=await page.locator('.loading-meter span').evaluate(e=>getComputedStyle(e).transform);await pause(200);const after=await page.locator('.loading-meter span').evaluate(e=>getComputedStyle(e).transform);assert.notEqual(before,after);
 });
 await check('confirmed success alone exposes 100; later run removes it',async()=>{
  await render(operation({status:'succeeded'}));const m=await meter();assert.equal(m.now,'100');assert.equal(m.animation,'none');assert.equal(m.width,'100%');
  assert.equal(await page.locator('#loading-progress').evaluate(e=>e.parentElement.id),'studio-library');
  await render(operation({id:'next'}));assert.equal((await meter()).now,null);
 });
 await check('failure and cancellation hide meter and stop animation with truthful label',async()=>{
  for(const status of ['failed','cancelled','canceled','interrupted','aborted']){
   await render(operation());await render(operation({status,stage:'resource_wait',error:'Fixture failure',history:[{stage:'succeeded'}]}));
   const m=await meter();assert.equal(m.display,'none');assert.equal(m.hidden,true);assert.equal(m.now,null);assert.equal(m.animation,'none');assert.equal(m.cancelHidden,true);
   assert.equal(m.label,status==='failed'?'加载失败':['cancelled','canceled'].includes(status)?'已取消等待':'加载已中断');
   assert.equal(await page.locator('.loading-error').textContent(),'Fixture failure');
  }
 });
 await check('native keyboard cancellation submits once and remains indeterminate until confirmed',async()=>{
  await page.evaluate(()=>fixture.render({resource_wait:{request_id:'wait',status:'waiting',elapsed_s:4}}));
  await page.locator('.loading-cancel').focus();await page.keyboard.press('Enter');await page.keyboard.press('Enter');
  assert.equal(await page.evaluate(()=>fixture.cancels),1);assert.equal((await meter()).now,null);
  await page.evaluate(()=>fixture.cancelDone({operation:{id:'wait',status:'failed',cancelled:true,stage:'resource_wait',elapsed_s:4}}));
  await page.waitForFunction(()=>document.querySelector('.loading-meter').hidden);assert.equal((await meter()).label,'已取消等待');
 });
 assert.deepEqual(errors,[]);
 console.log('PASS no uncaught browser errors');
 if(process.env.BROWSER_TEST_REPORT)await writeFile(resolve(process.env.BROWSER_TEST_REPORT),JSON.stringify({browser:browser.version(),mode:release?'staged release':'source',passed:count,tests:results,uncaughtErrors:errors,network:'loopback fixture only; all API responses synthetic; no live writes'},null,2));
 console.log('TOTAL '+count+' PASS');
}finally{
 for(const g of gates)g.done();
 await browser?.close();
 server.closeAllConnections();await new Promise(r=>server.close(r));
}
