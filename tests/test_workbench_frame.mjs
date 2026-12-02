// Source/DOM/math checks only; these budgets are not browser pixel measurements.
// The new reference explicitly replaces full-width/side-rail geometry with a
// bounded contain stage, taller horizontal cameras and a thin empty dock.
// Evidence with content and explicit user heights retain their reading space.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import postcss from 'postcss';
import {fitWorkbenchFrame,cameraBandNeedsNaturalFlow} from '../src/workbench_frame.js';
const css=postcss.parse(readFileSync(new URL('../src/workbench_reference.css',import.meta.url),'utf8'));
const scope='body.studio-ui[data-studio-page=workspace]';
const decl=selector=>{const values={};css.walkRules(selector,r=>{if(r.parent.type==='root')for(const d of r.nodes)if(d.type==='decl')values[d.prop]=d.value;});return values;};
for(const [width,height,rail] of [[1600,1000,170],[1440,900,170],[1440,1000,170],[1280,720,170],[1072,1244,64]]){
 test(`reference CSS budget ${width}x${height}: native contain, horizontal cameras and visible evidence`,()=>{
  const content=width-rail-24-12,sceneWidth=width<=1200?content-330:(content-12)*.7;
  const reserved=52+24+32+52+36;
  const input={available:height-reserved,sceneWidth,aspect:960/640,sceneOverhead:140+Math.max(120,Math.min(170,height*.16)),dockHeight:92,windowHeight:height,consoleMinHeight:512};
  const snapshot=structuredClone(input),fit=fitWorkbenchFrame(input);
  assert.ok(fit.imageHeight>=240&&fit.imageWidth<=sceneWidth);
  assert.equal(fit.imageWidth/fit.imageHeight,1.5);assert.ok(fit.height>=512);
  assert.ok(fit.height>=fit.imageHeight+input.sceneOverhead);assert.equal(fit.dockGap,12);
  assert.equal(input.dockHeight,92);assert.deepEqual(input,snapshot);
  if(width>=1440&&height>=900)assert.ok(height-reserved-fit.height-12>=92,'the default empty evidence strip stays visible in this measured-chrome budget');
  if(height===720)assert.ok(reserved+fit.height+92>height,'short height scrolls rather than hiding task or stop controls');
  assert.equal(fit.cameraRailWidth,undefined);
 });
}
test('filled panels and manual heights keep their requested size; errors may grow the page',()=>{
 const input={available:720,sceneWidth:850,aspect:1.5,sceneOverhead:230,dockHeight:340,windowHeight:900};
 for(const [dockHeight,consoleMinHeight] of [[300,500],[360,500],[480,500],[340,767]]){
  const value={...input,dockHeight,consoleMinHeight},fit=fitWorkbenchFrame(value);
  assert.ok(fit.height>=consoleMinHeight);assert.ok(fit.imageHeight>=240);assert.equal(fit.imageWidth/fit.imageHeight,1.5);
  assert.equal(value.dockHeight,dockHeight);assert.ok(fit.dockMax>=480);
 }
});
test('native portrait and wide frames use exact ratio without stretching or synthesized crop',()=>{
 for(const aspect of [3/4,1.5,16/9])for(const dockHeight of [220,348,480]){
  const input={available:780,sceneWidth:916,aspect,sceneOverhead:230,dockHeight,windowHeight:1000};
  const fit=fitWorkbenchFrame(input);assert.ok(Math.abs(fit.imageWidth/fit.imageHeight-aspect)<1e-12);assert.ok(fit.imageWidth<=916);
  assert.ok(fit.height>=fit.imageHeight+230);assert.equal(fit.dockGap,12);
 }
});
test('invalid measurements and short screens release automatic geometry',()=>{
 const input={available:800,sceneWidth:568,aspect:1.5,sceneOverhead:230,dockHeight:320,windowHeight:1000};
 for(const patch of [{sceneWidth:0},{aspect:0},{sceneOverhead:NaN},{available:Infinity},{windowHeight:600}])assert.equal(fitWorkbenchFrame({...input,...patch}),null);
});
test('reference chrome, containment, fixed row cameras and three sizes are explicit and scope limited',()=>{
 assert.equal(decl(scope)['--studio-rail'],'170px');assert.equal(decl(scope)['--tieract-header'],'52px');
 assert.deepEqual(['--font-meta','--font-body','--font-title'].map(key=>decl(scope)[key]),['14px','16px','18px']);
 assert.equal(decl(scope+' main').gap,'12px');assert.equal(decl(scope+' main').overflow,'auto');
 assert.equal(decl(scope+' .scene-column #viewport')['aspect-ratio'],'var(--viewer-aspect,3/2)');
 assert.equal(decl(scope+' #viewport :is(#sim-frame,#sim-poster)')['object-fit'],'contain');
 assert.equal(decl(scope+' .camera-grid img')['object-fit'],'contain');
 assert.equal(decl(scope+' .camera-grid').display,'flex');assert.equal(decl(scope+' .camera-grid')['justify-content'],'center');assert.equal(decl(scope+' .camera-grid').gap,'10px');
 assert.equal(decl(scope+' .studio-dock.studio-dock-empty:not(.studio-dock-collapsed)')['--studio-dock-height'],undefined,'data emptiness cannot change geometry');
 assert.equal(decl(scope+' .studio-dock')['--studio-dock-height'],'clamp(200px,calc(20dvh + 20px),240px)');
 assert.equal(decl(scope+' #workspace-view + #studio-monitor').margin,'0');
 assert.equal(decl(scope+' .tieract-run-actions').position,'sticky');
 assert.equal(decl(scope+' .tieract-command-fields').overflow,'visible');
 assert.equal(decl(scope+' .workspace>.agent')['max-height'],'none');
 css.walkDecls(d=>{
  assert.ok(!(d.prop==='margin-top'&&d.value==='auto'&&d.parent.selector.includes('studio-monitor')));
  if(/^border(-width|-top|-bottom|-left|-right)?$/.test(d.prop))assert.ok([...d.value.matchAll(/([0-9.]+)px/g)].every(m=>Number(m[1])===.5),d.toString());
  if(d.prop==='font-size')assert.ok(['14px','16px','18px'].includes(d.value));
  if(d.prop==='object-fit')assert.equal(d.value,'contain');
 });
});
test('saved order and height keep ownership, read mode retains stop actions and fullscreen fits existing image',()=>{
 const source=readFileSync(new URL('../src/studio.js',import.meta.url),'utf8');
 assert.match(source,/workspace\.classList\.contains\('layout-arranged'\)/);
 assert.match(source,/workspace\.querySelector\('\.layout-fixed-height,\.layout-custom-columns,\.layout-arranged'\)/);
 assert.match(source,/const fit=eligible\?fitWorkbenchFrame/);
 assert.match(source,/setDockCollapsed\(prefs\.dockExpanded === false, false\)/);
 assert.match(source,/if \(focused\) \$\('\.studio-dock-actions'\)\.before\(stopbar\)/);
 assert.equal(decl(scope+' .viewport-panel:fullscreen #viewport').flex,'1');
 assert.equal(decl(scope+' .viewport-panel:fullscreen #viewport')['aspect-ratio'],'auto');
});


