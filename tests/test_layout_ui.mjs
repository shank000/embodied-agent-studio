// Real DOM nodes/events with explicit CSS visibility/rect fixtures, not a browser.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {dom} from './dom_fixture.mjs';

function fixture({columns=false,stored=null}={}) {
  const {document,window}=dom(`<button id="layout-toggle">编辑布局</button><button id="layout-reset"></button><p id="layout-status"></p>
    <section data-layout-group="scene" ${columns?'data-layout-columns="3"':''}>
      <article id="viewport-panel" data-layout-item="viewport" data-layout-name="主视图" data-layout-min-height="150" data-layout-weight="2"><input id="retained-control"></article>
      <article id="environment-panel" class="css-hidden" data-layout-item="environment" data-layout-name="环境" data-layout-weight="6"></article>
      <article id="camera-panel" data-layout-item="cameras" data-layout-name="原生相机" data-layout-weight="2"></article>
    </section>`);
  const group=document.querySelector('[data-layout-group]'),items=[...group.children],refs=new Map(items.map(n=>[n.dataset.layoutItem,n]));
  const storage=new Map(stored?[['embodied-studio.layout.v1',JSON.stringify(stored)]]:[]),writes=[];
  const observers=[];
  const nativeCreate=document.createElement.bind(document);
  document.createElement=name=>{
    const n=nativeCreate(name);
    if(name==='dialog'){n.showModal=()=>{n.open=true;};n.close=()=>{n.open=false;};}
    return n;
  };
  const style=node=>({display:node.hidden||node.classList.contains('css-hidden')?'none':node.style.display||'block',visibility:node.style.visibility||'visible',paddingTop:'0px'});
  const event=(node,name,properties={})=>{const e=new window.Event(name,{bubbles:true,cancelable:true});Object.assign(e,properties);node.dispatchEvent(e);return e;};
  const notify=node=>{for(const o of observers)if(o.target===node)o.callback();};
  const source=readFileSync(new URL('../src/layout.js',import.meta.url),'utf8').replace(/^import .*;$/gm,'').replace(/^export /gm,'');
  const scope={document,window:{innerWidth:1440,addEventListener(){}},getComputedStyle:style,
    localStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>{storage.set(k,v);writes.push(v);},removeItem:k=>storage.delete(k)},
    MutationObserver:class{constructor(callback){this.callback=callback;}observe(target){observers.push({target,callback:this.callback});}}};
  vm.runInNewContext(source+'\ninitLayout();',scope);
  document.querySelector('#layout-toggle').click();
  const order=()=>[...group.children].filter(n=>n.dataset.layoutItem).map(n=>n.dataset.layoutItem);
  const visibleOrder=()=>order().filter(id=>style(refs.get(id)).display!=='none');
  const arrow=(id,direction)=>refs.get(id).querySelector(`[data-layout-${direction}]`);
  const saved=()=>JSON.parse(storage.get('embodied-studio.layout.v1'));
  const size=id=>refs.get(id).querySelector(`[aria-label="调整${refs.get(id).dataset.layoutName}尺寸"]`).click();
  const submit=()=>event(document.querySelector('#layout-size-dialog form'),'submit');
  const transfer={setData(){},effectAllowed:'',dropEffect:''};
  function startDrag(id){return event(refs.get(id).querySelector('.layout-drag-handle'),'dragstart',{dataTransfer:transfer});}
  return {document,window,group,refs,storage,writes,style,notify,event,order,visibleOrder,arrow,saved,size,submit,startDrag,transfer};
}

test('camera forward skips a CSS-hidden middle card, retains every registered node and stores all IDs',()=>{
  const f=fixture(),hidden=f.refs.get('environment'),control=f.document.querySelector('#retained-control');
  f.arrow('cameras','previous').click();
  assert.deepEqual(f.visibleOrder(),['cameras','viewport']);
  assert.equal(f.document.querySelector('#environment-panel'),hidden);
  assert.ok(hidden.querySelector('.layout-tools'),'hidden item stays registered');
  assert.equal(f.document.querySelector('#retained-control'),control);
  assert.deepEqual(f.saved().orders.scene,f.order());
  assert.deepEqual([...f.saved().orders.scene].sort(),['cameras','environment','viewport']);
  assert.ok(f.arrow('cameras','previous').disabled);assert.ok(f.arrow('viewport','next').disabled);
  f.arrow('cameras','next').click();assert.deepEqual(f.visibleOrder(),['viewport','cameras']);
});

