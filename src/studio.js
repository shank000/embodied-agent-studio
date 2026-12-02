// Presentation only: reuse existing controls and their listeners, never issue commands.
import {initCameraViewer} from './camera_viewer.js';
import {refineWorkbench} from './workbench_view.js';
import {engineLabel} from './engine_label.js';
import {setActionLabel} from './action_label.js';
import {fitWorkbenchFrame,cameraBandNeedsNaturalFlow} from './workbench_frame.js';
const $ = selector => document.querySelector(selector);
const PREFS = 'embodiworks.studio-display.v1';
function syncObservationStage(){
  const stages=$('.loop-stages');if(!stages)return;
  const observation=stages.querySelector('[data-stage=observing]');
  const history=$(`#${stages.dataset.owner}-history`),records=history&&!history.hidden?history.querySelector('.round-timeline-records'):null;
  // Move the one original phase row with its original evidence dataset.
  const home=records||$('#studio-pane-timeline');if(home&&stages.parentElement!==home)home.prepend(stages);
  const complete=!observation.classList.contains('active')&&Boolean(stages.dataset.evidenceKey&&history?.dataset.observedKey===stages.dataset.evidenceKey);
  observation.classList.toggle('completed',complete);observation.textContent=complete?'观察完成':'观察';
  observation.title=observation.classList.contains('active')?'正在采集本轮观察。':complete?'本轮已保存成功观察；不代表任务验收通过。':'未记录本轮成功观察。';
  for(const stage of stages.querySelectorAll('[data-stage]'))stage.setAttribute('aria-label',`${stage.textContent}，${stage.classList.contains('active')?'进行中':stage.classList.contains('completed')?'已记录':'未确认完成'}`);
}
function syncRuntimePhysics(){
  const connection=$('#connection');
  const confirmed=connection?.dataset.ready==='true'&&connection.dataset.switching!=='true'
    &&(!connection.dataset.connection||connection.dataset.connection==='confirmed');
  for(const node of document.querySelectorAll('.tieract-runtime-physics'))node.hidden=!confirmed||node.dataset.known!=='true';
}
let ready = false;
let lastPlan = '';
let showDockContent = () => {};
const text = (selector, value) => { const node = $(selector); if (node && node.textContent !== value) node.textContent = value; };
const el = (tag, className, content) => { const node = document.createElement(tag); node.className = className; if (content) node.textContent = content; return node; };

function fold(title, nodes, open = false) {
  const present = nodes.filter(Boolean);
  if (!present.length) return;
  const details = el('details', 'studio-fold'); details.open = open;
  details.append(el('summary', '', title)); present[0].before(details);
  for (const node of present) details.append(node);
  details.addEventListener('invalid', () => { details.open = true; }, true);
  return details;
}