test('empty evidence releases height to native frames and taller cameras without changing their aspect',()=>{
 for(const [width,height,rail] of [[1600,1000,170],[1440,900,170],[1440,1000,170],[1280,720,170],[1072,1244,64]]){
  const content=width-rail-24-12,sceneWidth=width<=1200?content-330:(content-12)*.7;
  const common={available:height-196,sceneWidth,aspect:1.5,windowHeight:height,consoleMinHeight:512};
  const oldCameras=Math.max(96,Math.min(120,height*.11)),newCameras=Math.max(120,Math.min(170,height*.16));
  const before=fitWorkbenchFrame({...common,sceneOverhead:140+oldCameras,dockHeight:220});
  const after=fitWorkbenchFrame({...common,sceneOverhead:140+newCameras,dockHeight:92});
  assert.ok(newCameras>oldCameras);assert.ok(after.imageHeight>=before.imageHeight);
  if(width>=1440)assert.ok(after.imageHeight>before.imageHeight);
  assert.equal(after.imageWidth/after.imageHeight,1.5);
 }
 assert.equal(decl(scope+' .camera-grid')['--camera-slot-height'],'clamp(120px,16dvh,170px)');
 assert.equal(decl(scope+' .camera-grid figure>div').height,'auto');
 assert.equal(decl(scope+' .agent-heading h2')['font-size'],'16px');
 assert.equal(decl(scope+' .tieract-config')['grid-template-columns'],'minmax(0,1fr)');assert.equal(decl(scope+' .tieract-config-row')['grid-template-columns'],'56px minmax(0,1fr)');
 assert.equal(decl(scope+' .tieract-config-value')['min-height'],'34px');
});

test('view/mode use shallow Indigo while navigation and evidence retain their distinct secondary hierarchies',()=>{
 const selector=scope+' .view-switch button.selected';
 assert.equal(decl(selector).background,'var(--indigo-3)');assert.equal(decl(selector).color,'var(--indigo-11)');
 assert.equal(decl(selector)['border-color'],'var(--indigo-7)');
 assert.equal(decl(selector+':hover:not(:disabled)').background,'var(--indigo-4)');
 assert.equal(decl(selector+':hover:not(:disabled)').color,'var(--indigo-11)');
 const nav='body.studio-ui .workspace-nav button.selected';
 assert.equal(decl(nav).background,'var(--indigo-3)');assert.equal(decl(nav).color,'var(--indigo-11)');
 assert.equal(decl(nav+':hover:not(:disabled)').background,'var(--indigo-4)');
 const tabs=scope+' .studio-dock-tabs button';
 assert.equal(decl(tabs).background,'transparent');assert.equal(decl(tabs)['border-radius'],'0');
 assert.equal(decl(tabs)['border-bottom'],'0.5px solid transparent');
 assert.equal(decl(tabs+'[aria-selected=true]').background,'transparent');
 assert.equal(decl(tabs+'[aria-selected=true]').color,'var(--indigo-11)');
 assert.equal(decl(tabs+'[aria-selected=true]')['border-bottom-color'],'var(--indigo-9)');
 assert.equal(decl(tabs+':hover:not(:disabled)').background,'var(--slate-3)');
 assert.equal(decl(scope+' .model-card.selected').background,'var(--indigo-2)');
 assert.equal(decl(scope+' .model-card.selected strong').color,'var(--slate-12)');
 assert.equal(decl(scope+' .model-card.selected small').color,'var(--slate-11)');
 // Do not reintroduce the grouped solid state that erased navigation/tab hierarchy.
 css.walkRules(r=>{
  if(r.selector.includes('.workspace-nav')||r.selector.includes('.studio-dock-tabs'))
   r.walkDecls(/^(background|background-color)$/,d=>assert.notEqual(d.value,'var(--indigo-9)'));
 });
});

test('observation well uses the page-neutral surface without changing either native image',()=>{
 for(const file of ['style.css','studio.css']){
  const legacy=postcss.parse(readFileSync(new URL('../src/'+file,import.meta.url),'utf8'));
  let important=false;
  legacy.walkRules(r=>{if(r.selector.endsWith('.native-viewport'))r.walkDecls('background',d=>{important ||= Boolean(d.important);});});
  assert.equal(important,true,'this is the existing cascade the scoped override must defeat');
 }
 let background;
 css.walkRules(scope+' .scene-column #viewport',r=>r.walkDecls('background',d=>{background=d;}));
 assert.equal(background.value,'var(--slate-2)');assert.equal(background.important,true);
 // The ID-scoped important declaration wins over both legacy class selectors.
 for(const selector of [' #viewport :is(#sim-frame,#sim-poster)',' .camera-grid img']){
  assert.equal(decl(scope+selector)['object-fit'],'contain');assert.equal(decl(scope+selector).filter,'none');
 }
});

test('idle console follows natural content height; fitted console stays within the measured workspace',()=>{
 assert.equal(decl(scope+' .workspace>.agent')['align-self'],'start');
 assert.equal(decl(scope+'.studio-content-fit .workspace>.agent')['align-self'],'start');assert.equal(decl(scope+'.studio-content-fit .workspace>.agent')['max-height'],'var(--studio-workspace-height)');
 assert.equal(decl(scope+' #agent-panel').flex,'1 0 auto');
 assert.equal(decl(scope+' #agent-panel .agent-content').flex,'none');
 assert.equal(decl(scope+' .tieract-verdict').margin,'6px 0 0');
 const heading=decl(scope+' .tieract-command-heading');
 assert.equal(heading.display,'grid');assert.equal(heading['grid-template-columns'],'minmax(0,1fr) auto auto');
 assert.equal(heading.gap,'12px');
 assert.equal(decl(scope+' :is(#example-task,#tieract-command-expand)').margin,'0');
 assert.equal(decl(scope+' #command-form').flex,'none');
 assert.equal(decl(scope+' .tieract-run-actions').position,'sticky');
});

