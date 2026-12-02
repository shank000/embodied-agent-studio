import './task_library.css';

let featuredOnly=true;
const element=(tag,className,text)=>{const node=document.createElement(tag);if(className)node.className=className;if(text)node.textContent=text;return node;};

export function taskChoices(catalog,sceneId,selected,featured=true){
  const scene=catalog.scenes.find(item=>item.id===sceneId);
  if(!scene)return [];
  const preferred=(scene.recommended_tasks||[]).filter(id=>scene.tasks.includes(id));
  let ids=featured&&preferred.length?preferred:scene.tasks;
  if(selected&&scene.tasks.includes(selected)&&!ids.includes(selected))ids=[selected,...ids];
  return ids.map(id=>({id,...catalog.tasks[id]}));
}

export function renderTaskChoices(catalog,sceneId,select,selected,onChange){
  const scene=catalog.scenes.find(item=>item.id===sceneId),recommended=scene?.recommended_tasks;
  if(select.id!=='task-select'||!recommended?.length){
    if(select.id==='task-select')document.querySelector('#task-library-filter')?.setAttribute('hidden','');
    return false;
  }
  let filter=document.querySelector('#task-library-filter');
  if(!filter){
    filter=element('div','task-library-filter');filter.id='task-library-filter';filter.setAttribute('aria-label','任务范围');
    const label=select.closest('label');if(!label)return false;label.before(filter);
  }
  filter.hidden=false;filter.replaceChildren();
  for(const [featured,label] of [[true,'精选长程'],[false,`全部 ${scene.tasks.length} 项`]]){
    const button=element('button','task-library-tab',label);button.type='button';button.setAttribute('aria-pressed',String(featuredOnly===featured));
    button.disabled=select.disabled;
    button.addEventListener('click',()=>{if(select.disabled)return;featuredOnly=featured;renderTaskChoices(catalog,sceneId,select,select.value,onChange);onChange();});filter.append(button);
  }
  const items=taskChoices(catalog,sceneId,selected,featuredOnly);select.replaceChildren();
  const groups=new Map();
  for(const task of items){
    const group=task.guide?.category||'更多复合任务';
    if(!groups.has(group)){const node=element('optgroup');node.label=group;groups.set(group,node);select.append(node);}
    const option=element('option',null,task.name);option.value=task.id;option.disabled=task.supported===false;groups.get(group).append(option);
  }
  select.value=items.some(item=>item.id===selected)?selected:items[0]?.id;
  return true;
}

export function renderTaskGuide(task,locked){
  document.querySelectorAll('#task-library-filter button').forEach(button=>button.disabled=locked);
  let panel=document.querySelector('#task-library-guide');
  const select=document.querySelector('#task-select');if(!select)return;
  if(!panel){panel=element('div','task-library-guide');panel.id='task-library-guide';select.closest('label')?.after(panel);}
  panel.hidden=!task?.guide;if(panel.hidden)return;
  const label=element('span','task-library-category',task.guide.category);
  const outline=element('p','task-library-outline',task.guide.outline.join(' → '));
  panel.replaceChildren(label,outline);
}
