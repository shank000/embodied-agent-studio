import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {installBackToTop} from '../src/back_to_top.js';

function setup(){
  const {document,window,Event}=dom('<main id="page"><section id="content"></section><textarea></textarea></main><dialog><div class="tieract-config-fields"></div></dialog>');
  let sequence=0,reduced=false;const frames=new Map(),calls=[];
  Object.assign(window,{innerWidth:1280,innerHeight:800,scrollX:0,
    requestAnimationFrame:callback=>{const id=++sequence;frames.set(id,callback);return id;},
    cancelAnimationFrame:id=>frames.delete(id),
    getComputedStyle:()=>({overflowY:'auto'}),matchMedia:()=>({matches:reduced}),
    scrollTo:options=>calls.push({target:'document',...options})});
  Object.defineProperty(document,'scrollingElement',{value:document.documentElement});
  function geometry(node,{height=600,total=2000,top=0,width=1000,right=1264,bottom=720}={}){
    Object.assign(node,{clientHeight:height,scrollHeight:total,scrollTop:top,scrollLeft:0,
      getClientRects:()=>node.closest('[hidden]')?[]:[{}],
      getBoundingClientRect:()=>({width,right,bottom,top:bottom-height}),
      scrollTo:options=>calls.push({target:node,...options})});return node;
  }
  geometry(document.documentElement,{height:800,total:800,right:1280,bottom:800});
  const content=geometry(document.getElementById('content'));
  const dialog=document.querySelector('dialog'),fields=geometry(dialog.firstElementChild,{height:500,total:1400,right:1000,bottom:650});geometry(dialog,{height:600,total:600,right:1024,bottom:700});
  async function flush(){for(let i=0;i<4;i++){await Promise.resolve();const pending=[...frames.values()];frames.clear();pending.forEach(callback=>callback());}}
  const scroll=async node=>{node.dispatchEvent(new Event('scroll',{bubbles:true}));await flush();};
  const dispose=installBackToTop(document),button=document.querySelector('.tieract-back-to-top');
  return{document,window,Event,content,dialog,fields,button,calls,geometry,flush,scroll,dispose,setReduced:value=>{reduced=value;}};
}

test('back-to-top stays absent on short or barely scrolled content and returns the long active pane only',async()=>{
  const ui=setup();await ui.flush();assert.equal(ui.button.hidden,true);
  ui.geometry(ui.content,{total:900,top:250});await ui.scroll(ui.content);assert.equal(ui.button.hidden,true,'short pane');
  ui.geometry(ui.content,{total:2400,top:100});await ui.scroll(ui.content);assert.equal(ui.button.hidden,true,'near top');
  ui.content.scrollTop=450;await ui.scroll(ui.content);assert.equal(ui.button.hidden,false);
  assert.equal(ui.button.style.right,'32px');assert.equal(ui.button.style.bottom,'96px');
  ui.button.click();assert.deepEqual(ui.calls,[{target:ui.content,top:0,left:0,behavior:'smooth'}]);
  ui.content.scrollTop=0;await ui.scroll(ui.content);assert.equal(ui.button.hidden,true);
  assert.equal(installBackToTop(ui.document),ui.dispose);assert.equal(ui.document.querySelectorAll('.tieract-back-to-top').length,1);
  ui.dispose();
});

test('dialogs get their own button and reduced-motion jump without scrolling the background',async()=>{
  const ui=setup();ui.content.scrollTop=500;await ui.scroll(ui.content);assert.equal(ui.button.hidden,false);
  ui.dialog.setAttribute('open','');await ui.flush();assert.equal(ui.button.hidden,true,'background button is hidden');
  ui.fields.scrollTop=350;await ui.scroll(ui.fields);assert.equal(ui.button.hidden,false);assert.equal(ui.button.parentElement,ui.dialog);
  ui.setReduced(true);ui.button.click();assert.deepEqual(ui.calls,[{target:ui.fields,top:0,left:0,behavior:'instant'}]);
  ui.fields.scrollTop=0;await ui.scroll(ui.fields);assert.equal(ui.button.hidden,true);
  ui.dialog.removeAttribute('open');await ui.flush();ui.content.scrollTop=500;await ui.scroll(ui.content);assert.equal(ui.button.parentElement,ui.document.body);
  ui.dispose();
});

test('route changes and shorter refreshed content hide the button while scrolling text inputs does not retarget it',async()=>{
  const ui=setup();ui.content.scrollTop=500;await ui.scroll(ui.content);assert.equal(ui.button.hidden,false);
  await ui.scroll(ui.document.querySelector('textarea'));ui.button.click();assert.equal(ui.calls[0].target,ui.content);
  ui.document.getElementById('page').hidden=true;await ui.flush();assert.equal(ui.button.hidden,true);
  ui.document.getElementById('page').hidden=false;await ui.scroll(ui.content);assert.equal(ui.button.hidden,false);
  ui.content.scrollHeight=650;ui.content.append(ui.document.createElement('p'));await ui.flush();assert.equal(ui.button.hidden,true);
  ui.dispose();
});

test('document scrolling supports keyboard activation and restores focus without an extra scroll jump',async()=>{
  const ui=setup();ui.geometry(ui.document.documentElement,{height:800,total:2600,top:650,right:1280,bottom:800});await ui.scroll(ui.document);
  assert.equal(ui.button.hidden,false);
  const click=new ui.Event('click');click.detail=0;ui.button.dispatchEvent(click);
  assert.deepEqual(ui.calls,[{target:'document',top:0,left:0,behavior:'smooth'}]);
  assert.equal(ui.document.documentElement.getAttribute('tabindex'),'-1');
  ui.document.documentElement.dispatchEvent(new ui.Event('blur'));assert.equal(ui.document.documentElement.hasAttribute('tabindex'),false);
  ui.dispose();
});
