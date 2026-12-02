const NODE_WIDTH = 174;
const NODE_HEIGHT = 104;
const DRAG_THRESHOLD = 4;
const DIAGRAM_LIMIT = 1_000_000;
const MIN_ZOOM = .06;
const MAX_ZOOM = 4;
const ZOOM_STEP = 1.22;
const DRAG_MODULE = 'application/x-tieract-harness-module';
const tones = {observe:'#4975c5',plan:'#7859b3',adjust:'#6774b1',adapt:'#ad7429',
  execute:'#268070',feedback:'#368494'};

function graphBounds(nodes, width=NODE_WIDTH, height=NODE_HEIGHT) {
  if (!nodes.length) return {left:0, top:0, width:0, height:0};
  const left = Math.min(...nodes.map(node=>node.x));
  const top = Math.min(...nodes.map(node=>node.y));
  return {left, top, width:Math.max(...nodes.map(node=>node.x))+width-left,
    height:Math.max(...nodes.map(node=>node.y))+height-top};
}

function worldPoint(camera, x, y) {
  return {x:(x-camera.x)/camera.zoom, y:(y-camera.y)/camera.zoom};
}

function anchoredCamera(camera, point, zoom, destination=point) {
  const anchor=worldPoint(camera,point.x,point.y);
  return {x:destination.x-anchor.x*zoom, y:destination.y-anchor.y*zoom, zoom};
}

export function connectorPath(source, target, edge, nodes, width=NODE_WIDTH, height=NODE_HEIGHT) {
  const from = {x:source.x+width,y:source.y+height*.72};
  const to = {x:target.x,y:target.y+height*.72};
  const horizontallyClear = to.x - from.x >= 18 && !nodes.some(node=>
    node.id!==source.id && node.id!==target.id && node.x < to.x && node.x+width > from.x &&
    node.y < Math.max(from.y,to.y) && node.y+height > Math.min(from.y,to.y));
  if (edge.kind==='feedback') {
    const floor=Math.max(...nodes.map(n=>n.y+height))+20;
    return [from,{x:from.x+15,y:from.y},{x:from.x+15,y:floor},
      {x:to.x-14,y:floor},{x:to.x-14,y:to.y},to];
  }
  if (horizontallyClear) {
    const mid=(from.x+to.x)/2;
    return [from,{x:mid,y:from.y},{x:mid,y:to.y},to];
  }
  const route = source.y===target.y ? (to.x>from.x ? Math.min(source.y,target.y)-18 : source.y+height+15)
    : from.y < to.y ? (source.y+height+target.y)/2 : (target.y+height+source.y)/2;
  return [from,{x:from.x+13,y:from.y},{x:from.x+13,y:route},
    {x:to.x-12,y:route},{x:to.x-12,y:to.y},to];
}

function strokeConnector(pen,points){
  pen.beginPath();pen.moveTo(points[0].x,points[0].y);
  for(let i=1;i<points.length-1;i++){
    const previous=points[i-1],corner=points[i],next=points[i+1];
    const incoming=Math.hypot(corner.x-previous.x,corner.y-previous.y);
    const outgoing=Math.hypot(next.x-corner.x,next.y-corner.y);
    if(incoming===0||outgoing===0){pen.lineTo(corner.x,corner.y);continue;}
    const radius=Math.min(8,incoming/2,outgoing/2);
    const approach=radius/incoming,departure=radius/outgoing;
    pen.lineTo(corner.x+(previous.x-corner.x)*approach,corner.y+(previous.y-corner.y)*approach);
    pen.quadraticCurveTo(corner.x,corner.y,corner.x+(next.x-corner.x)*departure,corner.y+(next.y-corner.y)*departure);
  }
  const end=points.at(-1);
  pen.lineTo(end.x,end.y);pen.stroke();
}

