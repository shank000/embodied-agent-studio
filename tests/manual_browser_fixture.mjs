// Optional real-browser fixture served from a production build with synthetic API errors.
// node tests/manual_browser_fixture.mjs [dist] [output directory]
// Override the bundled dependency or system Chrome with PLAYWRIGHT_MODULE or CHROME_PATH.
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {readFileSync,existsSync,mkdirSync,writeFileSync} from 'node:fs';
import {resolve,extname} from 'node:path';
import {pathToFileURL} from 'node:url';
const playwrightModule=process.env.PLAYWRIGHT_MODULE||process.env.PLAYWRIGHT_CORE;
const {chromium}=await import(playwrightModule?pathToFileURL(playwrightModule):'playwright-core');
const root=resolve(process.argv[2]||'dist'),out=resolve(process.argv[3]||'../chrome-fixture-final');
mkdirSync(out,{recursive:true});const logs=[],results=[];let failChunk=false,delayChunk=0;
const server=createServer(async(req,res)=>{
 const url=new URL(req.url,'http://fixture'),row={path:url.pathname,query:url.search,method:req.method};logs.push(row);
 const send=(status,data,type='text/plain')=>{row.status=status;row.bytes=Buffer.byteLength(data);res.writeHead(status,{'Content-Type':type,'Content-Length':row.bytes,'Cache-Control':'no-store'});res.end(data);};
 if(url.pathname.startsWith('/api/')||url.pathname==='/openapi.json'){send(503,JSON.stringify({detail:'Isolated fixture: live APIs disabled.'}),'application/json');return;}
 if(url.pathname.includes('manual_content')&&failChunk){send(404,'fixture missing chunk');return;}
 if(url.pathname.includes('manual_content')&&delayChunk)await new Promise(r=>setTimeout(r,delayChunk));
 const path=resolve(root,'.'+(url.pathname==='/'?'/index.html':url.pathname));
 if(!path.startsWith(root+'/')||!existsSync(path)){send(404,'fixture not found');return;}
 send(200,readFileSync(path),({'.html':'text/html','.js':'text/javascript','.css':'text/css','.png':'image/png','.svg':'image/svg+xml'})[extname(path)]||'application/octet-stream');
});
await new Promise(r=>server.listen(0,'127.0.0.1',r));const origin='http://127.0.0.1:'+server.address().port;
let browser;
const chunkRows=(start=0)=>logs.slice(start).filter(x=>x.path.includes('manual_content'));
async function fresh(hash=''){
 const start=logs.length,errors=[],failed=[];
 const context=await browser.newContext({viewport:{width:1365,height:900},serviceWorkers:'block'});
 await context.route('**/*',route=>route.request().url().startsWith(origin+'/')?route.continue():route.abort());
 const page=await context.newPage();page.setDefaultTimeout(10000);
 page.on('pageerror',e=>errors.push(e.message));page.on('requestfailed',r=>failed.push({url:r.url(),error:r.failure()?.errorText}));
 await page.goto(origin+'/'+hash);await page.locator('[data-page="manual"]').waitFor();return {context,page,start,errors,failed};
}
const loaded=page=>page.waitForSelector('#manual-load-status[hidden]',{state:'attached'});
const evidence=page=>page.evaluate(()=>({
 hash:location.hash,visiblePage:[...document.querySelectorAll('[id$="-view"]')].filter(x=>!x.hidden).map(x=>x.id),
 heading:document.querySelector('.manual-article-body h1')?.textContent,
 topic:document.querySelector('#manual-topics [aria-current="page"]')?.dataset.topic,
 focus:document.activeElement?.id,
 resources:performance.getEntriesByType('resource').filter(x=>x.name.includes('manual_content')).map(x=>({url:x.name,encodedBodySize:x.encodedBodySize,decodedBodySize:x.decodedBodySize,transferSize:x.transferSize}))
}));
try{
 const executablePath=process.env.CHROME_PATH||process.env.CHROME;
 const launch=executablePath?{executablePath}:{channel:'chrome'};
 browser=await chromium.launch({...launch,headless:true,chromiumSandbox:true});
 {
  const {context,page,start,errors}=await fresh();await page.waitForTimeout(300);assert.equal(chunkRows(start).length,0);
  await page.screenshot({path:out+'/initial-workspace.png'});
  await page.locator('[data-page="manual"]').click();await loaded(page);assert.equal(chunkRows(start).length,1);
  await page.locator('[data-topic="training"]').click();
  const before=await evidence(page);await page.evaluate(()=>window.savedManualNode=document.querySelector('.manual-article-body').firstChild);
  await page.locator('[data-page="workspace"]').click();await page.locator('[data-page="manual"]').click();await loaded(page);
  assert.equal(chunkRows(start).length,1);assert.equal(await page.evaluate(()=>savedManualNode===document.querySelector('.manual-article-body').firstChild),true);
  await page.screenshot({path:out+'/manual-training.png'});assert.deepEqual(errors,[]);
  results.push({test:'initial zero, first once, repeated entry preserves DOM',before,after:await evidence(page),requests:chunkRows(start)});
  await context.close();
 }
 {
  const {context,page,start,errors}=await fresh();delayChunk=1200;
  // The Lab shell mounts lazily; exercise its actual guide button once visible.
  await page.locator('[data-page="lab"]').click();
  await page.locator('#lab-guide').click();
  await loaded(page);delayChunk=0;assert.equal(chunkRows(start).length,1);assert.equal((await evidence(page)).topic,'training');assert.deepEqual(errors,[]);
  results.push({test:'cross-module Lab guide queues training chapter',evidence:await evidence(page),requests:chunkRows(start)});await context.close();
 }
 {
  const {context,page,start}=await fresh();
  // A programmatic search is valid before the panel has initiated a download.
  await page.evaluate(()=>{const q=document.querySelector('#manual-search');q.value='Qwen';q.dispatchEvent(new Event('input',{bubbles:true}));});
  await loaded(page);assert.equal(chunkRows(start).length,1);
  assert.equal(await page.locator('[data-topic="qwen"]').evaluate(e=>e.hidden),false);
  results.push({test:'search itself loads full text',evidence:await evidence(page),requests:chunkRows(start)});await context.close();
 }
 {
  const {context,page,start}=await fresh();delayChunk=1600;
  await page.locator('[data-page="manual"]').click();
  await page.locator('[data-topic="training"]').click();
  await page.locator('[data-page="workspace"]').click();
  const focus=await page.evaluate(()=>document.activeElement);
  await page.evaluate(()=>{window.returnFocus=document.activeElement;});
  await loaded(page);delayChunk=0;
  assert.equal(await page.evaluate(()=>document.activeElement===window.returnFocus),true);
  assert.equal(await page.locator('#manual-view').evaluate(e=>e.hidden),true);
  results.push({test:'slow chunk finishing after exit preserves route and focus',evidence:await evidence(page),requests:chunkRows(start)});
  await context.close();
 }
 for(const failure of ['404','offline']){
  const {context,page,start,failed}=await fresh();
  if(failure==='404')failChunk=true;else await context.setOffline(true);
  await page.locator('[data-page="manual"]').click();await page.locator('#manual-load-status button:not([hidden])').waitFor();
  const error=await page.locator('#manual-load-status').innerText();
  failChunk=false;await context.setOffline(false);
  await page.locator('#manual-load-status button').click();await loaded(page);
  const rows=chunkRows(start);assert.ok(rows.some(r=>r.query==='?manual-retry=1'&&r.status===200));
  assert.equal((await evidence(page)).topic,'start');
  await page.screenshot({path:out+'/recovered-'+failure+'.png'});
  results.push({test:failure+' native import cache recovers without page reload',error,failed,requests:rows,evidence:await evidence(page)});
  await context.close();
 }
 {
  const {context,page,start}=await fresh('#manual');await loaded(page);
  await page.locator('[data-topic="qwen"]').click();await page.evaluate(()=>window.savedManualNode=document.querySelector('.manual-article-body').firstChild);
  await page.evaluate(()=>{location.hash='lab';});await page.waitForFunction(()=>!document.querySelector('#lab-view').hidden);
  await page.goBack();await page.waitForFunction(()=>!document.querySelector('#manual-view').hidden);
  assert.equal((await evidence(page)).topic,'qwen');assert.equal(await page.evaluate(()=>savedManualNode===document.querySelector('.manual-article-body').firstChild),true);
  await page.goForward();await page.waitForFunction(()=>!document.querySelector('#lab-view').hidden);
  await page.goBack();await page.waitForFunction(()=>!document.querySelector('#manual-view').hidden);
  assert.equal(chunkRows(start).length,1);assert.equal((await evidence(page)).topic,'qwen');
  results.push({test:'initial hash plus real browser Back/Forward retains Qwen DOM',evidence:await evidence(page),requests:chunkRows(start)});await context.close();
 }
 assert.deepEqual(logs.filter(x=>x.method!=='GET'),[]);
 const report={browser:browser.version(),origin,apiPolicy:'All /api and /openapi responded with local 503; external destinations aborted; no POST or simulation calls',results,requests:logs};
 writeFileSync(out+'/evidence.json',JSON.stringify(report,null,2));console.log(JSON.stringify({browser:report.browser,passed:results.length,report:out+'/evidence.json',results:results.map(r=>({test:r.test,requests:r.requests}))}));
}finally{
 await browser?.close();server.closeAllConnections();server.close();
}