// CSS-derived budgets, not real browser measurements. Native rendering, dock
// preferences and frame-fit implementation are unchanged from published r3f5.
const number=value=>parseFloat(value);
function verticalPadding(selector){
 const values=decl(scope+selector).padding.split(/\s+/).map(number);
 return values.length<3?values[0]*2:values[0]+values[2];
}
function chromeBudget(width,height){
 const cameraHeight=Math.max(120,Math.min(170,height*.16));
 const top=number(decl(scope)['--tieract-header'])+verticalPadding(' main')+
  number(decl(scope+' .page-heading')['min-height'])+
  Math.max(number(decl(scope+' .tieract-context-line')['min-height']),width<=1200?42+verticalPadding(' .tieract-context-line')+1:0)+
  3*number(decl(scope+' main').gap);
 // The native image/camera row retain the same actual ratio and minimum sizes.
 const scene=Math.max(number(decl(scope+' .viewport-header')['min-height']),32+verticalPadding(' .viewport-header'))+
  Math.max(number(decl(scope+' .playback')['min-height']),32+verticalPadding(' .playback')+.5)+
  verticalPadding(' #camera-panel')+30+verticalPadding(' .camera-heading')+cameraHeight+
  2+number(decl(scope+' .scene-column').gap);
 return {top,scene,cameraHeight};
}
for(const [width,height,rail] of [[1600,1000,170],[1440,900,170],[1440,1000,170],[1280,720,170],[1072,1244,64]]){
 test(`round4 compact chrome releases native observation area at ${width}x${height} without shrinking cameras/evidence`,()=>{
  const current=chromeBudget(width,height),content=width-rail-24-12,sceneWidth=width<=1200?content-330:(content-12)*.7;
  const common={sceneWidth,aspect:1.5,dockHeight:92,windowHeight:height,consoleMinHeight:512};
  // Published r3f5: main vertical24, heading32, context52 (57 on two-row
  // summaries); viewport40, playback40.5, camera padding16/header36, gap12.
  const previous={top:52+24+32+(width<=1200?57:52)+36,scene:40+40.5+16+36+current.cameraHeight+2+12};
  const before=fitWorkbenchFrame({...common,available:height-previous.top,sceneOverhead:previous.scene});
  const after=fitWorkbenchFrame({...common,available:height-current.top,sceneOverhead:current.scene});
  assert.ok(current.top<previous.top);assert.ok(current.scene<previous.scene);
  assert.ok(after.imageHeight>=before.imageHeight);assert.ok(after.imageWidth<=sceneWidth);
  assert.equal(after.imageWidth/after.imageHeight,1.5);
  if(width>=1440)assert.ok(after.imageHeight>=before.imageHeight+28,'desktop chrome saving must become actual image area in this budget');
  if(height===720)assert.ok(current.top+after.height+12+92>height,'short screens scroll naturally instead of clipping controls');
  assert.equal(decl(scope+' .camera-grid')['--camera-slot-height'],'clamp(120px,16dvh,170px)');
 assert.equal(decl(scope+' .camera-grid figure>div').height,'auto');
  assert.equal(decl(scope+' .studio-dock')['--studio-dock-height'],'clamp(200px,calc(20dvh + 20px),240px)');
 });
}

test('in-page maximization fills the page without crop, retains playback and wraps exit and stop controls',()=>{
 const panel=scope+' .viewport-panel[data-viewer-mode=page]';
 assert.equal(decl(panel).position,'fixed');assert.equal(decl(panel).inset,'0');assert.equal(decl(panel).height,'100dvh');
 assert.equal(decl(panel+' #viewport').flex,'1');
 assert.equal(decl(panel+' #viewport').height,'0');
 assert.equal(decl(scope+' .viewport-panel:is(:fullscreen,[data-viewer-mode=page]) .playback').flex,'none');
 assert.equal(decl(scope+' .viewport-panel:is(:fullscreen,[data-viewer-mode=page]) .viewport-header')['flex-wrap'],'wrap');
 assert.equal(decl(scope+' .viewport-panel:is(:fullscreen,[data-viewer-mode=page]) .tieract-viewer-tools')['flex-wrap'],'wrap');
 assert.equal(decl(scope+' #viewport :is(#sim-frame,#sim-poster)')['object-fit'],'contain');
});

for(const [width,height,available,sceneWidth,cameraHeight] of [[1600,1000,834,975,160],[1440,900,734,863,144]]){
 test(`populated default dock fits the REAL ${width}x${height} boundary, including control and camera chrome`,()=>{
  const input={available,sceneWidth,aspect:1.5,sceneOverhead:134.5+cameraHeight,
   cameraHeight,dockHeight:height*.32,windowHeight:height,consoleMinHeight:547.33,
   consoleFitHeight:405,autoContent:true};
  const before=structuredClone(input),fit=fitWorkbenchFrame(input);
  assert.equal(fit.fitContent,true);
  assert.ok(fit.height+fit.dockGap+fit.dockHeight<=available,'entire workspace + gap + content dock must fit, not merely the image');
  assert.ok(fit.dockHeight===Math.round(height*.24+16),'viewport determines evidence height, not controller state');
  assert.ok(fit.height>=405,'the fixed console controls and scroll regions have space');
  assert.ok(fit.imageHeight>=200&&fit.cameraHeight>=100,'both real observation regions remain usable');
  assert.equal(fit.imageWidth/fit.imageHeight,1.5);assert.ok(fit.imageWidth<=sceneWidth);
  assert.ok(fit.imageHeight+fit.cameraHeight+134.5<=fit.height);
  assert.deepEqual(input,before);
  // Reading mode changes measurements. Restore must not learn the already
  // reduced camera size as a new fixed limit or shrink repeatedly on observers.
  const again=fitWorkbenchFrame({...input,cameraHeight:fit.cameraHeight,
   sceneOverhead:134.5+fit.cameraHeight,dockHeight:fit.dockHeight});
  assert.deepEqual(again,fit,'repeated measurements converge instead of accumulating shrink');
 });
}

test('content fitting accounts for extra chrome/collapsed cameras and never silently compresses explicit or short-screen layouts',()=>{
 const base={available:834,sceneWidth:975,aspect:1.5,sceneOverhead:294.5,cameraHeight:160,
  dockHeight:320,windowHeight:1000,consoleMinHeight:547.33,consoleFitHeight:405,autoContent:true};
 for(const cameraHeight of [0,160])for(const extra of [0,40,80]){
  const input={...base,available:base.available-extra,cameraHeight,sceneOverhead:134.5+cameraHeight};
  const fit=fitWorkbenchFrame(input);assert.equal(fit.fitContent,true);
  assert.ok(fit.height+fit.dockGap+fit.dockHeight<=input.available);assert.ok(fit.dockHeight>=220);
  assert.equal(fit.cameraHeight===0,cameraHeight===0);
 }
 const explicit=fitWorkbenchFrame({...base,autoContent:false,dockHeight:480});
 assert.notEqual(explicit.fitContent,true);assert.equal(explicit.imageHeight>=240,true);assert.ok(explicit.height>=547.33);
 const short=fitWorkbenchFrame({...base,windowHeight:720,available:554});
 assert.notEqual(short.fitContent,true,'short screens retain natural overflow');
 const impossible=fitWorkbenchFrame({...base,available:410});
 assert.notEqual(impossible.fitContent,true,'real extra UI content must not be clipped to force a fit');
 const idle=fitWorkbenchFrame({...base,autoContent:false,dockHeight:92});
 assert.ok(idle.imageHeight>fitWorkbenchFrame(base).imageHeight,'empty evidence still gives height to the main image');
});