test('arrows use visible boundaries and update when hidden status changes without rewriting saved layout',()=>{
  const f=fixture();
  assert.ok(f.arrow('viewport','previous').disabled);assert.ok(f.arrow('cameras','next').disabled);
  assert.ok(f.arrow('environment','previous').disabled);assert.ok(f.arrow('environment','next').disabled);
  f.refs.get('cameras').hidden=true;f.notify(f.refs.get('cameras'));
  assert.ok(f.arrow('viewport','next').disabled);
  f.refs.get('environment').classList.remove('css-hidden');f.notify(f.refs.get('environment'));
  assert.equal(f.arrow('viewport','next').disabled,false);
  assert.ok(f.arrow('environment','next').disabled);assert.equal(f.writes.length,0);
});

test('hidden drag targets and hidden drag sources are rejected without saving a false move',()=>{
  const f=fixture();f.startDrag('cameras');const hidden=f.refs.get('environment');
  const over=f.event(hidden,'dragover',{dataTransfer:f.transfer,clientY:0,clientX:0});
  assert.equal(over.defaultPrevented,false);assert.equal(hidden.classList.contains('layout-drop-before'),false);
  f.event(hidden,'drop',{dataTransfer:f.transfer});assert.equal(f.writes.length,0);
  const started=f.startDrag('environment');assert.ok(started.defaultPrevented);
});

test('dragging to a visible sibling changes visual order and retains hidden registration',()=>{
  const f=fixture();for(const [i,n] of [...f.refs.values()].entries())n.getBoundingClientRect=()=>({left:0,right:400,width:400,top:i*200,bottom:i*200+180,height:180});
  f.startDrag('cameras');const target=f.refs.get('viewport');
  f.event(target,'dragover',{dataTransfer:f.transfer,clientY:0,clientX:0});
  assert.ok(target.classList.contains('layout-drop-before'));
  f.event(target,'drop',{dataTransfer:f.transfer});assert.deepEqual(f.visibleOrder(),['cameras','viewport']);
  assert.ok(f.saved().orders.scene.includes('environment'));
});

test('width dialog and applied columns use visible peers while hidden width and height settings remain exact',()=>{
  const stored={version:1,orders:{},widths:{viewport:2,environment:6,cameras:2},heights:{environment:275}};
  const f=fixture({columns:true,stored});
  assert.equal((f.group.style.getPropertyValue('--layout-columns').match(/minmax/g)||[]).length,2);
  f.size('cameras');const input=f.document.querySelector('#layout-width-input');
  assert.equal(Number(input.value),50,'camera owns half of the two visible columns');
  input.value='60';f.submit();const after=f.saved();
  assert.equal(after.widths.environment,6);assert.equal(after.heights.environment,275);
  assert.ok(Math.abs(after.widths.cameras/(after.widths.cameras+after.widths.viewport)-.6)<1e-12);
  assert.equal(after.widths.cameras+after.widths.viewport,4,'do not rescale the hidden peer when it returns');
  f.refs.get('environment').classList.remove('css-hidden');f.notify(f.refs.get('environment'));
  assert.equal((f.group.style.getPropertyValue('--layout-columns').match(/minmax/g)||[]).length,3);
  assert.equal(f.saved().widths.environment,6);
});

test('one visible column and non-column groups expose height without a meaningless width slider',()=>{
  const single=fixture({columns:true});single.refs.get('viewport').hidden=true;single.notify(single.refs.get('viewport'));single.size('cameras');
  assert.ok(single.document.querySelector('#layout-width-field').hidden);assert.ok(single.document.querySelector('#layout-width-input').disabled);
  single.document.querySelector('#layout-height-input').value='320';single.submit();
  assert.equal(single.saved().heights.cameras,320);assert.deepEqual(single.saved().widths,{});
  const vertical=fixture();vertical.size('cameras');assert.ok(vertical.document.querySelector('#layout-width-field').hidden);
});

test('restoration and reset retain the hidden item and restore the complete original order and sizes',()=>{
  const f=fixture({stored:{version:1,orders:{scene:['cameras','environment','viewport']},widths:{environment:6},heights:{environment:275}}});
  assert.deepEqual(f.order(),['cameras','environment','viewport']);
  assert.equal(f.refs.get('environment').style.getPropertyValue('--layout-height'),'275px');
  f.document.querySelector('#layout-reset').click();
  assert.deepEqual(f.order(),['viewport','environment','cameras']);
  assert.equal(f.refs.get('environment').style.getPropertyValue('--layout-height'),'');
  assert.equal(f.storage.has('embodied-studio.layout.v1'),false);
});
