import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import {installRouterCatalogPicker} from '../src/router_catalog_picker.js';
import {catalogModelLink,managedCatalogRef} from '../src/catalog_model_picker.js';
import {parseHTML} from 'linkedom';
import {createPresenceTab} from '../web/portal/presence_tab.js';
import {recordDisplayName} from '../web/portal/record_display.js';
const storage=(initial=[])=>{const map=new Map(initial);return {getItem:k=>map.get(k),setItem:(k,v)=>map.set(k,v),entries:()=>[...map]};};
let next=1;const random=()=>`${(next++).toString(16).padStart(8,'0')}-0000-4000-8000-000000000000`;

function channels(){
  const peers=new Set();
  return class Channel{
    constructor(){peers.add(this);}
    postMessage(data){for(const peer of peers)if(peer!==this)queueMicrotask(()=>{if(peers.has(peer))peer.onmessage?.({data});});}
    close(){peers.delete(this);}
  };
}
const tick=()=>new Promise(resolve=>setImmediate(resolve));

test('account, maintenance and workbench navigation retain a tab ID, while another tab has its own ID',()=>{
  const memory=storage(),second=storage();let last;
  for(const page of ['account','maintenance','workspace']){
    const tab=createPresenceTab({storage:memory,random,Channel:null,lifecycle:null});
    if(last)assert.equal(tab.id,last,page);last=tab.id;tab.close();
  }
  const other=createPresenceTab({storage:second,random,Channel:null,lifecycle:null});assert.notEqual(other.id,last);other.close();
});

test('duplicating sessionStorage into a second tab changes only the joining tab ID',async()=>{
  const Channel=channels(),original=storage();
  const first=createPresenceTab({storage:original,random,Channel,lifecycle:null}),id=first.id;await tick();
  const clone=storage(original.entries());let updates=0;
  const second=createPresenceTab({storage:clone,random,Channel,lifecycle:null,onChange:()=>updates++});await tick();
  assert.equal(first.id,id);assert.notEqual(second.id,id);assert.equal(updates,1);
  const newId=second.id;second.close();
  const navigated=createPresenceTab({storage:clone,random,Channel,lifecycle:null});await tick();assert.equal(navigated.id,newId);
  first.close();navigated.close();
});

test('blocked optional sessionStorage does not break page initialization or access authentication data',()=>{
  const tab=createPresenceTab({storage:{getItem(){throw Error('denied');},setItem(){throw Error('denied');}},random,Channel:null,lifecycle:null});
  assert.match(tab.id,/^[0-9a-f-]{36}$/);tab.close();
});

test('record names format only an owned generated suffix, retaining user names, model IDs and source JSON',()=>{
  const rows=[
    {display_name:'model · internal · 2026-11-06 12:00:00',default_name:'model · internal · 2026-11-06 12:00:00',custom_name:null},
    {display_name:'用户名称 · 第一轮',default_name:'model · 2026-11-06 12:00:00',custom_name:'用户名称 · 第一轮'},
    {display_name:'旧记录 · 原文'},
  ];const before=JSON.stringify(rows);
  assert.equal(recordDisplayName(rows[0]),'model · internal / 2026-11-06 12:00:00');
  assert.equal(recordDisplayName(rows[1]),'用户名称 · 第一轮');assert.equal(recordDisplayName(rows[2]),'旧记录 · 原文');assert.equal(JSON.stringify(rows),before);
});

test('account translates limit/verified without changing records and keeps actual task text',()=>{
  const {document}=parseHTML(fs.readFileSync(new URL('../web/portal/account.html',import.meta.url),'utf8'));
  const source=fs.readFileSync(new URL('../web/portal/portal.js',import.meta.url),'utf8').replace(/^import .*;$/gm,'');
  const context=vm.createContext({document,createPresenceTab:()=>({id:'fixture-tab'}),recordDisplayName,window:{location:{assign(){}}}});
  vm.runInContext(source.slice(0,source.indexOf('session().then')),context);
  const rows=[{run_id:'a',display_name:'model · 2026-11-06 12:00:00',default_name:'model · 2026-11-06 12:00:00',status:'limit',instruction:'原始任务 · 保留'},
    {run_id:'b',custom_name:'用户 · 名称',status:'verified'}];const before=JSON.stringify(rows);context.rows=rows;
  vm.runInContext('renderRecords(rows)',context);
  assert.match(document.querySelector('#records').textContent,/达到运行上限/);assert.match(document.querySelector('#records').textContent,/已通过/);
  assert.match(document.querySelector('#records').textContent,/原始任务 · 保留/);assert.match(document.querySelector('#records').textContent,/用户 · 名称/);assert.equal(JSON.stringify(rows),before);
  assert.equal(document.querySelector('script').getAttribute('type'),'module');
});

test('Router legacy key guidance distinguishes the guest workspace and maintainer service',()=>{
  const {document}=parseHTML('<main></main>');let role='guest';
  const source=fs.readFileSync(new URL('../src/model_router.js',import.meta.url),'utf8').replace(/^import .*;$/gm,'').replace(/\bexport /g,'');
  const diagnostics=fs.readFileSync(new URL('../src/model_diagnostics.js',import.meta.url),'utf8')
    .replace(/^import .*;$/gm,'').replace(/\bexport /g,'');
  const context=vm.createContext({installRouterCatalogPicker,catalogModelLink,managedCatalogRef,document,structuredClone,workspaceSession:()=>({role})});
  vm.runInContext(diagnostics+'\n'+source,context);
  const editor=context.createRouterEditor(document.querySelector('main'));editor.load(context.routerPreset());
  assert.match(document.querySelector('[data-router=key-storage]').textContent,/旧版直连密钥保存在当前工作区/);
  assert.equal(document.querySelector('[data-field=api_key]').placeholder,'输入 API Key');
  role='maintenance';editor.load(context.routerPreset());assert.match(document.querySelector('[data-router=key-storage]').textContent,/旧版直连密钥由当前服务管理/);
});
