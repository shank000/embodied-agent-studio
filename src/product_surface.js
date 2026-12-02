import './product_surface.css';
import {installPageNavigation} from './page_navigation.js';
import './page_navigation.css';
import {installProductCopy} from '../web/login/product-copy.js';
import {installChartTooltips} from './chart_tooltips.js';
import {installModelSetup} from './model_setup.js';
import './model_setup.css';
import {installInformationDesign} from './information_design.js';
import './information_design.css';
import './rounds.css';
import './router_trace.css';
import {installTraceLayout} from './trace_layout.js';
import './trace_layout.css';
import './trace_zoom.css';
import {installSelectionUI} from './selection_ui.js';
import './selection_ui.css';
import {installSurfaceLayout} from './surface_layout.js';
import './surface_layout.css';
import {installResultLayout} from './result_layout.js';
import './research_layout.css';
import {installBackToTop} from './back_to_top.js';
import './back_to_top.css';
import './scroll_layout.css';
import './call_detail.css';
import {installCurrencyDisplay} from './currency_display.js';
import './currency_display.css';
import {installInterfaceMotion} from './interface_motion.js';
import './interface_motion.css';
import './robotics_charts.css';
import './ui_refinement.css';
// Existing business modules own controls and persistence; enhance their presentation.
let modelApiPromise=null,modelApiInstalled=false,pendingModelApiRoute=null;
function ensureModelApi(){
  if(modelApiInstalled)return Promise.resolve();
  if(!modelApiPromise){
    const root=document.getElementById('model-api-view');
    if(root&&!root.children.length)root.innerHTML='<div class="ta-skeleton-shell" role="status" aria-live="polite"><p class="ta-skeleton-label">正在加载模型 API 模块…</p><div class="ta-skeleton-bar"></div><div class="ta-skeleton-row"><div class="ta-skeleton-card"></div><div class="ta-skeleton-card"></div><div class="ta-skeleton-card"></div></div></div>';
    modelApiPromise=Promise.all([import('./model_api.js'),import('./model_api.css')]).then(([mod])=>{
      modelApiInstalled=true;
      mod.installModelApi();
      if(pendingModelApiRoute)document.dispatchEvent(new CustomEvent('tieract:model-api-route',{detail:pendingModelApiRoute}));
    }).catch(()=>{
      modelApiPromise=null;
      if(root&&!modelApiInstalled)root.innerHTML='<p class="rsi-alert" role="alert">模型 API 模块加载失败，请刷新重试。</p>';
    });
  }
  return modelApiPromise;
}
function installRouting(){
  const trigger=document.querySelector('.workspace-nav [data-page="routing"]');
  const host=document.getElementById('routing-view');
  if(!host)return;
  const group=document.createElement('details');
  group.className='route-children';group.open=true;
  group.innerHTML='<summary>路由子页</summary>';
  for(const [key,label] of Object.entries({overview:'子任务总览',models:'执行方案',policy:'子任务策略',replay:'离线试跑','model-table':'模型路由表'})){
    const link=document.createElement('a');link.href='#/routing/'+key;link.textContent=label;group.append(link);
  }
  trigger?.after(group);
  const links=document.createElement('nav');
  links.className='model-route-entry';
  links.setAttribute('aria-label','选择路由层级');
  for(const [path,label] of [['overview','子任务路由'],['model-table','模型路由表']]){
    const link=document.createElement('a');link.href='#/routing/'+path;link.textContent=label;links.append(link);
  }
  const subtaskHost=document.createElement('div'),modelHost=document.createElement('div');
  subtaskHost.hidden=modelHost.hidden=true;
  host.replaceChildren(links,subtaskHost,modelHost);
  let routingEditor=null,modelTable=null,navigationSequence=0;
  function retry(surface,path,caption){
    const control=document.createElement('button');
    control.type='button';
    control.textContent=caption;
    control.addEventListener('click',()=>render(path),{once:true});
    surface.replaceChildren(control);
  }
  function selectLink(link,selected){
    link.toggleAttribute('data-selected',selected);
    if(selected)link.setAttribute('aria-current','page');
    else link.removeAttribute('aria-current');
  }
  function render(path){
    const navigation=++navigationSequence;
    const showModels=path==='model-table';
    subtaskHost.hidden=showModels;
    modelHost.hidden=!showModels;
    for(const link of links.querySelectorAll('a')){
      selectLink(link,(link.hash==='#/routing/model-table')===showModels);
    }
    for(const link of group.querySelectorAll('a')){
      selectLink(link,link.hash==='#/routing/'+path);
    }
    if(showModels){
      modelTable ||= Promise.all([import('./model_routing_table.js'),import('./model_routing_table.css')])
        .then(([module])=>module.installModelRoutingTable(modelHost)).catch(()=>{
        modelTable=null;
        retry(modelHost,path,'模型路由表加载失败，点击重试');
      });
      modelTable.then(editor=>{if(navigation===navigationSequence&&!host.hidden)editor?.open();});
    }else{
      routingEditor ||= import('./subtask_routing_ui.js').then(module=>module.installRoutingEditor(subtaskHost)).catch(()=>{
        routingEditor=null;
        retry(subtaskHost,path,'子任务路由加载失败，点击重试');
      });
      routingEditor.then(editor=>{if(navigation===navigationSequence&&!host.hidden)editor?.(path);});
    }
  }
  document.addEventListener('tieract:routing-route',event=>render(event.detail.kind));
}
function installLazyModelApi(){
  document.addEventListener('tieract:model-api-route',event=>{
    pendingModelApiRoute=event.detail;
    if(!modelApiInstalled)void ensureModelApi();
  });
  document.querySelector('[data-page="model-api"]')?.addEventListener('click',()=>{if(!modelApiInstalled)void ensureModelApi();});
  if(/^#\/?model-api(?:$|\/)/.test(location.hash))void ensureModelApi();
}
let installed=false;
function start(){if(!installed){installed=true;installProductCopy();installChartTooltips();installModelSetup();installInformationDesign();installTraceLayout();installSelectionUI();installSurfaceLayout();installResultLayout();installBackToTop();installCurrencyDisplay();installInterfaceMotion();installLazyModelApi();installRouting();installPageNavigation();}}
window.addEventListener('studio:initialized',start,{once:true});
// The body class is present in the static HTML; it does not imply that Studio
// has finished moving the controls into their runtime containers.
if(document.querySelector('#agent-config-form > .tieract-config-fields'))start();
