// Actual presentation callbacks with DOM fixtures; no browser, fetch or native jobs.
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
import postcss from 'postcss';
import {dom} from './dom_fixture.mjs';

const source=readFileSync(new URL('../src/main.js',import.meta.url),'utf8');
const html=readFileSync(new URL('../index.html',import.meta.url),'utf8');
const slice=(a,b)=>{assert.ok(source.indexOf(a)>=0&&source.indexOf(b)>source.indexOf(a));return source.slice(source.indexOf(a),source.indexOf(b));};
function fixture(){
 const {document,window}=dom(html.match(/<body[^>]*>([\s\S]*?)<\/body>/i)[1]);
 const calls=[];let onStatus,resolveApi;
 const scope=vm.createContext({document,window,$:s=>document.querySelector(s),
  createMainViewer:options=>{onStatus=options.onStatus;return {retry(){calls.push('viewer-retry');},status(){return {visible:false};},
   suspend(){calls.push('suspend');onStatus({visible:false,error:'',mode:'loading'});},update(){calls.push('viewer-update');}};},
  api:payload=>{calls.push(['api',payload.action]);return new Promise(resolve=>{resolveApi=resolve;});},
  poll:async()=>calls.push('poll'),toast:message=>calls.push(['toast',message]),
  location:{assign:href=>calls.push(['navigate',href])},setConnectionPhase(){},enableControls(){},
  renderResearch(){},renderRsi(){},renderHarnessPAI(){},renderMultiarm(){},renderEnvironment(){},renderSimulator(){},renderBenchmarks(){},renderBehavior(){},renderStudio(){},
 });
 vm.runInContext('let connected=true,state={ready:true},busy=false,stopPending=false,lastObservation=1,lastPollError="";'+
  slice("const frame=$('#sim-frame');",'// Pause only delivery')+
  slice('async function operate(','const angular=')+
  slice('function disconnected(','let pollPromise=')+
  slice('function connectionUnconfirmed(','const statePoller='),scope);
 const run=code=>vm.runInContext(code,scope);
 const setState=(value,online=true)=>{scope.fixtureState=value;scope.fixtureConnected=online;run('state=fixtureState;connected=fixtureConnected;');};
 return {document,scope,calls,run,setState,status:value=>onStatus(value),resolve:value=>resolveApi(value),placeholder:document.querySelector('#scene-error')};
}

test('real viewer status callback distinguishes loading/error/ready and keeps the existing image retry action',()=>{
 const f=fixture(),p=f.placeholder;
 f.status({visible:false,error:'',mode:'loading'});
 assert.equal(p.dataset.viewState,'loading');assert.equal(p.hidden,false);assert.equal(p.querySelector('strong').textContent,'正在接收主视图');assert.equal(p.querySelector('button'),null);
 f.status({visible:false,error:'JPEG decode failed <raw detail>',mode:'error'});
 assert.equal(p.dataset.viewState,'error');assert.match(p.textContent,/JPEG decode failed <raw detail>/);
 p.querySelector('button').click();assert.deepEqual(f.calls,['viewer-retry']);
 f.status({visible:false,error:'',mode:'loading'});assert.equal(p.dataset.viewState,'loading');assert.doesNotMatch(p.textContent,/decode failed/);
 f.status({visible:true,error:'',mode:'live'});assert.equal(p.dataset.viewState,'ready');assert.equal(p.hidden,true);
});

test('load, native disconnect and authentication callers replace stale tone/message without changing requests or recovery',async()=>{
 const f=fixture(),p=f.placeholder,error='same native frame failure';
 f.status({visible:false,error,mode:'error'});assert.ok(p.dataset.frameMessage);
 const loading=f.run('operate({action:"load",model:"panda"})');
 assert.equal(p.dataset.viewState,'loading');assert.equal(p.dataset.frameMessage,undefined);assert.match(p.textContent,/正在编译模型/);
 assert.deepEqual(f.calls,[['api','load']]);
 f.resolve({});await loading;assert.deepEqual(f.calls,[['api','load'],'poll','viewer-update']);
 f.status({visible:false,error,mode:'error'});assert.equal(p.dataset.viewState,'error');assert.match(p.textContent,/same native frame failure/);
 f.setState({ready:false,error:'native worker exited'});f.run('disconnected(state.error,{serviceReachable:true})');
 assert.equal(p.dataset.viewState,'error','suspend publishes loading, but cannot overwrite a disconnected error');assert.equal(p.dataset.frameMessage,undefined);assert.match(p.textContent,/native worker exited/);
 f.setState({ready:false});f.run('disconnected("环境仍在初始化，请等待完成。",{serviceReachable:true})');
 assert.equal(p.dataset.viewState,'loading');assert.match(p.textContent,/环境仍在初始化/);
 f.setState(null);f.run('disconnected("Failed to fetch")');assert.equal(p.dataset.viewState,'error');
 for(const phase of ['uncertain','offline','unauthorized','forbidden','render_error']){
  p.dataset.viewState='loading';p.dataset.frameMessage='stale message';
  f.setState(null);f.scope.failure={phase,error:'real '+phase,lastConfirmedAt:null};
  f.run('connectionUnconfirmed(failure)');assert.equal(p.dataset.viewState,'error');assert.equal(p.dataset.frameMessage,undefined);
  assert.match(p.textContent,new RegExp('real '+phase));
  f.setState({ready:true});f.status({visible:false,error:'',mode:'loading'});
  assert.equal(p.dataset.viewState,'loading');assert.match(p.textContent,/正在接收主视图/);
 }
 assert.equal(f.calls.filter(item=>Array.isArray(item)&&item[0]==='api').length,1,'presentation must not repeat POST');
});

test('initial/loading placeholder is neutral Indigo; only an explicit real error uses red',()=>{
 const css=postcss.parse(readFileSync(new URL('../src/tieract.css',import.meta.url),'utf8'));
 const rule=selector=>{const d={};css.walkRules(selector,r=>r.walkDecls(v=>{d[v.prop]=v.value;}));return d;};
 const base='body.studio-ui #scene-error';
 assert.equal(rule(base).background,'var(--indigo-2)');assert.equal(rule(base).color,'var(--slate-11)');
 assert.equal(rule(base+' strong').color,'var(--slate-12)');
 assert.equal(rule(base+'[data-view-state=error]').background,'var(--red-3)');
 assert.equal(rule(base+'[data-view-state=error]').color,'var(--red-11)');
 assert.equal(rule(base+'[data-view-state=error] strong').color,'var(--red-11)');
});

test('start button reuses the existing linear play glyph without changing identity, semantics or disabled state',()=>{
 const {document}=dom(html.match(/<body[^>]*>([\s\S]*?)<\/body>/i)[1]);
 const button=document.querySelector('#send'),owner=button.closest('form'),disabled=button.disabled,label=button.getAttribute('aria-label');
 let clicks=0;button.addEventListener('click',()=>clicks++);
 vm.runInNewContext(slice('const icons={','const $='),{document});
 assert.equal(document.querySelector('#send'),button);assert.equal(button.closest('form'),owner);
 assert.equal(button.disabled,disabled);assert.equal(button.getAttribute('aria-label'),label);assert.equal(button.getAttribute('type'),'submit');
 assert.equal(button.dataset.icon,'play');assert.equal(button.querySelector('path').getAttribute('d'),'m8 4 12 8-12 8V4Z');
 assert.equal(button.querySelector('svg').getAttribute('aria-hidden'),'true');
 button.dispatchEvent(new document.defaultView.Event('click'));assert.equal(clicks,1);
});
