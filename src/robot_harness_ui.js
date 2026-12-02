import {workspaceFetch} from './connection_state.js';
import {createHarnessCanvas, draggableHarnessModule, drawArchitecture} from './harness_canvas.js';
import {createHarnessEvidence,harnessEventMarkup} from './harness_workflow_evidence.js';
import {createWorkbenchRunDialog} from './harness_workbench_run.js';
import {createHarnessRuntimeDialog} from './harness_runtime_dialog.js';
import './robot_harness.css';

const PREF='tieract:robot-harness-draft:v1';
const emptyGraph=()=>({schema_version:'tieract-harness-v1',nodes:[],edges:[]});
const roles={observe:'感知与观测',plan:'规划与策略',adjust:'目标校正',adapt:'动作适配',execute:'环境执行',feedback:'反馈与终止'};
const portLabels={state:'本体状态',goal:'动作目标',pose:'控制指令',receipt:'执行回执',again:'继续观察',continue:'反馈入口'};
const stageStatus={passed:'检查通过',blocked:'需要调整',unverified:'等待检查'};
const isPlatformReference=ref=>ref?.group==='platform';

function make(tag,cls='',value){
  const element=document.createElement(tag);element.className=cls;
  if(value!==undefined)element.textContent=value;
  return element;
}

function button(text,click,cls='rh-button'){
  const element=make('button',cls,text);element.type='button';element.addEventListener('click',click);return element;
}

async function api(path,payload) {
  const signal=path==='runtimes'||path.startsWith('runtimes/')?AbortSignal.timeout(15000):undefined;
  const response=await workspaceFetch('/api/robot-harness/'+path,{
    ...(payload===undefined?{}:{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(payload)}),
    ...(signal?{signal}:{}),
  });
  let json;
  try{json=await response.json();}catch{throw new Error('工作区暂时无法读取 Robot Harness 数据。');}
  if(!response.ok){
    if(response.status===404&&(path==='runtimes'||path.startsWith('runtimes/'))){
      const error=new Error('当前工作区暂不支持在线更新 Harness 运行时。');
      error.status=404;error.unsupported=true;throw error;
    }
    const detail=json?.detail;
    const error=new Error(typeof detail==='string'?detail:Array.isArray(detail)?detail.map(item=>item.msg).join('。'):'请求未完成');
    error.status=response.status;throw error;
  }
  return json;
}

