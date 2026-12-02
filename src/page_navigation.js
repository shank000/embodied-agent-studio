const pages=new Set(['workspace','lab','logs','rsi','comparison','benchmarks','skills','manual','model-api','routing']);
const titles={workspace:'仿真工作台',lab:'训练与测评',logs:'结果分析',rsi:'智能体工作流',comparison:'方法对比',benchmarks:'官方基准',skills:'技能库',manual:'使用手册','model-api':'模型 API',routing:'路由决策'};
const labTabs=new Set(['training','train','remote','references']);
const jobTabs=new Set(['progress','analysis','evidence']);
const resultTabs=new Set(['overview','execution','usage','evidence']);
export function parsePageRoute(hash=''){
 const raw=String(hash).replace(/^#\/?/,'');
 if(raw==='routing'||raw.startsWith('routing/')){const k=raw.split('/')[1];return {page:'routing',kind:['overview','models','policy','replay','model-table'].includes(k)?k:'overview'};}
 if(raw==='model-api'||raw.startsWith('model-api/'))
  return {page:'model-api',kind:'catalog',path:raw==='model-api'?'model-api/models':raw};
 let path;try{path=decodeURI(raw);}catch{path='';}
 const parts=path.split('/').filter(Boolean),page=pages.has(parts[0])?parts[0]:'workspace';
 const id=value=>/^[\w.:-]{1,160}$/.test(value||'')?value:null;
 if(page==='lab'){
  if(parts[1]==='training'){
   const path=parts.slice(2).every(id)&&parts.length<=9?parts.slice(2).join('/'):'projects';
   return {page,kind:'training',path:path||'projects'};
  }
  if(parts[1]==='new')return {page,kind:'new',section:['methods','tasks','budget'].includes(parts[2])?parts[2]:'methods'};
  if(parts[1]==='method'&&id(parts[2]))return {page,kind:'method',id:parts[2],edit:parts[3]==='edit'};
  if(parts[1]==='plan'&&id(parts[2]))return {page,kind:'plan',id:parts[2]};
  if(parts[1]==='job'&&id(parts[2])){
   const attempt=parts[3]==='attempt'&&/^\d{1,6}$/.test(parts[4]||'')?Number(parts[4]):null;
   return {page,kind:'job',id:parts[2],section:jobTabs.has(parts[3])?parts[3]:'progress',attempt};
  }
  return {page,kind:labTabs.has(parts[1])||['records','capture'].includes(parts[1])?parts[1]:'plans'};
 }
 if(page==='logs'){
  if(parts[1]!=='run'||!id(parts[2]))return {page,kind:parts[1]==='analysis'?'analysis':'list'};
  const route={page,kind:'run',id:parts[2],section:resultTabs.has(parts[3])?parts[3]:'overview'};
  if(route.section==='execution'&&parts.length===6&&parts[4]==='round'&&/^[1-9]\d{0,6}$/.test(parts[5]))
   route.round=Number(parts[5]);
  return route;
 }
 if(page==='rsi'){
  if(parts[1]==='atlas'&&id(parts[2]))return {page,kind:'atlas',id:parts[2]};
  return {page,kind:['library','validation','experiments'].includes(parts[1])?parts[1]:'home'};
 }
 return {page,kind:'home'};
}
export function pageRoutePath(r){
 if(r.page==='routing')return 'routing/'+r.kind;
 if(r.page==='model-api')return r.path||'model-api/models';
 if(r.page==='lab'){
  if(r.kind==='training')return 'lab/training/'+r.path;
  if(r.kind==='new')return `lab/new/${r.section}`;
  if(r.kind==='method')return `lab/method/${r.id}${r.edit?'/edit':''}`;
  if(r.kind==='plan')return `lab/plan/${r.id}`;
  if(r.kind==='job')return `lab/job/${r.id}/${r.attempt!==null&&r.attempt!==undefined?'attempt/'+r.attempt:r.section}`;
  return `lab/${r.kind}`;
 }
 if(r.page==='logs')return r.kind==='run'?`logs/run/${r.id}/${r.section}${r.section==='execution'&&r.round?'/round/'+r.round:''}`:r.kind==='analysis'?'logs/analysis':'logs';
 if(r.page==='rsi')return r.kind==='atlas'?`rsi/atlas/${r.id}`:r.kind==='home'?'rsi':`rsi/${r.kind}`;
 return r.page;
}
export function parentPageRoute(r){
 if(r.page==='lab'){
  if(r.kind==='job')return r.attempt!==null&&r.attempt!==undefined?`lab/job/${r.id}/progress`:'lab/records';
  if(r.kind==='method')return 'lab/new/methods';
  if(r.kind==='training'){
   const [section,id,part,draftId,action]=r.path.split('/');
   const base='lab/training/'+section;
   if(section==='projects'&&id&&part==='drafts')return base+'/'+id+(['edit','capture','freeze','train-smolvla'].includes(action)?'/drafts/'+draftId:'');
   if(section==='projects'&&id&&part==='jobs'&&draftId&&['derive-policy','pair-methods'].includes(action))return base+'/'+id+'/jobs/'+draftId;
   if(section==='projects'&&id&&part==='collections'&&draftId&&action==='runs')return base+'/'+id+'/collections/'+draftId;
   if(section==='projects'&&id&&part&&part!=='drafts')return base+'/'+id;
   if(section==='reports'&&id&&part==='supplemental')return base+'/'+id;
   return id?base:'lab/plans';
  }
  return 'lab/plans';
 }
 if(r.page==='rsi'&&r.kind==='atlas')return 'rsi/library';
 return r.page;
}

// Inspection stays in place; only configuration workflows open another page.
export function sameInlineSurface(a,b){
 const group=r=>r.page==='lab'&&['records','job'].includes(r.kind)?'evaluations':
  r.page==='lab'&&['plans','plan'].includes(r.kind)?'plans':
  r.page==='logs'&&['list','run'].includes(r.kind)?'results':null;
 return Boolean(group(a)&&group(a)===group(b));
}

export function installPageNavigation(doc=document){
 const win=doc.defaultView,lab=doc.getElementById('lab-view'),logs=doc.getElementById('logs-view');
 if(!lab||!logs||doc.body.dataset.pageNavigation)return;
 doc.body.dataset.pageNavigation='ready';
 const $=s=>doc.querySelector(s),el=(tag,text,cls)=>{const n=doc.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
 const emit=(name,detail)=>doc.dispatchEvent(new win.CustomEvent(name,{detail}));
 const scroller=$('main'),scrollY=()=>scroller?.scrollTop||0;
 let labEnhanced=false,bench=null,builder=null,form=null,library=null,capture=null,method=null,steps=null;
 const stepPanels=new Map();
 function enhanceLab(){
  if(labEnhanced)return true;
  bench=$('[data-lab-pane=bench]');builder=$('.lab-plan-builder');form=$('#lab-bench');library=$('#lab-plan-library');capture=$('#lab-capture-panel');method=$('#lab-method-detail');
  if(!bench||!builder||!form||!capture||!method)return false;
  labEnhanced=true;
  bench.append(method);
  steps=el('nav',undefined,'page-stepper');steps.setAttribute('aria-label','新建计划步骤');builder.prepend(steps);
  for(const [name,label] of [['methods','选择方法'],['tasks','环境与任务'],['budget','预算与生成']]){
   const b=el('button',label);b.type='button';b.dataset.planStep=name;b.addEventListener('click',()=>go('lab/new/'+name,{keepStepPosition:true}));steps.append(b);
   const panel=el('section');panel.dataset.builderStep=name;stepPanels.set(name,panel);
  }
  for(const child of [...form.children]){
   const name=child.matches('.lab-methods')?'methods':child.matches('.lab-budget,.lab-eval-summary,.lab-plan-actions,#lab-plan-note')?'budget':'tasks';
   stepPanels.get(name).append(child);
  }
  for(const panel of stepPanels.values())form.append(panel);
  const captureLink=el('button','新建测评方法','page-capture-link');captureLink.type='button';captureLink.addEventListener('click',()=>go('lab/capture'));stepPanels.get('methods').prepend(captureLink);
  for(const [step,next] of [['methods','tasks'],['tasks','budget']]){
   const footer=el('div',undefined,'page-step-actions'),button=el('button',step==='methods'?'下一步 · 选择任务':'下一步 · 执行预算');button.type='button';
   button.addEventListener('click',()=>go('lab/new/'+next));footer.append(button);stepPanels.get(step).append(footer);
  }
  return true;
 }
 enhanceLab();
 const bars=new Map();
 for(const host of [lab,logs]){
  const bar=el('header',undefined,'page-pathbar'),back=el('button','← 返回','page-back'),copy=el('div'),crumb=el('nav',undefined,'page-breadcrumb'),heading=el('h2');
  back.type='button';back.addEventListener('click',()=>backPage());crumb.setAttribute('aria-label','当前位置');heading.tabIndex=-1;
  copy.append(crumb,heading);bar.append(back,copy);host.prepend(bar);bars.set(host,{bar,back,crumb,heading});
 }
 let active=parsePageRoute(win.location.hash),changing=false,restoring=false,sequence=0;
 const memories=new Map(),draftKey='tieract:page-positions';
 try{const saved=JSON.parse(win.sessionStorage.getItem(draftKey)||'[]');for(const [key,value]of saved.slice(-40))if(typeof key==='string'&&Number.isFinite(value))memories.set(key,value);}catch{}
 const currentPath=()=>pageRoutePath(active);
 function remember(){memories.set(currentPath(),scrollY());try{win.sessionStorage.setItem(draftKey,JSON.stringify([...memories].slice(-40)));}catch{}}
 function click(selector){$(selector)?.click();}
 function load(detail){emit('tieract:open-lab-page',detail);}
 function header(host,title,trail,parent){
  const {bar,back,crumb,heading}=bars.get(host);bar.hidden=false;back.hidden=!parent;back.textContent=active.kind==='job'&&active.attempt!==null?'← 返回任务列表':'← 返回';
  heading.textContent=title;crumb.replaceChildren();
  for(const [label,path]of trail){const b=el('button',label);b.type='button';b.addEventListener('click',()=>go(path));crumb.append(b);}
  const here=el('span',title);here.setAttribute('aria-current','page');crumb.append(here);
 }
 function apply({loadData=true,restorePosition=false,keepPosition=null}={}){
  const ticket=++sequence;changing=true;
  try{
   click(`.workspace-nav [data-page="${active.page}"]`);
   doc.body.dataset.routePage=active.page;
   if(active.page==='lab'){
    if(!enhanceLab()){
     lab.dataset.routeView=active.kind;
     bars.get(lab).bar.hidden=true;
     emit('tieract:need-lab',active);
     return;
    }
    const r=active,tab=r.kind==='job'||r.kind==='records'?'history':labTabs.has(r.kind)?r.kind:'bench';
    click(`[data-lab-tab="${tab}"]`);lab.dataset.routeView=r.kind;
    builder.open=r.kind==='new';capture.open=r.kind==='capture';
    method.hidden=r.kind!=='method';
    for(const [key,panel]of stepPanels)panel.hidden=key!==r.section;
    for(const b of steps.children)b.setAttribute('aria-current',b.dataset.planStep===r.section?'step':'false');
    const rootTrail=[['训练与测评','lab/plans']];
    if(r.kind==='plans')header(lab,'测评计划',rootTrail,null);
    else if(r.kind==='new'){header(lab,'新建测评计划',[...rootTrail,['测评计划','lab/plans']],'lab/plans');$('.lab-budget').open=true;}
    else if(r.kind==='capture')header(lab,'新建测评方法',[...rootTrail,['选择方法','lab/new/methods']],'lab/new/methods');
    else if(r.kind==='method'){
     header(lab,r.edit?'编辑方法配置':'方法配置',[...rootTrail,['选择方法','lab/new/methods']],'lab/new/methods');
     if(loadData&&(method.dataset.methodId!==r.id||method.dataset.mode!==(r.edit?'edit':'view')))load({kind:'method',id:r.id,edit:r.edit});
    }else if(r.kind==='plan'){
     header(lab,'核对测评计划',[...rootTrail,['测评计划','lab/plans']],'lab/plans');if(loadData)load({kind:'plan',id:r.id});
    }else if(r.kind==='records')header(lab,'测评记录',rootTrail,null);
    else if(r.kind==='job'){
     const single=r.attempt!==null;lab.dataset.routeAttempt=String(single);
     header(lab,single?'子任务执行详情':'测评详情',[...rootTrail,['测评记录','lab/records']],parentPageRoute(r));
     click('#monitor-tab-'+r.section);if(loadData)load({kind:'job',id:r.id});
     if(single)emit('tieract:open-attempt',{jobId:r.id,index:r.attempt});
    }else if(r.kind==='training'){
      const root='lab/training/projects';
      const nested=r.path.includes('/');
      header(lab,'训练工作台',[...rootTrail,['训练工作台',root]],nested?parentPageRoute(r):null);
      emit('tieract:training-route',{path:r.path});
     }else header(lab,({train:'选择策略',remote:'训练服务',references:'公开参考'})[r.kind],rootTrail,null);
    bars.get(lab).bar.hidden=['records','job','plans','plan'].includes(r.kind)||r.kind==='training';
   }else if(active.page==='logs'){
    const r=active;logs.dataset.routeView=r.kind;
    click(r.kind==='analysis'?'#results-analysis-tab':'#results-records-tab');
    header(logs,r.kind==='run'?'实验详情':r.kind==='analysis'?'跨实验分析':'实验结果',r.kind==='run'?[['结果分析','logs']]:[],r.kind==='run'?'logs':null);
    bars.get(logs).bar.hidden=true;
    if(r.kind==='run'){
     click('#result-detail-tab-'+r.section);
     if(loadData&&$('#log-detail-id').textContent!==r.id)win.dispatchEvent(new win.CustomEvent('embodiworks:open-result',{detail:{run_id:r.id}}));
     if(r.round)emit('tieract:focus-result-round',{runId:r.id,round:r.round});
    }
    }else if(active.page==='routing'){
      emit('tieract:routing-route',active);
    }else if(active.page==='model-api'){
      emit('tieract:model-api-route',active);
    }else if(active.page==='rsi'){
      const legacy=$('#rsi-legacy'),workflow=$('#robot-harness-workflow');
      if(legacy)legacy.hidden=active.kind!=='experiments';
      if(workflow)workflow.hidden=active.kind==='experiments';
      emit('tieract:workflow-route',active);
   }
  }finally{changing=false;}
  win.requestAnimationFrame(()=>{if(sequence!==ticket)return;if(scroller)scroller.scrollTop=keepPosition??(restorePosition?(memories.get(currentPath())||0):0);});
 }
 function go(path,{replace=false,loadData=true,restorePosition=false,scrollBefore,keepStepPosition=false}={}){
  const next=parsePageRoute('#/'+path),nextPath=pageRoutePath(next);
  if(nextPath===currentPath())return;
  const inline=sameInlineSurface(active,next);
  const keepPosition=inline||keepStepPosition ? scrollBefore??scrollY() : null;
  remember();const from=inline?win.history.state?.tieractPage?.from:currentPath();active=next;
  win.history[replace||inline?'replaceState':'pushState']({...win.history.state,tieractPage:{path:nextPath,from}},'',win.location.pathname+win.location.search+'#/'+nextPath);
  apply({loadData,restorePosition,keepPosition});
 }
 function backPage(){
  const parent=parentPageRoute(active),from=win.history.state?.tieractPage?.from;
  if(from&&from!==currentPath())win.history.back();else go(parent,{restorePosition:true});
 }
 doc.addEventListener('tieract:navigate',event=>{if(!changing&&!restoring&&event.detail?.path)go(event.detail.path,{loadData:false,replace:event.detail.replace===true,keepStepPosition:event.detail.keepPosition===true});});
 doc.addEventListener('tieract:back',backPage);
 let monitorTabPosition=null;
 doc.addEventListener('click',event=>{
  if(!changing&&!restoring&&event.target.closest?.('#lab-monitor > .monitor-sections > .surface-section-tabs [role=tab]')){
   monitorTabPosition=scrollY();
  }
 },{capture:true});
 doc.addEventListener('click',event=>{
  if(changing||restoring)return;
  const n=event.target.closest('button,a');if(!n)return;
  if(n.matches('.workspace-nav [data-page]')&&pages.has(n.dataset.page)){go(n.dataset.page==='lab'?'lab/plans':n.dataset.page);return;}
  if(n.dataset.labTab){go('lab/'+(n.dataset.labTab==='bench'?'plans':n.dataset.labTab==='history'?'records':n.dataset.labTab));return;}
  if(n.id==='results-records-tab'){go('logs');return;}
  if(n.id==='results-analysis-tab'){go('logs/analysis');return;}
  if(n.id.startsWith('monitor-tab-')&&active.kind==='job'){
   const scrollBefore=monitorTabPosition;monitorTabPosition=null;
   go(`lab/job/${active.id}/${n.id.replace('monitor-tab-','')}`,{loadData:false,scrollBefore});
  }
  if(n.id.startsWith('result-detail-tab-')&&active.kind==='run')go(`logs/run/${active.id}/${n.id.replace('result-detail-tab-','')}`,{loadData:false});
 });
 // External links from the timeline and task monitor open the actual result page.
 win.addEventListener('embodiworks:open-result',event=>{if(!changing&&event.detail?.run_id)go('logs/run/'+encodeURIComponent(event.detail.run_id)+'/overview',{loadData:false});});
 function restore(){remember();active=parsePageRoute(win.location.hash);restoring=true;try{apply({restorePosition:true});}finally{restoring=false;}}
 win.addEventListener('popstate',restore);win.addEventListener('hashchange',()=>{if(pageRoutePath(parsePageRoute(win.location.hash))!==currentPath())restore();});
 win.addEventListener('pagehide',remember);
 // Existing renderers may recreate panels after an asynchronous record fetch.
 doc.addEventListener('tieract:lab-mounted',()=>{
  if(enhanceLab()&&active.page==='lab')apply({loadData:true,restorePosition:true});
 });
 doc.addEventListener('tieract:lab-job-rendered',event=>{
  if(active.page==='lab'&&active.kind==='job'&&event.detail?.id===active.id){
   changing=true;
   try{
    const tab=$('#monitor-tab-'+active.section);
    if(tab?.getAttribute('aria-selected')==='false')tab.click();
    if(active.attempt!==null)emit('tieract:open-attempt',{jobId:active.id,index:active.attempt});
   }finally{changing=false;}
  }
 });
 const resultObserver=new win.MutationObserver(()=>{
  if(active.page==='logs'&&active.kind==='run'&&$('#result-detail-tab-'+active.section)?.getAttribute('aria-selected')!=='true'){changing=true;click('#result-detail-tab-'+active.section);changing=false;}
 });
 resultObserver.observe($('.log-detail-panel'),{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:['hidden']});
 apply({restorePosition:true});
 return {go,current:()=>({...active}),back:backPage};
}