export function initStudio() {
  if (ready || !$('#workspace-view')) return;
  ready = true; document.body.classList.add('studio-ui');
  let prefs = {};
  try { prefs = JSON.parse(localStorage.getItem(PREFS) || '{}') || {}; } catch { /* Display preferences are optional. */ }
  const save = () => { try { localStorage.setItem(PREFS, JSON.stringify(prefs)); } catch { text('#studio-display-note', '显示已调整；浏览器无法保存偏好。'); } };

  const nav = $('.workspace-nav');
  $('.rail-item')?.remove(); $('.rail-version')?.remove(); $('.avatar')?.remove();
  $('.brand-icon').after(nav);
  const names = {workspace: ['仿真工作台', '工作台', 'M4 5h16v12H4z M9 21h6 M12 17v4'], rsi: ['智能体工作流', '智能体工作流', 'M5 5h5v5H5z M14 14h5v5h-5z M14 5h5v5h-5z M7 10v6h7 M10 7h4'], comparison: ['方法对比', '方法对比', 'M12 4v16 M6 8h12 M6 8l-3 6h6L6 8 M18 8l-3 6h6l-3-6 M8 20h8'], logs: ['实验结果与分析', '结果分析', 'M5 3h10l4 4v14H5z M9 11h6 M9 15h6 M14 3v5h5'], benchmarks: ['官方基准', '官方基准', 'M8 4h8v6a4 4 0 0 1-8 0z M8 6H4v3a4 4 0 0 0 4 4 M16 6h4v3a4 4 0 0 1-4 4 M12 14v6 M8 21h8']};
  names.lab=['训练与评测','训练与评测','M9 3h6 M10 3v6L5 18a2 2 0 0 0 2 3h10a2 2 0 0 0 2-3l-5-9V3 M8 15h8'];
  names.skills=['技能库','技能库','M6 4h12v16l-6-3.5L6 20z M9 8h6 M9 12h4'];
  names.routing=['路由决策','路由决策','M5 5v14 M5 10h6l5-5m-5 5 5 5 M13 5h4v4 M13 15h4v-4'];
  names['model-api']=['模型 API','模型 API','M7 7h10v10H7z M9 3v4 M15 3v4 M9 17v4 M15 17v4 M3 9h4 M3 15h4 M17 9h4 M17 15h4 M10 10h4v4h-4z'];
  names.manual=['使用手册','使用手册','M12 5v15 M3 4h5a4 4 0 0 1 4 2 4 4 0 0 1 4-2h5v15h-5a4 4 0 0 0-4 2 4 4 0 0 0-4-2H3z'];
  names.workspace[1]='工作台';
  for (const button of nav.querySelectorAll('[data-page]')) {
    const [label, short, path] = names[button.dataset.page];
    button.setAttribute('aria-label', label); button.title = label;
    button.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg><span>${short}</span>`;
  }
  nav.querySelector('.nav-detail')?.remove();

  const toolbar = $('.layout-toolbar');
  $('.page-heading').insertBefore(toolbar, $('#reset'));
  const resources = el('button', 'secondary studio-resource-toggle', '环境与任务');
  resources.id = 'studio-resources'; resources.type = 'button'; resources.setAttribute('aria-controls', 'studio-library');
  $('.library').id = 'studio-library';
  const density = el('select', 'studio-density'); density.id = 'studio-density'; density.setAttribute('aria-label', '界面显示密度');
  density.append(new Option('舒适', 'comfortable'), new Option('紧凑', 'compact'));
  density.value = prefs.density === 'compact' ? 'compact' : 'comfortable';
  document.body.dataset.density = density.value;
  density.addEventListener('change', () => { prefs.density = density.value; document.body.dataset.density = density.value; save(); });
  toolbar.prepend(resources, density);
  const displayNote = el('span', 'studio-display-note'); displayNote.id = 'studio-display-note'; displayNote.setAttribute('role', 'status'); toolbar.append(displayNote);
  const narrow = matchMedia('(max-width: 1279px)');
  let resourceChoice = false;
  function updateResources() {
    const visible = resourceChoice;
    document.body.classList.toggle('studio-resources-hidden', !visible);
    document.body.classList.toggle('studio-resources-open', visible);
    resources.setAttribute('aria-expanded', String(visible));
  }
  resources.addEventListener('click', () => { resourceChoice = resources.getAttribute('aria-expanded') !== 'true'; updateResources(); });
  narrow.addEventListener('change', updateResources); updateResources();
  const closeResourceDrawer = () => { resourceChoice = false; updateResources(); resources.focus({preventScroll:true}); };
  const drawerBackdrop = el('div', ''); drawerBackdrop.id = 'studio-drawer-backdrop'; drawerBackdrop.setAttribute('aria-hidden', 'true');
  document.body.append(drawerBackdrop);
  drawerBackdrop.addEventListener('click', closeResourceDrawer);
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && document.body.classList.contains('studio-resources-open') && !document.querySelector('dialog[open]')) closeResourceDrawer();
  });
  document.addEventListener('pointerdown', event => {
    if (document.body.classList.contains('studio-resources-open') && !event.target.closest('#studio-library,#studio-resources,dialog')) { resourceChoice = false; updateResources(); }
  });

  const panelTitle = el('h2', 'studio-panel-title');
  panelTitle.append(el('span', '', '环境与任务'));
  const closeLibraryButton = el('button', '', '关闭');
  closeLibraryButton.id = 'studio-library-close'; closeLibraryButton.type = 'button'; closeLibraryButton.setAttribute('aria-label', '关闭环境与任务抽屉');
  closeLibraryButton.addEventListener('click', closeResourceDrawer);
  panelTitle.append(closeLibraryButton);
  $('.library').prepend(panelTitle);
  const captions = [...$('.library').querySelectorAll(':scope > .section-caption')];
  const robots = fold('机器人本体', [$('#model-cards'), $('#model-note')]);
  robots.querySelector('summary').id = 'studio-robot-label';
  fold('场景与评价任务', [$('.scene-settings')], true);
  fold('模型信息与来源', [$('.model-info'), $('#model-source')]);
  fold('快速操作', [...$('.library').querySelectorAll('.preset')]).classList.add('tasks-heading');
  const modelCount=$('#model-catalog-count');modelCount.hidden=true;$('.library').append(modelCount);
  for (const caption of captions) caption.remove();

  // Keep all editing controls in their original library; summarize the actual loaded state.
  const contextBar=el('section','tieract-context panel');contextBar.id='tieract-context';contextBar.setAttribute('aria-label','环境与任务工具栏');
  $('#workspace-view').before(contextBar);
  const summary=el('dl','tieract-context-summary');
  for(const [id,label] of [['engine','引擎'],['robot','机器人'],['scene','场景'],['task','任务'],['seed','Seed']]){
    const group=el('div','');const value=el('dd','','未就绪');value.id=`tieract-current-${id}`;group.append(el('dt','',label),value);summary.append(group);
  }
  const contextLine=el('div','tieract-context-line');contextLine.append(summary,resources);contextBar.append(contextLine);
  const contextFeedback=el('div','tieract-context-feedback');contextFeedback.append($('#simulator-diagnostic'));contextBar.append(contextFeedback);
  // The library is a drawer outside edit mode. Keep saved widths and DOM order
  // for the remaining columns instead of overriding the existing layout editor.
  const workspace=$('#workspace-view');
  function syncWorkspaceColumns(){
    const items=[...workspace.children].filter(node=>{if(!node.hasAttribute('data-layout-item')||node.hidden)return false;const style=getComputedStyle(node);return style.display!=='none'&&style.visibility!=='hidden'&&style.visibility!=='collapse';});
    const saved=workspace.style.getPropertyValue('--layout-columns').match(/minmax\([^)]*\)/g);
    const libraryInGrid=document.body.classList.contains('layout-editing')&&!document.body.classList.contains('studio-resources-hidden');
    const columns=items.flatMap((node,index)=>node.classList.contains('library')&&!libraryInGrid?[]:[saved?.[index]||(node.classList.contains('library')?'240px':node.classList.contains('agent')?'var(--studio-control)':'minmax(0,1fr)')]).join(' ');
    if(workspace.style.getPropertyValue('--tieract-columns')!==columns)workspace.style.setProperty('--tieract-columns',columns);
  }
  new MutationObserver(syncWorkspaceColumns).observe(workspace,{childList:true,attributes:true,attributeFilter:['style','class']});
  new MutationObserver(syncWorkspaceColumns).observe(document.body,{attributes:true,attributeFilter:['class']});syncWorkspaceColumns();
  const cameraHelp=fold('相机观察说明',[$('#camera-description')]);
  cameraHelp.className='manual-original-help';($('#manual-reference')||$('#manual-view .manual-index')).append(cameraHelp);
  const originalHelp=$('#help-dialog');
  const helpArticle=el('details','manual-original-help');helpArticle.append(el('summary','','原工作台操作说明'));
  for(const node of [...originalHelp.children])if(!node.matches('button,.eyebrow,h2'))helpArticle.append(node);
  ($('#manual-reference')||$('#manual-view .manual-index')).append(helpArticle);

  const cameraToggle = el('button', 'studio-fold-toggle', '收起'); cameraToggle.type = 'button'; cameraToggle.setAttribute('aria-expanded', 'true'); setActionLabel(cameraToggle,'收起相机观察',{text:'收起'});
  $('.camera-heading').append(cameraToggle);
  cameraToggle.addEventListener('click', () => { const collapsed = $('#camera-panel').classList.toggle('studio-cameras-collapsed'); setActionLabel(cameraToggle,collapsed?'展开相机观察':'收起相机观察',{text:collapsed?'展开':'收起'}); cameraToggle.setAttribute('aria-expanded', String(!collapsed)); });

  const monitor = el('section', 'studio-monitor'); monitor.id = 'studio-monitor';
  const dock = el('section', 'studio-dock panel'); dock.id = 'studio-dock';
  dock.innerHTML = '<div class="studio-dock-heading"><div class="studio-dock-tabs" role="tablist" aria-label="实验检查面板"></div><div class="studio-dock-actions"><button type="button" id="studio-dock-focus" aria-controls="studio-dock" aria-pressed="false">展开阅读</button><button type="button" id="studio-dock-toggle" class="studio-fold-toggle" aria-controls="studio-dock-content" aria-expanded="true">收起</button></div></div><div id="studio-dock-content" class="studio-dock-content"></div>';
  monitor.append(dock); $('#workspace-view').after(monitor);
  const panes = new Map();
  let selectedPane = null, readingScroll = null;
  let automaticPane = null, paneChosen = false;
  // A user's view choice wins for the rest of this page, including a layout
  // edit opened and closed between state polls. No experiment state is written.
  $('#layout-toggle').addEventListener('click', () => { paneChosen = true; });
  let updateSelectedPaneSize = () => {};
  const tabSpecs = [['timeline', '执行时间线'], ['tools', '工具与计划'], ['events', '引擎日志'], ['evaluation', '物理验收'], ['usage', '用量与回放']];
  for (const [id, label] of tabSpecs) {
    const button = el('button', '', label); button.type = 'button'; button.id = `studio-tab-${id}`; button.setAttribute('role', 'tab'); button.setAttribute('aria-controls', `studio-pane-${id}`);
    const pane = el('section', 'studio-tabpanel'); pane.id = `studio-pane-${id}`; pane.setAttribute('role', 'tabpanel'); pane.setAttribute('aria-labelledby', button.id);
    $('.studio-dock-tabs').append(button); $('.studio-dock-content').append(pane); panes.set(id, pane);
    button.addEventListener('click', () => selectPane(id, true));
  }
  function selectPane(id, expand = false) {
    if (expand) paneChosen = true;
    if (id !== selectedPane) readingScroll = null;
    selectedPane = id;
    for (const [key, pane] of panes) { const selected = key === id; pane.hidden = !selected; const tab = $(`#studio-tab-${key}`); tab.setAttribute('aria-selected', String(selected)); tab.tabIndex = selected ? 0 : -1; }
    if (expand && dock.classList.contains('studio-dock-collapsed')) $('#studio-dock-toggle').click();
    updateSelectedPaneSize();
  }
  $('.studio-dock-tabs').addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    const buttons = [...$('.studio-dock-tabs').children], current = buttons.indexOf(document.activeElement);
    if (current < 0) return; event.preventDefault();
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 : (current + (event.key === 'ArrowRight' ? 1 : -1) + buttons.length) % buttons.length;
    buttons[next].click(); buttons[next].focus();
  });
  const timeline = panes.get('timeline');
  timeline.append($('#agent-history'), $('#policy-history'));
  panes.get('tools').append($('#agent-autonomy-activity'));
  const toolsEmpty = el('p', 'studio-empty', '自主 Harness 的计划和工具调用会显示在这里。受限动作模式可在执行时间线查看逐轮反馈。'); toolsEmpty.id = 'studio-tools-empty'; panes.get('tools').append(toolsEmpty);
  panes.get('events').append($('#event-log'));
  panes.get('evaluation').dataset.layoutGroup = 'inspection';
  panes.get('evaluation').append($('.evaluation-card'), $('.telemetry'));
  const usage = panes.get('usage');
  usage.append(el('p', 'studio-empty', '逐调用 Token 和费用保留在执行时间线中；完整成本分析、计价依据与历史视频可在实验结果查看。'));
  const resultLink = el('button', 'secondary', '打开实验结果'); resultLink.type = 'button'; resultLink.addEventListener('click', () => $('[data-page="logs"]').click());
  usage.append(resultLink, $('#agent-video'), $('#policy-video'));
  selectPane('timeline');
  const stopHome = () => document.body.dataset.studioControl==='agent'?$('.tieract-run-actions')||$('.agent-heading'):$('.agent-heading'), stopbar = el('div', 'studio-stopbar');
  stopHome().append(stopbar); stopbar.append($('#agent-stop'), $('#policy-stop'));
  // These buttons originally lived outside a form; relocation must not submit it.
  for(const button of stopbar.querySelectorAll('button'))button.type='button';
  const focusButton = $('#studio-dock-focus'), collapseButton = $('#studio-dock-toggle');
  setActionLabel(focusButton,'展开阅读');
  const dockContent = $('.studio-dock-content');
  function setDockFocus(focused) {
    if (focused) paneChosen = true;
    const scroll = dockContent.scrollTop;
    const restoreScroll = readingScroll && scroll === readingScroll.expanded ? readingScroll.before : scroll;
    if (focused) readingScroll = {before:scroll, expanded:null};
    if (focused) setDockCollapsed(false, false);
    document.body.classList.toggle('studio-dock-focused', focused);
    setActionLabel(focusButton,focused?'还原布局':'展开阅读');
    focusButton.setAttribute('aria-pressed', String(focused));
    // Move the original controls, with their existing handlers and disabled state.
    // No copies, task commands, or runtime decisions belong to this layout mode.
    if (focused) $('.studio-dock-actions').before(stopbar); else stopHome().append(stopbar);
    syncDockSize();
    queueBounds();
    requestAnimationFrame(() => {
      if (document.body.classList.contains('studio-dock-focused') !== focused) return;
      // Growing a scrollport can clamp its offset. Restore the prior offset
      // unless the reader has moved to a different position in expanded mode.
      if (focused) { if (readingScroll) readingScroll.expanded = dockContent.scrollTop; }
      else { dockContent.scrollTop = restoreScroll; readingScroll = null; }
    });
  }
  function setDockCollapsed(collapsed, persist = true) {
    if (collapsed && document.body.classList.contains('studio-dock-focused')) setDockFocus(false);
    dock.classList.toggle('studio-dock-collapsed', collapsed);
    setActionLabel(collapseButton,collapsed?'打开':'收起');
    collapseButton.setAttribute('aria-expanded', String(!collapsed));
    if (persist) { prefs.dockExpanded = !collapsed; save(); }
  }
  collapseButton.addEventListener('click', () => setDockCollapsed(!dock.classList.contains('studio-dock-collapsed')));
  focusButton.addEventListener('click', () => setDockFocus(!document.body.classList.contains('studio-dock-focused')));
  dock.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !event.defaultPrevented && document.body.classList.contains('studio-dock-focused')) {
      event.preventDefault(); setDockFocus(false); focusButton.focus();
    }
  });
  // Keep a useful inspection area by default; an explicit user collapse persists.
  setDockCollapsed(prefs.dockExpanded === false, false);
  let dockContents = {}, dockActive = false;
  updateSelectedPaneSize = () => {
    syncDockSize();
    if ((dockActive || dockContents[selectedPane]) && prefs.dockExpanded !== false) setDockCollapsed(false, false);
  };
  showDockContent = (contents, active, sceneReady) => {
    dockContents = contents; dockActive = Boolean(active);
    if (document.body.classList.contains('layout-editing')) paneChosen = true;
    if (!paneChosen && sceneReady) {
      const hasExecution = contents.timeline || contents.tools;
      const next = automaticPane === null ? (hasExecution ? 'timeline' : 'evaluation')
        : automaticPane === 'evaluation' && hasExecution ? 'timeline' : automaticPane;
      if (next !== automaticPane) { automaticPane = next; selectPane(next); }
    }
    updateSelectedPaneSize();
  };
  for(const history of [$('#agent-history'),$('#policy-history')])new MutationObserver(syncObservationStage).observe(history,{childList:true,attributes:true,attributeFilter:['data-observed-key']});
  // The dock has one height mechanism; other panels retain the existing layout editor.
  const grip = el('div', 'studio-dock-grip'); grip.setAttribute('role', 'separator'); grip.tabIndex = 0; grip.setAttribute('aria-label', '调整实验面板高度'); grip.setAttribute('aria-orientation', 'horizontal');
  grip.setAttribute('aria-controls', 'studio-dock'); grip.setAttribute('aria-valuemin', '160'); grip.setAttribute('aria-valuemax', String(Math.round(innerHeight * .6)));
  grip.setAttribute('aria-valuenow', String(Number.isFinite(prefs.dockHeight) ? prefs.dockHeight : Math.max(200, Math.min(260, innerHeight * .2 + 40))));
  dock.prepend(grip);
  function syncDockSize(){
    // Data arrival and controller phases never own the observation budget.
    grip.setAttribute('aria-valuemin','160');
    queueBounds();
  }
  let drag = null;
  let maxDockHeight = innerHeight * .6;
  const resize = height => { grip.setAttribute('aria-valuemin','160'); const value = Math.round(Math.max(160, Math.min(maxDockHeight, height))); dock.style.setProperty('--studio-dock-height', `${value}px`); grip.setAttribute('aria-valuenow', String(value)); queueBounds(); return value; };
  const frameScreen=matchMedia('(min-width:1000px) and (min-height:700px)');
  const setStyle=(node,key,value)=>{if(node.style.getPropertyValue(key)!==value)node.style.setProperty(key,value);};
  let boundsQueued=false;
  const queueBounds=()=>{if(boundsQueued)return;boundsQueued=true;requestAnimationFrame(()=>{boundsQueued=false;updateDockBounds();});};
  frameScreen.addEventListener('change',queueBounds);
  function updateDockBounds() {
    const main = $('main'), style = getComputedStyle(main), workspace = $('#workspace-view');
    const px=value=>parseFloat(value)||0;
    const box=node=>!node||node.hidden?0:node.getBoundingClientRect().height;
    const spacing=(node,gaps=0)=>{const s=getComputedStyle(node);return px(s.paddingTop)+px(s.paddingBottom)+gaps*px(s.rowGap);};
    // The original workbench heading now lives in the global header. Count
    // only main's remaining context gap; the solver owns the workspace/dock gap.
    const mainHeading=$('.page-heading').parentElement===main?$('.page-heading'):null;
    const available=main.clientHeight-box(mainHeading)-box(contextBar)-px(style.paddingTop)-px(style.paddingBottom)-(mainHeading?2:1)*px(style.rowGap);
    const releaseContentFit=()=>{document.body.classList.remove('studio-content-fit');dock.style.removeProperty('--studio-auto-dock-height');workspace.style.removeProperty('--studio-camera-height');};
    if (document.body.classList.contains('studio-dock-focused')) {
      releaseContentFit();
      document.body.classList.remove('studio-screen-frame');
      setStyle(dock,'--studio-dock-focus-height',`${Math.max(160, Math.floor(available))}px`);
      return;
    }
    const custom=document.body.classList.contains('layout-editing')||workspace.classList.contains('layout-fixed-height')||workspace.classList.contains('layout-custom-columns')||workspace.classList.contains('layout-arranged')||workspace.querySelector('.layout-fixed-height,.layout-custom-columns,.layout-arranged');
    const fullscreen=Boolean(document.fullscreenElement||document.body.classList.contains('studio-viewer-maximized'));
    const scene=$('.scene-column'),panel=$('.viewport-panel'),cameras=$('#camera-panel');
    const cameraCount=cameras.querySelectorAll('.camera-grid figure').length;
    const collapsed=cameras.classList.contains('studio-cameras-collapsed');
    const naturalCameras=cameraBandNeedsNaturalFlow({cameraCount,sceneWidth:scene.clientWidth,cameraVisible:!cameras.hidden&&!collapsed});
    const eligible=frameScreen.matches&&!custom&&!fullscreen&&!naturalCameras&&document.body.dataset.studioPage==='workspace';
    if(document.body.classList.contains('studio-screen-frame')!==Boolean(eligible))document.body.classList.toggle('studio-screen-frame',Boolean(eligible));
    const parts=$('#viewport').style.getPropertyValue('--viewer-aspect').split('/').map(Number),aspect=parts[0]>0&&parts[1]>0?parts[0]/parts[1]:1.5;
    const autoContent=eligible&&!Number.isFinite(prefs.dockHeight)&&!dock.classList.contains('studio-dock-collapsed');
    if(!autoContent)releaseContentFit();
    const playback=$('.playback');
    if($('#viewport').nextElementSibling!==playback)$('#viewport').after(playback);
    const playbackStyle=getComputedStyle(playback);
    const playbackOverhead=box(playback)+px(playbackStyle.marginTop)+px(playbackStyle.marginBottom);
    const panelStyle=getComputedStyle(panel),sceneStyle=getComputedStyle(scene);
    const overhead=box($('.viewport-header'))+playbackOverhead+(cameras.hidden?0:box(cameras))+spacing(panel,2)+spacing(scene,cameras.hidden?0:1)+px(panelStyle.borderTopWidth)+px(panelStyle.borderBottomWidth)+px(sceneStyle.borderTopWidth)+px(sceneStyle.borderBottomWidth);
    const sceneMinimumHeight=0;
    const core=['.agent-heading','.active-robot-field','.control-tabs','.tieract-config','.tieract-command-scroll','.tieract-verdict'];
    const consoleMinHeight=Math.max(480,24+core.reduce((height,selector)=>{const node=$(selector);if(!node||node.hidden)return height;const style=getComputedStyle(node);return height+box(node)+px(style.marginTop)+px(style.marginBottom);},0));
    const cameraHeight=cameras.hidden||collapsed?0:box(cameras.querySelector('.camera-grid'));
    // The original action row now sticks inside the ONE shared scroller.
    // Reserve room for that row plus the task heading and two readable lines;
    // advanced content never becomes a second tiny scrolling region.
    const fixedConsole=['.agent-heading','.active-robot-field','.control-tabs','.tieract-config','.tieract-verdict'];
    const agent=$('.workspace>.agent'),agentStyle=getComputedStyle(agent);
    const inputStyle=getComputedStyle($('#command')),heading=$('.tieract-command-heading'),headingStyle=getComputedStyle(heading);
    const lineHeight=px(inputStyle.lineHeight)||px(inputStyle.fontSize)*1.5;
    const scrollMinimum=box(heading)+px(headingStyle.marginBottom)+2*lineHeight+px(inputStyle.paddingTop)+px(inputStyle.paddingBottom)+box($('.tieract-run-actions'));
    const consoleFitHeight=scrollMinimum+px(getComputedStyle($('#command-form')).rowGap)+spacing(agent)+px(agentStyle.borderTopWidth)+px(agentStyle.borderBottomWidth)+fixedConsole.reduce((height,selector)=>{const node=$(selector);if(!node||node.hidden)return height;const s=getComputedStyle(node);return height+box(node)+px(s.marginTop)+px(s.marginBottom);},0);
    const fit=eligible?fitWorkbenchFrame({available,sceneWidth:scene.clientWidth,aspect,sceneOverhead:overhead,dockHeight:box(dock),windowHeight:innerHeight,consoleMinHeight,sceneMinimumHeight,autoContent,cameraHeight,consoleFitHeight,cameraCount}):null;
    if(fit?.fitContent){
      document.body.classList.add('studio-content-fit');
      setStyle(dock,'--studio-auto-dock-height',`${fit.dockHeight}px`);
      if(fit.cameraHeight>0)setStyle(workspace,'--studio-camera-height',`${fit.cameraHeight}px`);else workspace.style.removeProperty('--studio-camera-height');

    }else releaseContentFit();
    if(fit){setStyle(workspace,'--studio-workspace-height',`${fit.height}px`);setStyle(workspace,'--studio-image-height',`${fit.imageHeight}px`);setStyle(workspace,'--studio-image-width',`${fit.imageWidth}px`);maxDockHeight=fit.dockMax;}
    else{document.body.classList.remove('studio-screen-frame');workspace.style.removeProperty('--studio-workspace-height');maxDockHeight=Math.max(280,innerHeight*.6);}
    setStyle(dock,'--studio-dock-max',`${Math.floor(maxDockHeight)}px`);
    grip.setAttribute('aria-valuemax', String(Math.floor(maxDockHeight)));
    if (!dock.classList.contains('studio-dock-collapsed')) grip.setAttribute('aria-valuenow', String(Math.round(dock.getBoundingClientRect().height)));
  }
  const dockBounds = new ResizeObserver(queueBounds);
  dockBounds.observe($('main')); dockBounds.observe($('.page-heading'));
  dockBounds.observe(contextBar);
  dockBounds.observe(workspace);
  dockBounds.observe(dock);
  for(const selector of ['.scene-column','.viewport-panel','.viewport-header','.playback','#camera-panel','.camera-grid','.studio-dock-heading','.tieract-command-scroll','.tieract-command-fields','.tieract-command-heading','#command','.agent-run-status','.tieract-config','.agent-heading','.active-robot-field','.control-tabs','.tieract-run-actions','.tieract-verdict'])if($(selector))dockBounds.observe($(selector));
  let frameContext='';
  new MutationObserver(()=>{const next=[document.body.dataset.studioPage,document.body.classList.contains('layout-editing'),document.body.classList.contains('studio-viewer-maximized')].join('/');if(next!==frameContext){frameContext=next;queueBounds();}}).observe(document.body,{attributes:true,attributeFilter:['class','data-studio-page']});
  new MutationObserver(queueBounds).observe(workspace,{subtree:true,attributes:true,attributeFilter:['class','hidden']});
  new MutationObserver(queueBounds).observe($('#camera-panel .camera-grid'),{childList:true});
  document.addEventListener('fullscreenchange',queueBounds);
  window.addEventListener('resize',queueBounds);
  new MutationObserver(queueBounds).observe($('#viewport'),{attributes:true,attributeFilter:['style']});
  const loadingBounds=new MutationObserver(()=>{const loading=$('#loading-progress');if(loading){dockBounds.observe(loading);loadingBounds.disconnect();queueBounds();}});
  loadingBounds.observe(contextBar,{childList:true});
  if (Number.isFinite(prefs.dockHeight)) resize(prefs.dockHeight);
  $('#layout-reset').addEventListener('click', () => { paneChosen = true; delete prefs.dockHeight; dock.style.removeProperty('--studio-dock-height'); syncDockSize(); save(); });
  grip.addEventListener('pointerdown', event => { if (event.button !== 0) return; paneChosen = true; event.preventDefault(); drag = {y: event.clientY, height: dock.getBoundingClientRect().height}; grip.setPointerCapture(event.pointerId); });
  grip.addEventListener('pointermove', event => { if (drag) prefs.dockHeight = resize(drag.height + drag.y - event.clientY); });
  for (const type of ['pointerup', 'pointercancel']) grip.addEventListener(type, event => { if (!drag) return; drag = null; if (grip.hasPointerCapture(event.pointerId)) grip.releasePointerCapture(event.pointerId); save(); });
  grip.addEventListener('keydown', event => { if (!['ArrowUp', 'ArrowDown'].includes(event.key)) return; paneChosen = true; event.preventDefault(); prefs.dockHeight = resize(dock.getBoundingClientRect().height + (event.key === 'ArrowUp' ? 24 : -24)); save(); });

  const plan = el('div', 'studio-plan'); plan.id = 'studio-plan'; plan.hidden = true; $('#agent-action').before(plan);
  fold('录制与任务预算', [$('#agent-record-video').closest('label'), $('.environment-budget'), $('#agent-sim-budget')?.closest('label'), $('.composer-hint')]);
  fold('动作接口说明', [$('.agent-contract')]);
  const repair = $('.repair-card');
  if (repair) { const details = fold('故障诊断与恢复', [repair]); details.classList.add('studio-repair'); }

  const footer = $('main > footer'); footer.className = 'studio-statusbar';
  footer.innerHTML = '<span id="studio-connection">连接中</span><span id="studio-physics">等待环境</span><span id="studio-elapsed">实验未开始</span><span id="studio-call">暂无调用</span><button id="studio-cost-link" type="button">费用</button>';
  // Keep the full status/cost details in the existing inspection pane. The
  // header, physics toolbar and console each own their respective live status.
  usage.prepend(footer);
  $('#studio-cost-link').addEventListener('click', () => $('[data-page="logs"]').click());
  function syncPage() {
    const button = nav.querySelector('.selected'), page = button?.dataset.page || 'workspace';
    if (page !== 'workspace' && document.body.classList.contains('studio-dock-focused')) setDockFocus(false);
    document.body.dataset.studioPage = page;
    monitor.hidden = page !== 'workspace'; resources.hidden = page !== 'workspace';
    contextBar.hidden = page !== 'workspace';
    const titles = {workspace:'实验工作台', rsi:'智能体工作流', comparison:'方法对比', logs:'实验结果与分析', benchmarks:'官方基准',skills:'技能库',manual:'使用手册',lab:'训练与评测','model-api':'模型 API',routing:'路由决策'};
    $('.page-heading h1').textContent = titles[page] || names[page]?.[0] || '';
    for (const item of nav.querySelectorAll('button')) { if (item === button) item.setAttribute('aria-current', 'page'); else item.removeAttribute('aria-current'); }
  }
  new MutationObserver(syncPage).observe(nav, {subtree: true, attributes: true, attributeFilter: ['class']}); syncPage();
  function syncControl() {
    const tab = $('.control-tabs [aria-selected="true"]'); document.body.dataset.studioControl = tab?.id.replace('-tab', '') || 'agent';
    if(!document.fullscreenElement&&!document.body.classList.contains('studio-viewer-maximized')&&!document.body.classList.contains('studio-dock-focused')&&stopbar.parentElement!==stopHome())stopHome().append(stopbar);
  }
  new MutationObserver(syncControl).observe($('.control-tabs'), {subtree: true, attributes: true, attributeFilter: ['aria-selected']}); syncControl();
  const connection = $('#connection');
  new MutationObserver(() => text('#studio-connection', connection.textContent)).observe(connection, {subtree: true, childList: true, characterData: true});
  new MutationObserver(syncRuntimePhysics).observe(connection,{attributes:true,attributeFilter:['data-ready','data-switching','data-connection']});
  initCameraViewer();
  refineWorkbench();
  for(const selector of ['.tieract-command-fields','.agent-run-status','.tieract-config'])if($(selector))dockBounds.observe($(selector));
  queueBounds();
}