test('fitted console has one natural content scroller and a separate action row of equal 34px controls',()=>{
 const fit=scope+'.studio-content-fit';
 assert.equal(decl(fit+' .workspace').height,'var(--studio-workspace-height)');
 assert.equal(decl(fit+' #command-form').display,'flex');
 assert.equal(decl(fit+' #command-form')['flex-direction'],'column');
 assert.equal(decl(fit+' #command-form')['grid-template-rows'],undefined);
 assert.equal(decl(fit+' .tieract-command-scroll').overflow,'auto');
 assert.equal(decl(fit+' .tieract-command-scroll').flex,'0 1 auto');
 assert.equal(decl(scope+' .tieract-command-fields').overflow,'visible');
 assert.equal(decl(scope+' .tieract-command-secondary').overflow,'visible');
 assert.equal(decl(scope+' .tieract-command-secondary')['max-height'],'none');
 const state=decl(scope+' #command-form .agent-run-status');
 assert.equal(state.flex,'none');assert.equal(state['min-height'],'0');assert.equal(state.border,'0');assert.equal(state.background,'var(--slate-2)');
 assert.equal(decl(scope+' #command-form .agent-run-status p')['max-height'],'none');
 assert.equal(decl(scope+' #command-form .agent-run-status p').overflow,'visible');
 assert.equal(decl(fit+' .tieract-run-actions').position,'sticky');
 assert.equal(decl(fit+' .tieract-run-actions').flex,'none');
 const action=decl(scope+' .tieract-run-actions :is(#send,#agent-one-round,.stop)');
 assert.equal(action.height,'34px');assert.equal(action['min-height'],'34px');assert.equal(action['box-sizing'],'border-box');
 assert.equal(action.display,'inline-flex');assert.equal(action['align-items'],'center');assert.equal(action['justify-content'],'center');
 assert.equal(decl(scope+' #send').height,'34px');
 assert.equal(decl(fit+' .camera-grid')['--camera-slot-height'],'var(--studio-camera-height,clamp(120px,16dvh,170px))');
 assert.equal(decl(scope+' .camera-grid img')['object-fit'],'contain');
 assert.equal(decl(fit+' .studio-dock').height,'var(--studio-auto-dock-height)');
});

test('default cameras never become an automatic vertical rail; saved layout guards retain ownership',()=>{
 const studio=readFileSync(new URL('../src/studio.js',import.meta.url),'utf8');
 assert.doesNotMatch(studio,/cameraRailEligible|setCameraPlacement|studio-camera-rail/);
 assert.match(studio,/workspace.querySelector\('\.layout-fixed-height,\.layout-custom-columns,\.layout-arranged'\)/);
 assert.doesNotMatch(css.toString(),/studio-camera-rail/);
 assert.equal(decl(scope+' .camera-grid')['flex-wrap'],'wrap');
});

test('wide and portrait desktop budgets keep one horizontal camera band below a bounded native stage',()=>{
 for(const [width,windowHeight] of [[2560,1392],[1600,1000],[1440,900],[1287,1400]]){
  const workspace=Math.min(1760,width-170-36),console=Math.min(420,Math.max(320,workspace*.3)),sceneWidth=workspace-console-12;
  assert.ok(console>=320&&console<=420);assert.ok(sceneWidth+console+12<=workspace);
  const input={available:windowHeight-166,sceneWidth,aspect:1.5,windowHeight,autoContent:true,consoleFitHeight:405,sceneOverhead:134.5+160,dockHeight:320,cameraCount:3,cameraHeight:160};
  const fit=fitWorkbenchFrame(input);
  assert.equal(fit.fitContent,true);assert.ok(fit.imageHeight>=200);assert.ok(fit.cameraHeight>=96);assert.equal(fit.imageWidth/fit.imageHeight,1.5);
  assert.ok(fit.height+fit.dockHeight+12<=input.available);assert.ok(fit.imageHeight+fit.cameraHeight+134.5<=fit.height+.01);
  assert.deepEqual(fitWorkbenchFrame({...input,sceneOverhead:134.5+fit.cameraHeight,cameraHeight:fit.cameraHeight,dockHeight:fit.dockHeight}),fit);
  assert.equal(fit.cameraRailWidth,undefined);
 }
});

test('camera labels bound to native aspect and semantic verdict styles remain local to live inspection',()=>{
 const figure=decl(scope+' .camera-grid figure');
 assert.equal(figure.width,'min(100%,max(130px,calc((100% - 20px) / 3)),calc(var(--camera-slot-height) * var(--camera-ratio,1.5)))');
 assert.equal(decl(scope+' .camera-grid figure>div')['aspect-ratio'],'var(--camera-aspect,3/2)');
 assert.equal(decl(scope+' .camera-grid img')['object-fit'],'contain');
 for(const [tone,color] of [['success','jade'],['pending','amber'],['error','red']]){
  assert.equal(decl(scope+' #evaluation-result.'+tone).color,`var(--${color}-11)`);
  assert.equal(decl(scope+' #tieract-verdict-label.'+tone).color,`var(--${color}-11)`);
 }
});

test('default observations form a compact centered band with a single shared white boundary',()=>{
 const band=decl(scope+' .camera-grid');assert.equal(band.display,'flex');assert.equal(band['flex-wrap'],'wrap');assert.equal(band['justify-content'],'center');assert.equal(band.gap,'10px');
 assert.equal(decl(scope+' .camera-grid figure').flex,'0 1 auto');
 assert.equal(decl(scope+' .scene-column').background,'var(--white)');assert.equal(decl(scope+' .scene-column').border,'0.5px solid var(--slate-6)');
 assert.equal(decl(scope+' .scene-column>.panel').border,'0');
 for(const [space,height] of [[975,170],[863,144],[568,170]]){
  const width=Math.min(height*1.5,Math.max(130,(space-2*parseFloat(band.gap))/3),space),used=3*width+2*parseFloat(band.gap),start=(space-used)/2;
  assert.ok(start>=0);assert.ok(used<=space);assert.equal(width/(width/1.5),1.5);
  const origins=[start,start+width+10,start+2*(width+10)];
  assert.equal(origins[1]-(origins[0]+width),10);assert.equal(origins[2]-(origins[1]+width),10);
 }
 for(const space of [975,568,300])for(const count of [3,5]){
  const frameWidth=Math.min(space,Math.max(130,(space-20)/3),170*1.5);
  const perRow=Math.max(1,Math.floor((space+10+1e-8)/(frameWidth+10)));
  assert.ok(perRow*frameWidth+(perRow-1)*10<=space+1e-8);
  if(count===5||space===300)assert.ok(Math.ceil(count/perRow)>1,'additional or narrow cameras wrap instead of being squeezed into one line');
 }

});

