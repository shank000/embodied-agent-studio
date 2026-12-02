import {createRouterEditor,routerPreset} from '../src/model_router.js';
import {setActionLabel} from '../src/action_label.js';
import {fitWorkbenchFrame,cameraBandNeedsNaturalFlow} from '../src/workbench_frame.js';
import {engineLabel} from '../src/engine_label.js';
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync,writeFileSync} from 'node:fs';
import vm from 'node:vm';
import postcss from 'postcss';
import {dom} from './dom_fixture.mjs';
import {renderRoundTimeline} from '../src/rounds.js';
import {refineWorkbench} from '../src/workbench_view.js';

test('main5 moves no physics/Agent buttons and names their distinct actions',()=>{
  const {document,before}=workspace();
  for(const id of ['step','pause','agent-one-round','agent-stop','policy-stop','send'])assert.equal(document.getElementById(id),before.get(id));
  assert.equal(document.querySelector('#step').textContent,'物理单步');
  assert.equal(document.querySelector('#step').getAttribute('aria-label'),'推进一个物理步长');
  assert.equal(document.querySelector('#agent-one-round').textContent,'Agent 单轮');
  assert.equal(document.querySelector('#agent-one-round').getAttribute('type'),'button');
  for(const button of document.querySelectorAll('.workspace-nav button'))assert.ok(button.title&&button.getAttribute('aria-label'),'collapsed labels retain full accessible navigation name and tooltip');
});

test('physics stays beneath the native viewport with original listeners and form ownership; camera tools stay separate',()=>{
  const calls=[],owned=new Map();
  const f=workspace({}, {sceneWidth:900,height:1000,mainHeight:900},document=>{
    for(const id of ['pause','step','speed','capture-observation']){
      const node=document.getElementById(id);owned.set(id,{node,form:node.closest('form')});
      node.addEventListener(id==='speed'?'change':'click',()=>calls.push(id));
    }
  });
  f.flushFrames();
  assert.equal(f.document.querySelector('#viewport').nextElementSibling,f.document.querySelector('.playback'));
  assert.equal(f.document.querySelector('.camera-heading .playback'),null);
  assert.ok(f.document.querySelector('.camera-heading #capture-observation'));
  assert.ok(f.document.querySelector('.camera-heading .studio-fold-toggle'));
  for(const [id,{node,form}] of owned){assert.equal(f.document.getElementById(id),node);assert.equal(node.closest('form'),form);node.dispatchEvent(new f.window.Event(id==='speed'?'change':'click'));}
  assert.deepEqual(calls,['pause','step','speed','capture-observation']);
});

test('an existing or asynchronously appended personal-center anchor moves once to the global header',()=>{
  for(const early of [true,false]){
    let anchor,clicks=0;
    const add=document=>{anchor=document.createElement('a');anchor.className='workspace-account-link';anchor.href='/account';anchor.textContent='个人中心';anchor.addEventListener('click',event=>{event.preventDefault();clicks++;});document.querySelector('.page-heading').append(anchor);};
    const f=workspace({},null,early?add:()=>{});
    if(!early){add(f.document);f.notify(f.document.querySelector('.page-heading'));}
    f.notify(f.document.querySelector('.page-heading'));
    assert.equal(f.document.querySelector('.header-right .workspace-account-link'),anchor);
    assert.equal(f.document.querySelectorAll('.workspace-account-link').length,1);
    assert.equal(anchor.getAttribute('href'),'/account');anchor.click();assert.equal(clicks,1);
    for(const id of ['layout-toggle','layout-reset','reset'])assert.ok(f.document.querySelector('.shell-page-actions').contains(f.document.getElementById(id)),id+' stays with workbench');
  }
});

test('visible saved column weights stay aligned when a library item is CSS-hidden and later revealed',()=>{
  const f=workspace(),area=f.document.querySelector('#workspace-view'),library=f.document.querySelector('.library');
  library.style.display='none';area.style.setProperty('--layout-columns','minmax(320px,45fr) minmax(280px,40fr)');f.notify(area,'style');
  assert.equal(area.style.getPropertyValue('--tieract-columns'),'minmax(320px,45fr) minmax(280px,40fr)');
  library.style.removeProperty('display');f.document.body.classList.add('layout-editing');
  f.document.querySelector('#studio-resources').click();
  area.style.setProperty('--layout-columns','minmax(210px,15fr) minmax(320px,45fr) minmax(280px,40fr)');f.notify(area,'style');
  assert.equal(area.style.getPropertyValue('--tieract-columns'),'minmax(210px,15fr) minmax(320px,45fr) minmax(280px,40fr)');
});

test('horizontal native cameras and original playback persist across widths, collapse and custom order',()=>{
 const geometry={sceneWidth:900,height:1000,mainHeight:900};
 const {document,before,notify,flushFrames}=workspace({dockHeight:420},geometry);
 const scene=document.querySelector('.scene-column'),root=document.querySelector('#workspace-view');
 const camera=document.querySelector('#camera-panel'),viewport=document.querySelector('.viewport-panel');
 for(const width of [900,650,568]){
  geometry.sceneWidth=width;notify(scene,'class');flushFrames();
  assert.equal(scene.classList.contains('studio-camera-rail'),false);
  assert.equal(document.querySelector('#viewport').nextElementSibling,document.querySelector('.playback'));
  const h=parseFloat(root.style.getPropertyValue('--studio-image-height')),w=parseFloat(root.style.getPropertyValue('--studio-image-width'));
  assert.equal(w/h,1.5);assert.ok(w<=width);
 }
 camera.classList.add('studio-cameras-collapsed');notify(camera,'class');flushFrames();
 assert.equal(document.querySelector('.playback').parentElement,viewport);
 camera.classList.remove('studio-cameras-collapsed');camera.hidden=true;notify(camera,'class');flushFrames();
 assert.equal(document.querySelector('.playback').parentElement,viewport,'hidden cameras never own playback');camera.hidden=false;
 scene.insertBefore(camera,viewport);scene.classList.add('layout-arranged');notify(scene,'class');flushFrames();
 assert.equal(scene.classList.contains('layout-custom-columns'),false);assert.equal(document.body.classList.contains('studio-screen-frame'),false);
 assert.equal(camera.nextElementSibling,viewport);assert.equal(root.style.getPropertyValue('--studio-workspace-height'),'');
 scene.classList.remove('layout-arranged');root.classList.add('layout-custom-columns');notify(root,'class');flushFrames();
 assert.equal(document.body.classList.contains('studio-screen-frame'),false);
 document.querySelector('#studio-dock-focus').click();flushFrames();
 assert.ok(document.querySelector('.studio-dock-heading').contains(before.get('agent-stop')));
 document.querySelector('#studio-dock-focus').click();flushFrames();
 assert.equal(document.querySelector('#studio-dock').style.getPropertyValue('--studio-dock-height'),'420px');
 for(const id of ['camera-front','camera-side','camera-wrist','sim-frame'])assert.equal(document.getElementById(id),before.get(id));
});

function workspace(prefs={},geometry=null,beforeInit=()=>{}) {
  // Use the real body once; wrapping a complete HTML document creates nested
  // html/body trees in LinkeDOM, unlike the browser's document parser.
  const markup=readFileSync(new URL('../index.html',import.meta.url),'utf8');
  const {window,document}=dom(markup.match(/<body[^>]*>([\s\S]*?)<\/body>/i)[1]);
  document.body.className=markup.match(/<body[^>]*class="([^"]*)"/i)[1];
  // These nodes are created by main.js before studio initialization in production.
  const poster=document.createElement('img');poster.id='sim-poster';poster.hidden=true;document.querySelector('#sim-frame').before(poster);
  const budget=document.createElement('details');budget.id='agent-execution-budget';budget.innerHTML='<summary>单动作执行保护 / 墙钟时间</summary><input id="agent-action-timeout" type="number" value="600"><input id="agent-action-stall" type="number" value="45">';document.querySelector('#command-form').append(budget);
  const manual=document.createElement('section');manual.id='manual-view';manual.innerHTML='<aside class="manual-index"></aside>';document.body.append(manual);
  const manualButton=document.createElement('button');manualButton.dataset.page='manual';document.querySelector('.workspace-nav').append(manualButton);
  const bench=document.createElement('button');bench.type='button';bench.className='secondary';bench.dataset.page='benchmarks';document.querySelector('.workspace-nav').append(bench);
  beforeInit(document);
  const navigationBefore=new Map([...document.querySelectorAll('.workspace-nav [data-page]')].map(node=>[node.dataset.page,node]));
  const before=new Map([...document.querySelectorAll('[id]')].map(node=>[node.id,node]));
  const configBefore=[...document.querySelectorAll('#agent-config-form input,#agent-config-form select,#agent-config-form textarea,#agent-config-form button,#agent-config-form .config-help')].map(node=>({node,html:node.outerHTML}));
  const storage=new Map([['embodiworks.studio-display.v1',JSON.stringify(prefs)]]);
  // Invoke registered observers explicitly: LinkeDOM does not model browser
  // observer filters, layout, scrolling, focus rings or rendered pixels.
  const observations=[],measurements=[];
  const Observer=class{constructor(callback){this.callback=callback;}observe(target,options){observations.push({target,options,callback:this.callback});}takeRecords(){return [];}};
  const notify=(target,attribute)=>{for(const entry of observations){if((entry.target===target||(entry.options.subtree&&entry.target.contains(target)))&&(!attribute||!entry.options.attributeFilter||entry.options.attributeFilter.includes(attribute)))entry.callback();}};
  const frames=[];
  Object.defineProperty(document.querySelector('main'),'clientHeight',{value:geometry?.mainHeight??900});
  if(geometry){
    const scene=document.querySelector('.scene-column'),panel=document.querySelector('.viewport-panel'),cameras=document.querySelector('#camera-panel');
    Object.defineProperty(scene,'clientWidth',{get:()=>geometry.sceneWidth});
    Object.defineProperty(panel,'clientWidth',{get:()=>geometry.sceneWidth-(scene.classList.contains('studio-camera-rail')?(parseFloat(document.querySelector('#workspace-view').style.getPropertyValue('--studio-camera-rail-width'))||180)+12:0)});
    cameras.getBoundingClientRect=()=>({height:scene.classList.contains('studio-camera-rail')?510:210});
    document.querySelector('.viewport-header').getBoundingClientRect=()=>({height:40});
    document.querySelector('.playback').getBoundingClientRect=()=>({height:40});
  }
  const globals={fitWorkbenchFrame,cameraBandNeedsNaturalFlow,setActionLabel,requestAnimationFrame:callback=>frames.push(callback),engineLabel,document,window,MutationObserver:Observer,ResizeObserver:class{constructor(callback){this.callback=callback;}observe(target){measurements.push({target,callback:this.callback});}},
    // Explicit zero-spacing measurements for event/scroll contracts, not pixels.
    getComputedStyle:node=>({paddingTop:'0',paddingBottom:'0',rowGap:'0',marginTop:'0',marginBottom:'0',display:node.hidden?'none':node.style.display||'block',visibility:node.style.visibility||'visible',...(geometry?.contentBudget?(
      node.matches('main')?{paddingTop:'10px',paddingBottom:'10px',rowGap:'12px'}:
      node.matches('.viewport-panel')?{borderTopWidth:'0',borderBottomWidth:'0'}:
      node.matches('.scene-column')?{rowGap:node.classList.contains('studio-camera-rail')?'0':'8px',borderTopWidth:'.5px',borderBottomWidth:'.5px'}:
      node.matches('.workspace>.agent')?{paddingTop:'8px',paddingBottom:'8px',borderTopWidth:'.5px',borderBottomWidth:'.5px'}:
      node.matches('#command')?{paddingTop:'8px',paddingBottom:'8px',fontSize:'14px',lineHeight:'21px'}:
      node.matches('.tieract-command-heading')?{marginBottom:'4px'}:
      node.matches('#command-form')?{rowGap:'8px'}:
      node.matches('.tieract-verdict')?{marginTop:'6px'}:{}):{})}),
    Option:function(label,value){const option=document.createElement('option');option.textContent=label;option.value=value;return option;},
    localStorage:{getItem:key=>storage.get(key),setItem:(key,value)=>storage.set(key,value)},
    matchMedia:()=>({matches:Boolean(geometry),addEventListener(){}}),innerHeight:geometry?.height??900,innerWidth:geometry?.width??1280,
    initCameraViewer:()=>{},refineWorkbench:()=>refineWorkbench()};
  Object.assign(globalThis,{document,MutationObserver:Observer});
  const source=readFileSync(new URL('../src/studio.js',import.meta.url),'utf8').replace(/^import .*;$/gm,'').replace(/^export /gm,'');
  vm.runInNewContext(source+'\ninitStudio();',globals,{timeout:3000});
  if(geometry?.contentBudget){
    // Supplied CSS/Root geometry, not a browser renderer. Model only the box
    // inputs consumed by the actual studio callbacks, including fitted sizes.
    const area=document.querySelector('#workspace-view'),dock=document.querySelector('#studio-dock');
    const cameraHeight=()=>document.querySelector('#camera-panel').classList.contains('studio-cameras-collapsed')?0:
      parseFloat(area.style.getPropertyValue('--studio-camera-height'))||Math.max(120,Math.min(170,geometry.height*.16));
    for(const [selector,height] of Object.entries({'.page-heading':28,'#tieract-context':42,'.viewport-header':36,'.playback':36.5,
      '.agent-heading':36,'.control-tabs':42,'.tieract-config':72,
      '.tieract-command-heading':28,'.tieract-command-fields':96,'#command-form .agent-run-status':44,'.tieract-command-scroll':220,'.tieract-run-actions':42,'.tieract-verdict':32}))
      document.querySelector(selector).getBoundingClientRect=()=>({height});
    document.querySelector('.camera-grid figure>div').getBoundingClientRect=()=>({height:cameraHeight()});
    const cameraGridHeight=()=>{
      if(document.querySelector('.scene-column').classList.contains('studio-camera-rail'))return 3*cameraHeight()+16;
      if(!geometry.measureWrapping||cameraHeight()===0)return cameraHeight();
      // Explicit CSS-budget fixture for this regression, not browser geometry.
      const width=geometry.sceneWidth-16,frame=Math.min(width,Math.max(130,(width-20)/3),cameraHeight()*1.5);
      const perRow=Math.max(1,Math.floor((width+10+1e-8)/(frame+10)));
      const rows=Math.ceil(document.querySelector('.camera-grid').children.length/perRow);
      return rows*frame/1.5+Math.max(0,rows-1)*10;
    };
    document.querySelector('.camera-grid').getBoundingClientRect=()=>({height:cameraGridHeight()});
    document.querySelector('.camera-heading').getBoundingClientRect=()=>({height:34});
    document.querySelector('#camera-panel').getBoundingClientRect=()=>({height:34+cameraGridHeight()+(document.querySelector('.scene-column').classList.contains('studio-camera-rail')?0:4)});
    dock.getBoundingClientRect=()=>{
      const focused=document.body.classList.contains('studio-dock-focused');
      const height=focused?parseFloat(dock.style.getPropertyValue('--studio-dock-focus-height'))||500:
        document.body.classList.contains('studio-content-fit')?parseFloat(dock.style.getPropertyValue('--studio-auto-dock-height')):
        parseFloat(dock.style.getPropertyValue('--studio-dock-height'))||Math.max(200,Math.min(320,geometry.height*.24+16));
      const top=focused?116:116+(parseFloat(area.style.getPropertyValue('--studio-workspace-height'))||0)+12;
      return {height,top,bottom:top+height};
    };
  }
  const flushFrames=()=>{let count=0;while(frames.length){assert.ok(++count<50,'layout callback queue settles');frames.shift()();}};
  return {document,window,before,configBefore,navigationBefore,notify,storage,flushFrames,measure:target=>{for(const r of measurements)if(r.target===target)r.callback();},render:state=>globals.renderStudio(state)};
}