function draw(canvas, graph, {width,height,nodeWidth=NODE_WIDTH,nodeHeight=NODE_HEIGHT,active=null,picked=-1,
  camera={x:0,y:0,zoom:1}}) {
  const ratio=Math.min(2,window.devicePixelRatio||1);
  const pixelsWide=Math.ceil(width*ratio),pixelsHigh=Math.ceil(height*ratio);
  if(canvas.width!==pixelsWide)canvas.width=pixelsWide;
  if(canvas.height!==pixelsHigh)canvas.height=pixelsHigh;
  if(canvas.style.width!==width+'px')canvas.style.width=width+'px';
  if(canvas.style.height!==height+'px')canvas.style.height=height+'px';
  const pen=canvas.getContext('2d');
  if(!pen)return;
  pen.setTransform(1,0,0,1,0,0);pen.clearRect(0,0,pixelsWide,pixelsHigh);
  const scale=ratio*camera.zoom;
  pen.setTransform(scale,0,0,scale,ratio*camera.x,ratio*camera.y);
  pen.lineJoin='round';pen.lineCap='round';
  const strokeScale=Math.max(.35,camera.zoom);
  const byId=new Map(graph.nodes.map(node=>[node.id,node]));
  graph.edges.forEach((edge,index)=>{
    const from=byId.get(edge.source),to=byId.get(edge.target);
    if(!from||!to)return;
    const path=connectorPath(from,to,edge,graph.nodes,nodeWidth,nodeHeight);
    const live=edge.source===active||edge.target===active,feedback=edge.kind==='feedback';
    const color=feedback?(live?'#277d78':'#50988f'):(live?'#496bd0':'#879dc9');
    pen.strokeStyle=index===picked?'#b05c32':color;
    pen.fillStyle=pen.strokeStyle;pen.lineWidth=(live||index===picked?2.25:1.5)/strokeScale;
    pen.setLineDash(feedback?[5,4]:[]);
    strokeConnector(pen,path);pen.setLineDash([]);
    const end=path.at(-1);
    pen.beginPath();pen.moveTo(end.x,end.y);
    pen.lineTo(end.x-6,end.y-3.2);pen.lineTo(end.x-6,end.y+3.2);pen.closePath();pen.fill();
  });
}

export function drawArchitecture(view, reference, make) {
  const mini=view.classList.contains('rh-mini-map');
  const nodeWidth=mini?116:144, nodeHeight=mini?35:48;
  const xGap=nodeWidth+(mini?24:48), yGap=nodeHeight+(mini?16:33);
  const graph={...reference,nodes:reference.nodes.map(n=>({...n,x:20+n.x*xGap,y:22+n.y*yGap}))};
  const bounds=graphBounds(graph.nodes,nodeWidth,nodeHeight);
  const gutter=24, width=bounds.width+gutter*2, height=bounds.height+gutter*2;
  const stage=make('div','rh-diagram-stage'),canvas=make('canvas'),labels=make('div','rh-assembly-nodes');
  canvas.setAttribute('aria-hidden','true');stage.append(canvas,labels);
  for(const node of graph.nodes){
    const item=make('span','rh-diagram-node',node.label);
    item.style.cssText=`left:${node.x}px;top:${node.y}px;width:${nodeWidth}px;height:${nodeHeight}px;--node-accent:${tones[node.role]||tones.plan}`;
    labels.append(item);
  }
  view.append(stage);
  const refit=()=>{
    const availableWidth=view.clientWidth;
    if(!availableWidth)return;
    const scale=Math.min(1,availableWidth/width,(mini?190:620)/height);
    const frameWidth=Math.ceil(width*scale),frameHeight=Math.ceil(height*scale);
    const camera={x:(gutter-bounds.left)*scale,y:(gutter-bounds.top)*scale,zoom:scale};
    stage.style.left=Math.floor((availableWidth-frameWidth)/2)+'px';
    stage.style.width=frameWidth+'px';stage.style.height=frameHeight+'px';
    labels.style.transform=`translate(${camera.x}px,${camera.y}px) scale(${scale})`;
    view.style.height=frameHeight+'px';
    draw(canvas,graph,{width:frameWidth,height:frameHeight,nodeWidth,nodeHeight,camera});
  };
  refit();
  const observer=new ResizeObserver(()=>{if(view.isConnected)refit();else observer.disconnect();});
  observer.observe(view);
}