test('fitted console shares the observation baseline; original actions stay fixed and one content area scrolls',()=>{
 const fit=scope+'.studio-content-fit',card=decl(fit+' .workspace>.agent');
 assert.equal(card.height,'auto');assert.equal(card['max-height'],'var(--studio-workspace-height)');assert.equal(card['align-self'],'start');
 for(const selector of [' #agent-panel',' #command-form'])assert.equal(decl(fit+selector).flex,'1 1 auto');assert.equal(decl(fit+' .tieract-command-scroll').flex,'0 1 auto');
 assert.equal(decl(fit+' .tieract-command-scroll').overflow,'auto');
 for(const selector of [' .tieract-command-fields',' .tieract-command-secondary'])assert.equal(decl(scope+selector).overflow,'visible');
 assert.equal(decl(scope+' #command-form .agent-run-status')['margin-top'],undefined);
 assert.equal(decl(fit+' .tieract-run-actions').flex,'none');
});

test('all navigation buttons own identical 16px type and insets; desktop brand follows the 170px rail grid',()=>{
 const nav='body.studio-ui .workspace-nav button[data-page]',wide='body.studio-ui .workspace-nav button[data-page]';
 assert.equal(decl(nav)['font-size'],'16px');assert.equal(decl(nav+'>'+ 'span')['font-size'],'16px');
 assert.equal(decl(nav).border,'0');assert.equal(decl(wide).padding,'8px');assert.equal(decl(wide).gap,'10px');
 // The data-page specificity beats the later generic secondary-action padding,
 // equally for all six entries; no special benchmark translation/offset.
 const item=readFileSync(new URL('../src/benchmarks.js',import.meta.url),'utf8');assert.match(item,/function button\(label,className='secondary'\)/);
 const styles={};css.walkAtRules('media',at=>{if(at.params==='(min-width:1201px)')at.walkRules(r=>styles[r.selector]=Object.fromEntries(r.nodes.filter(n=>n.type==='decl').map(n=>[n.prop,n.value])));});
 assert.equal(styles['body.studio-ui .header .brand-icon'].width,'calc(var(--studio-rail) - 16px)');
 assert.equal(styles['body.studio-ui .header .brand-icon'].flex,'none');assert.equal(decl('body.studio-ui .header .brand-icon strong')['font-size'],'18px');assert.equal(decl('body.studio-ui .header .brand-icon strong')['font-weight'],'700');assert.equal(decl('body.studio-ui .header .brand-icon strong').color,'var(--slate-12)');
 assert.equal(styles['body.studio-ui .header .brand']['font-size'],'16px');
 const rail=parseFloat(decl(scope)['--studio-rail']),headerInset=16,headerGap=12,mainInset=12;
 assert.equal(headerInset+rail-16+headerGap,rail+mainInset);assert.equal(rail+mainInset,182);
});

test('multi-camera or potentially wrapped strips reject a single-row automatic fit using stable horizontal bounds',()=>{
 const input={available:734,sceneWidth:863,aspect:1.5,windowHeight:900,autoContent:true,consoleFitHeight:373,dockHeight:320,
  sceneOverhead:353.5,cameraHeight:234,cameraCount:5};
 assert.equal(fitWorkbenchFrame(input),null,'the reported 457px workspace must not contain a 579px scene');
 for(const cameraHeight of [112,234,298,350])assert.equal(fitWorkbenchFrame({...input,cameraHeight}),null,'current fitted height cannot flip eligibility');
 for(const [cameraCount,sceneWidth,natural] of [[5,863,true],[5,568,true],[5,1700,true],[3,300,true],[3,425,true],[3,426,false],[2,285,true],[2,286,false],[1,180,false]]){
  assert.equal(cameraBandNeedsNaturalFlow({cameraCount,sceneWidth,cameraVisible:true}),natural);
  assert.equal(cameraBandNeedsNaturalFlow({cameraCount,sceneWidth,cameraVisible:false}),false);
 }
 assert.notEqual(fitWorkbenchFrame({...input,cameraHeight:0,sceneOverhead:73.5})?.fitContent,undefined,'hidden/collapsed camera pixels need no multi-row budget');
 // Tie conservative admission dimensions to the current CSS contract.
 assert.equal(decl(scope+' #camera-panel').padding,'0 8px 4px');assert.equal(decl(scope+' .camera-grid').gap,'10px');
 assert.match(decl(scope+' .camera-grid figure').width,/max\(130px,calc\(\(100% - 20px\) \/ 3\)\)/);
});

test('empty timeline stays naturally readable without any data-driven dock height rule',()=>{
 const margin=parseFloat(decl(scope+' .tieract-timeline-empty').margin),padding=parseFloat(decl(scope+' .studio-dock-content').padding);
 const rootLineHeight=22.4,rootClientHeight=51;
 assert.ok(rootLineHeight+2*8+2*8>rootClientHeight,'the former 8px margin reproduces the reported overflow');
 assert.ok(rootLineHeight+2*margin+2*padding<=rootClientHeight);assert.equal(margin,4);
 const base=postcss.parse(readFileSync(new URL('../src/studio.css',import.meta.url),'utf8'));
 let overflow; base.walkRules('body.studio-ui .studio-dock-content',r=>r.walkDecls('overflow',d=>overflow=d.value));
 assert.equal(overflow,'auto');assert.equal(decl(scope+' .studio-dock-content').overflow,undefined);
 assert.equal(decl(scope+' .studio-dock.studio-dock-empty:not(.studio-dock-collapsed)')['--studio-dock-height'],undefined,'data emptiness cannot change geometry');
});

test('compact configuration and native verdict hierarchy use existing semantic colors and accessible focus',()=>{
 assert.equal(decl(scope+' .tieract-config-value').border,'0.5px solid var(--slate-6)');assert.equal(decl(scope+' .tieract-config-value').background,'var(--white)');
 assert.equal(decl(scope+' .tieract-config-value')['min-height'],'34px');
 assert.equal(decl(scope+' .tieract-config-value:hover:not(:disabled)').background,'var(--indigo-3)');
 assert.equal(decl(scope+' .tieract-config-value:focus-visible').outline,'0.5px solid var(--indigo-9)');
 assert.equal(decl(scope+' .tieract-command-heading>label')['font-size'],'16px');assert.equal(decl(scope+' .tieract-command-heading>label')['font-weight'],'600');
 assert.equal(decl(scope+' #example-task').color,'var(--indigo-11)');
 assert.equal(decl(scope+' #evaluation-result')['font-size'],'18px');assert.equal(decl(scope+' .evaluation-summary strong')['font-size'],'18px');
 assert.equal(decl(scope+' .evaluation-summary dd>span')['font-size'],'14px');
 assert.equal(decl(scope+' .playback #status-dot').background,'var(--slate-9)');
 assert.equal(decl(scope+' .playback #status-dot.running').background,'var(--jade-9)');
 // The product continues to consume the original paused / disconnect class,
 // rather than introducing a second physics-state inference in UI code.
 const main=readFileSync(new URL('../src/main.js',import.meta.url),'utf8');
 assert.match(main,/\$\('#status-dot'\)\.classList\.toggle\('running',!state\.paused\)/);
 assert.match(main,/\$\('#status-dot'\)\.classList\.remove\('running'\)/);
});

