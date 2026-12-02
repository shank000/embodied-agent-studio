import {workspaceFetch} from './connection_state.js';
import './skills.css';

const KIND_LABELS={prompt:'提示词',controller:'控制程序',router:'路由策略',vla:'VLA 技能',tool:'工具调用',other:'其他'};
const VIEW_LABELS={community:'社区',mine:'我的技能'};

export function initSkills(){
 const host=document.querySelector('#skills-view');if(!host)return;
 host.innerHTML=`<div class="skills-toolbar"><div class="skills-tabs" role="tablist" aria-label="技能范围"><button type="button" role="tab" aria-selected="true" data-skills-view="community">社区</button><button type="button" role="tab" aria-selected="false" data-skills-view="mine">我的技能</button></div><a class="skills-manage" href="/skills">完整技能库 ↗</a></div><div class="skills-status-row"><p id="skills-status" class="skills-status" role="status">打开技能库后读取。</p><button id="skills-retry" type="button" class="secondary" hidden>重试</button></div><ul id="skills-list" class="skills-list" aria-live="polite"></ul>`;
 const list=host.querySelector('#skills-list'),status=host.querySelector('#skills-status'),retry=host.querySelector('#skills-retry'),manage=host.querySelector('.skills-manage');
 let view='community',loaded=false,loading=false,pending=false,request=0;
 const label=value=>KIND_LABELS[value]||value||'技能';
 const when=value=>{const date=new Date(value);return Number.isNaN(date.getTime())?'时间未记录':date.toLocaleDateString('zh-CN',{month:'2-digit',day:'2-digit'});};
 async function load(force=false){
  if(loading){pending=true;return;}
  if(loaded&&!force)return;
  loading=true;const current=++request,requestedView=view;status.hidden=false;retry.hidden=true;status.dataset.error='false';status.textContent='正在读取技能…';
  try{
   const response=await workspaceFetch(`/api/skills?view=${requestedView}&offset=0&limit=6`,{cache:'no-store',signal:AbortSignal.timeout(12000)});
   if(response.status===404){
    if(current!==request||requestedView!==view)return;
    list.replaceChildren();
    if(manage)manage.hidden=true;
    status.dataset.error='false';
    status.textContent='';
    const empty=document.createElement('li');
    empty.className='skills-empty skills-standalone-note';
    empty.innerHTML='<strong>当前为本地独立仿真工作台</strong><p>社区技能库与个人技能同步需通过工作区网关登录后使用。</p>';
    list.append(empty);
    loaded=true;
    return;
   }
   const data=await response.json().catch(()=>({}));
   if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:`技能接口返回 HTTP ${response.status}`);
   if(current!==request||requestedView!==view)return;
   if(!Array.isArray(data.items)||!Number.isFinite(data.total))throw Error('技能列表响应无效。');
   if(manage)manage.hidden=false;
   list.replaceChildren();
   for(const item of data.items){
    const row=document.createElement('li'),link=document.createElement('a'),head=document.createElement('div'),title=document.createElement('strong'),meta=document.createElement('span');
    row.className='skill-row';link.href='/skills';link.className='skill-row-link';
    if(item.id){
     link.dataset.skillId=String(item.id);
     link.addEventListener('click',()=>{try{sessionStorage.setItem('tieract.open-skill',String(item.id));}catch{}});
    }
    head.className='skill-row-head';title.textContent=item.title||'未命名技能';meta.textContent=[label(item.kind),item.model,item.environment].filter(Boolean).join(' / ');
    head.append(title,meta);
    const summary=document.createElement('p');summary.textContent=item.summary||'未填写说明';
    const footer=document.createElement('small');footer.textContent=[item.author?.name,when(item.updated)].filter(Boolean).join(' / ');
    link.append(head,summary,footer);row.append(link);list.append(row);
   }
   if(!data.items.length){const empty=document.createElement('li');empty.className='skills-empty';empty.textContent=view==='mine'?'还没有私人技能。':'暂无共享技能。';list.append(empty);}
   status.textContent=data.total?`${Math.min(data.items.length,data.total)} / ${data.total} 项`:'0 项';
   loaded=true;
  }catch(error){
   if(current!==request||requestedView!==view)return;
   list.replaceChildren();status.dataset.error='true';status.textContent='技能读取失败：'+error.message;retry.hidden=false;
  }finally{
   loading=false;
   if(pending){pending=false;void load(true);}
  }
 }
 async function switchView(next){
  if(next===view&&loaded)return;
  view=next;loaded=false;
  for(const button of host.querySelectorAll('[data-skills-view]'))button.setAttribute('aria-selected',String(button.dataset.skillsView===view));
  if(loading){pending=true;request++;return;}
  await load(true);
 }
 for(const button of host.querySelectorAll('[data-skills-view]'))button.addEventListener('click',()=>void switchView(button.dataset.skillsView));
 retry.addEventListener('click',()=>void load(true));
 document.querySelector('[data-page="skills"]')?.addEventListener('click',()=>void load());
 return {load:()=>load(true),view:()=>view,label:VIEW_LABELS[view]};
}