for(const [width,height,sceneWidth] of [[2560,1392,1328],[1600,1000,975],[1440,900,863],[1287,1400,745]])for(const pane of ['evaluation','events']){
 test(`default ${pane} content stays inside ${width}x${height} after actual reading/restore handlers`,()=>{
  const f=workspace({}, {width,sceneWidth,height,mainHeight:height-52,contentBudget:true});
  const {document,render,flushFrames,before,notify,storage}=f,area=document.querySelector('#workspace-view'),dock=document.querySelector('#studio-dock');
  const state={ready:true,paused:true,agent:{},policy:{},evaluation:{success:false},events:[{id:1,message:'native engine initialized'}]};
  const original=JSON.stringify(state),command=before.get('command');command.value='原始任务指令，不改写';
  render(state);flushFrames();assert.equal(document.querySelector('#studio-pane-evaluation').hidden,false);
  document.querySelector('#studio-tab-timeline').click();flushFrames();const idleImage=area.style.getPropertyValue('--studio-image-height');
  document.querySelector('#studio-tab-'+pane).click();flushFrames();
  const stable=()=>({work:area.style.getPropertyValue('--studio-workspace-height'),image:area.style.getPropertyValue('--studio-image-height'),
    camera:area.style.getPropertyValue('--studio-camera-height'),dock:dock.getBoundingClientRect().height});
  const fitted=stable();assert.equal(document.body.classList.contains('studio-content-fit'),true);
  assert.ok(dock.getBoundingClientRect().bottom<=height-10,'content dock bottom, including main padding, must fit the real viewport boundary');
  assert.equal(fitted.dock,Math.min(270,Math.round(height*.24+16)));assert.ok(parseFloat(fitted.camera)>=100);
  const focus=document.querySelector('#studio-dock-focus');
  for(let n=0;n<3;n++){
    focus.click();flushFrames();assert.equal(document.body.classList.contains('studio-content-fit'),false);
    assert.ok(before.get('agent-stop').closest('.studio-dock-heading'));
    focus.click();flushFrames();assert.equal(document.body.classList.contains('studio-content-fit'),true);
    assert.deepEqual(stable(),fitted);assert.ok(dock.getBoundingClientRect().bottom<=height-10);
    assert.ok(before.get('agent-stop').closest('.tieract-run-actions'));
    notify(area,'class');flushFrames();assert.deepEqual(stable(),fitted,'observer remeasurement does not shrink camera/evidence again');
  }
  assert.equal(command.value,'原始任务指令，不改写');assert.equal(JSON.stringify(state),original);
  assert.equal(JSON.parse(storage.get('embodiworks.studio-display.v1')).dockHeight,undefined,'automatic fit is not saved as a manual height');
  document.querySelector('#studio-tab-timeline').click();flushFrames();
  assert.equal(document.body.classList.contains('studio-content-fit'),true);
  assert.equal(area.style.getPropertyValue('--studio-image-height'),idleImage,'returning to empty evidence preserves the same viewport geometry');
  assert.equal(document.querySelector('.scene-column').classList.contains('studio-camera-rail'),false);
 });
}

test('running stop stays in the original fixed action row, while manual height immediately exits default content fit',()=>{
 const f=workspace({}, {sceneWidth:863,height:900,mainHeight:848,contentBudget:true});
 const {document,window,render,before,flushFrames,storage}=f,dock=document.querySelector('#studio-dock');
 render({ready:true,paused:false,agent:{active:true,status:'executing'},policy:{}});flushFrames();
 assert.equal(document.body.classList.contains('studio-content-fit'),true);
 const stop=before.get('agent-stop');assert.equal(stop.closest('.tieract-command-fields'),null);assert.equal(stop.closest('.tieract-command-secondary'),null);
 assert.equal(stop.closest('.tieract-run-actions').closest('form').id,'command-form');
 let stopped=0;stop.addEventListener('click',()=>stopped++);stop.click();assert.equal(stopped,1);
 const prior=dock.getBoundingClientRect().height,grip=document.querySelector('.studio-dock-grip');
 const e=new window.Event('keydown',{bubbles:true});Object.defineProperty(e,'key',{value:'ArrowUp'});grip.dispatchEvent(e);flushFrames();
 assert.equal(document.body.classList.contains('studio-content-fit'),false,'manual resize must override the auto height even before a ResizeObserver size change');
 assert.equal(dock.style.getPropertyValue('--studio-dock-height'),`${prior+24}px`);
 assert.equal(JSON.parse(storage.get('embodiworks.studio-display.v1')).dockHeight,prior+24);
 const focus=document.querySelector('#studio-dock-focus');focus.click();flushFrames();focus.click();flushFrames();
 assert.equal(dock.style.getPropertyValue('--studio-dock-height'),`${prior+24}px`);
 assert.equal(document.body.classList.contains('studio-content-fit'),false);
});

test('refined workbench preserves existing controls, listener ownership and task submission',()=>{
  const {document,window,before}=workspace();
  for(const [id,node] of before) assert.ok(document.getElementById(id)===node,`existing control ${id} stays connected`);
  assert.equal(document.querySelector('#send').closest('form').id,'command-form');
  assert.equal(document.querySelector('#send').getAttribute('type'),'submit');
  const actions=document.querySelector('.tieract-run-actions'),fields=document.querySelector('.tieract-command-fields'),secondary=document.querySelector('.tieract-command-secondary');
  assert.ok(fields.nextElementSibling===document.querySelector('.agent-run-status'));assert.ok(secondary.previousElementSibling===actions);
  assert.ok(actions.previousElementSibling===document.querySelector('.agent-run-status'),'original status and actions stay adjacent');
  assert.equal(actions.closest('form').id,'command-form');assert.equal(fields.parentElement.className,'tieract-command-scroll');
  assert.ok(secondary.contains(document.querySelector('#agent-record-video')));assert.ok(document.querySelector('#command-form').contains(document.querySelector('#agent-status')));assert.equal(document.querySelector('#agent-status').closest('.tieract-command-fields'),null);
  assert.equal(document.querySelector('#agent-one-round').getAttribute('type'),'button');
  assert.equal(document.querySelector('#agent-one-round').closest('form').id,'command-form');
  let opened=0;document.querySelector('#agent-settings').addEventListener('click',()=>opened++);
  document.querySelector('[aria-label="配置模型连接与 Router"]').dispatchEvent(new window.Event('click'));
  assert.equal(opened,1,'model entry uses the existing config handler');
  assert.ok(document.querySelector('.workspace-nav [data-page="manual"]'),'manual retains the original navigation owner');
});

test('all navigation items share fixed icon and text columns despite the benchmark action-button class',()=>{
  const {document,navigationBefore}=workspace();
  const pages=['workspace','rsi','comparison','logs','benchmarks','skills','manual'];
  assert.ok(navigationBefore.get('benchmarks').classList.contains('secondary'),'fixture retains the real benchmark factory class');
  const labels=[];
  for(const page of pages){
    const button=document.querySelector(`.workspace-nav [data-page="${page}"]`);
    assert.ok(button===navigationBefore.get(page),'existing navigation node remains attached');
    assert.deepEqual([...button.children].map(node=>node.tagName.toLowerCase()),['svg','span']);
    labels.push(button.lastElementChild.textContent);
    assert.ok(button.title);assert.ok(button.getAttribute('aria-label'));assert.equal(button.firstElementChild.getAttribute('aria-hidden'),'true');
  }
  assert.deepEqual(labels,['工作台','智能体工作流','方法对比','结果分析','官方基准','技能库','使用手册']);
  const rules=[];postcss.parse(readFileSync(new URL('../src/tieract.css',import.meta.url),'utf8')).walkRules(rule=>{
    if(rule.selector==='body.studio-ui .workspace-nav button')rules.push({media:rule.parent.type==='atrule'?rule.parent.params:null,style:Object.fromEntries(rule.nodes.filter(n=>n.type==='decl').map(n=>[n.prop,n.value]))});
  });
  const full=rules.find(rule=>!rule.media).style,narrow=rules.find(rule=>rule.media==='(max-width:1000px)').style;
  assert.equal(full.display,'grid');assert.equal(full['grid-template-columns'],'20px minmax(0,1fr)');assert.equal(full['justify-content'],'start');assert.equal(full['justify-items'],'start');
  assert.equal(full['min-width'],'0');assert.equal(full.width,'100%');
  assert.equal(narrow['grid-template-columns'],'20px');assert.equal(narrow['justify-content'],'center');assert.equal(narrow.gap,'0');
  assert.ok(rules.every(rule=>!Object.keys(rule.style).some(key=>key.startsWith('margin'))),'alignment never relies on per-item offsets');
  const hoverRules=[];postcss.parse(readFileSync(new URL('../src/tieract.css',import.meta.url),'utf8')).walkRules(rule=>{
    if(rule.selector.includes('.workspace-nav button')&&rule.selector.includes(':hover'))hoverRules.push(rule);
  });
  const selected=hoverRules.find(rule=>rule.selectors.includes('body.studio-ui .workspace-nav button.selected:hover:not(:disabled)'));
  assert.ok(selected,'selected hover explicitly outranks the generic secondary action-button hover');
  assert.equal(selected.nodes.find(node=>node.prop==='color').value,'var(--indigo-11)');
  assert.equal(selected.nodes.find(node=>node.prop==='background').value,'var(--indigo-3)');
});

test('layout and display menus are keyboard dismissible without issuing simulation actions',()=>{
  const {document,window}=workspace();
  const menu=document.querySelector('.tieract-display-menu');menu.open=true;
  let simulationChanges=0;document.querySelector('#gravity').addEventListener('change',()=>simulationChanges++);
  const event=new window.Event('keydown',{bubbles:true});Object.defineProperty(event,'key',{value:'Escape'});menu.dispatchEvent(event);
  assert.equal(menu.open,false);
  assert.equal(simulationChanges,0);
  assert.equal(document.querySelector('#gravity').hasAttribute('checked'),true);
  assert.equal(document.querySelector('.tieract-display-menu #show-contacts').id,'show-contacts');
  assert.equal(document.querySelector('.tieract-layout-menu #layout-toggle').id,'layout-toggle');
  assert.equal(document.querySelector('#pause').closest('.scene-column'),document.querySelector('.scene-column'));
  menu.open=true;const leave=new window.Event('focusout');Object.defineProperty(leave,'relatedTarget',{value:document.querySelector('#pause')});menu.dispatchEvent(leave);
  assert.equal(menu.open,false,'tabbing away dismisses the menu');
});

test('ordinary environment instructions and running lock stay in their original drawer; one progress owner exposes real loading/errors',()=>{
  const {document,window,notify}=workspace();const card=document.querySelector('#simulator-card'),message=document.querySelector('#simulator-message'),lock=document.querySelector('#simulator-lock'),feedback=document.querySelector('.tieract-context-feedback');
  const originalText=message.textContent;
  assert.ok(card.contains(message));assert.ok(card.contains(lock));assert.equal(document.querySelector('.tieract-context-instruction'),null,'no duplicate copy');
  const scope=vm.createContext({document,window,MutationObserver:globalThis.MutationObserver,setInterval(){},Date,request(){throw new Error('no load expected');},snapshot:{}});
  vm.runInContext(readFileSync(new URL('../src/loading_progress.js',import.meta.url),'utf8').replace(/\bexport /g,''),scope);
  vm.runInContext('initLoadingProgress({request,getState:()=>snapshot})',scope);
  assert.equal(message.parentElement,feedback,'initial catalog loading remains visible');
  card.setAttribute('aria-busy','false');notify(card,'aria-busy');message.textContent='选择环境后点击加载；切换会重置当前仿真。';lock.hidden=false;
  assert.ok(card.contains(message));assert.ok(card.contains(lock));assert.ok(!feedback.contains(message));
  scope.snapshot.load_operation={id:'load',status:'running',stage:'scene',elapsed_s:1};vm.runInContext('renderLoadingProgress(snapshot)',scope);
  assert.equal(message.closest('details').className,'loading-details');assert.equal(document.querySelector('#loading-progress').parentElement.id,'tieract-context');
  message.classList.add('error');message.textContent='真实 · 诊断错误\n堆栈 <native>';notify(message,'class');assert.equal(message.parentElement,feedback);assert.match(feedback.textContent,/堆栈 <native>/);
  scope.snapshot.load_operation.status='succeeded';vm.runInContext('renderLoadingProgress(snapshot)',scope);assert.equal(message.parentElement,feedback,'unresolved error is never hidden by success metadata');
  message.classList.remove('error');notify(message,'class');assert.ok(card.contains(message));assert.equal(document.querySelectorAll('#simulator-message').length,1);
  assert.ok(feedback.contains(document.querySelector('#simulator-diagnostic')));assert.ok(originalText);
});

test('Harness/model entries mirror disabled state, expose full names and focus their own configuration fields',()=>{
  const {document,window,notify}=workspace();const settings=document.querySelector('#agent-settings');
  const model=document.querySelector('[aria-label="配置模型连接与 Router"]'),dialog=document.querySelector('#agent-config-dialog');
  let opens=0,focused='';settings.addEventListener('click',()=>opens++);
  for(const id of ['config-model','config-harness'])document.getElementById(id).focus=()=>{focused=id;};
  settings.disabled=true;notify(settings,'disabled');assert.equal(model.disabled,true);
  model.dispatchEvent(new window.Event('click'));assert.equal(opens,0);
  settings.disabled=false;notify(settings,'disabled');assert.equal(model.disabled,false);
  const source=document.querySelector('#agent-model-name');source.textContent='organization/very-long-model-name-with-routing-profile';notify(source);
  assert.ok(model.title.includes(source.textContent));
  model.click();dialog.open=true;notify(dialog,'open');assert.equal(opens,1);assert.equal(focused,'config-model');
  dialog.open=false;settings.click();dialog.open=true;notify(dialog,'open');assert.equal(focused,'config-harness');
});

test('active stop controls stay adjacent to Agent actions and physics status stays independent',()=>{
  const {document,render}=workspace();const stop=document.querySelector('#agent-stop'),policy=document.querySelector('#policy-stop');
  assert.ok(stop.closest('.tieract-run-actions'));assert.ok(policy.closest('.tieract-run-actions'));
  render({ready:true,paused:true,agent:{active:true},policy:{active:false}});
  assert.equal(stop.hidden,false);assert.equal(policy.hidden,true);assert.equal(document.querySelector('#studio-physics').textContent,'物理暂停');
  render({ready:true,paused:false,agent:{active:false},policy:{active:true}});
  assert.equal(stop.hidden,true);assert.equal(policy.hidden,false);assert.equal(document.querySelector('#studio-physics').textContent,'物理运行');
  const css=readFileSync(new URL('../src/tieract.css',import.meta.url),'utf8');
  assert.match(css,/\.agent-heading\{position:sticky;top:0/,'sticky applies to the whole heading, not a child bounded by it');
});

test('connection and Agent dot attributes mirror real states without changing errors, records or actions',()=>{
  const {document,render}=workspace(),connection=document.querySelector('#connection'),status=document.querySelector('.agent-run-status');
  const message=document.querySelector('#agent-message');message.textContent='Codex capacity 原始错误 · 保留';
  for(const value of ['idle','loading','executing','error','failed','repair_paused','unverified','model_done','verified','stopped']){
    const state={ready:true,paused:true,backend_switching:false,agent:{status:value,active:false,message:message.textContent,run_id:'user-record'},policy:{active:false}};
    const before=JSON.stringify(state);render(state);
    assert.equal(connection.dataset.ready,'true');assert.equal(connection.dataset.switching,'false');assert.equal(status.dataset.status,value);
    assert.equal(message.textContent,'Codex capacity 原始错误 · 保留');assert.equal(JSON.stringify(state),before);
  }
  render({ready:true,backend_switching:true,agent:{status:'loading'}});assert.equal(connection.dataset.switching,'true');
  render({ready:false,agent:{status:'error'}});assert.equal(connection.dataset.ready,'false');
  const css=readFileSync(new URL('../src/tieract.css',import.meta.url),'utf8');
  assert.match(css,/#connection\[data-ready=true\]\[data-switching=false\] i\{background:var\(--jade-9\)/);
  assert.match(css,/\[data-status=error\][^}]*background:var\(--red-9\)/);
  assert.match(css,/\[data-status=loading\][^}]*background:var\(--amber-9\)/);
});