test('r14 desktop real two-lane trace and a record fit side by side within the unchanged dock',()=>{
 const px=n=>parseFloat(n)||0;
 const header=px(decl(scope+' .studio-dock-heading')['min-height'])+.5;
 const stages=px(decl(scope+' .loop-stages')['min-height']);
 const summary=px(decl(scope+' .run-execution-inspector>summary')['min-height']);
 const filter=px(decl(scope+' .trace-compact .trace-heading')['min-height'])+2;
 const axis=px(decl(scope+' .trace-compact .trace-axis')['line-height'])+2;
 const lane=px(decl(scope+' .trace-compact .trace-track').height)+2*px(decl(scope+' .trace-compact .trace-lane').margin);
 const trace=summary+filter+axis+lane*2;
 const record=20.5+40+4+.5+36; // column, full two-line feedback, row padding/border, paging
 const required=header+8+Math.max(trace,stages+record)+1;
 assert.equal(trace,136,'real filter + axis + two lanes, no invented empty lane');
 for(const [windowHeight,available,sceneWidth,expected] of [[900,774,876,232],[1000,874,975,256]]){
  const fit=fitWorkbenchFrame({available,sceneWidth,aspect:1.5,windowHeight,autoContent:true,consoleFitHeight:373,sceneOverhead:134.5+160,dockHeight:320,cameraCount:3,cameraHeight:160});
  assert.equal(fit.dockHeight,expected);assert.ok(required<=fit.dockHeight,'both columns visible without resizing native canvas');
  assert.ok(fit.height+12+fit.dockHeight<=available);assert.ok(fit.imageHeight>=200);assert.ok(fit.imageHeight+fit.cameraHeight+134.5<=fit.height);assert.equal(fit.imageWidth/fit.imageHeight,1.5);
 }
 assert.equal(decl(scope+' .trace-compact .execution-trace').border,'0');assert.equal(decl(scope+' .trace-compact .trace-detail').overflow,'visible');
 assert.equal(decl(scope+' .trace-compact .trace-track')['border-radius'],'0');assert.equal(decl(scope+' .run-execution-inspector').margin,'0');
});

test('status hierarchy, numeric units and advanced entries stay within the original single scroller',()=>{
 assert.equal(decl(scope+' .agent-run-status>div:first-child strong')['font-size'],'16px');
 assert.equal(decl(scope+' #command-form:has(.agent-run-status[data-active=true]) :is(.agent-run-status,.tieract-run-actions)').background,'var(--indigo-2)');
 const message=decl(scope+' .agent-run-status[data-active=true] :is(#agent-message,#policy-message,#reference-subgoal)');assert.equal(message.color,'var(--slate-12)');assert.equal(message['font-size'],'18px');assert.equal(message['font-weight'],'600');
 assert.equal(decl(scope+' .run-timer .timer-wall strong')['font-size'],'18px');
 assert.equal(decl(scope+' .run-timer :is(.timer-label,.timer-metric small)')['font-size'],'14px');
 assert.equal(decl(scope+' .run-timer .timer-request')['font-size'],'14px');assert.equal(decl(scope+' .run-timer').border,'0');
 assert.equal(decl(scope+' .tieract-command-secondary').display,'flex');assert.equal(decl(scope+' .tieract-command-secondary')['flex-wrap'],'nowrap');
 assert.equal(decl(scope+' .tieract-command-secondary>.studio-fold').flex,'0 0 auto');
 assert.equal(decl(scope+' #command-form .agent-run-status p')['max-height'],'none');assert.equal(decl(scope+'.studio-content-fit .tieract-command-scroll').overflow,'auto');
 assert.equal(decl(scope+' .camera-grid img')['object-fit'],'contain');assert.equal(decl(scope+' .camera-grid figcaption')['font-size'],'14px');assert.equal(decl(scope+' .camera-grid figcaption')['border-radius'],'0');
});

test('expanded budget and diagnosis cannot form a second flex column or shrink their fields',()=>{
 const column=decl(scope+' .tieract-command-secondary'),item=decl(scope+' .tieract-command-secondary>.studio-fold');
 assert.equal(column['flex-direction'],'column');assert.equal(column['flex-wrap'],'nowrap');
 assert.equal(column['align-items'],'stretch');assert.equal(column['max-width'],'100%');
 assert.equal(column.overflow,'visible','do not mask horizontal overflow or hide optional parameters');
 assert.equal(item.flex,'0 0 auto','open details grow naturally, without percentage main-axis basis');
 assert.equal(item.width,'100%');assert.equal(item['max-width'],'100%');assert.equal(item['min-width'],'0');
 assert.equal(decl(scope+' .tieract-command-secondary>.studio-fold[open]')['flex-basis'],undefined);
 assert.equal(decl(scope+' .tieract-run-actions').position,'sticky');
 assert.equal(decl(scope+'.studio-content-fit .tieract-command-scroll').overflow,'auto');
 // Source cascade contract for both viewport sizes; real scrollWidth/geometry is Root's browser check.
 for(const viewport of [1440,1600])assert.equal(column['flex-wrap'],'nowrap',`${viewport}: expanded 409px details must remain in the same column`);
});

test('r12 fixed viewport budget ignores legacy content preference and preserves native/manual contracts',()=>{
 for(const [windowHeight,available,sceneWidth,expected] of [[900,774,876,232],[1000,874,975,256]]){
  const args={available,sceneWidth,aspect:1.5,windowHeight,autoContent:true,consoleFitHeight:373,sceneOverhead:134.5+160,dockHeight:320,cameraCount:3,cameraHeight:160};
  const fit=fitWorkbenchFrame(args);assert.equal(fit.dockHeight,expected);
  assert.deepEqual(fitWorkbenchFrame({...args,preferredDockHeight:160}),fit);assert.deepEqual(fitWorkbenchFrame({...args,preferredDockHeight:340}),fit,'r11 data-driven preference has been removed');
  assert.ok(fit.height+fit.dockHeight+12<=available);assert.ok(fit.height>=373);assert.equal(fit.imageWidth/fit.imageHeight,1.5);assert.ok(fit.cameraHeight>100);
  assert.equal(fitWorkbenchFrame({...args,autoContent:false,dockHeight:350}).fitContent,undefined);
 }
 assert.equal(decl(scope)['--studio-rail'],'170px');
});

