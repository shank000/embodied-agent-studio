// Right-button gestures belong to the browser. Camera panning uses an explicit
// left-drag mode, Shift+left or middle-drag; pointer capture stays on the image.
export function initCameraGestures({frame,toolbar,enabled,onMove}){
  const doc=frame.ownerDocument,modes=doc.createElement('div');
  modes.className='camera-drag-modes';modes.hidden=true;modes.setAttribute('role','group');modes.setAttribute('aria-label','视角操作');
  let mode='rotate',pointer=null;
  const buttons=[];
  const SVG_NS='http://www.w3.org/2000/svg';
  const modePaths={
    rotate:'M4 8a6 6 0 1 1 0 5M4 3v5h5',
    pan:'M10 2v16M2 10h16M7 5l3-3 3 3M7 15l3 3 3-3M5 7l-3 3 3 3M15 7l3 3-3 3',
  };
  for(const [value,label,title]of [['rotate','旋转','左键拖动旋转，Shift＋左键临时平移'],['pan','平移','左键拖动平移']]){
    const b=doc.createElement('button');b.type='button';b.title=title;b.dataset.cameraMode=value;b.setAttribute('aria-pressed',String(value===mode));
    if(doc.createElementNS){
      const svg=doc.createElementNS(SVG_NS,'svg');svg.setAttribute('viewBox','0 0 20 20');svg.setAttribute('aria-hidden','true');svg.setAttribute('class','camera-mode-svg');
      const p=doc.createElementNS(SVG_NS,'path');p.setAttribute('d',modePaths[value]);p.setAttribute('fill','none');p.setAttribute('stroke','currentColor');p.setAttribute('stroke-width','1.7');p.setAttribute('stroke-linecap','round');p.setAttribute('stroke-linejoin','round');
      svg.append(p);b.append(svg);
    }
    const span=doc.createElement('span');span.textContent=label;b.append(span);
    b.addEventListener('click',()=>{mode=value;frame.dataset.cameraMode=mode;for(const n of buttons)n.setAttribute('aria-pressed',String(n.dataset.cameraMode===mode));});buttons.push(b);modes.append(b);
  }
  toolbar.append(modes);frame.dataset.cameraMode=mode;
  const end=e=>{if(pointer&&(!e||pointer.id===e.pointerId)){const id=pointer.id;pointer=null;frame.classList.remove('camera-dragging');if(frame.hasPointerCapture?.(id))frame.releasePointerCapture(id);}};
  frame.addEventListener('pointerdown',e=>{
    if(pointer||!enabled()||![0,1].includes(e.button)||e.ctrlKey||e.metaKey)return;
    e.preventDefault();e.stopPropagation();
    pointer={id:e.pointerId,x:e.clientX,y:e.clientY,pan:mode==='pan'||e.button===1||e.shiftKey};
    frame.setPointerCapture(e.pointerId);frame.classList.add('camera-dragging');
  });
  frame.addEventListener('mousedown',e=>{if(e.button===1&&enabled())e.preventDefault();});
  frame.addEventListener('pointermove',e=>{
    if(!pointer||pointer.id!==e.pointerId)return;
    if(!enabled()){end(e);return;}
    e.preventDefault();e.stopPropagation();
    const dx=e.clientX-pointer.x,dy=e.clientY-pointer.y;pointer.x=e.clientX;pointer.y=e.clientY;
    if(!dx&&!dy)return;
    if(pointer.pan){const bounds=frame.getBoundingClientRect();const height=Math.max(1,Math.min(bounds.height,bounds.width*(frame.naturalHeight||640)/(frame.naturalWidth||960)));onMove({pan_dx:dx/height,pan_dy:dy/height});}
    else onMove({dx:-dx*.35,dy:-dy*.25});
  });
  for(const type of ['pointerup','pointercancel','lostpointercapture'])frame.addEventListener(type,end);
  frame.addEventListener('wheel',e=>{if(!enabled()||e.ctrlKey||e.metaKey)return;e.preventDefault();e.stopPropagation();onMove({zoom:e.deltaY*.001});},{passive:false});
  return {cancel:()=>end(),getMode:()=>mode};
}
