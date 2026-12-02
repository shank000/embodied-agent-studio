import {$,el,api,avatar,author,busy,message,time} from './community_ui.js';
import {createPresenceTab} from './presence_tab.js';
const kinds={prompt:'提示词与操作经验',controller:'控制程序',router:'路由策略',vla:'VLA 技能',tool:'工具调用',other:'其他'};
let view='community',offset=0,total=0,loadId=0,editing=null,current=null,detailId=0,lastListError='';
const presence=createPresenceTab({onChange:()=>heartbeat()});async function heartbeat(){if(document.hidden)return;try{await api('/api/presence',{method:'POST',body:JSON.stringify({tab:presence.id,page:'skills'})});}catch{}}
function errorIn(id,e){const target=$(id);target.textContent=e.message;target.dataset.status='error';}
function skillReadState(state){
 const status=$('#skills-read-status'),list=$('#skills-list'),loading=state==='loading';
 list.setAttribute('aria-busy',String(loading));
 // A tab may already hold the previous HTML during an atomic static rollout.
 if(!status){list.hidden=false;return;}
 status.replaceChildren();status.hidden=state==='ready';
 status.dataset.state=state;list.hidden=loading;
 const retry=$('#skills-retry');if(retry)retry.hidden=!['error','cancelled'].includes(state);
 if(loading){const progress=el('progress');progress.setAttribute('aria-label','读取中，完成时间未知');status.append(progress,document.createTextNode(' 正在读取技能列表…'));}
 else if(state!=='ready')status.textContent=state==='cancelled'?'技能列表读取已取消，可重试。':'技能列表读取失败，可重试。';
 if(state!=='ready'){$('#skill-prev').disabled=true;$('#skill-next').disabled=true;$('#skill-count').textContent=loading?'正在读取…':'尚未取得列表';}
}
$('#skills-retry')?.addEventListener('click',()=>void load());
async function load(){const id=++loadId;if(lastListError&&$('#community-message').textContent===lastListError)message('');lastListError='';skillReadState('loading');const params=new URLSearchParams({view,q:$('#skill-query').value.trim(),kind:$('#skill-kind-filter').value,offset:String(offset),limit:'20'});try{const data=await api('/api/skills?'+params);if(id!==loadId)return;const mLink=$('#maintenance-link');if(mLink&&data.role)mLink.hidden=data.role!=='maintenance';if(!Array.isArray(data.items)||!Number.isFinite(data.total)||data.total<0)throw Error('技能列表响应无效。');total=data.total;if(offset>=total&&offset>0){offset=Math.max(0,Math.floor((total-1)/20)*20);await load();return;}const list=$('#skills-list');list.replaceChildren();for(const s of data.items){const row=el('li',undefined,'skill-row'),main=el('div'),title=el('button',s.title,'skill-title');title.addEventListener('click',()=>openDetail(s.id));main.append(title,el('p',s.summary,'skill-summary'));const meta=el('div',undefined,'skill-meta');meta.append(el('span',kinds[s.kind]),el('span',s.model||'模型未指定'),el('span',s.environment||'环境未指定'));if(view!=='community')meta.append(el('span',s.archived?'已归档':s.unpublished_changes?'有未发布更改':s.published?'已发布':'私人草稿'));main.append(meta);if(s.tags.length){const tags=el('div',undefined,'skill-tags');for(const t of s.tags)tags.append(el('span',t,'skill-tag'));main.append(tags);}const side=el('div');side.append(author(s.author),el('p',time(s.updated),'meta'));row.append(main,side);list.append(row);}if(!data.items.length){const empty=el('li',undefined,'community-empty');empty.append(el('strong',$('#skill-query').value.trim()||$('#skill-kind-filter').value?'没有符合当前筛选的技能':view==='community'?'暂无共享技能':view==='trash'?'回收站为空':'还没有私人技能'));if(view==='mine'){const b=el('button','新建技能');b.addEventListener('click',()=>edit());empty.append(b);}list.append(empty);}$('#skill-count').textContent=total?`${offset+1}–${Math.min(offset+20,total)} / ${total} 项`:'0 项';$('#skill-prev').disabled=offset===0;$('#skill-next').disabled=offset+20>=total;skillReadState('ready');}catch(e){if(id===loadId){$('#skills-list').replaceChildren();skillReadState(e.name==='AbortError'?'cancelled':'error');lastListError=e.message;message(e.message,true);}}}
// Keep drafts in memory only; all user dismissals share this guard.
let editorBaseline='',editorSaving=false;
function editorValues(){return JSON.stringify(Array.from($('#skill-form').querySelectorAll('input,textarea,select'),field=>field.value));}
function requestEditorClose(){
 if(editorSaving){$('#editor-message').textContent='正在保存，请稍候。';return;}
 if(editorValues()!==editorBaseline&&!window.confirm('有未保存的更改。确定放弃并关闭吗？选择取消可继续编辑。'))return;
 $('#skill-editor').close();
}
$('#skill-editor').addEventListener('cancel',event=>{event.preventDefault();requestEditorClose();});
function edit(s=null){if($('#skill-editor').open)return;editing=s;$('#editor-title').textContent=s?'编辑技能':'新建技能';for(const k of ['title','summary','content','model','environment','task','source_url'])$('#skill-'+k).value=s?.[k]||'';$('#skill-kind').value=s?.kind||'prompt';$('#skill-license').value=s?.license||'private';$('#skill-tags').value=(s?.tags||[]).join(', ');$('#editor-message').textContent='';delete $('#editor-message').dataset.status;editorBaseline=editorValues();$('#skill-editor').showModal();$('#skill-title').focus();}
function renderDetail(s){current=s;$('#detail-title').textContent=s.title;$('#detail-author').replaceChildren(author(s.author));$('#detail-summary').textContent=s.summary;$('#detail-content').textContent=s.content;$('#detail-meta').replaceChildren(...[kinds[s.kind],s.model,s.environment,s.task,`版本 ${s.revision}`,s.license==='private'?'私人草稿':s.license].filter(Boolean).map(x=>el('span',x)));const source=$('#detail-source');source.hidden=!s.source_url;source.href=s.source_url||'#';const actions=$('#detail-actions');actions.replaceChildren();const add=(label,fn,cls='')=>{const b=el('button',label,cls);b.type='button';b.addEventListener('click',()=>busy(b,async()=>{try{await fn();}catch(e){errorIn('#detail-message',e);}}));actions.append(b);};const link=el('a','下载技能');link.href='/api/skills/'+s.id+'/download';actions.append(link);if(s.mine){if(s.archived)add('恢复为草稿',()=>change('restore'));else{add('编辑草稿',()=>{edit(current);});add(s.published?'发布新版本':'发布到社区',()=>change('publish'),'community-primary');if(s.published)add('撤回发布',()=>change('unpublish'));add('移入回收站',()=>change('archive'),'community-danger');}}$('#discussion').hidden=!s.published||s.archived;const comments=$('#comments');comments.replaceChildren();for(const c of s.comments){const item=el('article',undefined,'skill-comment'),head=el('div',undefined,'skill-comment-head');head.append(author(c.author),el('span',`版本 ${c.revision} / ${time(c.created)}`,'meta'));item.append(head,el('p',c.content));if(c.mine){const b=el('button','撤回讨论');b.addEventListener('click',()=>busy(b,async()=>{try{renderDetail(await api('/api/skills/'+s.id+'/comments/'+c.id,{method:'DELETE'}));}catch(e){errorIn('#detail-message',e);}}));item.append(b);}comments.append(item);}if(!s.comments.length)comments.append(el('p','暂无讨论','meta'));}
async function openDetail(id){const marker=++detailId;$('#detail-message').textContent='';delete $('#detail-message').dataset.status;try{const data=await api('/api/skills/'+id);if(marker!==detailId)return;renderDetail(data);$('#skill-detail').showModal();}catch(e){message(e.message,true);}}
async function change(action){const s=current;const updated=await api('/api/skills/'+s.id+'/state',{method:'POST',body:JSON.stringify({action,revision:s.revision})});if(current?.id===s.id){renderDetail(updated);$('#detail-message').textContent=({publish:'已发布到社区。',unpublish:'已撤回发布，草稿保留。',archive:'已移入回收站。',restore:'已恢复为私人草稿，需要分享时请重新发布。'})[action];$('#detail-message').dataset.status='ok';message($('#detail-message').textContent);}await load();}
$('#new-skill').addEventListener('click',()=>edit());document.querySelectorAll('[data-close]').forEach(b=>b.addEventListener('click',()=>b.dataset.close==='skill-editor'?requestEditorClose():$('#'+b.dataset.close).close()));
document.querySelectorAll('[data-view]').forEach(b=>b.addEventListener('click',()=>{view=b.dataset.view;offset=0;document.querySelectorAll('[data-view]').forEach(x=>x.setAttribute('aria-selected',String(x===b)));void load();}));
$('#skill-search').addEventListener('submit',e=>{e.preventDefault();offset=0;void load();});$('#skill-prev').addEventListener('click',()=>{offset=Math.max(0,offset-20);void load();});$('#skill-next').addEventListener('click',()=>{offset+=20;void load();});
$('#skill-form').addEventListener('submit',async event=>{
 event.preventDefault();
 if(editorSaving)return;
 editorSaving=true;
 const form=$('#skill-form');
 const controls=Array.from(form.querySelectorAll('input,textarea,select,button'));
 const disabled=controls.map(control=>control.disabled);
 form.setAttribute('aria-busy','true');
 $('#editor-message').textContent='正在保存，请稍候。';
 // Freeze the submitted snapshot so later keystrokes cannot be lost on success.
 controls.forEach(control=>{control.disabled=true;});
 try{
  const data={};
  for(const k of ['title','summary','content','model','environment','task','source_url','kind','license'])data[k]=$('#skill-'+k).value.trim();
  data.tags=$('#skill-tags').value.split(/[,，]/).map(x=>x.trim()).filter(Boolean);
  if(editing)data.revision=editing.revision;
  const saved=await api('/api/skills'+(editing?'/'+editing.id:''),{method:editing?'PUT':'POST',body:JSON.stringify(data)});
  editing=saved;
  $('#skill-editor').close();
  message('草稿已保存。');
  if($('#skill-detail').open&&current?.id===saved.id)renderDetail(saved);
  view='mine';offset=0;
  document.querySelectorAll('[data-view]').forEach(x=>x.setAttribute('aria-selected',String(x.dataset.view===view)));
 }catch(error){
  errorIn('#editor-message',error);
  return;
 }finally{
  controls.forEach((control,index)=>{control.disabled=disabled[index];});
  form.removeAttribute('aria-busy');
  editorSaving=false;
 }
 // List refresh must not keep a newly opened editor locked or reset its draft.
 await load();
});
$('#comment-form').addEventListener('submit',e=>{e.preventDefault();void busy(e.submitter,async()=>{try{const sid=current.id,s=await api('/api/skills/'+sid+'/comments',{method:'POST',body:JSON.stringify({content:$('#comment-content').value.trim()})});if(current?.id===sid){renderDetail(s);$('#comment-content').value='';}}catch(error){errorIn('#detail-message',error);}});});
$('#logout')?.addEventListener('click',async event=>{const button=event.currentTarget;if(button.disabled)return;button.disabled=true;try{await api('/login/logout',{method:'POST',body:'{}'});location.assign('/login');}catch(error){message(error.message,true);button.disabled=false;}});
let heartbeatTimer=null;
function stopHeartbeat(){if(heartbeatTimer!==null){globalThis.clearInterval?.(heartbeatTimer);heartbeatTimer=null;}}
function syncHeartbeat(){if(document.hidden){stopHeartbeat();return;}void heartbeat();if(heartbeatTimer===null)heartbeatTimer=setInterval(heartbeat,30000);}
document.addEventListener?.('visibilitychange',syncHeartbeat);
window.addEventListener?.('pagehide',stopHeartbeat);
window.addEventListener?.('pageshow',syncHeartbeat);
void load();syncHeartbeat();
{
 let targetSkill=new URLSearchParams(location.search).get('skill');
 if(!targetSkill){try{targetSkill=sessionStorage.getItem('tieract.open-skill');if(targetSkill)sessionStorage.removeItem('tieract.open-skill');}catch{}}
 if(targetSkill)void openDetail(targetSkill);
}
