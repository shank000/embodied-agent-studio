import packageInfo from '../package.json' with {type:'json'};
import {setActionLabel} from './action_label.js';
// Presentation adapter: move the existing controls, keep their original handlers.
const $ = selector => document.querySelector(selector);
const setText = (node,value) => {if(node.textContent!==value)node.textContent=value;};
const setTitle = (node,value) => {if(node.title!==value)node.title=value;};
const icon = path => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg>`;
const glyphs = {
  grid:'M4 4h6v6H4z M14 4h6v6h-6z M4 14h6v6H4z M14 14h6v6h-6z',
  eye:'M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
  robot:'M8 4h8 M12 2v2 M5 8h14v12H5z M2 11v6 M22 11v6 M9 12h.01 M15 12h.01 M9 16h6',
  cube:'m12 3 8 4.5v9L12 21l-8-4.5v-9L12 3Z M4 7.5l8 4.5 8-4.5 M12 12v9',
  refresh:'M4 9a8 8 0 1 1 0 6 M4 4v5h5',
  chevron:'m9 5 7 7-7 7',
  settings:'M12 8a4 4 0 1 1 0 8 4 4 0 0 1 0-8 M9 3h6l1 3 3 1 2 5-2 5-3 1-1 3H9l-1-3-3-1-2-5 2-5 3-1 1-3',
};
function menu(label, className, contents, glyph) {
  const root=document.createElement('details');root.className=`tieract-menu ${className}`;
  const summary=document.createElement('summary');summary.innerHTML=icon(glyph)+`<span>${label}</span><svg class="menu-chevron" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>`;
  const body=document.createElement('div');body.className='tieract-menu-body';body.append(...contents);root.append(summary,body);
  root.addEventListener('keydown',event=>{if(event.key==='Escape'){event.stopPropagation();root.open=false;summary.focus();}});
  root.addEventListener('focusout',event=>{if(event.relatedTarget&&!root.contains(event.relatedTarget))root.open=false;});
  document.addEventListener('pointerdown',event=>{if(root.open&&!root.contains(event.target))root.open=false;});
  return root;
}
function shortLabel(label, text) {
  const old=[...label.childNodes].find(node=>node.nodeType===3);
  if(old)old.textContent=text;
}

function refineConfigDialog(dialog) {
  const form=$('#agent-config-form'),apply=$('#apply-agent-config'),error=$('#config-error');
  const header=document.createElement('header');header.className='tieract-config-header';
  const heading=dialog.querySelector('h2');heading.id='tieract-config-title';dialog.setAttribute('aria-labelledby',heading.id);
  header.append($('#close-agent-config'),heading);dialog.prepend(header);
  const fields=document.createElement('div');fields.className='tieract-config-fields';
  const actions=document.createElement('footer');actions.className='tieract-config-actions';
  // Retain every field/help node, its form owner and all existing listeners.
  // Only the fields scroll; header and original submit/error area stay outside.
  const reference=$('#manual-reference')||$('#manual-view .manual-index');
  for(const id of ['harness-help','harness-mode-help','config-rounds-help'])reference.append($('#'+id));
  fields.append(...[...form.children].filter(node=>node!==apply&&node!==error));
  actions.append(error,apply);form.append(fields,actions);
  // Router keeps its own connection fields. Preserve the disabled single-model
  // nodes and values, but don't make users scroll past unused inputs.
  const single=document.createElement('section');single.className='tieract-single-model';
  const protocol=$('#config-provider').closest('label');protocol.before(single);
  const rounds=$('#config-rounds').closest('label');$('#config-harness-mode').closest('label').after(rounds);
  for(const node of [protocol,$('#config-model').closest('label'),$('#api-config-fields'),$('#reasoning-field').parentElement,
    $('#custom-reasoning-field'),$('#refresh-model-capabilities').parentElement,$('#model-capability-help'),$('#api-budget-fields'),$('#output-budget-help'),$('#provider-help')])single.append(node);
  const modelField=$('#config-model').closest('label'),capabilityAction=$('#refresh-model-capabilities').parentElement;
  modelField.classList.add('tieract-model-field');capabilityAction.classList.add('tieract-capability-action');
  modelField.after(capabilityAction,$('#model-capability-help'));
  const modelHeading=[...fields.querySelectorAll('.agent-config-section')].find(node=>node.textContent==='模型连接');
  const syncSingle=()=>{single.hidden=$('#config-provider').disabled;if(modelHeading)modelHeading.hidden=single.hidden;};
  // Keep the original compatibility result and validation owner; only its
  // position and disclosure change. A concise first sentence stays visible.
  const issue=$('#harness-compatibility'),details=document.createElement('details'),summary=document.createElement('summary');
  details.className='harness-issue';summary.setAttribute('aria-live','polite');details.append(summary,issue);rounds.after(details);
  const syncIssue=()=>{details.hidden=issue.hidden;summary.textContent=issue.textContent.split('。')[0];};
  new MutationObserver(syncIssue).observe(issue,{attributes:true,attributeFilter:['hidden'],childList:true,characterData:true,subtree:true});syncIssue();
  new MutationObserver(syncSingle).observe($('#config-provider'),{attributes:true,attributeFilter:['disabled']});syncSingle();
}

export function refineWorkbench() {
  const brand=$('.brand-icon');$('.header').prepend(brand);
  $('.brand').textContent='具身研究平台';brand.title='TierAct 具身研究平台';brand.setAttribute('aria-label','TierAct 具身研究平台');
  const version=document.createElement('span');version.className='reference-version';version.textContent=`v${packageInfo.version}`;$('.rail').append(version);
  const workspaceNav=$('[data-page="workspace"]');workspaceNav.querySelector('span').textContent='工作台';
  const manual=$('[data-page="manual"]');manual.querySelector('span').textContent='使用手册';
  const help=$('#help');help.setAttribute('aria-label','打开使用手册');help.title='使用手册';
  // Session initialization can append this existing link after refinement.
  // Relocate the same anchor; authentication, presence and navigation stay owned there.
  const pageHeading=$('.page-heading'),headerRight=$('.header-right');
  const placeAccountLink=()=>{const link=pageHeading.querySelector('.workspace-account-link');if(link)headerRight.append(link);};
  new MutationObserver(placeAccountLink).observe(pageHeading,{childList:true});placeAccountLink();
  const pageActions=document.createElement('div');pageActions.className='shell-page-actions';
  pageHeading.before(pageActions);
  for(const action of pageHeading.querySelectorAll('.layout-toolbar,#reset'))pageActions.append(action);
  // The shared header owns the title on every page; preserve the same nodes.
  if(pageHeading.parentElement!==$('.header'))$('.header').insertBefore(pageHeading,headerRight);

  const density=$('#studio-density'),densityLabel=document.createElement('label');densityLabel.textContent='显示密度';densityLabel.append(density);
  const layoutMenu=menu('布局','tieract-layout-menu',[densityLabel,$('#layout-toggle'),$('#layout-reset')],glyphs.grid);
  $('.layout-toolbar').append(layoutMenu);
  $('#layout-toggle').addEventListener('click',()=>{layoutMenu.open=false;});
  $('#studio-resources').innerHTML=icon(glyphs.settings)+'<span>配置环境</span>';
  for(const [id,label] of [['simulator-select','引擎'],['scene-select','场景'],['task-select','任务'],['scene-seed','Seed']])shortLabel($('#'+id).closest('label'),label);
  $('#apply-scene').textContent='应用';$('#apply-scene').title='应用所选场景、任务与布局种子';
  // Original environment instructions and lock details stay in their drawer.
  // loading_progress owns temporary error/progress placement without text copies.

  const title=document.createElement('strong');title.className='tieract-viewer-title';title.innerHTML=icon(glyphs.cube)+'仿真视窗';
  $('.viewport-header').prepend(title);$('.viewport-header').insertBefore($('.view-switch'),$('.render-info'));
  $('#viewport').title='左键旋转 / 右键或 Shift 拖动平移 / 滚轮缩放';
  // Fit the container to a decoded native image, without cropping, resampling
  // the image data, or changing the stream/fallback request lifecycle.
  const viewport=$('#viewport');
  const fitNativeFrame=image=>{
    if(image.naturalWidth>0&&image.naturalHeight>0&&!image.hidden){
      viewport.style.setProperty('--viewer-aspect',`${image.naturalWidth} / ${image.naturalHeight}`);
    }
  };
  for(const image of [$('#sim-frame'),$('#sim-poster')].filter(Boolean)){
    image.addEventListener('load',()=>fitNativeFrame(image));
    new MutationObserver(()=>fitNativeFrame(image)).observe(image,{attributes:true,attributeFilter:['hidden']});
    fitNativeFrame(image);
  }
  const displayMenu=menu('显示','tieract-display-menu',[$('.viewer-options')],glyphs.eye);
  $('.viewport-header').insertBefore(displayMenu,$('.render-info'));
  const metadata=menu('信息','tieract-metadata-menu',[$('.native-watermark')],glyphs.cube);
  metadata.querySelector('summary').title='环境版本与来源';
  const tools=document.createElement('div');tools.className='tieract-viewer-tools';tools.setAttribute('role','group');tools.setAttribute('aria-label','显示与环境信息');
  tools.append(displayMenu,metadata,$('.render-info'));$('.viewport-header').append(tools);
  const fullscreen=document.createElement('button');fullscreen.type='button';fullscreen.className='icon-button reference-fullscreen';fullscreen.id='reference-fullscreen';
  fullscreen.innerHTML=icon('M8 3H3v5 M16 3h5v5 M21 16v5h-5 M8 21H3v-5');
  const fullPanel=$('.viewport-panel');fullPanel.id||='reference-viewport-panel';
  fullscreen.setAttribute('aria-controls',fullPanel.id);
  const fullscreenLabel=document.createElement('span');fullscreenLabel.hidden=true;fullscreen.append(fullscreenLabel);
  const viewerMode=document.createElement('span');viewerMode.id='reference-viewer-mode';viewerMode.setAttribute('role','status');viewerMode.setAttribute('aria-live','polite');viewerMode.hidden=true;
  tools.append(viewerMode,fullscreen);
  let stopOrigin=null,returnFocus=null,mode='inline',pageMaximized=false,fullscreenPending=false,inertSiblings=[];
  const workspaceView=$('#workspace-view');
  let lifecycle=0,viewerLifecycle=-1,staleNativeExit=null;
  const inWorkbench=()=>!workspaceView.hidden&&fullPanel.isConnected&&!fullPanel.hidden&&$('.workspace-nav .selected')?.dataset.page==='workspace';
  const currentRequest=token=>token===lifecycle&&token===viewerLifecycle&&inWorkbench();
  const rememberFocus=()=>{returnFocus=document.activeElement?.focus&&document.activeElement!==document.body?document.activeElement:fullscreen;};
  const syncFullscreen=(restoreFocus=true)=>{
    const current=currentRequest(viewerLifecycle),native=document.fullscreenElement===fullPanel&&current;
    if(!current)pageMaximized=false;
    if(native)pageMaximized=false;
    const next=native?'native':pageMaximized?'page':'inline',active=next!=='inline';
    // Keep the same panel in its saved layout. Only siblings become inert while
    // the fixed page overlay is active, preserving prior inert attributes.
    if(next==='page'&&mode!=='page'){
      for(let branch=fullPanel;branch.parentElement;branch=branch.parentElement){
        for(const sibling of branch.parentElement.children)if(sibling!==branch&&!sibling.hasAttribute('inert')&&!sibling.matches('script,style,link')){sibling.setAttribute('inert','');inertSiblings.push(sibling);}
        if(branch.parentElement===document.body)break;
      }
    }else if(next!=='page'&&mode==='page'){
      for(const sibling of inertSiblings)sibling.removeAttribute('inert');inertSiblings=[];
    }
    document.body.classList.toggle('studio-viewer-maximized',next==='page');fullPanel.dataset.viewerMode=next;
    fullscreen.setAttribute('aria-pressed',String(active));
    setActionLabel(fullscreen,next==='native'?'退出全屏':next==='page'?'退出页面内最大化':'全屏观察',{target:fullscreenLabel,text:next==='native'?'退出全屏':next==='page'?'退出最大化':''});fullscreenLabel.hidden=!active;
    viewerMode.textContent=next==='native'?'原生全屏':next==='page'?'页面内最大化':'';viewerMode.hidden=!active;
    const stops=$('.studio-stopbar');
    if(stops){
      if(active&&!stopOrigin){stopOrigin={parent:stops.parentElement,next:stops.nextSibling};tools.prepend(stops);}
      else if(!active&&stopOrigin){stopOrigin.parent.insertBefore(stops,stopOrigin.next?.parentElement===stopOrigin.parent?stopOrigin.next:null);stopOrigin=null;}
    }
    if(active&&mode==='inline')fullscreen.focus({preventScroll:true});
    if(!active&&mode!=='inline'){
      if(restoreFocus&&inWorkbench()){
        const target=returnFocus?.isConnected&&!returnFocus.disabled&&!returnFocus.closest('[inert]')?returnFocus:fullscreen;
        target.focus({preventScroll:true});
      }
      returnFocus=null;
    }
    mode=next;
  };
  const discardStaleNative=()=>{
    if(staleNativeExit)return staleNativeExit;
    if(document.fullscreenElement!==fullPanel)return Promise.resolve();
    // Coalesce the fullscreenchange event and the late promise completion.
    staleNativeExit=Promise.resolve().then(()=>{
      if(document.fullscreenElement===fullPanel)return document.exitFullscreen();
    }).catch(()=>{setText($('#studio-display-note'),'浏览器未退出全屏，请按 Esc');})
      .finally(()=>{staleNativeExit=null;syncFullscreen(false);});
    return staleNativeExit;
  };
  const invalidateViewer=()=>{
    lifecycle++;pageMaximized=false;returnFocus=null;syncFullscreen(false);
    void discardStaleNative();
  };
  // Invalidate synchronously even if navigation leaves and returns before the
  // mutation observer runs. Keep research.js as the sole page-switch owner.
  document.addEventListener('click',event=>{
    const destination=event.target.closest?.('[data-page]');
    if(destination&&destination.dataset.page!=='workspace')invalidateViewer();
  },true);
  const lifecycleObserver=new MutationObserver((records=[])=>{
    if(!inWorkbench()||records.some(record=>record.attributeName==='hidden'&&record.oldValue===null))invalidateViewer();
  });
  lifecycleObserver.observe(workspaceView,{attributes:true,attributeFilter:['hidden'],attributeOldValue:true});
  fullscreen.addEventListener('click',async()=>{
    if(fullscreenPending||staleNativeExit||!inWorkbench())return;
    if(mode==='page'){pageMaximized=false;syncFullscreen();return;}
    // A fresh explicit action owns only the current lifecycle, not queued hide
    // records from an earlier leave/return. Browser requests remain single-flight
    // until settled because requestFullscreen has no cancellation API.
    lifecycleObserver.takeRecords();
    const exiting=document.fullscreenElement===fullPanel;
    const requestLifecycle=exiting?viewerLifecycle:++lifecycle;viewerLifecycle=requestLifecycle;
    if(!exiting)rememberFocus();
    fullscreenPending=true;fullscreen.setAttribute('aria-busy','true');
    try{
      if(exiting)await document.exitFullscreen();
      else if(typeof fullPanel.requestFullscreen==='function')await fullPanel.requestFullscreen();
      if(!currentRequest(requestLifecycle)){await discardStaleNative();syncFullscreen(false);return;}
      if(!exiting&&document.fullscreenElement!==fullPanel)pageMaximized=true;
      syncFullscreen();
    }catch{
      if(!currentRequest(requestLifecycle)){await discardStaleNative();syncFullscreen(false);return;}
      if(exiting){syncFullscreen();viewerMode.textContent='浏览器未退出全屏，请按 Esc';viewerMode.hidden=false;}
      else{pageMaximized=true;syncFullscreen();}
    }finally{fullscreenPending=false;fullscreen.setAttribute('aria-busy','false');}
  });
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape'&&!event.defaultPrevented&&mode==='page'){event.preventDefault();pageMaximized=false;syncFullscreen();}
  });
  document.addEventListener('fullscreenchange',()=>{
    if(document.fullscreenElement===fullPanel&&!currentRequest(viewerLifecycle))void discardStaleNative();
    syncFullscreen(inWorkbench());
  });syncFullscreen();
  $('.viewport-header').setAttribute('aria-label','观察工具');
  $('.playback').setAttribute('aria-label','物理播放控制');
  $('#step').textContent='物理单步';$('#step').setAttribute('aria-label','推进一个物理步长');
  $('.playback').append($('#sim-time'));
  // The actual renderer and its pointer/keyboard handlers stay on the same viewport.
  $('#viewport').after($('.playback'));
  for(const node of [...$('.speed-label').childNodes])if(node.nodeType===3)node.remove();
  const panel=$('.viewport-panel'),placeholder=$('#scene-error');
  const fps=$('#fps'),fpsDisplay=document.createElement('span');fpsDisplay.id='tieract-fps';fps.hidden=true;fps.after(fpsDisplay);
  const syncViewportStatus=()=>{
    const unavailable=!placeholder.hidden;
    panel.classList.toggle('tieract-viewer-unavailable',unavailable);
    setText(fpsDisplay,unavailable?'FPS 不可用':$('#viewport').dataset.frameState==='cached'?'最近画面':fps.dataset.paused==='true'?'已暂停':fps.textContent);
    // Pause belongs to the physics toolbar; don't repeat it as a frame rate.
    fpsDisplay.hidden=!unavailable&&viewport.dataset.frameState!=='cached'&&fps.dataset.paused==='true';
    setTitle(fpsDisplay,unavailable?'连接或画面未就绪，当前帧率不可用。':fps.dataset.paused==='true'?`物理已暂停；服务帧率 ${fps.textContent}`:$('#viewport').dataset.frameState==='cached'?'原生渲染器的最近画面，实时流尚未就绪。':'服务返回的实际帧率');
  };
  // Read the existing placeholder/source value; never change polling or retries.
  new MutationObserver(syncViewportStatus).observe(placeholder,{attributes:true,attributeFilter:['hidden']});
  new MutationObserver(syncViewportStatus).observe(fps,{childList:true,characterData:true,subtree:true,attributes:true,attributeFilter:['data-paused']});
  new MutationObserver(syncViewportStatus).observe($('#viewport'),{attributes:true,attributeFilter:['data-frame-state']});syncViewportStatus();
  const refresh=$('#capture-observation');refresh.innerHTML=icon(glyphs.refresh);refresh.setAttribute('aria-label','更新相机观察');refresh.title='更新观察';
  const cameraTitle=$('#camera-title'),cameraSummary=document.createElement('strong');cameraSummary.id='tieract-camera-title';cameraTitle.after(cameraSummary);
  const syncCameraTitle=()=>{setText(cameraSummary,cameraTitle.textContent.replace('Agent 的原生相机观察 / ','相机 / ').replace('Agent 的三路观察','相机 / 3'));setTitle(cameraSummary,$('#observation-time').textContent);};
  new MutationObserver(syncCameraTitle).observe(cameraTitle,{subtree:true,characterData:true,childList:true});
  new MutationObserver(syncCameraTitle).observe($('#observation-time'),{subtree:true,characterData:true,childList:true});syncCameraTitle();

  // Keep the original heading and stop-control home above the mode tabs.
  $('.agent').setAttribute('aria-label','控制台');
  $('.agent-heading h2').textContent='控制台';$('.agent-symbol').remove();$('.agent-heading .demo-badge')?.remove();
  for(const [id,label] of [['joints-tab','手动'],['agent-tab','Agent'],['policy-tab','VLA / WAM']]){const button=$('#'+id);button.title=button.textContent;button.textContent=label;}
  const settings=$('#agent-settings'),model=$('#agent-model-name'),harness=$('#agent-harness-name'),provider=$('#agent-provider-name');
  const config=document.createElement('div');config.className='tieract-config';settings.before(config);
  const harnessSource=document.createElement('span');harnessSource.className='tieract-config-source';harnessSource.append(harness,provider);
  const harnessValue=document.createElement('span');harnessValue.className='tieract-config-text';
  settings.replaceChildren(harnessValue);settings.insertAdjacentHTML('beforeend',icon(glyphs.chevron));settings.className='tieract-config-value';settings.setAttribute('aria-label','配置 Agent Harness');
  const modelButton=document.createElement('button');modelButton.type='button';modelButton.className='tieract-config-value';modelButton.setAttribute('aria-label','配置模型连接与 Router');modelButton.append(model);modelButton.insertAdjacentHTML('beforeend',icon(glyphs.chevron));
  // Both entries keep the existing configuration request/handler. Only initial
  // keyboard focus differs after that handler opens the shared dialog.
  const configDialog=$('#agent-config-dialog');let focusTarget=null,fromModel=false;
  refineConfigDialog(configDialog);
  settings.addEventListener('click',()=>{focusTarget=fromModel?'#config-model':'#config-harness';});
  modelButton.addEventListener('click',()=>{
    if(settings.disabled||modelButton.disabled)return;
    fromModel=true;try{settings.click();}finally{fromModel=false;}
  });
  new MutationObserver(()=>{
    if(configDialog.open&&focusTarget){const target=$(focusTarget);if(!target.disabled)target.focus();else $('#probability-router-editor [data-router=enabled]')?.focus();focusTarget=null;}
  }).observe(configDialog,{attributes:true,attributeFilter:['open']});
  for(const [label,button] of [['Harness',settings],['模型',modelButton]]){const row=document.createElement('div');row.className='tieract-config-row';const name=document.createElement('span');name.textContent=label;row.append(name,button);config.append(row);}
  config.append(harnessSource);
  const syncConfig=()=>{setText(harnessValue,harness.textContent.replace(/^Harness：/,''));setTitle(settings,harness.textContent);setTitle(modelButton,model.textContent+'\n'+provider.textContent);if(modelButton.disabled!==settings.disabled)modelButton.disabled=settings.disabled;};
  new MutationObserver(syncConfig).observe(settings,{attributes:true,attributeFilter:['disabled']});
  new MutationObserver(syncConfig).observe(harnessSource,{subtree:true,childList:true,characterData:true});
  new MutationObserver(syncConfig).observe(model,{subtree:true,childList:true,characterData:true});syncConfig();

  const form=$('#command-form'),taskLabel=form.querySelector(':scope>label');shortLabel(taskLabel,'');
  const taskName=document.createElement('span');taskName.id='tieract-command-task';taskName.textContent='任务指令';taskLabel.append(taskName);
  const expand=document.createElement('button');expand.type='button';expand.id='tieract-command-expand';expand.className='secondary small';
  setActionLabel(expand,'展开指令');expand.setAttribute('aria-controls','command');expand.setAttribute('aria-expanded','false');
  expand.addEventListener('click',()=>{const open=expand.getAttribute('aria-expanded')!=='true';expand.setAttribute('aria-expanded',String(open));setActionLabel(expand,open?'收起指令':'展开指令');form.classList.toggle('tieract-command-expanded',open);});
  $('#example-task').textContent='使用当前任务';
  const commandHeading=document.createElement('div');commandHeading.className='tieract-command-heading';
  taskLabel.before(commandHeading);commandHeading.append(taskLabel,$('#example-task'),expand);
  const actions=$('.composer-bottom');actions.classList.add('tieract-run-actions');actions.querySelector('span').remove();
  $('#send').insertAdjacentHTML('beforeend','<span>开始 Agent</span>');
  actions.append($('#agent-one-round'));$('#agent-one-round').textContent='Agent 单轮';$('#agent-one-round').setAttribute('aria-label','仅执行一轮动作决策');
  for(const id of ['agent-stop','policy-stop'])$('#'+id).insertAdjacentHTML('afterbegin',icon('M6 6h12v12H6Z'));
  const status=$('.agent-run-status');$('.composer').after(actions,status);
  // Keep the same fields and handlers in configuration → task → execution order.
  const agentPanel=$('#agent-panel');agentPanel.prepend(config,form);
  const contract=$('.agent-contract').closest('details');
  ($('#manual-reference')||$('#manual-view .manual-index')).append($('.agent-contract'));contract.remove();
  const pose=$('#agent-action');$('#studio-pane-tools').append(pose);
  const stages=$('.loop-stages');const verification=document.createElement('span');verification.dataset.stage='verifying';verification.textContent='验收';stages.append(document.createElement('i'),verification);
  for(const [id,label] of [['observing','观察'],['thinking','决策'],['executing','执行'],['verifying','验收']])stages.querySelector(`[data-stage="${id}"]`).textContent=label;
  for(const connector of stages.querySelectorAll('i'))connector.replaceChildren();
  $('#studio-pane-timeline').prepend(stages);
  const empty=document.createElement('p');empty.className='tieract-timeline-empty';empty.textContent='暂无执行记录';stages.after(empty);
  // Keep the original live criterion outside the replaceable evidence body.
  $('#evaluation-evidence').before($('#evaluation-criterion'));
  const budget=$('#agent-record-video').closest('details'),budgetSummary=budget.querySelector('summary');budgetSummary.firstChild.textContent='录制、预算与执行保护';budget.append($('#agent-run-budget'));
  const execution=$('#agent-execution-budget');if(execution){budget.append(execution);execution.open=true;}
  $('.agent-start-actions').remove();
  const repairSummary=$('.studio-repair>summary');if(repairSummary)repairSummary.textContent='诊断与恢复';
  // One natural content scroller, with the original action row outside it but
  // still owned by this form. No controls or handlers are cloned.
  const commandFields=document.createElement('div');commandFields.className='tieract-command-fields';
  commandFields.append(...[...form.children].filter(node=>node!==actions));
  const repair=$('.studio-repair');if(repair)commandFields.append(repair);
  const secondary=document.createElement('div');secondary.className='tieract-command-secondary';
  secondary.append(budget);if(repair)secondary.append(repair);
  const subgoal=document.createElement('p');subgoal.id='reference-subgoal';subgoal.hidden=true;subgoal.setAttribute('aria-label','当前子目标');status.querySelector('#agent-message').after(subgoal);
  const content=document.createElement('div');content.className='tieract-command-scroll';
  // One scroller in task → status → actions → settings order. The SAME action
  // row sticks to either visible edge when long task/settings content scrolls.
  // Keeping it a direct child avoids a short sticky containing block.
  content.append(commandFields,status,actions,secondary);form.append(content);
  // Keep the original message directly visible, including the real stop reason.
  for(const actor of ['agent','policy']){
    const runtime=$(`#${actor}-status`).closest('.agent-run-status');
    const physics=document.createElement('span');physics.className='tieract-runtime-physics';physics.hidden=true;
    runtime.firstElementChild.append(physics);
    const result=document.createElement('button');result.type='button';result.className='tieract-run-result';result.hidden=true;result.textContent='结果详情 ↗';
    result.addEventListener('click',()=>{
      if(result.hidden||result.disabled||!result.dataset.runId)return;
      const view=result.ownerDocument.defaultView;
      result.ownerDocument.querySelector('#results-records-tab').click();
      view.dispatchEvent(new view.CustomEvent('embodiworks:open-result',{detail:{run_id:result.dataset.runId}}));
    });
    runtime.append(result);
  }
  if(document.body.dataset.studioControl==='agent')actions.insertBefore($('.studio-stopbar'),$('#agent-one-round'));
  const verdict=document.createElement('button');verdict.type='button';verdict.className='tieract-verdict';verdict.innerHTML='<span>环境验收</span><span id="tieract-verdict-label"></span>'+icon(glyphs.chevron);
  verdict.addEventListener('click',()=>$('#studio-tab-evaluation').click());$('.agent').append(verdict);
  const syncVerdict=()=>{const result=$('#evaluation-result'),label=$('#tieract-verdict-label');const pending=verdict.dataset.pending==='true'&&result.classList.contains('pending');setText(label,pending?'待验收':result.textContent);setTitle(verdict,result.title||result.textContent);for(const state of ['success','pending','error'])label.classList.toggle(state,result.classList.contains(state));};
  new MutationObserver(syncVerdict).observe($('#evaluation-result'),{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['class']});
  new MutationObserver(syncVerdict).observe(verdict,{attributes:true,attributeFilter:['data-pending']});syncVerdict();
  const placeVerdict=()=>{const mode=document.body.dataset.studioControl;const host=mode==='agent'?$('#agent-status').closest('.agent-run-status'):mode==='policy'?$('#policy-status').closest('.agent-run-status'):$('.agent');if(verdict.parentElement!==host)host.append(verdict);};
  new MutationObserver(placeVerdict).observe(document.body,{attributes:true,attributeFilter:['data-studio-control']});placeVerdict();
}