test('saved layout order and relative widths survive a hidden library drawer and edit mode',()=>{
  const {document,notify}=workspace({density:'compact',dockExpanded:true});
  assert.equal(document.body.dataset.density,'compact');assert.equal(document.querySelector('#studio-dock').classList.contains('studio-dock-collapsed'),false);
  const area=document.querySelector('#workspace-view'),agent=document.querySelector('.workspace>.agent');
  area.prepend(agent);area.style.setProperty('--layout-columns','minmax(280px, 40fr) minmax(210px, 15fr) minmax(320px, 45fr)');notify(area,'style');
  assert.equal(area.style.getPropertyValue('--tieract-columns'),'minmax(280px, 40fr) minmax(320px, 45fr)');
  document.body.classList.add('layout-editing');document.querySelector('#studio-resources').click();notify(document.body,'class');
  assert.equal(area.style.getPropertyValue('--tieract-columns'),'minmax(280px, 40fr) minmax(210px, 15fr) minmax(320px, 45fr)');
  assert.equal(area.firstElementChild,agent);
});

test('camera explanations remain accessible in the manual and real verdict text is preserved',()=>{
  const {document,notify}=workspace();const camera=document.querySelector('#camera-description');
  assert.ok(camera.closest('#manual-view'));assert.ok(camera.closest('details').querySelector('summary'));
  const source=document.querySelector('#evaluation-result'),label=document.querySelector('#tieract-verdict-label');
  assert.equal(label.textContent,source.textContent);
  source.textContent='尚未满足物理判据';source.className='result-pill error';notify(source);
  assert.equal(label.textContent,'尚未满足物理判据');assert.ok(label.classList.contains('error'));
  source.textContent='物理验收通过';source.className='result-pill success';notify(source);
  assert.equal(label.textContent,'物理验收通过');assert.ok(label.classList.contains('success'));assert.equal(label.classList.contains('error'),false);
  document.querySelector('.tieract-verdict').click();assert.equal(document.querySelector('#studio-tab-evaluation').getAttribute('aria-selected'),'true');
});