export function createHarnessCanvas(view,{make,moduleInfo,onSelect,onMove,onAdd,onPort}) {
  const layer=make('canvas','rh-canvas-links'),nodeLayer=make('div','rh-assembly-nodes');
  layer.setAttribute('aria-hidden','true');view.append(layer,nodeLayer);
  let graph={nodes:[],edges:[]}, live=null, issue=null;
  let camera={x:0,y:0,zoom:1}, size={width:0,height:0}, fitting=true, pendingReveal=null;
  let frame=0, displayedZoom=null, pan=null, drag=null, pinch=null, space=false, hovered=false;
  const touches=new Map(), suppressed=new Set();
  const formControl='button,a,input,select,textarea,[contenteditable]';
  const place=(x,y)=>({
    x:Math.round(Math.max(-DIAGRAM_LIMIT,Math.min(DIAGRAM_LIMIT,x))),
    y:Math.round(Math.max(-DIAGRAM_LIMIT,Math.min(DIAGRAM_LIMIT,y))),
  });
  function screenPoint({clientX,clientY}){
    const rect=view.getBoundingClientRect();
    return {x:clientX-rect.left,y:clientY-rect.top};
  }
  const center=()=>({x:(view.clientWidth||size.width)/2,y:(view.clientHeight||size.height)/2});
  function dragPosition(motion){
    const mouse=worldPoint(camera,motion.point.x,motion.point.y);
    return place(mouse.x-motion.offsetX,mouse.y-motion.offsetY);
  }
  function paint(){
    frame=0;
    const {x,y,zoom}=camera;
    nodeLayer.style.transform=`translate(${x}px,${y}px) scale(${zoom})`;
    const grid=18*zoom/(2**Math.floor(Math.log2(zoom)));
    view.style.setProperty('--rh-grid',`${grid}px`);
    view.style.setProperty('--rh-grid-x',`${x%(grid*4)}px`);
    view.style.setProperty('--rh-grid-y',`${y%(grid*4)}px`);
    let preview=graph;
    if(drag?.moving){
      const position=dragPosition(drag);
      drag.item.style.transform=`translate(${position.x-drag.node.x}px,${position.y-drag.node.y}px)`;
      preview={...graph,nodes:graph.nodes.map(node=>node===drag.node?{...node,...position}:node)};
    }
    if(size.width&&size.height)draw(layer,preview,{...size,camera,active:live,picked:issue??-1});
    const percentage=Number((zoom*100).toFixed(zoom<.01?2:zoom<.1?1:0));
    if(percentage!==displayedZoom){
      displayedZoom=percentage;
      view.dispatchEvent(new CustomEvent('harnesszoom',{detail:percentage}));
    }
  }
  function requestPaint(){if(!frame)frame=requestAnimationFrame(paint);}
  function measureViewport(){
    const width=view.clientWidth,height=view.clientHeight;
    if(!width||!height)return false;
    if(!fitting&&size.width&&size.height){
      camera={...camera,x:camera.x+(width-size.width)/2,y:camera.y+(height-size.height)/2};
    }
    size={width,height};
    return true;
  }
  function fitZoom(){
    fitting=true;pendingReveal=null;
    if(!measureViewport())return;
    const bounds=graphBounds(graph.nodes),{x,y}=center();
    const pad=Math.min(40,x/3,y/3);
    const zoom=bounds.width?Math.min(1,(size.width-2*pad)/bounds.width,(size.height-2*pad)/bounds.height):1;
    camera={x:x-(bounds.left+bounds.width/2)*zoom,y:y-(bounds.top+bounds.height/2)*zoom,zoom};
    requestPaint();
  }
  function changeZoom(desired,anchor=center(),destination=anchor,from=camera){
    fitting=false;
    const zoom=Math.max(Math.min(MIN_ZOOM,from.zoom),Math.min(MAX_ZOOM,desired));
    camera=anchoredCamera(from,anchor,zoom,destination);
    requestPaint();
  }
  function panBy(x,y){
    fitting=false;camera={...camera,x:camera.x+x,y:camera.y+y};requestPaint();
  }
  function reveal(key){
    const node=graph.nodes.find(item=>item.id===key);
    if(!node)return;
    if(!measureViewport()){pendingReveal=key;return;}
    pendingReveal=null;
    const left=camera.x+node.x*camera.zoom,top=camera.y+node.y*camera.zoom;
    const right=left+NODE_WIDTH*camera.zoom,bottom=top+NODE_HEIGHT*camera.zoom;
    if(camera.zoom>=.55&&left>=12&&top>=12&&right<=size.width-12&&bottom<=size.height-12)return;
    const zoom=Math.min(Math.max(.65,camera.zoom),(size.width-20)/NODE_WIDTH,(size.height-20)/NODE_HEIGHT);
    if(zoom<=0)return;
    fitting=false;
    const {x,y}=center();
    camera={x:x-(node.x+NODE_WIDTH/2)*zoom,y:y-(node.y+NODE_HEIGHT/2)*zoom,zoom};
    requestPaint();
  }
  function newNodePosition(){
    const {x,y}=center();
    const point=worldPoint(camera,x,y);
    const offset=place(point.x-NODE_WIDTH/2,point.y-NODE_HEIGHT/2);
    const slots=[[0,0],[1,0],[-1,0],[0,1],[0,-1],[1,1],[-1,1],[1,-1],[-1,-1]];
    for(const [column,row] of slots){
      const candidate=place(offset.x+column*(NODE_WIDTH+22),offset.y+row*(NODE_HEIGHT+22));
      const left=camera.x+candidate.x*camera.zoom,top=camera.y+candidate.y*camera.zoom;
      if(left<0||top<0||left+NODE_WIDTH*camera.zoom>size.width||top+NODE_HEIGHT*camera.zoom>size.height)continue;
      if(graph.nodes.every(node=>Math.abs(node.x-candidate.x)>=NODE_WIDTH+4||Math.abs(node.y-candidate.y)>=NODE_HEIGHT+4))return candidate;
    }
    return place(offset.x+graph.nodes.length%6*12,offset.y+graph.nodes.length%6*12);
  }
  function clearDrag(){
    if(!drag)return;
    drag.item.style.transform='';delete drag.item.dataset.dragging;
    drag=null;
  }
  function render(next, state={}){
    clearDrag();
    const first=!graph.nodes.length&&next.nodes.length;
    graph=next;live=state.live;issue=state.edge;
    const focus=view.ownerDocument.activeElement;
    const focusNode=nodeLayer.contains(focus)?focus.closest('.rh-node'):null;
    let restoredFocus=null;
    const nodes=graph.nodes.map(node=>{
      const spec=moduleInfo(node),role=spec.role;
      const item=make('article','rh-node');item.dataset.node=node.id;
      item.dataset.selected=String(node.id===state.selected);item.dataset.live=String(node.id===live);
      item.style.cssText=`left:${node.x}px;top:${node.y}px;--node-accent:${tones[role]||tones.plan}`;
      const grip=make('button','rh-node-grip','⠿');grip.type='button';grip.title='拖动模块';
      grip.setAttribute('aria-label','移动 '+(node.label||spec.name));
      const label=make('button','rh-node-label',node.label||spec.name);label.type='button';
      const heading=make('div','rh-node-heading');heading.append(grip,label);
      const type=make('span','rh-node-type',spec.reference?'待适配':spec.custom?'自定义':spec.title);
      const ports=make('div','rh-node-ports');
      for(const side of ['in','out']){
        const group=make('div','rh-port-group');
        for(const [name,contract] of Object.entries(side==='in'?spec.inputs:spec.outputs)){
          const port=make('button','rh-port',side==='in'?'◂':'▸');port.type='button';
          port.title=contract;port.dataset.port=name;port.dataset.side=side;
          port.dataset.wired=String(graph.edges.some(edge=>side==='in'
            ?edge.target===node.id&&edge.into===name:edge.source===node.id&&edge.out===name));
          port.setAttribute('aria-label',label.textContent+' · '+(side==='in'?'输入 ':'输出 ')+name);
          port.setAttribute('aria-pressed',String(side==='out'&&state.wire?.node===node.id&&state.wire.port===name));
          port.addEventListener('click',()=>onPort(node.id,side,name));
          group.append(port);
        }
        ports.append(group);
      }
      item.addEventListener('click',event=>{if(canMove(event.target))onSelect(node.id);});
      grip.addEventListener('keydown',event=>{
        const delta={ArrowLeft:[-12,0],ArrowRight:[12,0],ArrowUp:[0,-12],ArrowDown:[0,12]}[event.key];
        if(!delta)return;event.preventDefault();
        const {x,y}=place(node.x+delta[0],node.y+delta[1]);
        if(x===node.x&&y===node.y)return;
        fitting=false;onMove(node.id,x,y);
      });
      item.append(heading,type,ports);
      if(focusNode?.dataset.node===node.id){
        if(focus.matches('.rh-port')){
          restoredFocus=[...ports.querySelectorAll('.rh-port')].find(port=>
            port.dataset.port===focus.dataset.port&&port.dataset.side===focus.dataset.side);
        }else restoredFocus=focus.matches('.rh-node-grip')?grip:label;
      }
      return item;
    });
    nodeLayer.replaceChildren(...nodes);
    restoredFocus?.focus({preventScroll:true});
    if(first&&fitting)fitZoom();else requestPaint();
  }
  function setActivity(node){
    if(live===node)return;live=node;
    for(const item of nodeLayer.children)item.dataset.live=String(item.dataset.node===node);
    requestPaint();
  }
  function canMove(target){
    const control=target.closest(formControl);
    return !control||control.matches('.rh-node-grip,.rh-node-label');
  }
  const accepts=event=>event.dataTransfer&&Array.from(event.dataTransfer.types).includes(DRAG_MODULE);
  view.addEventListener('dragover',event=>{if(accepts(event)){event.preventDefault();event.dataTransfer.dropEffect='copy';view.dataset.drop='true';}});
  view.addEventListener('dragleave',event=>{if(!view.contains(event.relatedTarget))view.dataset.drop='false';});
  view.addEventListener('drop',event=>{
    if(!accepts(event))return;event.preventDefault();view.dataset.drop='false';
    const point=screenPoint(event),{x,y}=worldPoint(camera,point.x,point.y),pos=place(x,y);
    fitting=false;onAdd(event.dataTransfer.getData(DRAG_MODULE),pos.x,pos.y);
  });
  function pinchPoints(ids){
    const [first,second]=ids.map(id=>touches.get(id));
    return {point:{x:(first.x+second.x)/2,y:(first.y+second.y)/2},
      distance:Math.max(1,Math.hypot(first.x-second.x,first.y-second.y))};
  }
  function beginPinch(){
    const ids=[...touches.keys()].slice(0,2);
    pinch={...pinchPoints(ids),ids,camera};
  }
  view.addEventListener('pointerdown',event=>{
    if(event.button!==0&&event.button!==1)return;
    if(!drag&&!pan&&!pinch&&!touches.size)suppressed.clear();
    const point=screenPoint(event),{pointerId}=event;
    if(event.pointerType==='touch'){
      touches.set(pointerId,point);
      if(touches.size>=2){
        clearDrag();pan=null;
        if(!pinch)beginPinch();
        for(const id of touches.keys())suppressed.add(id);
        view.dataset.panning='true';
        requestPaint();
        return;
      }
    }
    if(event.isPrimary===false||drag||pan||pinch)return;
    const item=event.target.closest('.rh-node');
    if(event.button===1||space||!item){
      if(event.button===1||space)event.preventDefault();
      if(event.pointerType!=='touch')view.focus({preventScroll:true});
      pan={pointerId,...point};
      view.setPointerCapture(pointerId);
      view.dataset.panning='true';
      return;
    }
    if(!canMove(event.target))return;
    const node=graph.nodes.find(node=>node.id===item.dataset.node);
    if(!node)return;
    const anchor=worldPoint(camera,point.x,point.y);
    event.target.setPointerCapture(pointerId);
    drag={node,item,pointerId,start:point,point,offsetX:anchor.x-node.x,offsetY:anchor.y-node.y,moving:false};
  });
  function trackDrag(point){
    drag.point=point;
    if(drag.moving)return;
    if(Math.hypot(point.x-drag.start.x,point.y-drag.start.y)<DRAG_THRESHOLD)return;
    drag.moving=true;drag.item.dataset.dragging='true';
  }
  view.addEventListener('pointermove',event=>{
    if(!touches.has(event.pointerId)&&pan?.pointerId!==event.pointerId&&drag?.pointerId!==event.pointerId)return;
    const point=screenPoint(event);
    if(touches.has(event.pointerId))touches.set(event.pointerId,point);
    if(pinch){
      const next=pinchPoints(pinch.ids);
      changeZoom(pinch.camera.zoom*next.distance/pinch.distance,pinch.point,next.point,pinch.camera);
    }else if(pan?.pointerId===event.pointerId){
      panBy(point.x-pan.x,point.y-pan.y);
      Object.assign(pan,point);
    }else if(drag?.pointerId===event.pointerId){
      trackDrag(point);
      if(drag.moving)requestPaint();
    }
  });
  view.addEventListener('click',event=>{
    if(event.detail>0&&suppressed.delete(event.pointerId)){
      event.preventDefault();event.stopPropagation();
    }
  },true);
  for(const type of ['pointerup','pointercancel','lostpointercapture'])view.addEventListener(type,event=>{
    if(type!=='lostpointercapture')touches.delete(event.pointerId);
    if(pinch){
      if(touches.size<2){pinch=null;delete view.dataset.panning;}
      else if(pinch.ids.some(id=>!touches.has(id)))beginPinch();
      return;
    }
    if(pan?.pointerId===event.pointerId){
      pan=null;delete view.dataset.panning;
    }
    if(drag?.pointerId!==event.pointerId)return;
    const released=type==='pointerup';
    if(released)trackDrag(screenPoint(event));
    const {x,y}=dragPosition(drag),{moving,node}=drag;
    if(moving)suppressed.add(event.pointerId);
    clearDrag();
    if(released&&moving&&(x!==node.x||y!==node.y)){fitting=false;onMove(node.id,x,y);}
    requestPaint();
  });
  view.addEventListener('auxclick',event=>{if(event.button===1)event.preventDefault();});
  view.addEventListener('wheel',event=>{
    event.preventDefault();
    if(pinch)return;
    const unit=event.deltaMode===1?16:event.deltaMode===2?view.clientHeight:1;
    if(event.shiftKey||!event.deltaY){panBy(-(event.deltaX||event.deltaY)*unit,0);return;}
    const exponent=Math.max(-.55,Math.min(.55,-event.deltaY*unit*.002));
    changeZoom(camera.zoom*Math.exp(exponent),screenPoint(event));
  },{passive:false});
  view.addEventListener('pointerenter',()=>{hovered=true;});
  view.addEventListener('pointerleave',()=>{hovered=false;});
  const window=view.ownerDocument.defaultView;
  const setSpace=value=>{
    space=value;
    view.dataset.space=String(value);
  };
  window.addEventListener('keydown',event=>{
    if(event.code!=='Space'||event.ctrlKey||event.altKey||event.metaKey||!view.getClientRects().length)return;
    const control=event.target.closest?.(formControl);
    if(event.target!==view&&!(hovered&&(!control||view.contains(control))))return;
    // Keep Space available to keyboard users who activate a focused canvas button.
    if(!control)event.preventDefault();
    setSpace(true);
  });
  window.addEventListener('keyup',event=>{if(event.code==='Space')setSpace(false);});
  window.addEventListener('blur',()=>setSpace(false));
  view.addEventListener('keydown',event=>{
    if(event.target!==view||event.ctrlKey||event.altKey||event.metaKey)return;
    const delta={ArrowLeft:[48,0],ArrowRight:[-48,0],ArrowUp:[0,48],ArrowDown:[0,-48]}[event.key];
    if(delta)panBy(...delta);
    else if(event.key==='+'||event.key==='=')changeZoom(camera.zoom*ZOOM_STEP);
    else if(event.key==='-')changeZoom(camera.zoom/ZOOM_STEP);
    else if(event.key==='0')fitZoom();
    else if(event.key==='1')changeZoom(1);
    else return;
    event.preventDefault();
  });
  view.addEventListener('focusin',event=>{
    const node=event.target.closest('.rh-node');
    if(node&&!drag&&!pan&&event.target.matches(':focus-visible'))reveal(node.dataset.node);
  });
  new ResizeObserver(()=>{
    if(!view.clientWidth||!view.clientHeight)return;
    if(pendingReveal)reveal(pendingReveal);
    else if(fitting)fitZoom();
    else{measureViewport();requestPaint();}
  }).observe(view);
  return {render,setActivity,reveal,fit:fitZoom,newNodePosition,
    zoomBy:direction=>changeZoom(camera.zoom*(ZOOM_STEP**direction)),zoomReset:()=>changeZoom(1)};
}

export function draggableHarnessModule(button,key) {
  button.draggable=true;
  button.addEventListener('dragstart',event=>{
    event.dataTransfer.effectAllowed='copy';event.dataTransfer.setData(DRAG_MODULE,key);
  });
}