test('r12 header, responsive task and parallel native observation share explicit geometry without cropping',()=>{
 assert.equal(decl('body.studio-ui .header').height,'52px');assert.equal(decl('body.studio-ui .header')['grid-template-columns'],'calc(var(--studio-rail) - 16px) minmax(0,1fr) auto');assert.equal(decl('body.studio-ui .header>.brand').display,'none');
 assert.equal(decl('body.studio-ui .header>.page-heading').display,'flex');assert.equal(decl('body.studio-ui .header>.page-heading').margin,'0');
 assert.equal(decl(scope+' #command').height,'clamp(88px,calc(16dvh - 56px),100px)');assert.equal(decl(scope+' #command')['min-height'],'88px');
 assert.equal(decl(scope+' #command-form.tieract-command-expanded #command').height,'220px');
 for(const h of [720,900,1000])assert.equal(Math.max(88,Math.min(100,h*.16-56)),{720:88,900:88,1000:100}[h]);
 const fit=scope+'.studio-content-fit';
 assert.equal(decl(scope+' .camera-grid').display,'flex');assert.equal(decl(scope+' #viewport :is(#sim-frame,#sim-poster)')['object-fit'],'contain');
});

test('r12 enabled Stop owns opaque existing Red styling; disabled single-round and current-request timing remain secondary',()=>{
 const enabled=decl(scope+' .studio-stopbar :is(#agent-stop,#policy-stop):enabled');assert.equal(enabled.opacity,'1');assert.equal(enabled.color,'var(--white)');assert.equal(enabled['border-color'],'var(--red-9)');assert.equal(enabled.background,'var(--red-9)');assert.equal(enabled['font-size'],'16px');assert.equal(enabled['font-weight'],'600');
 assert.equal(decl(scope+' .studio-stopbar :is(#agent-stop,#policy-stop):enabled:hover').background,'var(--red-10)');assert.equal(decl(scope+' .studio-stopbar .stop').border,'0.5px solid var(--red-9)');
 assert.equal(decl(scope+' .tieract-run-actions #agent-one-round:disabled').color,'var(--slate-11)');assert.equal(decl(scope+' .run-timer .timer-request>strong')['font-size'],'14px');
 assert.equal(decl(scope+' .run-timer .timer-wall strong')['font-size'],'18px');
 assert.equal(decl(scope+' .round-pagination-actions').display,'flex');assert.equal(decl(scope+' .round-pagination-actions').gap,'4px');assert.equal(decl(scope+' .round-list-count')['margin-left'],'auto');
 const source=readFileSync(new URL('../src/main.js',import.meta.url),'utf8'),mapping=source.match(/function renderAgent\(\)\{[\s\S]*?const names=(\{[^;]+\});/)[1];
 for(const pair of ["observing:'Agent 观察中'","thinking:'Agent 决策中'","executing:'Agent 执行中'","stopped:'Agent 已停止'","verified:'评价器确认成功'","model_done:'模型自报完成（非验收）'","round_complete:'本轮已结束'"])assert.ok(mapping.includes(pair),pair);
});

test('r14 active control mode is secondary to enabled Stop; viewport tools remain separate',()=>{
 const selected=decl(scope+' .control-tabs button.selected:not(:disabled)');assert.equal(selected.background,'var(--indigo-9)');assert.equal(selected.color,'var(--white)');assert.equal(selected['border-color'],'transparent');assert.equal(selected['font-weight'],'600');
 assert.equal(decl(scope+' .control-tabs button.selected:hover:not(:disabled)').background,'var(--indigo-4)');
 assert.equal(decl(scope+' .view-switch button.selected').background,'var(--indigo-3)');
 css.walkRules(rule=>{if(rule.nodes.some(d=>d.prop==='background'&&['var(--indigo-9)','var(--indigo-10)'].includes(d.value)))assert.ok(!rule.selector.includes('fullscreen'));});
});

test('r12 compact navigation never narrows the complete header brand into a 48px slot',()=>{
 const at=params=>css.nodes.find(n=>n.type==='atrule'&&n.params===params);
 const middle=at('(min-width:681px) and (max-width:1200px)').nodes[0];assert.equal(middle.nodes.find(d=>d.prop==='grid-template-columns').value,'110px minmax(0,1fr) auto');
 const phone=at('(max-width:680px)').nodes.find(r=>r.selector==='body.studio-ui .header');assert.equal(phone.nodes.find(d=>d.prop==='grid-template-columns').value,'110px minmax(0,1fr)');assert.equal(phone.nodes.find(d=>d.prop==='height').value,'auto');
 const brand=css.nodes.filter(n=>n.type==='atrule'&&n.params==='(max-width:1200px)').flatMap(n=>n.nodes).find(r=>r.selector==='body.studio-ui .header .brand-icon');assert.equal(brand.nodes.find(d=>d.prop==='width').value,'auto');
 assert.equal(at('(min-width:1001px) and (max-width:1200px)').nodes[0].nodes.find(d=>d.prop==='--studio-rail').value,'64px','navigation remains compact independently of brand width');
});

test('native camera height belongs to one horizontal row and collapsed/reading/manual paths remain independent',()=>{
 const base={available:874,sceneWidth:975,aspect:1.5,windowHeight:1000,autoContent:true,consoleFitHeight:373,sceneOverhead:134.5+160,dockHeight:320,cameraCount:3,cameraHeight:160};
 const fit=fitWorkbenchFrame(base);
 assert.ok(fit.height>=134.5+fit.cameraHeight+fit.imageHeight);assert.equal(fit.imageWidth/fit.imageHeight,1.5);
 assert.ok(fitWorkbenchFrame({...base,sceneOverhead:100,cameraHeight:0}).imageHeight>fit.imageHeight);
 assert.notEqual(fitWorkbenchFrame({...base,autoContent:false,dockHeight:480}).fitContent,true);
 assert.equal(decl(scope+' .camera-grid img')['object-fit'],'contain');
});

test('r13 task/state/actions are contiguous with one scroller and a direct sticky action child; runtime surface has no nested rounded tile',()=>{
 const fit=scope+'.studio-content-fit';assert.equal(decl(fit+' .tieract-command-scroll').overflow,'auto');assert.equal(decl(scope+' .tieract-command-scroll').gap,'0');
 for(const selector of [' .tieract-command-fields',' .tieract-command-secondary'])assert.equal(decl(scope+selector).overflow,'visible');
 const action=decl(fit+' .tieract-run-actions');assert.equal(action.position,'sticky');assert.equal(action.top,'0');assert.equal(action.bottom,'0');
 const state=decl(scope+' #command-form .agent-run-status');assert.equal(state['margin-top'],undefined);assert.equal(state.margin,'0');assert.equal(state['border-radius'],'6px 6px 0 0');assert.equal(state.background,'var(--slate-2)');assert.equal(decl(scope+' .tieract-run-actions')['border-radius'],'0 0 6px 6px');
 assert.equal(decl(scope+' .run-timer .timer-cumulative strong')['font-size'],'14px');assert.equal(decl(scope+' .run-timer .timer-wall strong')['font-size'],'18px');
 assert.equal(decl(scope+' .tieract-config-value>:is(span,#agent-model-name)')['-webkit-line-clamp'],'2');assert.equal(decl(scope+' .tieract-config-value>:is(span,#agent-model-name)')['white-space'],'normal');
});

test('r14 desktop 60/40 timeline reverts to full width for narrow, reading, custom edit and user-opened evidence',()=>{
 const media=css.nodes.find(n=>n.type==='atrule'&&n.params==='(min-width:1200px)');assert.ok(media);
 const parallel=scope+':not(.studio-dock-focused):not(.layout-editing) .round-timeline-body:not(:has(.round-record[open]))';
 const get=selector=>Object.fromEntries(media.nodes.find(n=>n.selector===selector).nodes.filter(n=>n.type==='decl').map(n=>[n.prop,n.value]));
 assert.equal(decl(scope+' .round-timeline-body')['grid-template-columns'],'minmax(0,1fr)');assert.equal(get(parallel)['grid-template-columns'],'minmax(0,3fr) minmax(0,2fr)');
 assert.equal(get(parallel+'>.run-execution-inspector')['border-left'],'0.5px solid var(--slate-6)');
 const scroll=get(parallel+' .run-execution-trace-body');assert.equal(scroll['max-height'],'200px');assert.equal(scroll.overflow,'auto');assert.ok(28+parseFloat(scroll['max-height'])<=230);
 for(const [viewport,rail] of [[1600,170],[1440,152],[1200,64]]){
  const inner=viewport-rail-24-24; // workspace gutters and dock inner padding
  const records=(inner-12)*.6,trace=(inner-12)*.4;
  const flexible=records-100-100-24-16;
  assert.ok(flexible>300,`${viewport}: room for action/feedback after fixed 100px columns`);
  assert.ok(trace-12-84>200,`${viewport}: actual time track remains readable after label and divider`);
 }
 const columns=decl(scope+' .round-columns')['grid-template-columns'];assert.equal(columns,'100px minmax(0,1.5fr) minmax(0,1fr) 100px');
 assert.equal(decl(scope+' .round-record>summary.round-summary')['grid-template-columns'],columns);
 assert.equal(decl(scope+' .trace-compact .trace-heading label').position,'static','filter has its own line, not overlapping the title');
 assert.equal(decl(scope+' .agent-run-status>div:first-child strong').color,'var(--slate-12)');
 assert.equal(decl(scope+' .round-timeline-body').color,'var(--slate-12)');
});

test('r15 larger default evidence budget fits available space, clamps genuine shortages and leaves explicit layouts untouched',()=>{
 const base={available:774,sceneWidth:876,aspect:1.5,windowHeight:900,autoContent:true,consoleFitHeight:373,sceneOverhead:134.5+160,dockHeight:320,cameraCount:3,cameraHeight:160};
 for(const [windowHeight,available,expected] of [[900,774,232],[1000,874,256]]){
  const fit=fitWorkbenchFrame({...base,windowHeight,available});assert.equal(fit.dockHeight,expected);assert.ok(fit.height+fit.dockGap+fit.dockHeight<=available);assert.equal(fit.imageWidth/fit.imageHeight,1.5);
  assert.ok(fit.height>=base.consoleFitHeight);assert.ok(fit.cameraHeight>=120);assert.ok(fit.imageHeight>=200);assert.ok(fit.imageHeight+fit.cameraHeight+134.5<=fit.height);
 }
 const constrained=fitWorkbenchFrame({...base,available:630});assert.equal(constrained.fitContent,true);assert.equal(constrained.dockHeight,206);assert.equal(constrained.height,411);assert.ok(constrained.imageHeight+constrained.cameraHeight+134.5<=constrained.height);assert.ok(constrained.cameraHeight>=96);
 assert.notEqual(fitWorkbenchFrame({...base,available:570}).fitContent,true,'impossible space uses natural flow, not clipping controls');
 for(const dockHeight of [220,350,480])assert.notEqual(fitWorkbenchFrame({...base,autoContent:false,dockHeight}).fitContent,true);
 assert.equal(decl(scope+' .loop-stages')['min-height'],'22px');assert.equal(decl(scope+' .loop-stages')['max-width'],'420px');assert.equal(decl(scope+' .loop-stages')['flex-wrap'],'wrap');
 const stopped=decl(scope+' .agent-run-status[data-status=stopped]>div:first-child strong');assert.equal(stopped['font-size'],'16px');assert.equal(stopped.color,'var(--slate-12)');
 assert.equal(decl(scope+' .tieract-run-result').background,'var(--white)');assert.equal(decl(scope+' .tieract-run-result')['font-size'],'14px');
});


test('bounded default columns and content-hugging console cannot inherit an unbounded 30 percent card',()=>{
 const def=scope+':not(.layout-editing) .workspace:not(.layout-custom-columns):not(.layout-arranged):not(.layout-fixed-height):not(:has(.layout-custom-columns,.layout-arranged,.layout-fixed-height))';
 assert.equal(decl(def)['grid-template-columns'],'minmax(0,1fr) clamp(320px,30%,420px)');
 assert.equal(decl(def)['max-width'],'1760px');assert.equal(decl(def)['margin-inline'],'auto');
 assert.equal(decl(scope+' .workspace>.agent')['min-width'],'0');
 const card=decl(scope+'.studio-content-fit .workspace>.agent');assert.equal(card.height,'auto');assert.equal(card['max-height'],'var(--studio-workspace-height)');assert.equal(card['align-self'],'start');
 assert.equal(decl(scope+' .agent-heading')['flex-wrap'],'wrap');
});

test('verification measurements use compact widths and XYZ can wrap instead of clipping',()=>{
 assert.equal(decl(scope+' #studio-pane-evaluation')['max-width'],'1200px');
 assert.equal(decl(scope+' .evaluation-summary')['grid-template-columns'],'repeat(auto-fit,minmax(min(100%,160px),220px))');
 const telemetry=decl(scope+' #studio-pane-evaluation .telemetry-cell :is(span,strong,.mono)');assert.equal(telemetry['white-space'],'normal');assert.equal(telemetry['overflow-wrap'],'anywhere');assert.equal(telemetry['max-width'],'100%');
 assert.equal(decl(scope+' .evaluation-summary strong')['font-size'],'18px');
});