test('disconnect placeholder keeps the original reason and retry while moving display controls out of its area',()=>{
  const {document,notify}=workspace();const placeholder=document.querySelector('#scene-error');
  const display=document.querySelector('.tieract-display-menu'),panel=document.querySelector('.viewport-panel');
  const retry=document.createElement('button');retry.textContent='重新连接';let retries=0;retry.addEventListener('click',()=>retries++);
  const title=document.createElement('strong');title.textContent='仿真服务未连接';
  const reason=document.createElement('p');reason.textContent='signal timed out';placeholder.replaceChildren(title,reason,retry);
  placeholder.hidden=false;notify(placeholder,'hidden');
  assert.ok(panel.classList.contains('tieract-viewer-unavailable'));
  assert.ok(display.closest('.viewport-header'));assert.equal(display.closest('#viewport'),null);
  assert.equal(title.textContent,'仿真服务未连接');assert.equal(reason.textContent,'signal timed out');
  assert.equal(placeholder.contains(retry),true);assert.equal(retries,0,'presentation does not request a retry');
  retry.click();assert.equal(retries,1,'existing retry listener stays attached');
  reason.textContent='原生资源加载失败：'+ 'unchanged-original-diagnostic/'.repeat(80);notify(placeholder,'hidden');
  assert.equal(reason.textContent,'原生资源加载失败：'+ 'unchanged-original-diagnostic/'.repeat(80));
  const css=readFileSync(new URL('../src/tieract.css',import.meta.url),'utf8');
  assert.match(css,/\.tieract-viewer-unavailable #scene-error\{position:relative;inset:auto;width:100%/);
  assert.match(css,/\.tieract-viewer-unavailable \.playback\{position:static;transform:none/);
  assert.match(css,/#scene-error\{[^}]*overflow-wrap:anywhere/);
});

test('stale FPS is unavailable during disconnect/loading and real values return after reconnection without changing camera observations',()=>{
  const {document,notify}=workspace();const placeholder=document.querySelector('#scene-error'),fps=document.querySelector('#fps'),display=document.querySelector('#tieract-fps');
  const camera=document.querySelector('#camera-front');camera.src='data:image/jpeg;base64,test-only-last-observation';camera.hidden=false;
  const beforeCamera=camera.outerHTML;const select=document.querySelector('#simulator-select');
  const pending=document.createElement('option');pending.value='omnigibson';pending.textContent='BEHAVIOR';select.append(pending);select.value='omnigibson';
  for(const rate of [30,29,31]){
    fps.textContent=`${rate} FPS`;notify(fps);placeholder.hidden=false;notify(placeholder,'hidden');
    assert.equal(display.textContent,'FPS 不可用');assert.equal(fps.textContent,`${rate} FPS`);
    assert.equal(fps.hidden,true,'legacy source stays writable but stale value is not displayed');
    placeholder.hidden=true;notify(placeholder,'hidden');
    assert.equal(display.textContent,`${rate} FPS`);assert.ok(document.querySelector('.viewport-header .tieract-viewer-tools>.tieract-display-menu'));
    assert.equal(document.querySelector('.viewport-panel').classList.contains('tieract-viewer-unavailable'),false);
  }
  assert.equal(camera.outerHTML,beforeCamera);assert.equal(select.value,'omnigibson','pending engine selection is never rewritten or loaded');
});

test('config dialog keeps fields in their form, tutorials accessible in the manual and actions outside the scroller',()=>{
  const {document,window,configBefore}=workspace();const form=document.querySelector('#agent-config-form');
  const fields=form.querySelector('.tieract-config-fields'),actions=form.querySelector('.tieract-config-actions');
  const apply=document.querySelector('#apply-agent-config'),close=document.querySelector('#close-agent-config');
  for(const {node,html} of configBefore){assert.equal(node.outerHTML,html,`field/help ${node.id||node.tagName} is unchanged`);if(['harness-help','harness-mode-help','config-rounds-help'].includes(node.id))assert.ok(node.closest('#manual-view'),'tutorial remains in existing manual');else assert.ok(node.closest('form')===form,'control keeps form owner');}
  assert.equal(apply.closest('footer'),actions);assert.equal(apply.getAttribute('type'),'submit');
  assert.equal(fields.contains(apply),false);assert.equal(fields.contains(close),false);
  assert.equal(close.closest('header').className,'tieract-config-header');
  assert.equal(fields.nextElementSibling,actions);assert.ok(actions.contains(document.querySelector('#config-error')));
  const rounds=document.querySelector('#config-rounds').closest('label'),mode=document.querySelector('#config-harness-mode').closest('label');
  assert.ok(mode.nextElementSibling===rounds,'round limit stays beside the execution mode');
  assert.ok(rounds.parentElement===fields,'round budget remains available when the single-model fields are disabled by Router');
  const model=document.querySelector('#config-model').closest('label'),read=document.querySelector('#refresh-model-capabilities').parentElement;
  assert.ok(model.nextElementSibling===read,'capability lookup sits beside the model');
  assert.ok(model.parentElement===read.parentElement&&model.parentElement.classList.contains('tieract-single-model'));
  const router=document.querySelector('#probability-router-editor');router.innerHTML='<fieldset><input name="test-only-router-target" value="original-value"></fieldset>';
  assert.ok(fields.contains(router));assert.equal(router.querySelector('input').closest('form'),form);
  let submissions=0;form.addEventListener('submit',event=>{event.preventDefault();submissions++;});form.dispatchEvent(new window.Event('submit',{cancelable:true}));assert.equal(submissions,1);
  const css=readFileSync(new URL('../src/tieract.css',import.meta.url),'utf8');
  assert.match(css,/#agent-config-dialog\{[^}]*max-height:calc\(100dvh - 32px\)[^}]*overflow:hidden/);
  assert.match(css,/\.tieract-config-fields\{[^}]*overflow:auto/);
  assert.match(css,/\.tieract-config-actions\{position:sticky;bottom:0;flex:none/);
  assert.match(css,/@media\(max-width:620px\)[^\n]*grid-template-columns:minmax\(0,1fr\)/);
});

test('actual environment summary is readable independently of pending selections and keeps editing in one drawer',()=>{
  const {document,window,before,render}=workspace();const select=document.querySelector('#simulator-select');
  const option=document.createElement('option');option.value='omnigibson';option.textContent='BEHAVIOR';select.append(option);select.value='omnigibson';
  let loads=0;document.querySelector('#simulator-load').addEventListener('click',()=>loads++);
  const longTask='long_actual_task_'.repeat(12);
  render({ready:true,engine:'MuJoCo',model:'panda',scene_id:'tabletop',evaluation:{task_id:longTask},backend:{engine_id:'mujoco'},agent:{},policy:{}});
  assert.equal(document.querySelector('#tieract-current-engine').textContent,'MuJoCo');
  assert.equal(document.querySelector('#tieract-current-task').textContent,longTask);
  assert.equal(document.querySelector('#tieract-current-task').title,longTask);
  assert.equal(select.value,'omnigibson','pending selection remains intact');
  for(const id of ['simulator-select','simulator-load','scene-select','task-select','scene-seed','apply-scene']){
    assert.equal(document.getElementById(id),before.get(id));assert.ok(document.getElementById(id).closest('#studio-library'));
  }
  const edit=document.querySelector('#studio-resources');assert.ok(edit.closest('#tieract-context'));
  edit.dispatchEvent(new window.Event('click'));assert.equal(edit.getAttribute('aria-expanded'),'true');assert.equal(loads,0);
  assert.equal(document.querySelectorAll('#studio-resources').length,1);
});

test('configuration precedes task and execution, and empty timeline does not masquerade as a run',()=>{
  const {document,render}=workspace();const panel=document.querySelector('#agent-panel'),form=document.querySelector('#command-form');
  assert.equal(panel.firstElementChild.className,'tieract-config');assert.equal(panel.firstElementChild.nextElementSibling,form);
  assert.ok(form.querySelector('.tieract-run-actions').parentElement===form.querySelector('.tieract-command-scroll'));
  assert.equal(form.querySelector('.tieract-command-fields').contains(form.querySelector('.tieract-run-actions')),false);
  assert.equal(form.querySelector('.tieract-command-fields').nextElementSibling.className,'agent-run-status');assert.equal(form.querySelector('.agent-run-status').parentElement,form.querySelector('.tieract-command-scroll'));
  assert.match(document.querySelector('#send').textContent,/开始 Agent/);
  render({ready:true,paused:true,agent:{},policy:{}});
  assert.equal(document.querySelector('.tieract-timeline-empty').hidden,false);
  assert.equal(document.querySelector('#agent-history').hidden,true);
  const run={run_id:'real-run',status:'error',active:false};render({ready:true,paused:true,agent:run,policy:{}});
  assert.equal(document.querySelector('.tieract-timeline-empty').hidden,true);
  assert.equal(document.querySelector('#agent-history').hidden,false);
  assert.equal(document.querySelector('#studio-dock').classList.contains('studio-timeline-empty'),false);
});

test('Router presentation conceals only unused single-model controls and restores values without submissions',()=>{
  const {document,notify}=workspace();const model=document.querySelector('#config-model'),protocol=document.querySelector('#config-provider');
  const section=model.closest('.tieract-single-model'),form=document.querySelector('#agent-config-form');let submits=0;
  form.addEventListener('submit',()=>submits++);model.value='preserved/custom-model';
  protocol.disabled=true;notify(protocol,'disabled');
  assert.equal(section.hidden,true);assert.equal(model.value,'preserved/custom-model');assert.equal(model.closest('form'),form);
  for(const id of ['config-rounds','probability-router-editor','config-error','harness-compatibility','apply-agent-config'])assert.equal(section.contains(document.getElementById(id)),false,id+' remains available outside unused fields');
  protocol.disabled=false;notify(protocol,'disabled');assert.equal(section.hidden,false);assert.equal(model.value,'preserved/custom-model');assert.equal(submits,0);
});

test('paused and cached main images never claim zero FPS is a missing image or a cached frame is live',()=>{
  const {document,notify,render}=workspace();const placeholder=document.querySelector('#scene-error'),source=document.querySelector('#fps'),view=document.querySelector('#viewport'),display=document.querySelector('#tieract-fps');
  placeholder.hidden=true;source.textContent='0 FPS';view.dataset.frameState='live';notify(placeholder,'hidden');
  render({ready:true,paused:true,agent:{},policy:{}});notify(source,'data-paused');assert.equal(display.textContent,'已暂停');assert.equal(source.textContent,'0 FPS');
  assert.equal(display.hidden,true,'physics pause is already shown in the physics toolbar');
  view.dataset.frameState='cached';notify(view,'data-frame-state');assert.equal(display.textContent,'最近画面');
  assert.equal(display.hidden,false,'a cached frame must stay explicitly labelled');
  render({ready:true,paused:false,agent:{},policy:{}});view.dataset.frameState='live';source.textContent='30 FPS';notify(view,'data-frame-state');assert.equal(display.textContent,'30 FPS');
});

test('decoded native frame dimensions size the view without replacing image nodes or changing their requests',()=>{
  const {document,window,notify}=workspace();const view=document.querySelector('#viewport'),stream=document.querySelector('#sim-frame'),poster=document.querySelector('#sim-poster');
  stream.src='/api/stream?camera=original';poster.src='blob:test-native-frame';
  const dimensions=(image,w,h)=>{Object.defineProperty(image,'naturalWidth',{configurable:true,value:w});Object.defineProperty(image,'naturalHeight',{configurable:true,value:h});};
  dimensions(stream,960,640);stream.hidden=false;stream.dispatchEvent(new window.Event('load'));
  assert.equal(view.style.getPropertyValue('--viewer-aspect'),'960 / 640');
  dimensions(poster,640,480);poster.dispatchEvent(new window.Event('load'));
  assert.equal(view.style.getPropertyValue('--viewer-aspect'),'960 / 640','an invisible cached frame cannot resize the active view');
  poster.hidden=false;notify(poster,'hidden');assert.equal(view.style.getPropertyValue('--viewer-aspect'),'640 / 480');
  dimensions(stream,0,0);stream.dispatchEvent(new window.Event('load'));
  assert.equal(view.style.getPropertyValue('--viewer-aspect'),'640 / 480','a missing image cannot create a zero-height view');
  assert.equal(document.querySelector('#sim-frame'),stream);assert.equal(stream.src,'/api/stream?camera=original');assert.equal(poster.src,'blob:test-native-frame');
});

test('initial pending summary preserves native false evidence and restores errors, counters and run timing after an attempt',()=>{
  const {document,notify,render}=workspace();const result=document.querySelector('#evaluation-result'),verdict=document.querySelector('.tieract-verdict'),label=document.querySelector('#tieract-verdict-label');
  result.textContent='条件未满足';result.className='result-pill pending';
  const initial={ready:true,paused:true,agent:{status:'idle',message:'配置模型后开始视觉任务。'},policy:{status:'idle'},task:{status:'idle'},evaluation:{success:false}};
  const before=JSON.stringify(initial);render(initial);notify(verdict,'data-pending');
  assert.equal(label.textContent,'待验收');assert.equal(result.textContent,'条件未满足');assert.ok(result.classList.contains('pending'));assert.equal(verdict.title,'条件未满足');
  assert.equal(JSON.stringify(initial),before);assert.equal(document.querySelector('#agent-round').hidden,true);assert.equal(document.querySelector('#agent-message').hidden,true);
  const failure='Codex capacity / 原始错误\nPlease try again later';document.querySelector('#agent-message').textContent=failure;document.querySelector('#agent-run-time').hidden=false;
  render({...initial,agent:{status:'error',active:false,message:failure,run_id:'real-attempt'}});notify(verdict,'data-pending');
  assert.equal(label.textContent,'条件未满足');assert.ok(label.classList.contains('pending'));assert.equal(document.querySelector('#agent-message').hidden,false);assert.equal(document.querySelector('#agent-message').textContent,failure);
  assert.equal(document.querySelector('#agent-round').hidden,false);assert.equal(document.querySelector('#agent-run-time').hidden,false);
  render({...initial,agent:{status:'idle',message:'未知故障必须保留'}});assert.equal(document.querySelector('#agent-message').hidden,false);
  result.textContent='验收通过';result.className='result-pill success';render({...initial,evaluation:{success:true}});notify(verdict,'data-pending');assert.equal(label.textContent,'验收通过');
  result.textContent='当前评价不可用';result.className='result-pill error';result.title='native worker disconnected / 原始错误';verdict.dataset.pending='true';notify(result,'class');
  assert.equal(label.textContent,'当前评价不可用');assert.equal(label.className,'error');assert.equal(verdict.title,result.title);
});

test('budget and execution guards share one optional group without changing field owners or values',()=>{
  const {document,before}=workspace();const guard=document.querySelector('#agent-execution-budget'),budget=document.querySelector('#agent-record-video').closest('details');
  assert.equal(guard.parentElement,budget);assert.equal(guard.open,true);assert.equal(budget.hasAttribute('open'),false);
  for(const id of ['agent-action-timeout','agent-action-stall']){const input=document.querySelector('#'+id);assert.equal(input,before.get(id));assert.equal(input.closest('form').id,'command-form');}
  assert.equal(document.querySelector('#agent-action-timeout').getAttribute('value'),'600');assert.equal(document.querySelector('#agent-action-stall').getAttribute('value'),'45');
  assert.equal(document.querySelector('#agent-run-budget').parentElement,budget);
  assert.ok(document.querySelector('#studio-pane-usage #studio-cost-link'),'full status/cost details remain reachable in the existing inspection pane');
});

test('experiment content opens the readable dock without overwriting a saved collapse or custom height',()=>{
  const view=workspace(),dock=view.document.querySelector('#studio-dock');
  view.render({ready:true,paused:true,agent:{},policy:{}});
  assert.equal(dock.classList.contains('studio-dock-collapsed'),false);
  assert.deepEqual(JSON.parse(view.storage.get('embodiworks.studio-display.v1')),{},'initial empty state is not a user preference');
  view.render({ready:true,paused:true,agent:{run_id:'existing-record',active:false},policy:{}});
  assert.equal(dock.classList.contains('studio-dock-collapsed'),false);
  view.document.querySelector('#studio-dock-toggle').click();
  view.render({ready:true,paused:true,agent:{run_id:'existing-record',active:true},policy:{}});
  assert.equal(dock.classList.contains('studio-dock-collapsed'),true,'new snapshots cannot reverse an explicit collapse');
  const saved=workspace({dockExpanded:true,dockHeight:312});
  saved.render({ready:true,agent:{run_id:'existing'},policy:{}});
  assert.equal(saved.document.querySelector('#studio-dock').style.getPropertyValue('--studio-dock-height'),'312px');
  const rules=[];postcss.parse(readFileSync(new URL('../src/tieract.css',import.meta.url),'utf8')).walkRules(rule=>{
    if(rule.selector==='body.studio-ui .studio-dock')rules.push(rule);
  });
  assert.equal(rules.at(-1).nodes.find(node=>node.prop==='--studio-dock-height').value,'clamp(300px,28dvh,360px)');
});

test('reading mode retains active stop controls and handlers, selection, content nodes and saved size',()=>{
  const {document,render,before}=workspace({dockExpanded:true,dockHeight:312});
  render({ready:true,paused:true,agent:{active:true,run_id:'a'},policy:{active:true,run_id:'p'}});
  const pane=document.querySelector('#studio-pane-events'),log=before.get('event-log'),focus=document.querySelector('#studio-dock-focus');
  log.textContent='原始错误 · 保留';document.querySelector('#studio-tab-events').click();
  let agentStops=0,policyStops=0;before.get('agent-stop').addEventListener('click',()=>agentStops++);before.get('policy-stop').addEventListener('click',()=>policyStops++);
  before.get('policy-stop').disabled=true;focus.click();
  assert.equal(document.body.classList.contains('studio-dock-focused'),true);assert.equal(focus.textContent,'还原布局');
  assert.equal(document.querySelector('#studio-tab-events').getAttribute('aria-selected'),'true');assert.equal(pane.hidden,false);
  assert.equal(pane.querySelector('#event-log'),log);assert.equal(log.textContent,'原始错误 · 保留');
  for(const id of ['agent-stop','policy-stop']){
    assert.equal(document.getElementById(id),before.get(id));assert.ok(before.get(id).closest('.studio-dock-heading'));
    assert.equal(before.get(id).hidden,false);assert.equal(document.querySelectorAll('#'+id).length,1);
  }
  assert.equal(before.get('policy-stop').disabled,true);assert.equal(agentStops+policyStops,0,'a layout toggle does not stop or start anything');
  before.get('agent-stop').click();assert.equal(agentStops,1,'the original handler remains attached');
  focus.click();assert.equal(focus.textContent,'展开阅读');
  assert.ok(before.get('agent-stop').closest('.tieract-run-actions'));
  assert.equal(document.querySelector('#studio-dock').style.getPropertyValue('--studio-dock-height'),'312px');
  assert.equal(document.querySelector('#studio-tab-events').getAttribute('aria-selected'),'true');
});

test('reading mode restores resize-clamped scroll but keeps a position intentionally changed while reading',()=>{
  const {document,flushFrames}=workspace({dockExpanded:true}),content=document.querySelector('.studio-dock-content'),focus=document.querySelector('#studio-dock-focus');
  content.scrollTop=240;focus.click();content.scrollTop=80;flushFrames(); // browser clamps after the scrollport grows
  focus.click();flushFrames();assert.equal(content.scrollTop,240);
  content.scrollTop=240;focus.click();content.scrollTop=80;flushFrames();
  content.scrollTop=120;focus.click();flushFrames();assert.equal(content.scrollTop,120,'reader changes win over the saved offset');
  content.scrollTop=240;focus.click();content.scrollTop=80;flushFrames();
  document.querySelector('#studio-tab-events').click();focus.click();flushFrames();
  assert.equal(content.scrollTop,80,'switching panes does not restore an offset from the prior pane');
});

test('dock drag and keyboard height remain available after restore and do not overwrite saved state on focus',()=>{
  const {document,window,storage}=workspace({dockExpanded:true,dockHeight:312}),dock=document.querySelector('#studio-dock'),grip=document.querySelector('.studio-dock-grip');
  dock.getBoundingClientRect=()=>({height:parseFloat(dock.style.getPropertyValue('--studio-dock-height'))});
  const event=(type,values)=>{const e=new window.Event(type,{bubbles:true,cancelable:true});for(const [key,value]of Object.entries(values))Object.defineProperty(e,key,{value});return e;};
  const focus=document.querySelector('#studio-dock-focus');focus.click();focus.click();
  grip.dispatchEvent(event('keydown',{key:'ArrowUp'}));assert.equal(dock.style.getPropertyValue('--studio-dock-height'),'336px');
  let captured=false;grip.setPointerCapture=()=>{captured=true;};grip.hasPointerCapture=()=>captured;grip.releasePointerCapture=()=>{captured=false;};
  grip.dispatchEvent(event('pointerdown',{button:0,clientY:600,pointerId:1}));
  grip.dispatchEvent(event('pointermove',{clientY:552,pointerId:1}));grip.dispatchEvent(event('pointerup',{pointerId:1}));
  assert.equal(dock.style.getPropertyValue('--studio-dock-height'),'384px');assert.equal(captured,false);
  assert.equal(JSON.parse(storage.get('embodiworks.studio-display.v1')).dockHeight,384);
  grip.dispatchEvent(event('keydown',{key:'ArrowDown'}));assert.equal(grip.getAttribute('aria-valuenow'),'360');
});

test('Escape, collapse and page navigation each restore the original stop location without changing a task',()=>{
  const {document,window,notify,render}=workspace({dockExpanded:true});
  render({ready:true,agent:{run_id:'running',active:true},policy:{}});
  const focus=document.querySelector('#studio-dock-focus'),dock=document.querySelector('#studio-dock'),stop=document.querySelector('#agent-stop');
  const label=value=>{assert.equal(focus.textContent,value);assert.equal(focus.getAttribute('aria-label'),value);assert.equal(focus.title,value);};
  label('展开阅读');
  const event=new window.Event('keydown',{bubbles:true,cancelable:true});Object.defineProperty(event,'key',{value:'Escape'});
  focus.click();label('还原布局');focus.click();label('展开阅读');
  focus.click();label('还原布局');focus.dispatchEvent(event);label('展开阅读');assert.equal(document.body.classList.contains('studio-dock-focused'),false);assert.ok(stop.closest('.tieract-run-actions'));
  focus.click();label('还原布局');document.querySelector('#studio-dock-toggle').click();label('展开阅读');assert.equal(dock.classList.contains('studio-dock-collapsed'),true);assert.ok(stop.closest('.tieract-run-actions'));
  focus.click();label('还原布局');assert.equal(dock.classList.contains('studio-dock-collapsed'),false);
  for(const button of document.querySelectorAll('.workspace-nav button'))button.classList.toggle('selected',button.dataset.page==='logs');
  notify(document.querySelector('.workspace-nav'),'class');label('展开阅读');assert.equal(document.body.classList.contains('studio-dock-focused'),false);assert.ok(stop.closest('.tieract-run-actions'));assert.equal(stop.hidden,false);
});

test('metadata leaves the image while original version nodes and task edits remain live',()=>{
  const {document,window,before,render}=workspace();
  const metadata=document.querySelector('.tieract-metadata-menu');
  assert.equal(document.querySelector('#viewport .native-watermark'),null);
  assert.equal(metadata.querySelector('#watermark-version'),before.get('watermark-version'));
  before.get('watermark-version').textContent='6.2 research / benchmark_equivalent=false';
  assert.match(metadata.textContent,/benchmark_equivalent=false/);
  assert.ok(metadata.closest('.viewport-header'));
  const input=document.querySelector('#command'),expand=document.querySelector('#tieract-command-expand');
  const exact='(:goal (and (inside cup_1 cabinet_2)))\n用户 · 原始指令';input.value=exact;
  let submits=0;document.querySelector('#command-form').addEventListener('submit',()=>submits++);
  expand.click();assert.equal(expand.getAttribute('aria-expanded'),'true');
  assert.ok(input.closest('form').classList.contains('tieract-command-expanded'));
  expand.click();assert.equal(expand.getAttribute('aria-expanded'),'false');
  render({ready:true,paused:true,evaluation:{task_id:'task_raw',name:'已有任务名称'},agent:{},policy:{}});
  assert.equal(document.querySelector('#tieract-command-task').textContent,'任务指令');
  assert.equal(document.querySelector('#tieract-current-task').textContent,'已有任务名称');
  assert.equal(input.value,exact);assert.equal(submits,0);
  assert.equal(input,before.get('command'));assert.equal(document.querySelector('#send'),before.get('send'));
});

test('long raw task and failure share the same scroller with advanced content without submitting or replacing controls',()=>{
  const {document,window,before,render}=workspace({dockExpanded:true});
  const command=document.querySelector('#command'),raw='(:goal (and (inside battery_0 cabinet_1)))\n用户 · 原始指令';command.value=raw;
  const failure='原始错误 · '+ '未完成鉴权\n'.repeat(35);document.querySelector('#agent-message').textContent=failure;
  const state={ready:true,paused:true,agent:{active:false,status:'error',message:failure,run_id:'existing-record'},policy:{}};
  const snapshot=JSON.stringify(state);let submits=0;document.querySelector('#command-form').addEventListener('submit',()=>submits++);
  render(state);document.querySelector('#tieract-command-expand').click();
  for(const group of document.querySelectorAll('.tieract-command-secondary details')){group.open=true;group.open=false;}
  const status=document.querySelector('.agent-run-status'),actions=document.querySelector('.tieract-run-actions');
  assert.equal(status.closest('.tieract-command-secondary'),null);assert.equal(status.closest('.tieract-command-fields'),null);
  assert.equal(status.querySelector('#agent-message').textContent,failure);assert.equal(command.value,raw);
  assert.ok(actions.previousElementSibling===status);assert.ok(actions.nextElementSibling===document.querySelector('.tieract-command-secondary'));assert.equal(actions.querySelector('#send'),before.get('send'));
  assert.equal(submits,0);assert.equal(JSON.stringify(state),snapshot);
});

test('initialized logs and explicitly selected empty timeline retain the same default layout and full content',()=>{
  const {document,render,storage}=workspace(),dock=document.querySelector('#studio-dock');
  const state={ready:true,paused:true,agent:{},policy:{},events:[{id:1,message:'native engine initialized'}],evaluation:{success:false}};
  const before=JSON.stringify(state),log=document.querySelector('#event-log');log.textContent='native engine initialized';
  render(state);assert.equal(document.querySelector('#studio-pane-evaluation').hidden,false);
  document.querySelector('#studio-tab-timeline').click();assert.equal(dock.classList.contains('studio-dock-empty'),false);
  document.querySelector('#studio-tab-events').click();assert.equal(dock.classList.contains('studio-dock-empty'),false);
  assert.equal(document.querySelector('#studio-pane-events').hidden,false);
  render({...state,events:[]});assert.equal(dock.classList.contains('studio-dock-empty'),false,'retained log content still has readable space');
  document.querySelector('#studio-tab-timeline').click();assert.equal(dock.classList.contains('studio-dock-empty'),false);
  assert.equal(log.textContent,'native engine initialized');assert.equal(document.querySelector('#event-log'),log);
  document.querySelector('#studio-tab-evaluation').click();assert.equal(dock.classList.contains('studio-dock-empty'),false);
  document.querySelector('#studio-tab-timeline').click();assert.equal(dock.classList.contains('studio-dock-empty'),false);
  assert.equal(JSON.stringify(state),before);
  assert.deepEqual(JSON.parse(storage.get('embodiworks.studio-display.v1')),{});
});

test('records, tool content and active runs do not assign data-driven empty geometry',()=>{
  const {document,render}=workspace(),dock=document.querySelector('#studio-dock');
  const empty={ready:true,paused:true,agent:{},policy:{},events:[]};
  render({...empty,agent:{run_id:'retained-record'}});assert.equal(dock.classList.contains('studio-dock-empty'),false);
  document.querySelector('#studio-tab-tools').click();assert.equal(dock.classList.contains('studio-dock-empty'),false);
  for(const extra of [{agent:{harness_events:[{type:'tool_result',result:'raw'}]}},{agent:{plan:{steps:['native plan']}}},{agent:{action:{action:[1]}}},{policy:{harness_events:[{type:'tool_result',result:'raw'}]}}]){
    const state={...empty,...extra},before=JSON.stringify(state);render(state);
    assert.equal(dock.classList.contains('studio-dock-empty'),false);
    document.querySelector('#studio-tab-timeline').click();assert.equal(dock.classList.contains('studio-dock-empty'),false);
    document.querySelector('#studio-tab-tools').click();assert.equal(dock.classList.contains('studio-dock-empty'),false);
    assert.equal(JSON.stringify(state),before);
  }
  for(const active of [{agent:{active:true}},{policy:{active:true}},{task:{status:'running'}}]){
    render({...empty,...active});
    for(const pane of ['timeline','tools','events','evaluation','usage']){
      document.querySelector(`#studio-tab-${pane}`).click();assert.equal(dock.classList.contains('studio-dock-empty'),false,'an active run remains readable in every pane');
    }
  }
  render(empty);document.querySelector('#studio-tab-timeline').click();assert.equal(dock.classList.contains('studio-dock-empty'),false);
});

test('pane changes preserve an explicit height and reading mode across empty and populated views',()=>{
  const state={ready:true,agent:{},policy:{},events:[{id:1,message:'native initialized'}]};
  const manual=workspace({dockHeight:350}),dock=manual.document.querySelector('#studio-dock');manual.render(state);
  for(const pane of ['events','timeline','evaluation','tools']){
    manual.document.querySelector(`#studio-tab-${pane}`).click();
    assert.equal(dock.classList.contains('studio-dock-empty'),false);assert.equal(dock.style.getPropertyValue('--studio-dock-height'),'350px');
  }
  assert.equal(JSON.parse(manual.storage.get('embodiworks.studio-display.v1')).dockHeight,350);
  const view=workspace(),readingDock=view.document.querySelector('#studio-dock');view.render(state);
  const focus=view.document.querySelector('#studio-dock-focus');focus.click();
  for(const pane of ['events','timeline','evaluation','tools']){
    view.document.querySelector(`#studio-tab-${pane}`).click();assert.equal(readingDock.classList.contains('studio-dock-empty'),false);
    assert.equal(view.document.body.classList.contains('studio-dock-focused'),true);
  }
  focus.click();assert.equal(readingDock.classList.contains('studio-dock-empty'),false);
});

test('reading mode, deliberate resize and reset govern empty dock height without losing content or stop ownership',()=>{
  const {document,window,render,storage}=workspace(),dock=document.querySelector('#studio-dock');
  const empty={ready:true,paused:true,agent:{},policy:{},events:[]};render(empty);document.querySelector('#studio-tab-timeline').click();
  const focus=document.querySelector('#studio-dock-focus');focus.click();render(empty);
  assert.equal(dock.classList.contains('studio-dock-empty'),false);assert.ok(document.querySelector('#agent-stop').closest('.studio-dock-heading'));
  focus.click();assert.equal(dock.classList.contains('studio-dock-empty'),false);assert.ok(document.querySelector('#agent-stop').closest('.tieract-run-actions'));
  dock.getBoundingClientRect=()=>({height:100});const grip=document.querySelector('.studio-dock-grip');
  const event=new window.Event('keydown',{bubbles:true,cancelable:true});Object.defineProperty(event,'key',{value:'ArrowUp'});grip.dispatchEvent(event);render(empty);
  assert.equal(dock.classList.contains('studio-dock-empty'),false);assert.equal(JSON.parse(storage.get('embodiworks.studio-display.v1')).dockHeight,160);
  document.querySelector('#layout-reset').click();assert.equal(dock.classList.contains('studio-dock-empty'),false);
});

test('original actions stick within the one task/status/advanced scroller, before settings, without changing form ownership',()=>{
  const {document,before,render,notify}=workspace();render({ready:true,agent:{active:true},policy:{}});
  const actions=document.querySelector('.tieract-run-actions'),scroll=document.querySelector('.tieract-command-scroll');assert.ok(actions.parentElement===scroll);
  assert.deepEqual([...scroll.children].map(n=>n.className),['tieract-command-fields','agent-run-status',document.querySelector('.tieract-run-actions').className,'tieract-command-secondary']);
  assert.equal(actions.querySelector('#agent-stop'),before.get('agent-stop'));assert.equal(actions.querySelector('#send'),before.get('send'));
  assert.equal(document.querySelector('#agent-stop').getAttribute('type'),'button');
  let stopCalls=0;before.get('agent-stop').addEventListener('click',()=>stopCalls++);before.get('agent-stop').click();assert.equal(stopCalls,1);
  for(const button of document.querySelectorAll('.control-tabs button'))button.setAttribute('aria-selected',String(button.id==='policy-tab'));
  notify(document.querySelector('.control-tabs'),'aria-selected');assert.ok(before.get('policy-stop').closest('.agent-heading'));
  for(const button of document.querySelectorAll('.control-tabs button'))button.setAttribute('aria-selected',String(button.id==='agent-tab'));
  notify(document.querySelector('.control-tabs'),'aria-selected');assert.equal(before.get('agent-stop').closest('.tieract-run-actions'),actions);
});

test('task instruction header keeps original use-current and expand actions without repeating the task name',()=>{
 const {document,before,render}=workspace();const command=before.get('command');
 const exact='用户原始指令 · (:goal (inside red box))';command.value=exact;
 const state={ready:true,paused:true,evaluation:{task_id:'native_task',name:'原生任务名称'},agent:{status:'idle'},policy:{}};
 const snapshot=JSON.stringify(state);render(state);
 assert.equal(document.querySelector('#tieract-current-task').textContent,'原生任务名称');
 assert.equal(document.querySelector('#tieract-command-task').textContent,'任务指令');
 const heading=document.querySelector('.tieract-command-heading');assert.ok(heading.contains(document.querySelector('label[for=command]')));
 assert.ok(heading.contains(document.querySelector('#example-task')));assert.ok(heading.contains(document.querySelector('#tieract-command-expand')));
 let used=0;document.querySelector('#example-task').addEventListener('click',()=>used++);document.querySelector('#example-task').click();assert.equal(used,1);
 document.querySelector('#tieract-command-expand').click();assert.equal(document.querySelector('#tieract-command-expand').getAttribute('aria-expanded'),'true');
 assert.equal(command.value,exact);assert.equal(JSON.stringify(state),snapshot);
 assert.equal(document.querySelector('#studio-physics').textContent,'物理暂停');assert.equal(document.querySelector('#studio-call').textContent,'Agent 等待');
 document.querySelector('#agent-status').textContent='调用或执行失败';render({...state,agent:{status:'error',message:'真实错误'}});
 assert.equal(document.querySelector('#studio-call').textContent,'Agent 调用或执行失败');
 assert.equal(document.querySelector('#studio-physics').textContent,'物理暂停');
});


test('reference context uses loaded seed, not pending input; subgoal and original configuration stay truthful',()=>{
 const {document,before,render,notify}=workspace();document.querySelector('#scene-seed').value='99';
 const state={ready:true,seed:7,paused:true,agent:{active:true,status:'thinking',round:2,harness_mode:'autonomous',plan:{steps:['真实子目标A','真实子目标B'],current_step:1}},policy:{}};
 const snapshot=JSON.stringify(state);render(state);
 assert.equal(document.querySelector('#tieract-current-seed').textContent,'7');assert.equal(document.querySelector('#scene-seed').value,'99');
 assert.equal(document.querySelector('#reference-subgoal').textContent,'真实子目标B');
 assert.equal(document.querySelector('.reference-version').textContent,'v0.6.0');
 assert.equal(document.querySelectorAll('.workspace-nav [data-page]').length,10);
 assert.ok(document.querySelector('.workspace-nav [data-page=routing]'));
 assert.ok(document.querySelector('.workspace-nav [data-page="model-api"]'));
 assert.ok(document.querySelector('.workspace-nav [data-page=lab]'));
 assert.equal(document.querySelector('.tieract-viewer-title').textContent,'仿真视窗');
 assert.deepEqual([...document.querySelectorAll('.loop-stages [data-stage]')].map(n=>n.textContent),['观察','决策','执行','验收']);
 assert.equal(document.querySelector('#agent-settings'),before.get('agent-settings'));
 assert.equal(JSON.stringify(state),snapshot);
 render({...state,agent:{plan:{steps:['valid'],current_step:9}}});assert.equal(document.querySelector('#reference-subgoal').hidden,true);
});

test('fullscreen uses the existing viewport and preserves stop, mouse and native image ownership',async()=>{
 const {document,window,before}=workspace();const panel=document.querySelector('.viewport-panel');
 let requests=0,exits=0;panel.requestFullscreen=async()=>{requests++;document.fullscreenElement=panel;document.dispatchEvent(new window.Event('fullscreenchange'));};document.exitFullscreen=async()=>{exits++;document.fullscreenElement=null;document.dispatchEvent(new window.Event('fullscreenchange'));};
 const button=document.querySelector('#reference-fullscreen');button.hidden=false;
 button.click();await Promise.resolve();assert.equal(requests,1);assert.equal(document.fullscreenElement,panel);assert.ok(panel.contains(before.get('agent-stop')));document.dispatchEvent(new window.Event('fullscreenchange'));assert.ok(panel.contains(before.get('agent-stop')));
 button.click();await Promise.resolve();assert.equal(exits,1);assert.ok(before.get('agent-stop').closest('.tieract-run-actions'));
 assert.equal(document.querySelector('#viewport #sim-frame'),before.get('sim-frame'));
 assert.equal(document.querySelector('#viewport').nextElementSibling,document.querySelector('.playback'));
 assert.equal(document.querySelector('#send'),before.get('send'));
});


test('console title and stable default dock preserve every configuration field and Router serialization',()=>{
 let fields,editor,serialized;
 const {document,render}=workspace({},null,doc=>{
  editor=createRouterEditor(doc.querySelector('#probability-router-editor'));editor.load(routerPreset());
  fields=[...doc.querySelectorAll('#agent-config-dialog input,#agent-config-dialog select,#agent-config-dialog textarea,#policy-config-dialog input,#policy-config-dialog select,#policy-config-dialog textarea')].map(node=>({node,form:node.closest('form'),value:node.value,checked:node.checked,disabled:node.disabled,html:node.outerHTML}));
  serialized=JSON.stringify(editor.read());
 });
 const controlsAfter=document.querySelectorAll('#agent-config-dialog input,#agent-config-dialog select,#agent-config-dialog textarea,#policy-config-dialog input,#policy-config-dialog select,#policy-config-dialog textarea');
 assert.equal(controlsAfter.length,fields.length);
 assert.deepEqual(new Set(controlsAfter),new Set(fields.map(item=>item.node)));
 for(const {node,form,value,checked,disabled,html} of fields){
  assert.ok(node.isConnected);assert.equal(node.closest('form'),form);assert.equal(node.value,value);
  assert.equal(node.checked,checked);assert.equal(node.disabled,disabled);assert.equal(node.outerHTML,html);
 }
 assert.equal(JSON.stringify(editor.read()),serialized);
 assert.equal(document.querySelector('.agent-heading h2')?.textContent,'控制台');
 render({ready:true,paused:true,agent:{active:false},policy:{active:false},events:[{type:'info',message:'环境已初始化'}]});
 document.querySelector('#studio-tab-timeline').click();
 const dock=document.querySelector('#studio-dock'),grip=document.querySelector('.studio-dock-grip');
 assert.equal(dock.classList.contains('studio-dock-empty'),false);assert.equal(grip.getAttribute('aria-valuemin'),'160');
 document.querySelector('#studio-tab-events').click();
 assert.equal(dock.classList.contains('studio-dock-empty'),false);assert.equal(grip.getAttribute('aria-valuemin'),'160');
});

test('confirmed pause snapshots synchronize visible, accessible and hover labels without changing the physical command',()=>{
 const {document,window,render}=workspace(),pause=document.querySelector('#pause'),form=pause.closest('form');
 pause.setAttribute('aria-label','暂停物理');pause.title='暂停物理';
 const source=readFileSync(new URL('../src/main.js',import.meta.url),'utf8');
 const calls=[],scope=vm.createContext({document,setActionLabel,$:s=>document.querySelector(s),
  frame:document.querySelector('#sim-frame'),mainViewer:{},environmentBudget:{hidden:true},simulationBudget:{hidden:false},
  generation:-1,activeRobot:'',renderedModelContext:'',lastEvent:0,connected:true,busy:false,
  catalogSession:'pause-fixture',catalogLoading:false,engineLabel,renderStudio:render,
  icon:name=>`<svg data-icon="${name}" aria-hidden="true"></svg>`,renderViewPresets:()=>[],
  operate:command=>calls.push(command),reloadWorkspaceCatalog:()=>assert.fail('no catalog reload expected')});
 for(const name of ['buildJoints','renderGripper','renderTask','renderAgent','enableControls','renderResearch','renderRsi','renderHarnessPAI','renderRepair','renderMultiarm','renderSimulator','renderEnvironment','renderBenchmarks','renderBehavior','lockResourceActions'])scope[name]=()=>{};
 vm.runInContext(source.slice(source.indexOf('function renderState(){'),source.indexOf('function lockResourceActions(){')),scope);
 vm.runInContext(source.slice(source.indexOf("$('#pause').addEventListener"),source.indexOf("$('#step').addEventListener")),scope);
 const fixture={ready:true,session_id:'pause-fixture',generation:1,active_robot:'arm1',model:'panda',
  backend:{engine_id:'mujoco',action_mode:'tcp_pose',capabilities:['camera','speed']},task:{status:'idle',steps:[]},
  fps:30,time:.202,steps:101,timestep:.002,tcp:[.2,0,.3],contacts:0,actuators:[],render_ms:1,
  speed:1,gravity:true,flags:{contacts:false,joints:false,collision:false},view:'perspective',events:[],agent:{},policy:{}};
 for(const paused of [false,true,true,true,false,false]){
  scope.state={...fixture,paused};const before=JSON.stringify(scope.state),disabled=pause.disabled;
  vm.runInContext('renderState()',scope);
  const label=paused?'继续物理':'暂停物理';
  assert.equal(pause.textContent,label);assert.equal(pause.getAttribute('aria-label'),label);assert.equal(pause.title,label);
  assert.equal(pause.querySelector('svg').dataset.icon,paused?'play':'pause');
  assert.equal(document.querySelector('#pause'),pause);assert.equal(pause.closest('form'),form);assert.equal(pause.disabled,disabled);
  assert.equal(JSON.stringify(scope.state),before);assert.equal(calls.length,0,'state rendering does not issue physical commands');
 }
 for(const paused of [true,false]){
  scope.state={...fixture,paused};vm.runInContext('renderState()',scope);
  pause.dispatchEvent(new window.Event('click'));
  assert.equal(calls.length,1);assert.equal(calls[0].action,'pause');assert.equal(calls[0].value,!paused);calls.length=0;
 }
});

test('fullscreen denial maximizes the original panel in-page, keeps stop listeners through control refresh and restores focus',async()=>{
 const {document,window,before,notify}=workspace({dockHeight:350});
 const panel=document.querySelector('.viewport-panel'),parent=panel.parentElement,button=document.querySelector('#reference-fullscreen');
 const stop=before.get('agent-stop'),stopParent=stop.parentElement.parentElement;
 const image=before.get('sim-frame');image.src='/api/stream?session=original';let requests=0,stopped=0,mouse=0;
 stop.disabled=false;stop.addEventListener('click',()=>stopped++);before.get('viewport').addEventListener('pointerdown',()=>mouse++);
 let focused=button;button.focus=()=>{focused=button;};Object.defineProperty(document,'activeElement',{configurable:true,get:()=>focused});
 const priorFocus=before.get('view-reset');priorFocus.disabled=false;priorFocus.focus=()=>{focused=priorFocus;};focused=priorFocus;
 panel.requestFullscreen=async()=>{requests++;throw new Error('Fullscreen permission denied');};
 button.click();await Promise.resolve();await Promise.resolve();
 assert.equal(requests,1);assert.equal(panel.dataset.viewerMode,'page');assert.equal(document.fullscreenElement??null,null);
 assert.equal(panel.parentElement,parent);assert.equal(document.querySelector('#sim-frame'),image);assert.equal(image.getAttribute('src'),'/api/stream?session=original');
 assert.equal(document.querySelectorAll('#sim-frame').length,1);assert.equal(document.querySelectorAll('#agent-stop').length,1);
 assert.equal(document.body.classList.contains('studio-viewer-maximized'),true);
 assert.match(document.querySelector('#reference-viewer-mode').textContent,/页面内最大化/);assert.equal(document.querySelector('#reference-viewer-mode').hidden,false);
 assert.equal(button.getAttribute('aria-label'),'退出页面内最大化');assert.match(button.textContent,/退出最大化/);assert.equal(focused,button);
 assert.equal(document.querySelector('.agent').hasAttribute('inert'),true);
 notify(document.querySelector('#agent-tab'),'aria-selected');notify(document.querySelector('#agent-tab'),'aria-selected');
 assert.ok(panel.contains(stop),'control refresh must not move the original stop out of the maximized view');
 stop.click();before.get('viewport').dispatchEvent(new window.Event('pointerdown'));assert.equal(stopped,1);assert.equal(mouse,1);
 button.click();await Promise.resolve();
 assert.equal(panel.dataset.viewerMode,'inline');assert.equal(document.body.classList.contains('studio-viewer-maximized'),false);
 assert.equal(document.querySelector('.agent').hasAttribute('inert'),false);assert.equal(stop.parentElement.parentElement,stopParent);
 assert.ok(focused===priorFocus,'restore the enabled prior focus target');assert.equal(document.querySelector('#studio-dock').style.getPropertyValue('--studio-dock-height'),'350px');
 assert.equal(requests,1);assert.equal(stopped,1);assert.equal(panel.parentElement,parent);
});

test('missing Fullscreen API still exposes maximize and Escape restores saved layout and existing inert state',async()=>{
 const {document,window,before}=workspace({},null,doc=>doc.querySelector('.header').setAttribute('inert',''));
 const panel=document.querySelector('.viewport-panel'),button=document.querySelector('#reference-fullscreen'),scene=panel.parentElement;
 scene.classList.add('layout-arranged');scene.style.setProperty('--layout-height','512px');
 let focused=button;button.focus=()=>{focused=button;};Object.defineProperty(document,'activeElement',{configurable:true,get:()=>focused});
 assert.equal(typeof panel.requestFullscreen,'undefined');assert.equal(button.hidden,false);
 button.click();await Promise.resolve();assert.equal(panel.dataset.viewerMode,'page');
 assert.equal(document.querySelector('#pause'),before.get('pause'));assert.equal(document.querySelector('#viewport').nextElementSibling,document.querySelector('.playback'));
 const escape=new window.Event('keydown',{bubbles:true,cancelable:true});Object.defineProperty(escape,'key',{value:'Escape'});button.dispatchEvent(escape);
 assert.equal(escape.defaultPrevented,true);assert.equal(panel.dataset.viewerMode,'inline');assert.equal(focused,button);
 assert.equal(document.querySelector('.header').hasAttribute('inert'),true,'preexisting inert belongs to its original owner');
 assert.equal(scene.classList.contains('layout-arranged'),true);assert.equal(scene.style.getPropertyValue('--layout-height'),'512px');
 assert.ok(before.get('agent-stop').closest('.tieract-run-actions'));assert.equal(button.getAttribute('aria-pressed'),'false');
});

test('fullscreen request is single-flight and native exit failures remain visible without claiming page mode',async()=>{
 const {document,window}=workspace(),panel=document.querySelector('.viewport-panel'),button=document.querySelector('#reference-fullscreen');
 let requests=0,resolve;panel.requestFullscreen=()=>{requests++;return new Promise(done=>resolve=done);};
 button.click();button.click();assert.equal(requests,1);
 document.fullscreenElement=panel;document.dispatchEvent(new window.Event('fullscreenchange'));resolve();await Promise.resolve();await Promise.resolve();
 assert.equal(panel.dataset.viewerMode,'native');assert.equal(document.body.classList.contains('studio-viewer-maximized'),false);
 assert.equal(document.querySelector('#reference-viewer-mode').textContent,'原生全屏');assert.equal(button.getAttribute('aria-label'),'退出全屏');
 document.exitFullscreen=async()=>{throw new Error('exit denied');};button.click();await Promise.resolve();await Promise.resolve();
 assert.equal(panel.dataset.viewerMode,'native');assert.match(document.querySelector('#reference-viewer-mode').textContent,/退出.*Esc/);
 document.fullscreenElement=null;document.dispatchEvent(new window.Event('fullscreenchange'));
 assert.equal(panel.dataset.viewerMode,'inline');assert.equal(document.querySelector('#reference-viewer-mode').hidden,true);
 assert.ok(document.querySelector('#agent-stop').closest('.tieract-run-actions'));
});

test('dock, command and camera folds keep text, accessible action and title aligned in both directions',()=>{
 const {document,before}=workspace(),dock=document.querySelector('#studio-dock'),command=before.get('command');
 command.value='原始任务指令 · 不改写';
 const contracts=[
  {button:document.querySelector('#studio-dock-toggle'),text:['收起','打开'],name:['收起','打开'],collapsed:()=>dock.classList.contains('studio-dock-collapsed'),ariaOpen:true},
  {button:document.querySelector('#tieract-command-expand'),text:['展开指令','收起指令'],name:['展开指令','收起指令'],collapsed:()=>document.querySelector('#command-form').classList.contains('tieract-command-expanded'),ariaOpen:false},
  {button:document.querySelector('.camera-heading .studio-fold-toggle'),text:['收起','展开'],name:['收起相机观察','展开相机观察'],collapsed:()=>document.querySelector('#camera-panel').classList.contains('studio-cameras-collapsed'),ariaOpen:true},
 ];
 for(const {button,text,name,collapsed,ariaOpen} of contracts){
  const form=button.closest('form');
  for(const state of [0,1,0,1,0]){
   assert.equal(button.textContent,text[state]);assert.equal(button.getAttribute('aria-label'),name[state]);assert.equal(button.title,name[state]);
   assert.equal(button.getAttribute('aria-expanded'),String(state?!ariaOpen:ariaOpen));assert.equal(collapsed(),Boolean(state));
   assert.ok(button.isConnected&&button.closest('form')===form);button.click();
  }
  button.click();
 }
 assert.equal(document.querySelector('#command'),command);assert.equal(command.value,'原始任务指令 · 不改写');
 for(const id of ['agent-stop','policy-stop','sim-frame','camera-front','camera-side','camera-wrist'])assert.ok(document.getElementById(id)===before.get(id));
});

function navigationFixture({lab=false}={}){
 const f=workspace(),{document,window}=f;
 if(lab){const b=document.createElement('button');b.dataset.page='lab';b.textContent='训练与评测';document.querySelector('.workspace-nav').append(b);const panel=document.createElement('section');panel.id='lab-view';panel.hidden=true;document.querySelector('main').append(panel);}
 const source=readFileSync(new URL('../src/research.js',import.meta.url),'utf8');
 const change=source.slice(source.indexOf('function changePage(page){'),source.indexOf('export async function reloadResearchCatalog'));
 const binding=source.split('\n').find(line=>line.includes("document.querySelectorAll('[data-page]').forEach(button=>button.addEventListener('click',()=>changePage(button.dataset.page)))"));
 assert.ok(binding,'use the actual research.js navigation binding, not a test-authored page switch');
 const scope=vm.createContext({document,$:selector=>document.querySelector(selector),refreshLogs:()=>assert.fail('no records request expected'),refreshPricingStatus:()=>assert.fail('no pricing request expected')});
 vm.runInContext("let currentPage='workspace';"+change+binding,scope);
 const panel=document.querySelector('.viewport-panel'),button=document.querySelector('#reference-fullscreen');
 let resolve,reject,exits=0,focusCalls=0;
 panel.requestFullscreen=()=>new Promise((done,fail)=>{resolve=done;reject=fail;});
 document.exitFullscreen=async()=>{exits++;document.fullscreenElement=null;document.dispatchEvent(new window.Event('fullscreenchange'));};
 button.focus=()=>{focusCalls++;};
 const go=page=>document.querySelector(`.workspace-nav [data-page="${page}"]`).click();
 const settle=async()=>{for(let i=0;i<10;i++)await Promise.resolve();};
 return {...f,panel,button,go,settle,reject:()=>reject(new Error('permission denied')),succeed:()=>{document.fullscreenElement=panel;document.dispatchEvent(new window.Event('fullscreenchange'));resolve();},exits:()=>exits,focusCalls:()=>focusCalls};
}

test('first ready view uses native evidence; loading cannot select it and later actual execution selects timeline once',()=>{
 const f=workspace(),{document,render,storage}=f;
 const selected=()=>document.querySelector('.studio-dock-tabs [aria-selected="true"]').id;
 const initial={ready:true,paused:true,agent:{},policy:{},evaluation:{success:false},events:[{type:'info',message:'engine initialized'}]};
 const original=JSON.stringify(initial);
 render({...initial,ready:false});assert.equal(selected(),'studio-tab-timeline');
 render({...initial,backend_switching:true});assert.equal(selected(),'studio-tab-timeline');
 render(initial);assert.equal(selected(),'studio-tab-evaluation');assert.equal(document.querySelector('#studio-dock').classList.contains('studio-dock-empty'),false);
 render(initial);assert.equal(selected(),'studio-tab-evaluation');
 render({...initial,task:{status:'running'}});assert.equal(selected(),'studio-tab-evaluation','physical motion alone does not invent an Agent timeline');
 render({...initial,agent:{active:true,status:'observing',run_id:'actual-run'}});assert.equal(selected(),'studio-tab-timeline');
 render(initial);assert.equal(selected(),'studio-tab-timeline','reset or a later idle snapshot cannot take back a previously chosen initial content view');
 assert.equal(JSON.stringify(initial),original);assert.deepEqual(JSON.parse(storage.get('embodiworks.studio-display.v1')),{});
 for(const owner of [{agent:{run_id:'retained-run'}},{policy:{run_id:'retained-policy'}},{agent:{harness_events:[{type:'tool_call',name:'observe'}]}},{agent:{active:true,status:'observing'}}]){
  const history=workspace();history.render({...initial,...owner});
  assert.equal(history.document.querySelector('#studio-pane-timeline').hidden,false,'existing run/tool activity keeps the timeline default');
 }
});

test('explicit tab, keyboard, reading and layout choices cannot be replaced by initial-ready or later execution',()=>{
 const initial={ready:true,paused:true,agent:{},policy:{}},running={...initial,agent:{active:true,run_id:'actual-run',status:'thinking'}};
 for(const beforeReady of [true,false])for(const pane of ['timeline','tools','events','evaluation','usage']){
  const f=workspace(),{document,render}=f;if(!beforeReady)render(initial);
  document.querySelector('#studio-tab-'+pane).click();render(initial);render(running);
  assert.equal(document.querySelector('#studio-pane-'+pane).hidden,false);
  assert.equal(document.querySelector('#studio-tab-'+pane).getAttribute('aria-selected'),'true');
 }
 for(const beforeReady of [true,false])for(const action of ['reading','layout','resize','reset']){
  const {document,window,render}=workspace();
  if(!beforeReady)render(initial);
  // Enter and leave between polls: the preference must still be remembered.
  if(action==='resize')document.querySelector('.studio-dock-grip').dispatchEvent(Object.assign(new window.Event('keydown',{bubbles:true,cancelable:true}),{key:'ArrowUp'}));
  else {const button=document.querySelector(action==='reading'?'#studio-dock-focus':action==='reset'?'#layout-reset':'#layout-toggle');button.click();button.click();}
  const pane=beforeReady?'timeline':'evaluation';
  render(initial);assert.equal(document.querySelector('#studio-pane-'+pane).hidden,false);
  render(running);assert.equal(document.querySelector('#studio-pane-'+pane).hidden,false);
 }
 const keyboard=workspace(),tab=keyboard.document.querySelector('#studio-tab-timeline');
 Object.defineProperty(keyboard.document,'activeElement',{configurable:true,get:()=>tab});
 const key=Object.assign(new keyboard.window.Event('keydown',{bubbles:true,cancelable:true}),{key:'ArrowRight'});
 keyboard.document.querySelector('.studio-dock-tabs').dispatchEvent(key);keyboard.render(initial);keyboard.render(running);
 assert.equal(keyboard.document.querySelector('#studio-pane-tools').hidden,false);
});

test('criterion moves as the same node into existing details and survives real evaluation evidence replacement',()=>{
 const f=workspace(),{document,before}=f,criterion=before.get('evaluation-criterion'),evidence=before.get('evaluation-evidence');
 const details=evidence.parentElement;
 assert.equal(details.tagName,'DETAILS');assert.equal(criterion.parentElement,details);assert.equal(criterion.nextElementSibling,evidence);
 assert.equal(evidence.contains(criterion),false);assert.equal(document.querySelectorAll('#evaluation-criterion').length,1);
 const source=readFileSync(new URL('../src/research.js',import.meta.url),'utf8').replace(/^(?:import .*|export\s+\{[^}]*\}\s+from\s+['"][^'"]+['"]);[ \t]*$/gm,'').replace(/^export /gm,'');
 const context=vm.createContext({document,taskGraphMarkup:()=>''});vm.runInContext(source,context);
 for(const distance of [.02,.18]){
  if(distance===.18)details.setAttribute('open','');
  const wasOpen=details.hasAttribute('open');
  const evaluation={name:'打开抽屉',criterion:'保留原文 · 打开距离 ≥ 0.18 m',source:'mujoco_privileged_state',success:distance>=.18,checks:[{key:'open',label:'打开距离',actual:distance,expected:'≥ 0.18 m',unit:'m',passed:distance>=.18}]};
  const snapshot={ready:true,backend:{evaluator_source:'mujoco_privileged_state'}},raw=JSON.stringify(evaluation);
  Object.assign(context,{evaluation,snapshot});vm.runInContext('renderSceneEvaluation(evaluation,snapshot)',context);
  assert.equal(document.querySelector('#evaluation-criterion'),criterion);assert.equal(criterion.parentElement,details);
  assert.equal(criterion.textContent,evaluation.criterion);assert.match(evidence.textContent,new RegExp(String(distance)+' m'));
  assert.equal(JSON.stringify(evaluation),raw);assert.equal(details.hasAttribute('open'),wasOpen,'polling preserves the original disclosure open/closed attribute');
 }
});

function assertViewerReleased(f,page){
 const {document,panel,before}=f;
 assert.equal(panel.dataset.viewerMode,'inline');assert.equal(document.body.classList.contains('studio-viewer-maximized'),false);
 assert.equal(document.querySelectorAll('[inert]').length,0,'late completion cannot lock navigation or the current page');
 assert.equal(document.querySelector(`#${page}-view`).hidden,false);assert.equal(document.querySelector('.workspace-nav .selected').dataset.page,page);
 assert.ok(before.get('agent-stop').closest('.tieract-run-actions'));assert.ok(!panel.contains(before.get('agent-stop')));
 assert.ok(document.querySelector('#sim-frame')===before.get('sim-frame'));assert.equal(f.focusCalls(),0,'do not focus a hidden or obsolete fullscreen action');
}

test('research navigation invalidates pending fullscreen before a late rejection',async()=>{
 const f=navigationFixture();f.button.click();f.go('manual');
 assert.equal(f.document.querySelector('#workspace-view').hidden,true);assert.equal(f.panel.dataset.viewerMode,'inline');
 f.reject();await f.settle();
 assertViewerReleased(f,'manual');assert.equal(f.exits(),0);assert.equal(f.button.getAttribute('aria-busy'),'false');
});

test('research navigation exits late native fullscreen success without moving stops into the hidden workspace',async()=>{
 const f=navigationFixture();f.button.click();f.go('manual');f.succeed();await f.settle();
 assertViewerReleased(f,'manual');assert.equal(f.document.fullscreenElement,null);assert.equal(f.exits(),1);
 assert.equal(f.button.getAttribute('aria-busy'),'false');
});

test('research leave-return navigation cannot revive the old fullscreen request; a new explicit request still works',async()=>{
 for(const outcome of ['reject','succeed']){
  const f=navigationFixture();f.button.click();
  // Both actual navigation handlers run before any observer/promise checkpoint.
  f.go('manual');f.go('workspace');f[outcome]();await f.settle();
  assertViewerReleased(f,'workspace');assert.equal(f.exits(),outcome==='succeed'?1:0);
  f.panel.requestFullscreen=async()=>{throw new Error('new request denied');};
  f.button.click();await f.settle();assert.equal(f.panel.dataset.viewerMode,'page');
  f.button.click();await f.settle();assert.equal(f.panel.dataset.viewerMode,'inline');assert.equal(f.document.querySelectorAll('[inert]').length,0);
 }
});

for(const [width,height,sceneWidth] of [[1440,900,863],[1600,1000,975]]){
 test(`automatic camera rail ${width}x${height} restores every original node after fold/hidden/read/fullscreen/custom/empty`,()=>{
  const geometry={width,height,sceneWidth,mainHeight:height-52,contentBudget:true};
  let refresh=0;
  const f=workspace({},geometry,doc=>doc.querySelector('#capture-observation').addEventListener('click',()=>refresh++));
  const {document,window,before,render,notify,flushFrames,storage}=f,scene=document.querySelector('.scene-column'),area=document.querySelector('#workspace-view');
  const cameras=document.querySelector('#camera-panel'),heading=document.querySelector('.camera-heading'),grid=document.querySelector('.camera-grid'),panel=document.querySelector('.viewport-panel');
  const initialOrder=[...scene.children],headingNext=heading.nextSibling;
  render({ready:true,paused:true,agent:{},policy:{},evaluation:{success:false},events:[{id:1,message:'engine initialized'}]});flushFrames();
  assert.equal(document.querySelector('#studio-pane-evaluation').hidden,false);
  document.querySelector('#studio-tab-timeline').click();flushFrames();
  assert.equal(scene.classList.contains('studio-camera-rail'),false,'empty and filled panes share the same automatic camera layout');
  const start=()=>{document.querySelector('#studio-tab-evaluation').click();flushFrames();};start();
  const stable=()=>[area.style.getPropertyValue('--studio-image-height'),area.style.getPropertyValue('--studio-camera-height'),area.style.getPropertyValue('--studio-workspace-height')];
  const rail=stable();assert.ok(parseFloat(rail[0])>=200);assert.equal(scene.classList.contains('studio-camera-rail'),false);
  assert.equal(heading.parentElement,cameras);assert.deepEqual([...scene.children],initialOrder);
  for(let i=0;i<4;i++){notify(scene,'class');flushFrames();assert.deepEqual(stable(),rail);}
  heading.querySelector('.studio-fold-toggle').click();notify(cameras,'class');flushFrames();
  assert.equal(scene.classList.contains('studio-camera-rail'),false);assert.equal(scene.classList.contains('studio-cameras-toolbar'),false);
  assert.equal(heading.parentElement,cameras);
  assert.ok(parseFloat(stable()[0])>=parseFloat(rail[0]),'collapse releases the horizontal camera row while its original heading stays accessible');
  document.querySelector('#capture-observation').click();assert.equal(refresh,1);
  heading.querySelector('.studio-fold-toggle').click();notify(cameras,'class');flushFrames();assert.deepEqual(stable(),rail);
  assert.equal(heading.nextSibling,headingNext);assert.equal(heading.parentElement,cameras);
  cameras.hidden=true;notify(cameras,'hidden');flushFrames();assert.equal(scene.classList.contains('studio-camera-rail'),false);
  assert.ok(parseFloat(stable()[0])>=parseFloat(rail[0]));
  cameras.hidden=false;notify(cameras,'hidden');flushFrames();assert.deepEqual(stable(),rail);
  document.querySelector('#studio-dock-focus').click();flushFrames();assert.equal(scene.classList.contains('studio-camera-rail'),false);
  assert.equal(heading.parentElement,cameras);assert.ok(before.get('agent-stop').closest('.studio-dock-heading'));
  document.querySelector('#studio-dock-focus').click();flushFrames();assert.deepEqual(stable(),rail);
  for(const native of [true,false]){
   if(native)document.fullscreenElement=panel;else document.body.classList.add('studio-viewer-maximized');
   if(native)document.dispatchEvent(new window.Event('fullscreenchange'));else notify(document.body,'class');flushFrames();
   assert.equal(scene.classList.contains('studio-camera-rail'),false);assert.equal(heading.parentElement,cameras);
   if(native)document.fullscreenElement=null;else document.body.classList.remove('studio-viewer-maximized');
   if(native)document.dispatchEvent(new window.Event('fullscreenchange'));else notify(document.body,'class');flushFrames();assert.deepEqual(stable(),rail);
  }
  // Actual layout.js reorder class, including one with no custom-column marker.
  scene.insertBefore(cameras,panel);scene.classList.add('layout-arranged');notify(scene,'class');flushFrames();
  assert.equal(scene.classList.contains('studio-camera-rail'),false);assert.equal(cameras.nextElementSibling,panel);
  scene.insertBefore(panel,cameras);scene.classList.remove('layout-arranged');notify(scene,'class');flushFrames();assert.deepEqual(stable(),rail);
  document.querySelector('#studio-dock-toggle').click();f.measure(document.querySelector('#studio-dock'));flushFrames();
  assert.equal(scene.classList.contains('studio-camera-rail'),false);
  document.querySelector('#studio-dock-toggle').click();f.measure(document.querySelector('#studio-dock'));flushFrames();assert.deepEqual(stable(),rail);
  document.querySelector('#studio-tab-timeline').click();flushFrames();assert.equal(scene.classList.contains('studio-camera-rail'),false);
  start();const grip=document.querySelector('.studio-dock-grip');grip.dispatchEvent(Object.assign(new window.Event('keydown'),{key:'ArrowUp'}));flushFrames();
  assert.equal(scene.classList.contains('studio-camera-rail'),false);assert.ok(Number.isFinite(JSON.parse(storage.get('embodiworks.studio-display.v1')).dockHeight));
  assert.equal(grid,document.querySelector('.camera-grid'));assert.equal(heading.parentElement,cameras);
  for(const id of ['sim-frame','camera-front','camera-side','camera-wrist','capture-observation','pause','step','agent-stop','policy-stop'])assert.equal(document.getElementById(id),before.get(id));
  assert.equal(document.querySelector('#viewport').nextElementSibling,document.querySelector('.playback'));
 });
}

for(const geometry of [
 {width:1440,height:900,sceneWidth:863,mainHeight:848,contentBudget:true,measureWrapping:true},
 {width:1072,height:1244,sceneWidth:568,mainHeight:1192,contentBudget:true,measureWrapping:true}
]){
 test(`five-camera content at ${geometry.width}x${geometry.height} keeps natural flow through repeated measurements and returns safely to three`,()=>{
  let stopped=0;
  const f=workspace({},geometry,doc=>{const stop=doc.querySelector('#agent-stop');stop.disabled=false;stop.hidden=false;stop.addEventListener('click',()=>stopped++);});
  const {document,window,before,notify,render,flushFrames,measure}=f,scene=document.querySelector('.scene-column'),area=document.querySelector('#workspace-view'),grid=document.querySelector('.camera-grid'),cameras=document.querySelector('#camera-panel');
  render({ready:true,paused:true,agent:{active:true,status:'executing'},policy:{},evaluation:{success:false}});
  document.querySelector('#studio-tab-evaluation').click();flushFrames();
  const originalImage=area.style.getPropertyValue('--studio-image-height'),originalOrder=[...scene.children],originalImages=[...grid.querySelectorAll('img')];
  const extras=[];for(let i=0;i<2;i++){const figure=grid.firstElementChild.cloneNode(true);figure.querySelector('img').id='extra-camera-'+i;grid.append(figure);extras.push(figure);}
  notify(grid);flushFrames();
  const check=()=>{
   assert.equal(document.body.classList.contains('studio-content-fit'),false);assert.equal(document.body.classList.contains('studio-screen-frame'),false);
   assert.equal(scene.classList.contains('studio-camera-rail'),false);assert.equal(area.style.getPropertyValue('--studio-workspace-height'),'');
   assert.equal(area.style.getPropertyValue('--studio-camera-height'),'');assert.equal(area.style.getPropertyValue('--studio-camera-rail-width'),'');
   assert.equal(document.querySelector('#studio-dock').style.getPropertyValue('--studio-auto-dock-height'),'');
   assert.equal(grid.children.length,5);assert.deepEqual([...scene.children],originalOrder);
   assert.ok(grid.getBoundingClientRect().height>170,'both real CSS-budget rows remain present instead of a one-row accounting height');
   assert.ok(before.get('agent-stop').closest('.tieract-run-actions'));assert.equal(before.get('agent-stop').hidden,false);assert.equal(before.get('agent-stop').disabled,false);
   for(const img of originalImages)assert.ok(grid.contains(img));
  };
  check();for(let i=0;i<6;i++){measure(grid);notify(scene,'class');flushFrames();check();}
  before.get('agent-stop').click();assert.equal(stopped,1,'same original local handler remains reachable; no API is installed in this fixture');
  document.querySelector('#studio-dock-focus').click();flushFrames();assert.ok(before.get('agent-stop').closest('.studio-dock-heading'));
  document.querySelector('#studio-dock-focus').click();flushFrames();check();
  cameras.hidden=true;notify(cameras,'hidden');flushFrames();assert.equal(document.body.classList.contains('studio-content-fit'),true);
  cameras.hidden=false;notify(cameras,'hidden');flushFrames();check();
  if(geometry.width===1072){
   // A narrow observation column can wrap even THREE frames. Its eligibility
   // must not depend on the compressed camera-slot height from a prior pass.
   extras.forEach(node=>node.remove());geometry.sceneWidth=300;notify(grid);window.dispatchEvent(new window.Event('resize'));flushFrames();
   for(let i=0;i<5;i++){measure(grid);flushFrames();assert.equal(document.body.classList.contains('studio-content-fit'),false);assert.equal(grid.children.length,3);}
   geometry.sceneWidth=568;
  }else extras.forEach(node=>node.remove());
  notify(grid);flushFrames();assert.equal(document.body.classList.contains('studio-content-fit'),true);assert.equal(area.style.getPropertyValue('--studio-image-height'),originalImage);
 });
}

test('running original stop owns action width while disabled start yields; terminal and policy state retain control identities',()=>{
 const {document,before,render}=workspace(),actions=document.querySelector('.tieract-run-actions'),send=before.get('send'),stop=before.get('agent-stop'),bar=stop.parentElement;
 const css=postcss.parse(readFileSync(new URL('../src/workbench_reference.css',import.meta.url),'utf8'));
 // Selector matching is a static resting-state check; browser focus/hover is not emulated.
 const declarations=(node,prop)=>{let value;css.walkRules(rule=>{if(rule.parent.type==='root'&&/tieract-run-actions|studio-stopbar|#send/.test(rule.selector)&&!/:hover|:focus-visible|::/.test(rule.selector)&&node.matches(rule.selector))rule.walkDecls(prop,d=>value=d.value);});return value;};
 send.disabled=true;before.get('agent-one-round').disabled=true;stop.disabled=false;
 const cases=[{agent:{active:true,status:'thinking'},policy:{active:false},visible:'agent-stop'},
   {agent:{active:true,status:'stopping'},policy:{active:false},visible:'agent-stop'},
   {agent:{active:false},policy:{active:true,status:'executing'},visible:'policy-stop'}];
 for(const c of cases){const state={ready:true,paused:true,...c},saved=JSON.stringify(state);render(state);
   assert.equal(bar.dataset.active,'true');assert.equal(declarations(send,'display'),'none');assert.equal(declarations(bar,'flex'),'1 1 100px');
   assert.equal(document.querySelectorAll('.studio-stopbar button:not([hidden])').length,1);assert.equal(before.get(c.visible).hidden,false);assert.ok(before.get(c.visible).querySelector('svg'));assert.equal(declarations(before.get(c.visible),'border'),'0.5px solid var(--red-9)');
   assert.ok(before.get('agent-one-round').disabled);assert.equal(before.get('send'),actions.querySelector('#send'));assert.equal(send.closest('form').id,'command-form');assert.equal(JSON.stringify(state),saved);
 }
 render({ready:true,paused:true,agent:{active:false,status:'cancelled'},policy:{active:false}});assert.equal(bar.dataset.active,'false');assert.notEqual(declarations(send,'display'),'none');assert.equal(stop.hidden,true);
 assert.equal(document.querySelector('#agent-stop'),stop);assert.equal(document.querySelectorAll('#agent-stop').length,1);
});

test('Agent and policy dots mirror reported states independently of physical run/pause and flat stages preserve labels',()=>{
 const {document,render}=workspace();const css=postcss.parse(readFileSync(new URL('../src/workbench_reference.css',import.meta.url),'utf8'));
 const color=node=>{let result;css.walkRules(rule=>{if(rule.parent.type==='root'&&/live-dot|loop-stages/.test(rule.selector)&&node.matches(rule.selector))rule.walkDecls('background',d=>result=d.value);});return result;};
 for(const [status,expected] of [['idle','slate'],['waiting','slate'],['thinking','indigo'],['executing','indigo'],['error','red'],['verified','jade']]){
   const state={ready:true,paused:true,agent:{active:status==='thinking',status},policy:{active:false,status:'idle'}};render(state);
   assert.equal(color(document.querySelector('#agent-status').parentElement.querySelector('.live-dot')),`var(--${expected}-9)`);assert.equal(color(document.querySelector('#policy-status').parentElement.querySelector('.live-dot')),'var(--slate-9)');
   assert.equal(document.querySelector('#studio-physics').textContent,'物理暂停');
 }
 const stages=[...document.querySelectorAll('.loop-stages>[data-stage]')];assert.deepEqual(stages.map(s=>s.textContent),['观察','决策','执行','验收']);
 for(const node of stages)assert.equal(color(node),'transparent');
});

test('stopped stages retain only current saved observation; current activity, other rounds and other owners cannot inherit it',()=>{
 const {document,render,notify}=workspace();const stages=document.querySelector('.loop-stages'),history=document.querySelector('#agent-history');
 const state={ready:true,paused:true,agent:{run_id:'actual-run',round:1,active:false,status:'stopped'},policy:{active:false}};const saved=JSON.stringify(state);
 render(state);const observe=stages.querySelector('[data-stage=observing]');assert.equal(observe.textContent,'观察');
 history.dataset.observedKey=JSON.stringify(['actual-run',1]);notify(history,'data-observed-key');assert.equal(observe.textContent,'观察完成');assert.match(observe.title,/不代表任务验收通过/);
 for(const stage of stages.querySelectorAll('[data-stage]:not([data-stage=observing])')){assert.equal(stage.classList.contains('completed'),false);assert.match(stage.getAttribute('aria-label'),/未确认完成/);}
 render(state);assert.equal(observe.textContent,'观察完成','polls do not overwrite proven phase presentation');
 render({...state,agent:{...state.agent,active:true,status:'observing'}});assert.equal(observe.textContent,'观察');assert.equal(observe.classList.contains('active'),true);
 render({...state,agent:{...state.agent,round:2}});assert.equal(observe.textContent,'观察');
 render({...state,agent:{...state.agent,run_id:'next-run'}});assert.equal(observe.textContent,'观察');
 render({...state,policy:{run_id:'policy-run',round:1,status:'thinking',active:true}});assert.equal(stages.dataset.owner,'policy');assert.equal(observe.textContent,'观察');assert.equal(JSON.stringify(state),saved);
});

test('r15 original stopped explanation is directly visible; full errors and messages remain verbatim',()=>{
 const {document,before,render}=workspace(),message=before.get('agent-message');
 const state={ready:true,paused:true,agent:{run_id:'stopped-run',status:'stopped',active:false,message:'Agent已停止；未执行的模型输出已丢弃。'},policy:{}};
 message.textContent=state.agent.message;const original=JSON.stringify(state);render(state);
 assert.equal(message.closest('details'),null);assert.equal(document.querySelector('.tieract-status-detail'),null);assert.equal(message.hidden,false);assert.equal(message.parentElement.className,'agent-run-status');
 render(state);assert.equal(message.textContent,state.agent.message);
 const failure='真实错误\n'+'调用栈原文。'.repeat(200);message.textContent=failure;
 render({...state,agent:{...state.agent,status:'error',message:failure}});
 assert.equal(message.hidden,false);assert.equal(message.textContent,failure);assert.equal(message.closest('details'),null);
 render({...state,agent:{active:false,status:'idle',message:'配置模型后开始视觉任务。'}});assert.equal(message.hidden,true);
 render({...state,agent:{active:true,status:'thinking',message:'真实请求正在进行'}});assert.equal(message.hidden,false);
 assert.equal(JSON.stringify(state),original);
});

for(const [width,height,sceneWidth] of [[1440,900,876],[1600,1000,975]]){
 test(`r12 idle/running/stopped/record updates preserve scene-camera-dock geometry at ${width}x${height}`,()=>{
  const f=workspace({}, {width,height,sceneWidth,mainHeight:height-52,contentBudget:true});const {document,window,render,measure,flushFrames,storage}=f;
  const pane=document.querySelector('#studio-pane-timeline'),dock=document.querySelector('#studio-dock'),area=document.querySelector('#workspace-view');
  let naturalHeight=160;pane.getBoundingClientRect=()=>({height:naturalHeight});document.querySelector('.studio-dock-heading').getBoundingClientRect=()=>({height:40});
  const state={ready:true,paused:true,agent:{run_id:'actual-run',round:1,status:'stopped',active:false,message:'停止原文'},policy:{}};
  render(state);flushFrames();
  const geometry=()=>({work:area.style.getPropertyValue('--studio-workspace-height'),image:area.style.getPropertyValue('--studio-image-height'),rail:area.style.getPropertyValue('--studio-camera-rail-width'),camera:area.style.getPropertyValue('--studio-camera-height'),dock:dock.getBoundingClientRect().height});
  const stable=geometry();assert.equal(stable.dock,height*.24+16);assert.ok(dock.getBoundingClientRect().bottom<=height-10);
  for(const active of [true,false])for(const status of ['observing','thinking','executing','stopped'])for(const rowsHeight of [160,900,2200]){
   naturalHeight=rowsHeight;render({...state,agent:{...state.agent,active,status,round:rowsHeight}});measure(pane);flushFrames();assert.deepEqual(geometry(),stable);
  }
  render({...state,agent:{status:'idle'}});flushFrames();document.querySelector('#studio-tab-timeline').click();flushFrames();assert.deepEqual(geometry(),stable,'no run is not a different observation size');
  const focus=document.querySelector('#studio-dock-focus');focus.click();flushFrames();assert.equal(document.body.classList.contains('studio-content-fit'),false);focus.click();flushFrames();assert.deepEqual(geometry(),stable);
  const grip=document.querySelector('.studio-dock-grip');grip.dispatchEvent(Object.assign(new window.Event('keydown'),{key:'ArrowUp'}));flushFrames();
  const manual=dock.style.getPropertyValue('--studio-dock-height');naturalHeight=1200;render(state);measure(pane);flushFrames();assert.equal(document.body.classList.contains('studio-content-fit'),false);assert.equal(dock.style.getPropertyValue('--studio-dock-height'),manual);assert.ok(Number.isFinite(JSON.parse(storage.get('embodiworks.studio-display.v1')).dockHeight));
  focus.click();flushFrames();focus.click();flushFrames();assert.equal(dock.style.getPropertyValue('--studio-dock-height'),manual);
 });
}

test('shared shell keeps original heading and action nodes mounted across navigation',()=>{
 const f=navigationFixture(),{document,before,notify,go}=f,heading=document.querySelector('.page-heading'),title=heading.querySelector('h1'),header=document.querySelector('.header'),nav=document.querySelector('.workspace-nav');
 const original=new Map(['reset','layout-toggle','layout-reset'].map(id=>[id,document.getElementById(id)]));let resetClicks=0;before.get('reset').addEventListener('click',()=>resetClicks++);
 assert.ok(heading.parentElement===header);assert.equal(title.textContent,'实验工作台');assert.equal(document.querySelectorAll('.page-heading').length,1);
 assert.match(document.querySelector('.brand-icon').title,/TierAct.*具身研究平台/);
 for(const [page,label] of [['manual','使用手册'],['rsi','智能体工作流'],['comparison','方法对比'],['benchmarks','官方基准'],['workspace','实验工作台']]){
   go(page);notify(nav,'class');notify(document.body,'data-studio-page');
   assert.ok(heading.parentElement===header);assert.equal(title.textContent,label);assert.ok(heading.querySelector('h1')===title);
   for(const [id,node] of original){assert.ok(document.getElementById(id)===node);assert.ok(document.querySelector('.shell-page-actions').contains(node));assert.equal(document.querySelectorAll('#'+id).length,1);}
   assert.equal(document.querySelectorAll('.header').length,1);
 }
 before.get('reset').click();assert.equal(resetClicks,1,'original handler remains on the exact node');
 assert.equal(document.getElementById('help'),before.get('help'));assert.equal(document.getElementById('connection'),before.get('connection'));
});

test('r13 compacts only the exact active thinking/model template; original text remains accessible and all other messages stay verbatim',()=>{
 const {document}=workspace(),message=document.querySelector('#agent-message'),source=readFileSync(new URL('../src/main.js',import.meta.url),'utf8');
 const start=source.indexOf('  const genericWait='),end=source.indexOf('  const roundLimit=',start);assert.ok(start>0&&end>start);const code=source.slice(start,end);
 const base={active:true,status:'thinking',model:'long/model · id',message:'long/model · id 正在读取当前观察并选择下一步。'};
 const show=agent=>{const saved=JSON.stringify(agent);vm.runInNewContext(code,{agent,$:selector=>document.querySelector(selector)});assert.equal(JSON.stringify(agent),saved);};
 show(base);assert.equal(message.textContent,'等待模型响应');assert.equal(message.title,base.message);assert.equal(message.getAttribute('aria-label'),base.message);
 for(const agent of [{...base,active:false},{...base,status:'error'},{...base,model:''},{...base,message:base.message+'真实错误。'},{...base,message:'Router → other/model · 第 2 次请求'},{...base,message:'Harness 正在调用 observe。'},{...base,message:'工具调用未完成，请根据反馈调整：真实异常\ntrace'},{...base,status:'executing',message:'真实执行反馈'}]){
  show(agent);assert.equal(message.textContent,agent.message);assert.equal(message.title,'');assert.equal(message.getAttribute('aria-label'),null);
 }
});

test('r13 original settings follow sticky actions in their original form; long instructions/errors never move Stop into a disclosure',()=>{
 const {document,window,before,render}=workspace(),scroll=document.querySelector('.tieract-command-scroll'),actions=document.querySelector('.tieract-run-actions'),secondary=document.querySelector('.tieract-command-secondary');
 const raw='(:goal 原始任务 · 不改)\n'.repeat(60),error='真实错误\n'.repeat(60);before.get('command').value=raw;before.get('agent-message').textContent=error;
 render({ready:true,paused:true,agent:{active:true,status:'error',message:error},policy:{}});
 assert.ok(actions.parentElement===scroll);assert.ok(actions.nextElementSibling===secondary);assert.equal(scroll.children.length,4);
 let stops=0;before.get('agent-stop').addEventListener('click',()=>stops++);for(const d of secondary.querySelectorAll('details'))d.open=true;
 for(const top of [0,200,2000]){scroll.scrollTop=top;before.get('agent-stop').click();assert.ok(actions.parentElement===scroll);assert.equal(before.get('agent-stop').closest('details'),null);}
 assert.equal(stops,3);assert.equal(before.get('agent-stop').closest('form').id,'command-form');assert.equal(document.querySelectorAll('#agent-stop').length,1);
 assert.equal(document.querySelector('#agent-record-video').closest('form').id,'command-form');assert.equal(before.get('command').value,raw);assert.equal(before.get('agent-message').textContent,error);
 const harness=before.get('agent-harness-name'),settings=before.get('agent-settings');harness.textContent='Harness：工作台视觉闭环'; // Original observer still owns button text/title.
 assert.equal(document.querySelectorAll('.tieract-config-row').length,2);assert.ok(document.querySelector('.tieract-config').contains(settings));
});

test('r15 physical context uses only confirmed ready/paused state and hides on connection uncertainty',()=>{
 const {document,render,notify}=workspace(),badge=document.querySelector('#connection'),state={ready:true,paused:true,agent:{active:true,status:'thinking'},policy:{}};
 badge.dataset.connection='confirmed';render(state);
 const nodes=[...document.querySelectorAll('.tieract-runtime-physics')];assert.equal(nodes.length,2);
 for(const node of nodes){assert.equal(node.hidden,false);assert.equal(node.textContent,'物理暂停');}
 render({...state,paused:false,agent:{active:false,status:'stopped'}});
 for(const node of nodes){assert.equal(node.hidden,false);assert.equal(node.textContent,'物理运行','Agent stop does not imply physics pause');}
 for(const phase of ['uncertain','offline','unauthorized','forbidden','render_error']){
  badge.dataset.connection=phase;notify(badge,'data-connection');for(const node of nodes)assert.equal(node.hidden,true);
 }
 badge.dataset.connection='confirmed';notify(badge,'data-connection');for(const node of nodes)assert.equal(node.hidden,false);
 for(const snapshot of [{...state,ready:false},{...state,ready:undefined},{...state,paused:undefined},{...state,backend_switching:true}]){
  render(snapshot);for(const node of nodes)assert.equal(node.hidden,true);
 }
 render(state);for(const node of nodes){assert.equal(node.hidden,false);assert.equal(node.textContent,'物理暂停');}
 assert.deepEqual(state,{ready:true,paused:true,agent:{active:true,status:'thinking'},policy:{}});
});

test('r15 result continuation reuses the existing event handler, original records tab and run ID without changing filters',()=>{
 const {document,window,render,before}=workspace(),calls=[],records=document.querySelector('#results-records-tab'),filter=document.querySelector('#log-filter');
 // LinkeDOM resets selection while later options are cleared; seed the real selected DOM attribute.
 const selectedFilter=filter.options[1].value;for(const option of filter.options)option.removeAttribute('selected');filter.options[1].setAttribute('selected','');assert.equal(filter.value,selectedFilter);records.addEventListener('click',()=>calls.push('records'));
 // Execute the existing public handler, with only navigation/data reads stubbed.
 const research=readFileSync(new URL('../src/research.js',import.meta.url),'utf8');
 const handler=research.match(/window\.addEventListener\('embodiworks:open-result',[\s\S]*?\n  \}\);/)?.[0];assert.ok(handler);
 let recordMode='batches';
 const navigation={window,changePage:page=>calls.push(page),showResultsTab:tab=>calls.push(tab),
  get recordMode(){return recordMode;},showRecordMode:mode=>{recordMode=mode;calls.push(mode);},showRun:run=>calls.push(run.run_id)};
 vm.runInNewContext(handler,navigation);
 const state={ready:true,paused:true,agent:{active:false,status:'stopped',run_id:'actual-run'},policy:{active:false,status:'complete',run_id:'actual-policy'}};
 render(state);
 for(const [actor,id] of [['agent','actual-run'],['policy','actual-policy']]){
  const action=document.querySelector(`#${actor}-status`).closest('.agent-run-status').querySelector('.tieract-run-result');
  assert.equal(action.hidden,false);assert.equal(action.type,'button');action.click();assert.deepEqual(calls.splice(0),actor==='agent'?['records','logs','records','runs',id]:['records','logs','records',id]);
  assert.equal(filter.value,selectedFilter);assert.equal(document.querySelector('#agent-stop'),before.get('agent-stop'));
 }
 for(const agent of [{...state.agent,active:true},{...state.agent,active:undefined},{...state.agent,run_id:null}]){
  render({...state,agent});const action=document.querySelector('#agent-status').closest('.agent-run-status').querySelector('.tieract-run-result');assert.equal(action.hidden,true);action.click();assert.equal(calls.length,0);
 }
 render({...state,agent:{...state.agent,run_id:'next-run'}});document.querySelector('#agent-status').closest('.agent-run-status').querySelector('.tieract-run-result').click();assert.deepEqual(calls,['records','logs','records','next-run']);
});

test('r15 one original phase row follows the owner record column and survives asynchronous run replacement',async()=>{
 const {document,render,notify}=workspace(),stages=document.querySelector('.loop-stages'),agentHistory=document.querySelector('#agent-history'),policyHistory=document.querySelector('#policy-history');
 const originalFetch=globalThis.fetch;
 globalThis.fetch=async()=>({ok:true,json:async()=>({total:1,rounds:[{round:1,status:'cancelled',events:[]}],execution_trace:{spans:[]}})});
 const state={ready:true,paused:true,agent:{run_id:'original-agent',active:true,status:'thinking',round:1},policy:{}};
 try{
  render(state);renderRoundTimeline(agentHistory,state.agent);await new Promise(resolve=>setImmediate(resolve));notify(agentHistory);
  assert.equal(stages.parentElement,agentHistory.querySelector('.round-timeline-records'));assert.equal(stages.nextElementSibling.className,'round-columns');
  assert.equal(document.querySelectorAll('.loop-stages').length,1);assert.equal(stages.dataset.owner,'agent');
  const next={...state,agent:{...state.agent,run_id:'next-agent',active:false,status:'stopped'}};
  renderRoundTimeline(agentHistory,next.agent);assert.equal(document.querySelector('.loop-stages'),stages,'park the same original node before clearing records');render(next);
  await new Promise(resolve=>setImmediate(resolve));notify(agentHistory);assert.equal(stages.parentElement,agentHistory.querySelector('.round-timeline-records'));assert.equal(stages.dataset.evidenceKey,JSON.stringify(['next-agent',1]));
  assert.equal(stages.querySelector('[data-stage=thinking]').classList.contains('completed'),false,'cancelled request is not completed reasoning');
  const policy={...next,policy:{run_id:'policy-run',active:true,status:'executing',round:1}};
  renderRoundTimeline(policyHistory,policy.policy);await new Promise(resolve=>setImmediate(resolve));render(policy);notify(policyHistory);
  assert.equal(stages.dataset.owner,'policy');assert.equal(stages.parentElement,policyHistory.querySelector('.round-timeline-records'));assert.equal(document.querySelectorAll('.loop-stages').length,1);
  assert.equal(stages.querySelector('[data-stage=executing]').classList.contains('active'),true);
  renderRoundTimeline(policyHistory,{});assert.equal(document.querySelector('.loop-stages'),stages);render({ready:true,paused:true,agent:{},policy:{}});assert.equal(stages.hidden,true);assert.equal(stages.parentElement.id,'studio-pane-timeline');
 }finally{globalThis.fetch=originalFetch;}
});

 test('shared shell workspace/Lab round trips preserve nodes, draft, viewer and navigation state',()=>{
 const {document,go,notify,storage}=navigationFixture({lab:true});
 const nav=document.querySelector('.workspace-nav'),heading=document.querySelector('.page-heading'),viewer=document.querySelector('.viewport-panel'),draft=document.querySelector('#command');
 draft.value='retained unsent draft';const saved=[...storage.entries()];let resets=0;document.querySelector('#reset').addEventListener('click',()=>resets++);
 for(const page of ['lab','workspace','lab','workspace']){
  go(page);notify(nav,'class');notify(document.body,'data-studio-page');
  assert.equal(document.body.dataset.studioPage,page);assert.equal(nav.querySelector('[aria-current="page"]').dataset.page,page);
  assert.equal(document.querySelector('.page-heading'),heading);assert.equal(heading.parentElement,document.querySelector('.header'));
  assert.equal(document.querySelector('.viewport-panel'),viewer);assert.equal(document.querySelector('#command'),draft);assert.equal(draft.value,'retained unsent draft');
  assert.equal(document.querySelector('#lab-view').hidden,page!=='lab');assert.equal(document.querySelector('#workspace-view').hidden,page!=='workspace');
  assert.deepEqual([...storage.entries()],saved);assert.equal(resets,0);
 }
 });

if(process.env.SHELL_RENDER_DIR)test('export isolated real-CSS shell fixtures',()=>{
 const {document,go,notify}=navigationFixture({lab:true});
 const styles=[...readFileSync(new URL('../src/main.js',import.meta.url),'utf8').matchAll(/import ['"](.+?\.css)['"]/g)].map(m=>new URL('../src/'+m[1],import.meta.url).href);
 styles.push(new URL('../src/lab.css',import.meta.url).href);
 for(const script of document.querySelectorAll('script'))script.remove();
 for(const page of ['workspace','lab']){
  go(page);notify(document.querySelector('.workspace-nav'),'class');notify(document.body,'data-studio-page');
  const html='<!doctype html><html><head>'+styles.map(h=>'<link rel="stylesheet" href="'+h+'">').join('')+'</head>'+document.body.outerHTML+'</html>';
  writeFileSync(process.env.SHELL_RENDER_DIR+'/'+page+'.html',html);
 }
});

test('skills navigation opens the in-workspace view with a stable icon and accessible name',()=>{
 const {document,go,notify}=navigationFixture({lab:true});
 const button=document.querySelector('.workspace-nav [data-page=skills]');assert.ok(button);
 assert.ok(document.querySelector('#skills-view'));
 for(const page of ['workspace','lab']){go(page);notify(document.querySelector('.workspace-nav'),'class');assert.equal(button.getAttribute('aria-label'),'技能库');assert.equal(button.title,'技能库');assert.ok(button.querySelector('svg'));assert.equal(button.querySelector('span').textContent,'技能库');}
 go('skills');assert.equal(document.querySelector('#skills-view').hidden,false);assert.equal(document.querySelector('#workspace-view').hidden,true);
});