export function renderStudio(state) {
  if (!ready) return;
  const agent = state.agent || {}, policy = state.policy || {};
  const optionLabel=(id,value)=>[...$('#'+id).options].find(option=>option.value===value)?.textContent||value||'未就绪';
  const loaded={engine:engineLabel(state.backend?.engine_id,state.engine)||'未就绪',robot:state.ready?$('#scene-name').textContent:'未就绪',
    seed:Number.isInteger(state.seed)?String(state.seed):'未记录',scene:optionLabel('scene-select',state.scene_id),task:state.evaluation?.name||state.environment?.task_name||optionLabel('task-select',state.evaluation?.task_id)};
  for(const [id,value] of Object.entries(loaded)){const node=$('#tieract-current-'+id);text('#tieract-current-'+id,value);node.title=value;}
  $('#fps').dataset.paused=String(Boolean(state.paused));
  const hasTimeline=Boolean(agent.run_id||policy.run_id||agent.active||policy.active);
  // Hidden panes retain their data without determining the selected pane's height.
  showDockContent({
    timeline:hasTimeline,
    tools:Boolean(agent.harness_events?.length||agent.plan?.steps?.length||agent.action||policy.harness_events?.length),
    events:Boolean($('#event-log').textContent.trim()||state.events?.length),
    evaluation:Boolean(state.ready||state.evaluation),
    usage:hasTimeline||Boolean(agent.video||policy.video),
  },agent.active||policy.active||state.task?.status==='running',state.ready===true&&!state.backend_switching);
  $('#studio-dock').classList.toggle('studio-timeline-empty',!hasTimeline);
  $('.tieract-timeline-empty').hidden=hasTimeline;
  $('#agent-history').hidden=!agent.run_id;$('#policy-history').hidden=!policy.run_id;
  $('.loop-stages').hidden=!hasTimeline;

  // Mirror existing state for presentation; no new lifecycle or retry decisions.
  $('#connection').dataset.ready = String(Boolean(state.ready));
  $('#connection').dataset.switching = String(Boolean(state.backend_switching));
  $('#agent-status').closest('.agent-run-status').dataset.status = agent.status || 'idle';
  $('#policy-status').closest('.agent-run-status').dataset.status = policy.status || 'idle';
  $('#agent-status').closest('.agent-run-status').dataset.active=String(Boolean(agent.active));
  $('#policy-status').closest('.agent-run-status').dataset.active=String(Boolean(policy.active));
  $('.studio-stopbar').dataset.active = String(Boolean(agent.active || policy.active));
  const idleAgent=!agent.active&&!agent.run_id&&(!agent.status||agent.status==='idle');
  $('#agent-round').hidden=idleAgent;
  if(idleAgent)$('#agent-run-time').hidden=true;
  const initialMessages=['配置模型后开始视觉任务。','场景已重置，等待新任务。'];
  $('#agent-message').hidden=idleAgent&&initialMessages.includes(agent.message);
  const physicsKnown=state.ready===true&&!state.backend_switching&&typeof state.paused==='boolean';
  for(const [actor,controller] of [['agent',agent],['policy',policy]]){
    const runtime=$(`#${actor}-status`).closest('.agent-run-status'),physics=runtime.querySelector('.tieract-runtime-physics');
    physics.dataset.known=String(physicsKnown);physics.textContent=physicsKnown?(state.paused?'物理暂停':'物理运行'):'';
    const result=runtime.querySelector('.tieract-run-result');
    const runId=typeof controller.run_id==='string'?controller.run_id:'';
    result.hidden=controller.active!==false||!runId;result.dataset.runId=result.hidden?'':runId;
  }
  syncRuntimePhysics();
  // Only describe the untouched initial state as pending. The native evaluator
  // remains visible in its original panel, including its actual false verdict.
  $('.tieract-verdict').dataset.pending=String(Boolean(state.ready&&state.evaluation?.success===false
    &&idleAgent&&!policy.active&&!policy.run_id&&(!policy.status||policy.status==='idle')
    &&state.task?.status==='idle'));
  document.body.classList.toggle('studio-agent-active', !!agent.active);
  text('#studio-robot-label', `机器人 / ${$('#scene-name').textContent}`);
  text('#studio-physics', state.ready === false ? '环境未就绪' : state.paused ? '物理暂停' : '物理运行');
  const owner = policy.active || (document.body.dataset.studioControl === 'policy' && !agent.active) ? policy : agent;
  const timer = owner === policy ? $('#policy-run-time') : $('#agent-run-time');
  const wall = timer?.querySelector('strong')?.textContent;
  text('#studio-elapsed', owner.run_id && wall ? `实验 ${wall}` : '实验未开始');
  $('.loop-stages').dataset.owner=owner===policy?'policy':'agent';
  for(const stage of $('.loop-stages').querySelectorAll('[data-stage]'))stage.classList.toggle('active',owner.active===true&&stage.dataset.stage===owner.status);
  $('.loop-stages').dataset.evidenceKey=owner.run_id&&Number.isInteger(owner.round)?JSON.stringify([owner.run_id,owner.round]):'';
  syncObservationStage();
  const ownerLabel=owner===policy?'策略':'Agent';
  const ownerStatus=owner===policy?$('#policy-status').textContent:$('#agent-status').textContent;
  text('#studio-call',!owner.active&&(!owner.status||owner.status==='idle')?`${ownerLabel} 等待`:`${ownerLabel} ${ownerStatus}`);
  $('#agent-stop').hidden = !agent.active; $('#policy-stop').hidden = !policy.active;
  $('#studio-tools-empty').hidden = agent.harness_mode === 'autonomous';
  const currentStep=agent.plan?.current_step, currentSteps=agent.plan?.steps;
  const subgoal=$('#reference-subgoal');
  if(subgoal){const value=Number.isInteger(currentStep)&&Array.isArray(currentSteps)?currentSteps[currentStep]:null;subgoal.hidden=typeof value!=='string'||!value; if(!subgoal.hidden)subgoal.textContent=value;}
  const steps = agent.plan?.steps, signature = JSON.stringify([agent.run_id, steps, agent.plan?.current_step]);
  if (signature !== lastPlan) {
    lastPlan = signature; const root = $('#studio-plan'); root.replaceChildren(); root.hidden = !Array.isArray(steps) || !steps.length;
    if (!root.hidden) {
      root.append(el('h3', '', '任务计划'));
      const list = el('ol', '');
      for (const [i, step] of steps.entries()) { const row = el('li', '', step); if (i === agent.plan.current_step) row.setAttribute('aria-current', 'step'); list.append(row); }
      root.append(list);
    }
  }
}
