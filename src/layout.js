import './layout.css';

const STORAGE_KEY='embodied-studio.layout.v1';
const children=group=>[...group.children].filter(node=>node.hasAttribute('data-layout-item'));
// Registration and persistence retain every item. Interactive peers exclude
// cards hidden by their own attribute or CSS, even while the group is off-page.
const visible=node=>{const style=getComputedStyle(node);return !node.hidden&&style.display!=='none'&&style.visibility!=='hidden'&&style.visibility!=='collapse';};
const visibleChildren=group=>children(group).filter(visible);
const clamp=(value,min,max)=>Math.max(min,Math.min(max,value));

export function initLayout({toast}={}){
  const toggle=document.querySelector('#layout-toggle'),reset=document.querySelector('#layout-reset'),message=document.querySelector('#layout-status');
  if(!toggle||toggle.dataset.ready)return;toggle.dataset.ready='true';
  const groups=new Map(),items=new Map();let editing=false,dragging=null,resizing=null,settings={orders:{},widths:{},heights:{}};
  const tell=text=>{message.textContent=text;};
  for(const group of document.querySelectorAll('[data-layout-group]')){
    const nodes=children(group);if(!nodes.length)continue;
    const anchor=document.createComment('layout end');nodes.at(-1).after(anchor);
    groups.set(group.dataset.layoutGroup,{group,ids:nodes.map(node=>node.dataset.layoutItem),anchor});
    for(const node of nodes)items.set(node.dataset.layoutItem,{node,group});
  }
  try{
    const stored=JSON.parse(localStorage.getItem(STORAGE_KEY)||'null');
    if(stored){if(stored.version!==1||['orders','widths','heights'].some(key=>!stored[key]||typeof stored[key]!=='object'||Array.isArray(stored[key])))throw new Error('配置格式无效');settings={orders:stored.orders,widths:stored.widths,heights:stored.heights};}
  }catch(error){tell('保存的布局无法读取，正在使用默认布局；可用“恢复默认”清除配置。');}
  function save(){
    try{localStorage.setItem(STORAGE_KEY,JSON.stringify({version:1,...settings}));tell('布局已保存在当前浏览器。拖拽只调整同组板块；窄屏也可使用前移、后移与尺寸按钮。');}
    catch(error){tell(`布局已应用，但无法在此浏览器保存：${error.message}`);}
  }
  function weights(group){return Object.fromEntries(children(group).map(node=>{const value=settings.widths[node.dataset.layoutItem];return [node.dataset.layoutItem,typeof value==='number'&&Number.isFinite(value)&&value>0&&value<=10000?value:Number(node.dataset.layoutWeight)||1];}));}
  function applyColumns(group){
    if(!group.hasAttribute('data-layout-columns'))return;
    const nodes=visibleChildren(group),custom=children(group).some(node=>Object.hasOwn(settings.widths,node.dataset.layoutItem));group.classList.toggle('layout-custom-columns',custom);
    const values=weights(group),columns=custom?nodes.map(node=>`minmax(${Number(node.dataset.layoutMinWidth)||220}px,${values[node.dataset.layoutItem]}fr)`).join(' '):'';
    if(group.style.getPropertyValue('--layout-columns')!==columns){if(columns)group.style.setProperty('--layout-columns',columns);else group.style.removeProperty('--layout-columns');}
  }
  function applyHeight(node){
    const height=settings.heights[node.dataset.layoutItem],valid=typeof height==='number'&&Number.isFinite(height)&&height>=Number(node.dataset.layoutMinHeight||150)&&height<=2400;
    node.classList.toggle('layout-fixed-height',valid);if(valid)node.style.setProperty('--layout-height',`${height}px`);else node.style.removeProperty('--layout-height');
  }
  function updateArrows(group){const peers=visibleChildren(group);children(group).forEach(node=>{const index=peers.indexOf(node);node.querySelector(':scope > .layout-tools [data-layout-previous]').disabled=index<=0;node.querySelector(':scope > .layout-tools [data-layout-next]').disabled=index<0||index===peers.length-1;});}
  function rememberOrder(group){
    settings.orders[group.dataset.layoutGroup]=children(group).map(node=>node.dataset.layoutItem);group.classList.add('layout-arranged');
    if(group.hasAttribute('data-layout-columns'))Object.assign(settings.widths,weights(group));applyColumns(group);updateArrows(group);save();
  }
  function move(node,step){const group=node.parentElement,list=visibleChildren(group),index=list.indexOf(node),other=list[index+step];if(index<0||!other)return;if(step<0)other.before(node);else other.after(node);rememberOrder(group);node.querySelector(':scope > .layout-tools .layout-drag-handle').focus();}
  function clearDrop(){document.querySelectorAll('.layout-drop-before,.layout-drop-after').forEach(node=>node.classList.remove('layout-drop-before','layout-drop-after','layout-drop-horizontal'));}
  function dropTarget(event,group){let target=event.target.closest('[data-layout-item]');while(target&&target.parentElement!==group)target=target.parentElement.closest('[data-layout-item]');return target&&visible(target)?target:null;}
  function hasHorizontalNeighbor(target,group,rect){
    return visibleChildren(group).some(node=>{if(node===target)return false;const other=node.getBoundingClientRect();return other.width>0&&other.height>0&&Math.min(rect.bottom,other.bottom)>Math.max(rect.top,other.top)+1&&(other.right<=rect.left+1||other.left>=rect.right-1);});
  }
  function setWidth(node,percent){
    const group=node.parentElement,peers=visibleChildren(group);if(!peers.includes(node)||peers.length<2)return;
    const values=weights(group),id=node.dataset.layoutItem,others=peers.map(peer=>peer.dataset.layoutItem).filter(key=>key!==id),remaining=others.reduce((total,key)=>total+values[key],0),total=remaining+values[id],share=clamp(percent,10,80);
    settings.widths[id]=total*share/100;for(const key of others)settings.widths[key]=values[key]/remaining*total*(100-share)/100;applyColumns(group);
  }
  const dialog=document.createElement('dialog');dialog.id='layout-size-dialog';dialog.setAttribute('aria-labelledby','layout-size-title');
  dialog.innerHTML='<h2 id="layout-size-title">调整板块尺寸</h2><form class="config-form"><p id="layout-size-name" class="config-help"></p><label id="layout-width-field">同组列宽占比 <output id="layout-width-value"></output><input id="layout-width-input" type="range" min="10" max="80" step="1"></label><label>板块高度 / px<input id="layout-height-input" type="number" max="2400" step="1" placeholder="留空使用内容自然高度"></label><p class="config-help">留空高度可恢复自动排版。自定义高度在窄屏仍保留，超出内容可在板块内滚动。列宽在宽屏生效；窄屏自动纵向排列。</p><div class="layout-dialog-actions"><button id="layout-size-cancel" type="button" class="secondary">取消</button><button type="submit" class="primary-button">应用尺寸</button></div></form>';
  document.body.append(dialog);let sizedItem=null,initialWidth='';
  const widthInput=dialog.querySelector('#layout-width-input'),heightInput=dialog.querySelector('#layout-height-input');
  widthInput.addEventListener('input',()=>{dialog.querySelector('#layout-width-value').textContent=`${widthInput.value}%`;});
  function openSize(node){
    if(!visible(node))return;
    sizedItem=node;const group=node.parentElement,peers=visibleChildren(group),values=weights(group),total=peers.reduce((sum,peer)=>sum+values[peer.dataset.layoutItem],0);
    dialog.querySelector('#layout-size-name').textContent=node.dataset.layoutName;const editable=group.hasAttribute('data-layout-columns')&&peers.length>1;dialog.querySelector('#layout-width-field').hidden=!editable;widthInput.disabled=!editable;
    widthInput.value=Math.round(values[node.dataset.layoutItem]/total*100);initialWidth=widthInput.value;dialog.querySelector('#layout-width-value').textContent=`${widthInput.value}%`;heightInput.min=node.dataset.layoutMinHeight||150;heightInput.value=settings.heights[node.dataset.layoutItem]||'';dialog.showModal();
  }
  dialog.querySelector('#layout-size-cancel').addEventListener('click',()=>dialog.close());
  dialog.querySelector('form').addEventListener('submit',event=>{event.preventDefault();if(!sizedItem)return;if(sizedItem.parentElement.hasAttribute('data-layout-columns')&&widthInput.value!==initialWidth)setWidth(sizedItem,Number(widthInput.value));if(heightInput.value)settings.heights[sizedItem.dataset.layoutItem]=Number(heightInput.value);else delete settings.heights[sizedItem.dataset.layoutItem];applyHeight(sizedItem);save();dialog.close();});
  for(const [id,{node,group}] of items){
    const bar=document.createElement('div');bar.className='layout-tools';bar.hidden=true;
    const handle=document.createElement('button');handle.type='button';handle.className='layout-drag-handle';handle.textContent=`⠿ ${node.dataset.layoutName||id}`;handle.title='拖动以调整同组板块顺序';handle.draggable=true;
    const previous=document.createElement('button');previous.type='button';previous.dataset.layoutPrevious='';previous.textContent='前移';previous.setAttribute('aria-label',`${node.dataset.layoutName}前移`);previous.addEventListener('click',()=>move(node,-1));
    const next=document.createElement('button');next.type='button';next.dataset.layoutNext='';next.textContent='后移';next.setAttribute('aria-label',`${node.dataset.layoutName}后移`);next.addEventListener('click',()=>move(node,1));
    const size=document.createElement('button');size.type='button';size.textContent='尺寸';size.setAttribute('aria-label',`调整${node.dataset.layoutName}尺寸`);size.addEventListener('click',()=>openSize(node));bar.append(handle,previous,next,size);node.prepend(bar);
    const grip=document.createElement('button');grip.type='button';grip.className='layout-resize-handle';grip.hidden=true;grip.title='拖动调整尺寸，也可点击打开尺寸设置';grip.setAttribute('aria-label',`拖动调整${node.dataset.layoutName}尺寸`);grip.textContent='◢';node.append(grip);
    handle.addEventListener('dragstart',event=>{if(!editing||!visible(node)){event.preventDefault();return;}event.stopPropagation();dragging={node,group};event.dataTransfer.setData('text/plain',id);event.dataTransfer.effectAllowed='move';node.classList.add('layout-dragging');});
    handle.addEventListener('dragend',()=>{node.classList.remove('layout-dragging');dragging=null;clearDrop();});
    grip.addEventListener('pointerdown',event=>{if(!editing||!visible(node)||event.button!==0)return;event.preventDefault();event.stopPropagation();const rect=node.getBoundingClientRect();resizing={node,grip,pointerId:event.pointerId,x:event.clientX,y:event.clientY,width:rect.width,height:rect.height,available:visibleChildren(group).reduce((sum,item)=>sum+item.getBoundingClientRect().width,0),moved:false,changed:false};grip.setPointerCapture(event.pointerId);});
    grip.addEventListener('pointermove',event=>{if(resizing?.node!==node||resizing.pointerId!==event.pointerId)return;const dx=event.clientX-resizing.x,dy=event.clientY-resizing.y;if(Math.abs(dx)+Math.abs(dy)<4)return;resizing.moved=true;if(Math.abs(dy)>=4){settings.heights[id]=Math.round(clamp(resizing.height+dy,Number(node.dataset.layoutMinHeight)||150,2400));applyHeight(node);resizing.changed=true;}if(Math.abs(dx)>=4&&group.hasAttribute('data-layout-columns')&&window.innerWidth>1100&&resizing.available>0){setWidth(node,(resizing.width+dx)/resizing.available*100);resizing.changed=true;}});
    const finishResize=event=>{if(resizing?.node!==node||resizing.pointerId!==event.pointerId)return;const {moved,changed}=resizing;resizing=null;if(grip.hasPointerCapture(event.pointerId))grip.releasePointerCapture(event.pointerId);if(changed)save();else if(!moved&&event.type==='pointerup')openSize(node);};
    grip.addEventListener('pointerup',finishResize);grip.addEventListener('pointercancel',finishResize);grip.addEventListener('keydown',event=>{if(['Enter',' '].includes(event.key)){event.preventDefault();openSize(node);}});
    applyHeight(node);
  }
  for(const [id,{group,ids,anchor}] of groups){
    const saved=settings.orders[id];if(Array.isArray(saved)){const order=[...new Set([...saved.filter(key=>ids.includes(key)),...ids])];for(const key of order)group.insertBefore(items.get(key).node,anchor);group.classList.add('layout-arranged');}
    applyColumns(group);updateArrows(group);
    group.addEventListener('dragover',event=>{if(!editing||dragging?.group!==group||!visible(dragging.node))return;const target=dropTarget(event,group);if(!target||target===dragging.node){clearDrop();return;}event.preventDefault();event.stopPropagation();const rect=target.getBoundingClientRect(),horizontal=hasHorizontalNeighbor(target,group,rect),after=horizontal?event.clientX>rect.left+rect.width/2:event.clientY>rect.top+rect.height/2;clearDrop();target.classList.add(after?'layout-drop-after':'layout-drop-before');target.classList.toggle('layout-drop-horizontal',horizontal);event.dataTransfer.dropEffect='move';});
    group.addEventListener('drop',event=>{if(!editing||dragging?.group!==group||!visible(dragging.node))return;const target=dropTarget(event,group);if(!target||target===dragging.node)return;event.preventDefault();event.stopPropagation();if(target.classList.contains('layout-drop-after'))target.after(dragging.node);else target.before(dragging.node);dragging.node.classList.remove('layout-dragging');dragging=null;clearDrop();rememberOrder(group);});
  }
  const visibleKeys=new Map();
  function refreshVisibility(){for(const {group} of groups.values()){const key=visibleChildren(group).map(node=>node.dataset.layoutItem).join('/');if(visibleKeys.get(group)===key)continue;visibleKeys.set(group,key);applyColumns(group);updateArrows(group);}}
  const visibilityObserver=new MutationObserver(refreshVisibility);
  for(const node of new Set([document.body,...[...items.values()].map(item=>item.node),...[...groups.values()].map(item=>item.group)]))visibilityObserver.observe(node,{attributes:true,attributeFilter:['hidden','class','style']});
  window.addEventListener('resize',refreshVisibility);refreshVisibility();
  function setEditing(value){
    if(value)for(const {node} of items.values())node.style.setProperty('--layout-base-padding-top',getComputedStyle(node).paddingTop);
    editing=value;document.body.classList.toggle('layout-editing',editing);toggle.textContent=editing?'完成布局':'编辑布局';toggle.setAttribute('aria-pressed',String(editing));reset.hidden=!editing;
    document.querySelectorAll('.layout-tools,.layout-resize-handle').forEach(element=>element.hidden=!editing);tell(editing?'拖动标题可在同组换序，拖动右下角调整尺寸；触屏可用前移、后移和尺寸按钮。':'布局保存在当前浏览器；业务控件可正常操作。');
  }
  toggle.addEventListener('click',()=>setEditing(!editing));
  reset.addEventListener('click',()=>{
    settings={orders:{},widths:{},heights:{}};for(const {group,ids,anchor} of groups.values()){for(const id of ids)group.insertBefore(items.get(id).node,anchor);group.classList.remove('layout-arranged');applyColumns(group);updateArrows(group);}for(const {node} of items.values())applyHeight(node);
    try{localStorage.removeItem(STORAGE_KEY);tell('已恢复默认顺序与尺寸。');}catch(error){tell(`本页已恢复默认，保存的配置未清除：${error.message}`);}toast?.('已恢复默认布局。');
  });
}