export function installRobotWorkflow(root){
  if(!root)return;
  const go=path=>document.dispatchEvent(new CustomEvent('tieract:navigate',{detail:{path}}));
  const id=()=>('node-'+(crypto.randomUUID?.()||Math.random().toString(36).slice(2)).slice(0,12));
  const doc=root.ownerDocument;
  let catalog=null, catalogRequest=null, versions=[], registry={history:[]}, reports=[], activeReport=null;
  let graph=emptyGraph(), name='', version=null, parent=null, dirty=true, selected=null, wire=null, edge=null;
  let check=null, report=null, route={kind:'home'}, checking=false, inFlight=false, revision=0;
  let filter='all', query='', view='cards', referenceModules=new Map(), pollTimer=null, reportRequest=0;
  let done=new Set(), workY=0;
  const previous=[], next=[];
  const editor=make('section','rh-editor-page'), library=make('section','rh-library-page'),
    atlas=make('section','rh-atlas-page'), verify=make('section','rh-verification-page');
  const note=make('p','rh-toast');note.hidden=true;note.setAttribute('role','status');
  const load=make('p','rh-callout','正在读取工作流目录…');load.hidden=true;load.setAttribute('role','status');
  const draftDialog=make('dialog','rh-draft-dialog');
  const draftTitle=make('h3','','切换工作流');
  draftTitle.id='rh-draft-dialog-title';draftDialog.setAttribute('aria-labelledby',draftTitle.id);
  const draftMessage=make('p','rh-muted');
  const draftForm=make('form','rh-controls');draftForm.method='dialog';
  const stayDraft=make('button','rh-button','保留当前草稿');stayDraft.value='cancel';stayDraft.autofocus=true;
  const switchDraft=make('button','rh-button primary-button','切换工作流');switchDraft.value='switch';
  draftForm.append(stayDraft,switchDraft);draftDialog.append(draftTitle,draftMessage,draftForm);
  const workbenchRun=createWorkbenchRunDialog({make,button,api,go});
  const runtimeDialog=createHarnessRuntimeDialog({make,button,api});
  root.append(load,editor,library,atlas,verify,note,draftDialog,workbenchRun.dialog,runtimeDialog.dialog);
  const info=node=>{
    const spec=catalog?.modules?.[node.module];
    if(!spec)return {
      name:node.label||referenceModules.get(node.module)?.label||'待适配模块',
      role:referenceModules.get(node.module)?.role||'adjust',reference:true,
      inputs:{},outputs:{},description:'为此参考模块选择适配当前环境的实现。',
    };
    return {...spec,title:roles[spec.role],inputs:spec.role==='observe'?{...spec.inputs,continue:'harness.continue.v1'}:spec.inputs};
  };
  const title=make('header','rh-page-header'), titleGroup=make('div','rh-page-copy');
  const headline=make('h2','','智能体工作流');
  titleGroup.append(headline,make('p','rh-muted','装配机器人模块，在仿真中检验每次改动。'));
  const toolbar=make('div','rh-controls');
  const addMenu=make('details','rh-new-menu'), menu=make('div','rh-new-options');
  addMenu.append(make('summary','rh-button','新建工作流'),menu);
  const libraryLink=button('Robot Harness 库 ↗',()=>go('rsi/library'),'rh-button rh-library-link');
  const legacyLink=button('实验编排档案',()=>go('rsi/experiments'),'rh-text-button');
  toolbar.append(legacyLink,addMenu,libraryLink);title.append(titleGroup,toolbar);
  const header=make('header','rh-builder-header'), draft=make('div','rh-draft');
  const nameInput=make('input','rh-draft-name');nameInput.placeholder='工作流名称';nameInput.maxLength=120;
  nameInput.setAttribute('aria-label','工作流名称');
  nameInput.addEventListener('input',()=>{name=nameInput.value;invalidate();paintMark();});
  const mark=make('span','rh-badge');draft.append(nameInput,mark);
  const saveButton=button('保存版本',()=>action(saveVersion));
  const checkButton=button('检查并运行',()=>go('rsi/validation'),'rh-button primary-button');
  const actions=make('div','rh-controls');actions.append(saveButton,checkButton);header.append(draft,actions);

  const workspace=make('div','rh-assembly');
  const palette=make('aside','rh-palette');
  const paletteSource=make('select','rh-palette-source');
  paletteSource.setAttribute('aria-label','模块来源');paletteSource.add(new Option('内置模块','builtin'));
  paletteSource.addEventListener('change',paintModules);
  const toolSearch=make('input');toolSearch.type='search';toolSearch.placeholder='搜索模块…';toolSearch.setAttribute('aria-label','搜索模块');
  const toolList=make('div','rh-module-palette');
  const addCode=button('＋ 编写自定义模块',()=>addModule('formula_goal'),'rh-button rh-add-code');
  palette.append(make('h3','','模块库'),paletteSource,toolSearch,toolList,addCode);
  const work=make('section','rh-work');
  const workbar=make('header','rh-workbar');
  const workTitle=make('div','rh-work-title');workTitle.append(make('strong','','装配画布'));
  const wireHint=make('span','rh-muted');workTitle.append(wireHint);
  const drawingTools=make('div','rh-controls');
  const undo=button('↶',()=>restoreHistory(previous,next),'rh-icon-button');
  undo.title='撤销';undo.setAttribute('aria-label','撤销');
  const redo=button('↷',()=>restoreHistory(next,previous),'rh-icon-button');
  redo.title='重做';redo.setAttribute('aria-label','重做');
  drawingTools.append(undo,redo);workbar.append(workTitle,drawingTools);
  const canvasBox=make('div','rh-canvas-box');
  const viewport=make('div','rh-canvas');
  viewport.setAttribute('aria-label','可拖拽模块装配画布');
  viewport.setAttribute('aria-describedby','rh-canvas-help');viewport.tabIndex=0;
  const empty=make('div','rh-canvas-empty');
  empty.append(make('strong','','开始装配你的 Harness'),
    make('p','rh-muted','从模块库拖入零件，或先载入可运行模板。'),
    button('载入闭环模板',()=>useTemplate(catalog.templates[0]),'rh-button'));
  canvasBox.append(viewport,empty);
  const canvasFooter=make('footer','rh-canvas-footer'),zoom=make('div','rh-controls');
  zoom.classList.add('rh-view-tools');
  zoom.setAttribute('role','group');zoom.setAttribute('aria-label','画布视图工具');
  const zoomOut=button('−',()=>canvas.zoomBy(-1),'rh-icon-button');zoomOut.setAttribute('aria-label','缩小画布');
  const zoomIn=button('＋',()=>canvas.zoomBy(1),'rh-icon-button');zoomIn.setAttribute('aria-label','放大画布');
  const zoomLabel=button('100%',()=>canvas.zoomReset(),'rh-icon-button rh-zoom');
  zoomLabel.title='恢复 100% 缩放（1）';zoomLabel.setAttribute('aria-label',zoomLabel.title);
  const fitView=button('查看全部',()=>canvas.fit(),'rh-icon-button rh-fit-view');
  fitView.title='将全部模块放进视图（0）';
  zoom.append(zoomOut,zoomLabel,zoomIn,fitView);
  const canvasHelp=make('div','rh-canvas-help');
  canvasHelp.id='rh-canvas-help';
  canvasHelp.append(make('span','rh-mouse-help','滚轮缩放 · 拖动空白平移'),
    make('span','rh-touch-help','双指缩放 · 拖动空白平移'));
  const legend=make('div','rh-line-legend');
  legend.append(make('span','', '数据流'),make('span','rh-feedback-key', '反馈回路'));
  canvasFooter.append(canvasHelp,zoom,legend);work.append(workbar,canvasBox,canvasFooter);
  const runtimeBand=make('footer','rh-runtime-band');
  runtimeBand.append(make('strong','','Harness 运行底座'),make('span','','模块调度'),
    make('span','','动作限幅'),make('span','','执行预算'),make('span','','终止管理'),make('span','','运行轨迹'));
  work.append(runtimeBand);
  const inspector=make('aside','rh-inspector');workspace.append(palette,work,inspector);
  const runtime=make('section','rh-card rh-run-dock'),runInfo=make('div','rh-dock-info');
  const simulationHeading=make('div','rh-card-heading');
  const simScope=make('span','rh-scope','MuJoCo · Franka Panda');
  simulationHeading.append(make('h3','','仿真执行'),simScope);
  const runSummary=make('p','rh-muted');
  const runLinks=make('div','rh-controls');
  const openReport=button('验证与对比 ↗',()=>go('rsi/validation'),'rh-text-button');
  runLinks.append(openReport);
  runInfo.append(simulationHeading,runSummary,runLinks);
  const preview=make('div','rh-run-preview'),previewImage=make('img');
  previewImage.alt='本次独立仿真的原生观测';previewImage.hidden=true;
  previewImage.addEventListener('load',()=>{previewImage.hidden=false;preview.dataset.loaded='true';});
  previewImage.addEventListener('error',()=>{previewImage.hidden=true;preview.dataset.loaded='false';});
  preview.append(previewImage,make('span','', '实测画面'));
  const eventsPanel=make('details','rh-trace-details');
  eventsPanel.append(make('summary','','节点执行证据'));
  const eventBody=make('div','rh-event-body');
  eventsPanel.append(eventBody);
  runtime.append(preview,runInfo,eventsPanel);editor.append(title,header,workspace,runtime);

  const canvas=createHarnessCanvas(viewport,{make,moduleInfo:info,onSelect:choose,
    onMove:(key,x,y)=>change(()=>Object.assign(graph.nodes.find(node=>node.id===key),{x,y})),
    onAdd:addModule,onPort:connect});
  viewport.addEventListener('harnesszoom',event=>{
    zoomLabel.textContent=event.detail+'%';
    zoomLabel.setAttribute('aria-label','当前缩放 '+event.detail+'%，恢复 100%');
  });
  toolSearch.addEventListener('input',paintModules);
  editor.addEventListener('keydown',event=>{
    if(!(event.ctrlKey||event.metaKey)||event.target.closest('input,textarea,select')||event.key.toLowerCase()!=='z')return;
    event.preventDefault();if(event.shiftKey)restoreHistory(next,previous);else restoreHistory(previous,next);
  });

  const evidence=createHarnessEvidence(verify,{make,button,go,
    selectNode:issue=>{
      selected=issue.node||graph.edges[issue.edge]?.target;
      edge=issue.edge;go('rsi');paintGraph();canvas.reveal(selected);
      const ref=selected&&viewport.querySelector(`[data-node="${selected}"]`);
      ref?.querySelector('.rh-node-label')?.focus({preventScroll:true});
    },
    selectReport:key=>action(()=>readReport(key)),start:settings=>action(()=>run(settings)),
    stop:()=>action(async()=>{await api('stop',{});await readReport(activeReport);}),
    promote:key=>action(async()=>{registry=await api('promote',{report_id:key});notify('候选已经晋升。');paintEvidence();}),
    rollback:()=>action(async()=>{registry=await api('rollback',{});notify('已回退到上一已登记版本。');paintEvidence();}),
  });
  root.addEventListener('harness-options',paintEvidence);

  function notify(text,error=false){
    note.textContent=text;note.dataset.error=String(error);note.hidden=!text;
    clearTimeout(notify.timer);if(text)notify.timer=setTimeout(()=>{note.hidden=true;},error?8000:3600);
  }
  async function action(work){
    if(inFlight)return;
    inFlight=true;paintMark();paintEvidence();
    try{return await work();}catch(error){notify(error.message,true);}
    finally{inFlight=false;paintMark();paintEvidence();}
  }
  function stash(){
    try{sessionStorage.setItem(PREF,JSON.stringify({graph,name,version,parent,dirty}));}
    catch{/* A failed browser draft write does not change saved versions. */}
  }
  function invalidate(){
    dirty=true;check=null;revision++;stash();
  }
  function change(revise){
    previous.push(structuredClone(graph));if(previous.length>35)previous.shift();
    next.length=0;revise();edge=null;invalidate();paintGraph();
  }
  function restoreHistory(from,to){
    if(!from.length)return;
    to.push(structuredClone(graph));graph=from.pop();if(!graph.nodes.some(node=>node.id===selected))selected=null;
    wire=null;edge=null;invalidate();paintGraph();
  }
  async function startDraft(nextGraph,label,base=null,current=null){
    if(draftDialog.open)return false;
    if(dirty&&graph.nodes.length&&name!==label){
      draftMessage.textContent=`当前草稿尚未保存。切换到「${label}」会替换当前草稿。`;
      draftDialog.returnValue='cancel';
      const choice=new Promise(resolve=>draftDialog.addEventListener('close',()=>resolve(draftDialog.returnValue),{once:true}));
      draftDialog.showModal();
      if(await choice!=='switch')return false;
    }
    graph=structuredClone(nextGraph);name=label;version=current;parent=base;selected=graph.nodes[0]?.id||null;
    previous.length=0;next.length=0;wire=null;edge=null;check=null;report=null;revision++;
    dirty=!version;stash();paintGraph();canvas.fit();go('rsi');return true;
  }
  function useTemplate(template){startDraft(template.graph,template.name);}
  function choose(key){selected=key;edge=null;paintGraph();}

  function addModule(key,x,y){
    const spec=catalog?.modules?.[key],ref=referenceModules.get(key);
    if(!spec&&!ref){notify('这个模块尚未登记。',true);return;}
    if(graph.nodes.length>=40){notify('当前装配台最多容纳 40 个模块。',true);return;}
    const positioned=Number.isFinite(x)&&Number.isFinite(y);
    const position=positioned?{x:Math.round(x),y:Math.round(y)}:canvas.newNodePosition();
    selected=id();
    change(()=>{
      graph.nodes.push({id:selected,module:key,label:ref?.label||'',...position,params:{},
        source:spec?.custom?catalog.formula.example:'',origin:ref?.origin||''});
    });
    if(route.kind!=='home')go('rsi');
    if(!positioned)canvas.reveal(selected);
    if(ref)notify('参考模块已添加。选择适配实现后可运行。');
  }
  function connect(key,side,port){
    if(side==='out'){
      wire=wire?.node===key&&wire.port===port?null:{node:key,port};paintGraph();return;
    }
    if(!wire){notify('先选择输出端口，再选择接收端。');return;}
    const a=graph.nodes.find(node=>node.id===wire.node), b=graph.nodes.find(node=>node.id===key);
    if(!a||!b)return;
    const out=info(a).outputs[wire.port],input=info(b).inputs[port];
    if(a===b||out!==input||!input){notify('端口类型或物理语义不匹配。',true);return;}
    if(graph.edges.some(item=>item.target===key&&item.into===port)){
      notify('此输入已有来源。请先在模块配置中断开现有连线。',true);return;
    }
    const source=wire;wire=null;
    change(()=>graph.edges.push({source:source.node,out:source.port,target:key,into:port,
      kind:input==='harness.continue.v1'?'feedback':'data'}));
  }
  function paintMark(){
    nameInput.value!==name&&(nameInput.value=name);
    mark.textContent=dirty?'草稿':version?'已冻结':'草稿';mark.dataset.status=dirty?'unverified':'passed';
    saveButton.textContent=dirty?'保存版本':'已保存';
    saveButton.disabled=inFlight||!dirty||!catalog;
    checkButton.disabled=!catalog||inFlight;
    undo.disabled=!previous.length;redo.disabled=!next.length;
  }
  function paintModules(){
    const search=toolSearch.value.trim().toLowerCase();
    const reference=catalog?.references.find(item=>item.id===paletteSource.value);
    if(reference){
      const items=reference.nodes.filter(node=>node.label.toLowerCase().includes(search));
      toolList.replaceChildren(make('p','rh-muted',isPlatformReference(reference)?'平台模板 · 待适配':'论文参考 · 待适配'));
      for(const node of items){
        const key='ref:'+reference.id+':'+node.id;
        const item=button(node.label,()=>addModule(key),'rh-part');
        item.dataset.role=node.role;item.append(make('span','rh-part-grip','⠿'));
        draggableHarnessModule(item,key);toolList.append(item);
      }
      if(!items.length)toolList.append(make('p','rh-muted','没有找到匹配模块。'));
      return;
    }
    const sorted=Object.entries(catalog?.modules||{}).filter(([key,spec])=>!spec.custom&&
      [key,spec.name,spec.description,roles[spec.role]].some(value=>value?.toLowerCase().includes(search)));
    const groups=[['观测',[ 'observe' ]],['规划与校正',['plan','adjust']],['执行与反馈',['adapt','execute','feedback']]];
    toolList.replaceChildren();
    for(const [label,group] of groups){
      const items=sorted.filter(([,module])=>group.includes(module.role));
      if(!items.length)continue;
      const pane=make('section','rh-module-group');pane.append(make('h4','',label));
      for(const [key,module] of items){
        const item=button(module.name,()=>addModule(key),'rh-part');
        const symbol=make('span','rh-part-symbol',({observe:'◎',plan:'◇',adjust:'⊕',adapt:'↔',execute:'▷',feedback:'↻'})[module.role]);
        item.prepend(symbol);item.dataset.role=module.role;item.title=module.description;
        item.append(make('span','rh-part-grip','⠿'));draggableHarnessModule(item,key);pane.append(item);
      }
      toolList.append(pane);
    }
    if(!sorted.length)toolList.append(make('p','rh-muted','没有找到匹配模块。'));
  }
  function moduleEditor(){
    const node=graph.nodes.find(item=>item.id===selected);
    inspector.replaceChildren(make('h3','','模块配置'));
    if(!node){inspector.append(make('p','rh-muted','选择一个模块查看它的参数与端口。'));return;}
    const spec=info(node);
    inspector.append(make('h4','rh-selected-name',node.label||spec.name),make('p','rh-muted',spec.description));
    if(node.origin)inspector.append(make('span','rh-scope','来源 · '+node.origin));
    const field=(title,control)=>{const label=make('label','rh-field');label.append(make('span','',title),control);inspector.append(label);};
    const replace=make('select');replace.setAttribute('aria-label','模块实现');
    if(spec.reference)replace.add(new Option('待选择适配实现',node.module));
    for(const [key,module] of Object.entries(catalog.modules))replace.add(new Option(module.name,key));
    replace.value=node.module;
    replace.addEventListener('change',()=>{
      const key=replace.value;
      if(!catalog.modules[key])return;
      const count=graph.edges.length;
      change(()=>{
        const old=info(node);node.module=key;node.label='';node.params={};node.source=info(node).custom?catalog.formula.example:'';
        const fresh=info(node);
        graph.edges=graph.edges.filter(item=>
          (item.source!==node.id||fresh.outputs[item.out]&&fresh.outputs[item.out]===old.outputs[item.out])&&
          (item.target!==node.id||fresh.inputs[item.into]&&fresh.inputs[item.into]===old.inputs[item.into]));
      });
      if(count!==graph.edges.length)notify('已断开 '+(count-graph.edges.length)+' 条不匹配连线。');
    });
    field('模块实现',replace);
    for(const [key,param] of Object.entries(spec.params||{})){
      const input=make('input');input.type='number';input.min=param.min;input.max=param.max;input.step=param.step;
      input.value=node.params[key]??param.default;
      input.addEventListener('change',()=>{
        if(!input.checkValidity()||input.value===''){input.reportValidity();input.value=node.params[key]??param.default;return;}
        change(()=>{node.params[key]=input.valueAsNumber;});
      });
      field(param.label,input);
    }
    if(spec.custom){
      const label=make('textarea','rh-code');label.rows=4;label.spellcheck=false;label.maxLength=1200;label.value=node.source;
      label.addEventListener('change',()=>change(()=>{node.source=label.value;}));
      field('策略表达式',label);
      inspector.append(make('p','rh-muted','返回 (dx, dy, dz, 夹爪开度, 时长)。可用 x、y、z、x0、y0、z0、grip、round。'));
    }
    const IO=make('details','rh-node-details');IO.append(make('summary','','输入与输出'));
    for(const [side,ports] of [['输入',spec.inputs],['输出',spec.outputs]]){
      for(const [port,contract] of Object.entries(ports)){
        const detail=make('div','rh-port-contract');
        detail.append(make('strong','',side+' · '+(portLabels[port]||port)),
          make('span','rh-muted',catalog.ports[contract]||contract));IO.append(detail);
      }
    }
    inspector.append(IO);
    const attached=graph.edges.filter(item=>item.source===node.id||item.target===node.id);
    if(attached.length){
      const links=make('details','rh-node-details');links.append(make('summary','',`相邻连线 · ${attached.length}`));
      for(const item of attached){
        const other=graph.nodes.find(n=>n.id===(item.source===node.id?item.target:item.source));
        const row=make('div','rh-port-contract');
        row.append(make('span','',`${item.kind==='feedback'?'反馈 · ':''}${other?.label||info(other||{}).name}`),
          button('断开',()=>{
            change(()=>{graph.edges=graph.edges.filter(link=>link!==item);});
          },'rh-text-button'));links.append(row);
      }
      inspector.append(links);
    }
    inspector.append(button('移除模块',()=>{change(()=>{
      graph.nodes=graph.nodes.filter(item=>item.id!==node.id);graph.edges=graph.edges.filter(item=>item.source!==node.id&&item.target!==node.id);
      selected=null;if(wire?.node===node.id)wire=null;
    });},'rh-text-button rh-remove-node'));
  }
  function paintGraph(){
    if(!catalog)return;
    wireHint.textContent=wire?'请选择接收输入端口':'拖动卡片移动模块 · 点击端口连线';
    empty.hidden=graph.nodes.length>0;canvas.render(graph,{selected,wire,live:activity(),edge});
    moduleEditor();paintMark();paintRunDock();
  }
  function activity(){
    return version && !dirty && activeReport===report?.id && report.progress?.method_id===version
      && report.status==='running'?report.progress.node:null;
  }
  function paintRunDock(){
    const matches=version&&report?.version_id===version&&!dirty;
    const running=matches&&['running','stopping'].includes(report.status);
    runSummary.textContent=matches?(running?`独立仿真 · 种子 ${report.progress?.seed??'准备中'} · 第 ${report.progress?.round||0} 轮`:
      `最近报告 · 环境验收 ${report.evidence?.task?.successes??0} / ${report.evidence?.task?.assigned??0}`):
      `${catalog?.task?.name||'末端定位'} · 从验证到真实仿真`;
    const frame=matches&&report.progress?.frame&&report.progress.run_id?
      '/api/runs/'+encodeURIComponent(report.progress.run_id)+'/artifact/'+report.progress.frame.split('/').map(encodeURIComponent).join('/'):'';
    if(!frame){previewImage.removeAttribute('src');previewImage.hidden=true;preview.dataset.loaded='false';}
    else if(previewImage.getAttribute('src')!==frame)previewImage.src=frame;
    const items=matches?report.events.filter(event=>!selected||event.node===selected).slice(-3).reverse():[];
    const key=JSON.stringify(items);
    if(eventBody.dataset.contents!==key){
      eventBody.dataset.contents=key;eventBody.replaceChildren();
      for(const event of items){
        const box=make('article','rh-node-event');
        box.append(make('strong','',`第 ${event.round} 轮 · ${catalog.modules[event.module]?.name||event.module}`));
        const values=make('div');values.innerHTML=harnessEventMarkup(event);box.append(values);eventBody.append(box);
      }
    }
    eventsPanel.hidden=!items.length;
    canvas.setActivity(activity());runtime.dataset.running=String(Boolean(running));
  }

  async function saveVersion(){
    if(!dirty&&version)return version;
    if(!name.trim()){nameInput.focus();throw new Error('请填写工作流名称。');}
    const stamp=revision;
    const result=await api('versions',{name:name.trim(),graph, parent_id:version||parent,
      change_summary:version||parent?'从装配台派生候选。':'从装配台保存。'});
    if(stamp===revision){version=result.id;parent=result.recipe.parent_id;graph=result.recipe.harness_graph;
      name=result.recipe.name;dirty=false;stash();paintGraph();}
    await readLibrary();notify('版本已冻结，保存的配置和模块来源可追溯。');
    return result.id;
  }
  async function validateGraph(){
    const stamp=revision;checking=true;paintEvidence();
    try{
      const result=await api('validate',graph);
      if(stamp===revision)check=result;
    }finally{checking=false;paintEvidence();}
  }
  async function run(settings){
    if(!check?.runnable)throw new Error('先修复图中的阻断项。');
    const stamp=revision,saved=await saveVersion();
    if(stamp!==revision)throw new Error('保存时修改了装配图，请检查当前草稿后重新运行。');
    report=await api('run',{version_id:saved,...settings});
    activeReport=report.id;done=new Set();paintEvidence();paintRunDock();schedulePoll();
  }
  async function readLibrary(){
    const data=await api('versions');versions=data.versions;registry=data.registry;
    if(route.kind==='library')paintLibrary();paintEvidence();
  }
  async function readReport(key){
    const ticket=++reportRequest;
    const response=key?await api('reports/'+encodeURIComponent(key)):null;
    if(ticket!==reportRequest)return;
    report=response;paintEvidence();paintRunDock();
  }
  async function listReports(){
    const body=await api('reports');reports=body.reports;activeReport=body.active;
    if(activeReport&&!report?.id)await readReport(activeReport);
    schedulePoll();paintEvidence();
  }
  function schedulePoll(){
    clearTimeout(pollTimer);
    if(activeReport)pollTimer=setTimeout(async()=>{
      if(!activeReport)return;
      const key=activeReport;
      try{
        const current=await api('reports/'+encodeURIComponent(key));
        if(['running','stopping'].includes(current.status)){
          if(!report||report.id===key){report=current;paintRunDock();if(route.kind==='validation')paintEvidence();}
        }else{
          activeReport=null;
          if(!report||report.id===key)report=current;
          if(!done.has(key)){done.add(key);notify('仿真运行已结束，报告可以查看。');}
          await listReports();paintRunDock();
        }
      }catch(error){notify(error.message,true);}
      schedulePoll();
    },750);
  }
  function paintEvidence(){
    if(!catalog)return;
    evidence.show({check, report, versions, reports, active:registry, busy:activeReport,
      selectedVersion:version,name,task:catalog.task,protocol:catalog.protocol,bias:catalog.bias_m,
      dirty,checking,inFlight});
  }

  const libHeading=make('header','rh-stage-title');
  const libCopy=make('div');libCopy.append(make('p','rh-breadcrumb','智能体工作流 / Robot Harness 库'),make('h2','','Robot Harness 库'));
  const libActions=make('div','rh-controls');
  const file=make('input');file.type='file';file.accept='.json,application/json';file.hidden=true;
  file.addEventListener('change',()=>action(async()=>{
    if(file.files[0]?.size>200000)throw new Error('工作流文件超过 200 KB。');
    if(!file.files[0])return;
    const item=JSON.parse(await file.files[0].text());file.value='';
    if(item.graph?.schema_version!=='tieract-harness-v1'||!Array.isArray(item.graph?.nodes)||!Array.isArray(item.graph?.edges)
      ||item.graph.nodes.length>40||item.graph.edges.length>100)
      throw new Error('请选择从 TierAct 导出的 Harness 文件。');
    await api('validate',item.graph);
    await startDraft(item.graph,String(item.name||'导入的 Harness').slice(0,120));
  }));
  const updateRuntimesButton=button('更新 Harness',runtimeDialog.open);
  libActions.append(file,button('导入 Harness',()=>file.click()),updateRuntimesButton,
    button('返回装配台 →',()=>go('rsi'),'rh-button primary-button'));
  libHeading.append(libCopy,libActions);
  const libTabs=make('div','rh-library-tabs');libTabs.setAttribute('role','group');libTabs.setAttribute('aria-label','Harness 来源');
  for(const [value,label] of [['all','全部'],['platform','平台执行框架'],['papers','论文参考架构'],['mine','我的 Harness']]){
    const tab=button(label,()=>{
      filter=value;kind.value='';paintLibrary();
    },'rh-library-tab');
    tab.dataset.source=value;libTabs.append(tab);
  }
  const filters=make('div','rh-library-filters');
  const librarySearch=make('input');librarySearch.type='search';librarySearch.placeholder='搜索架构、模块或任务…';
  librarySearch.setAttribute('aria-label','搜索 Robot Harness');
  librarySearch.addEventListener('input',()=>{query=librarySearch.value.trim().toLowerCase();paintLibrary();});
  const kind=make('select');kind.setAttribute('aria-label','架构类型');
  kind.add(new Option('全部架构类型',''));kind.addEventListener('change',paintLibrary);
  const layoutButton=button('列表视图',()=>{view=view==='cards'?'list':'cards';paintLibrary();});
  filters.append(librarySearch,kind,layoutButton);
  const libCards=make('div','rh-library-cards');library.append(libHeading,libTabs,filters,libCards);

  function refGraph(ref){
    return {schema_version:'tieract-harness-v1',nodes:ref.nodes.map(node=>({
      id:node.id,module:'ref:'+ref.id+':'+node.id,label:node.label,origin:ref.name,x:40+node.x*216,y:48+node.y*154,
      params:{},source:'',
    })),edges:ref.edges.map(item=>({...item,out:item.kind==='feedback'?'again':'ref_output',into:item.kind==='feedback'?'continue':'ref_input'}))};
  }
  function userMap(row) {
    const nodes=row.graph.nodes;
    return {nodes:nodes.map(node=>({...node,x:node.x/190,y:node.y/130,label:node.label||info(node).name,
      role:info(node).role})),edges:row.graph.edges};
  }
  function paintLibrary(){
    if(!catalog)return;
    updateRuntimesButton.hidden=catalog?.features?.runtimes===false;
    layoutButton.textContent=view==='cards'?'列表视图':'图谱视图';libCards.dataset.mode=view;
    for(const tab of libTabs.children){
      tab.hidden=tab.dataset.source==='platform'&&!catalog.references.some(isPlatformReference);
      tab.setAttribute('aria-pressed',String(tab.dataset.source===filter));
    }
    const matched=(name,description,nodes,aliases=[])=>[name,description,...aliases,...nodes.map(item=>item.label||info(item).name)]
      .some(value=>value?.toLowerCase().includes(query));
    const references=catalog.references.filter(ref=>filter==='all'||
      filter==='platform'&&isPlatformReference(ref)||filter==='papers'&&(!isPlatformReference(ref)||ref.source));
    const priorCategory=kind.value;
    kind.replaceChildren(new Option('全部架构类型',''));
    for(const category of new Set(references.map(ref=>ref.category)))kind.add(new Option(category,category));
    if([...kind.options].some(option=>option.value===priorCategory))kind.value=priorCategory;
    kind.hidden=filter==='mine'||references.length===0;
    const items=[];
    for(const ref of references){
      if(kind.value&&kind.value!==ref.category)continue;
      if(matched(ref.name,ref.description,ref.nodes,[ref.framework]))items.push(card(ref,true));
    }
    if((filter==='mine'||filter==='all')&&!kind.value)for(const row of versions){
      if(matched(row.name,catalog.task.name,row.graph.nodes))items.push(card(row,false));
    }
    libCards.replaceChildren(...items);
    if(!items.length){
      const message=make('div','rh-card rh-empty-library');
      message.append(make('strong','',filter==='mine'?'没有匹配的 Harness 版本':'没有匹配的架构'),
        make('p','rh-muted','在装配台保存版本后，可从这里重新编辑、复制和提取模块。'));
      libCards.append(message);
    }
  }
  function card(item,reference){
    const platform=isPlatformReference(item),box=make('article','rh-card rh-library-card');
    const top=make('header','rh-card-heading'),caption=make('div');
    caption.append(make('h3','',item.name),make('p','rh-muted',reference?item.description:`G${item.generation} · ${item.graph.nodes.length} 个模块`));
    top.append(caption,make('span',platform?'rh-scope rh-platform-scope':'rh-scope',platform?'平台模板':reference?item.category:'我的 Harness'));
    box.append(top);
    if(view==='cards'){
      const mini=make('div','rh-mini-map');box.append(mini);
      const map=reference?item:userMap(item);
      if(map.nodes.length)drawArchitecture(mini,map,make);
    }
    const foot=make('footer','rh-library-card-foot'),ops=make('div','rh-controls');
    const status=item.launch==='workbench'?'可运行 · MuJoCo':
      platform&&['kimi_code','qwen_code','uni_robot_agent_libero'].includes(item.framework)?'已接入 · 测评方法可选':
      platform?'接入模板 · 待适配':reference?'参考架构 · 待适配':
      item.id===registry.active_id?'当前晋升版本':'已冻结版本';
    foot.append(make('span','rh-muted',status));
    ops.append(button('查看图谱',()=>go('rsi/atlas/'+item.id),'rh-button'));
    if(reference){
      if(item.source){
        const link=make('a','rh-text-button','论文来源 ↗');link.href=item.source;link.target='_blank';link.rel='noreferrer';
        ops.append(link);
      }
      ops.append(button('复制到装配台',()=>startDraft(refGraph(item),item.name+' · 参考草稿'),'rh-button'));
      if(item.launch==='workbench')ops.append(button('运行模板',()=>void workbenchRun.open(),'rh-button primary-button'));
      if(item.launch==='lab-uni-libero')ops.append(button('配置测评方法',configureLibero,'rh-button primary-button'));
    }else ops.append(button('继续编辑',()=>startDraft(item.graph,item.name,item.parent_id,item.id),'rh-button'));
    foot.append(ops);box.append(foot);return box;
  }
  function configureLibero(){
    go('lab/capture');
    doc.dispatchEvent(new doc.defaultView.CustomEvent('tieract:configure-libero-harness'));
  }
  function exportDraft(row){
    const blob=new Blob([JSON.stringify({name:row.name,graph:row.graph},null,2)],{type:'application/json'});
    const url=URL.createObjectURL(blob),link=make('a');link.href=url;link.download='tieract-harness.json';link.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  function paintAtlas(){
    const ref=catalog.references.find(item=>item.id===route.id),row=versions.find(item=>item.id===route.id);
    const item=ref||row;atlas.replaceChildren();
    const bar=make('header','rh-stage-title'),copy=make('div');
    copy.append(make('p','rh-breadcrumb','Robot Harness 库 / 智能体图谱'),make('h2','',item?.name||'架构未找到'));
    bar.append(copy,button('← 返回库',()=>go('rsi/library')));atlas.append(bar);
    if(!item)return;
    const section=make('section','rh-card rh-atlas-graph'),head=make('div','rh-card-heading'),ops=make('div','rh-controls');
    head.append(make('h3','',ref?'架构结构':'模块装配图'));
    if(ref){
      ops.append(button('复制整套架构',()=>startDraft(refGraph(ref),ref.name+' · 参考草稿'),
        ref.launch?'rh-button':'rh-button primary-button'));
      if(ref.launch==='workbench')ops.append(button('运行模板',()=>void workbenchRun.open(),'rh-button primary-button'));
      if(ref.launch==='lab-uni-libero')ops.append(button('配置测评方法',configureLibero,'rh-button primary-button'));
    }
    else ops.append(button('导出',()=>exportDraft(row)),button('复制为新 Harness',()=>startDraft(row.graph,row.name+' · 副本')),
      button('派生候选',()=>startDraft(row.graph,row.name+' · 候选',row.id),'rh-button primary-button'));
    head.append(ops);section.append(head,make('p','rh-muted',ref?ref.description:`G${row.generation} · ${row.graph.nodes.length} 个模块`));
    const map=make('div','rh-large-map');section.append(map);
    const data=ref||userMap(row);if(data.nodes.length)drawArchitecture(map,data,make);
    if(isPlatformReference(ref)){
      section.append(make('p','rh-muted',ref.execution_notice||'复制后可编辑模块，运行前需要适配。'));
      if(ref.dependencies?.length){
        const requirements=make('div','rh-framework-requirements');
        const dependencies=make('ul','rh-framework-dependencies');
        for(const requirement of ref.dependencies)dependencies.append(make('li','',requirement));
        requirements.append(make('h4','','运行依赖'),dependencies);section.append(requirements);
      }
    }else if(ref)section.append(make('p','rh-muted','论文结构视图 · 可提取模块作为设计零件，运行前需适配。'));
    atlas.append(section);
    const list=make('section','rh-card rh-atlas-parts');list.append(make('h3','','提取模块'));
    const grid=make('div','rh-atlas-modules');
    for(const node of ref?ref.nodes:row.graph.nodes){
      const key=ref?'ref:'+ref.id+':'+node.id:node.module;
      const label=node.label||info(node).name;
      const item=button('＋ '+label,()=>{
        if(ref){addModule(key);return;}
        if(graph.nodes.length>=40){notify('当前装配台最多容纳 40 个模块。',true);return;}
        const position=canvas.newNodePosition();
        selected=id();change(()=>graph.nodes.push({...structuredClone(node),id:selected,...position,origin:node.origin||row.name}));
        go('rsi');canvas.reveal(selected);
      },'rh-part');if(ref)draggableHarnessModule(item,key);grid.append(item);
    }
    list.append(grid);atlas.append(list);
  }

  async function loadCatalog(){
    if(catalog)return;
    if(catalogRequest)return catalogRequest;
    load.hidden=false;load.textContent='正在读取工作流目录…';
    catalogRequest=(async()=>{
      catalog=await api('catalog');
      for(const ref of catalog.references){
        paletteSource.add(new Option(ref.name,ref.id));
        for(const node of ref.nodes)referenceModules.set('ref:'+ref.id+':'+node.id,{...node,origin:ref.name});
      }
      menu.append(button('空白装配台',()=>{addMenu.open=false;startDraft(emptyGraph(),'未命名 Harness');}));
      for(const template of catalog.templates)menu.append(button(template.name,()=>{addMenu.open=false;useTemplate(template);}));
      try{
        const stored=JSON.parse(sessionStorage.getItem(PREF)||'null');
        if(stored?.graph?.schema_version==='tieract-harness-v1')({graph,name,version,parent,dirty}=stored);
        else {graph=structuredClone(catalog.templates[0].graph);name=catalog.templates[0].name;selected='plan';}
      }catch{graph=emptyGraph();name='未命名 Harness';}
      if(!selected)selected=graph.nodes[0]?.id||null;
      paintModules();paintGraph();
      await Promise.allSettled([readLibrary(),listReports()]);
      load.hidden=true;
    })();
    try{await catalogRequest;}finally{catalogRequest=null;}
  }
  async function activate(nextRoute){
    if(route.kind==='home'&&nextRoute.kind!=='home')workY=root.closest('main')?.scrollTop||0;
    route=nextRoute;
    editor.hidden=route.kind!=='home';library.hidden=route.kind!=='library';
    atlas.hidden=route.kind!=='atlas';verify.hidden=route.kind!=='validation';
    if(route.kind==='experiments'){load.hidden=true;return;}
    try{
      await loadCatalog();
      if(route.kind==='validation'){paintEvidence();await validateGraph();}
      else if(route.kind==='library'){paintLibrary();await readLibrary();}
      else if(route.kind==='atlas'){paintAtlas();}
      else {paintGraph();if(workY)requestAnimationFrame(()=>{if(route.kind==='home'&&root.closest('main'))root.closest('main').scrollTop=workY;});}
    }catch(error){
      load.hidden=false;
      if(error.status===404&&!catalog){
        load.replaceChildren(make('span','','当前工作区尚未接入 Robot Harness。'),button('打开实验编排档案',()=>go('rsi/experiments')));
      }else load.replaceChildren(make('span','',error.message),button('重试',()=>activate(route)));
    }
  }
  doc.addEventListener('tieract:workflow-route',event=>void activate(event.detail));
}
