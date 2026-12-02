import {applyTraceGeometry} from './trace_layout.js';
import {traceGroups} from './trace_models.js';

const views=new WeakMap();
const clamp=(value,min,max)=>Math.min(max,Math.max(min,value));
const seconds=value=>`${Number(value.toFixed(3)).toLocaleString('zh-CN',{maximumFractionDigits:3})} s`;
export function constrainTraceWindow(start,end,domain){
  const [min,max]=domain,extent=max-min,minimum=Math.min(extent,.001);
  const width=clamp(end-start,minimum,extent),left=clamp(start,min,max-width);
  return [left,left+width];
}
export function scaleTraceWindow(window,domain,factor,anchor=.5){
  const [start,end]=window,ratio=clamp(anchor,0,1),point=start+(end-start)*ratio;
  const width=clamp((end-start)*factor,Math.min(domain[1]-domain[0],.001),domain[1]-domain[0]);
  return constrainTraceWindow(point-width*ratio,point+width*(1-ratio),domain);
}

// The navigator survives polling and pointer capture. Only the detailed plot is
// repainted; absolute user ranges stay put as a live experiment grows.
export function updateTraceZoom(host,trace,{scope='',markup,onRender,selected=()=>null}={}){
  let view=views.get(host);
  if(!view||!host.contains(view.nav)){
    host.innerHTML='<div class="trace-zoom-toolbar"><div class="trace-window-heading"><strong>局部时间轴</strong><span class="trace-window-range"></span></div><div class="trace-zoom-actions" role="group" aria-label="时间轴缩放"><button type="button" data-zoom="out" aria-label="缩小时间轴" title="缩小">−</button><span class="trace-zoom-level"></span><button type="button" data-zoom="in" aria-label="放大时间轴" title="放大">＋</button><button type="button" data-zoom="selected" disabled>放大所选</button><button type="button" data-zoom="reset">全部</button></div></div><div class="trace-zoom-plot"></div><div class="trace-navigator-caption"><strong>全局定位</strong><span>拖动选框或边缘 · Alt + 滚轮缩放</span></div><div class="trace-navigator" role="group" aria-label="时间范围选择，拖动选框平移，拖动边缘调整范围"><svg viewBox="0 0 1000 64" preserveAspectRatio="none" aria-hidden="true"></svg><div class="trace-range-window"><button type="button" class="trace-range-pan" data-drag="pan" aria-label="平移时间范围，左右方向键移动，加减键缩放"></button><button type="button" class="trace-range-handle" data-drag="start" role="slider" aria-label="放大范围起点" aria-orientation="horizontal"></button><button type="button" class="trace-range-handle" data-drag="end" role="slider" aria-label="放大范围终点" aria-orientation="horizontal"></button></div></div><div class="trace-navigator-axis"><span></span><span></span></div>';
    view={nav:host.querySelector('.trace-navigator'),plot:host.querySelector('.trace-zoom-plot'),window:[0,1],domain:[0,1],full:true,scope:null,drag:null};
    views.set(host,view);
    view.set=(next)=>{
      view.window=constrainTraceWindow(...next,view.domain);view.full=Math.abs(view.window[0]-view.domain[0])<1e-7&&Math.abs(view.window[1]-view.domain[1])<1e-7;
      const win=host.ownerDocument.defaultView;
      if(!win.requestAnimationFrame){paint();return;}
      if(!view.frame)view.frame=win.requestAnimationFrame(()=>{view.frame=null;if(host.isConnected)paint();});
    };
    const zoom=(factor,anchor=.5)=>view.set(scaleTraceWindow(view.window,view.domain,factor,anchor));
    const reset=()=>{view.full=true;view.window=[...view.domain];paint();};
    host.querySelector('[data-zoom=in]').onclick=()=>zoom(.5);
    host.querySelector('[data-zoom=out]').onclick=()=>zoom(2);
    host.querySelector('[data-zoom=reset]').onclick=reset;
    host.querySelector('[data-zoom=selected]').onclick=()=>{
      const span=view.trace.spans.find(span=>span.id===view.options.selected());if(!span)return;
      const length=Math.max(span.end_s-span.start_s,.001),padding=length*.75;
      view.set([span.start_s-padding,span.end_s+padding]);
    };
    const x=event=>{const rect=view.nav.getBoundingClientRect();return rect.width?clamp((event.clientX-rect.left)/rect.width,0,1):null;};
    view.nav.onpointerdown=event=>{
      if(event.button!==0||event.isPrimary===false)return;
      const ratio=x(event);if(ratio===null)return;
      const mode=event.target.closest?.('[data-drag]')?.dataset.drag||'brush';
      view.drag={mode,ratio,window:[...view.window],domain:[...view.domain],pointer:event.pointerId,moved:false};
      event.preventDefault();view.nav.setPointerCapture?.(event.pointerId);view.nav.classList.add('is-dragging');
      event.target.closest?.('button')?.focus({preventScroll:true});
    };
    view.nav.onpointermove=event=>{
      const drag=view.drag,ratio=x(event);if(!drag||drag.pointer!==event.pointerId||ratio===null)return;
      const delta=(ratio-drag.ratio)*(drag.domain[1]-drag.domain[0]),[start,end]=drag.window,minimum=Math.min(view.domain[1]-view.domain[0],.001);
      drag.moved=drag.moved||Math.abs(ratio-drag.ratio)>.002;
      if(drag.mode==='pan')view.set([start+delta,end+delta]);
      else if(drag.mode==='start')view.set([clamp(start+delta,view.domain[0],end-minimum),end]);
      else if(drag.mode==='end')view.set([start,clamp(end+delta,start+minimum,view.domain[1])]);
      else if(drag.moved){const anchor=drag.domain[0]+drag.ratio*(drag.domain[1]-drag.domain[0]),point=anchor+delta;view.set([Math.min(anchor,point),Math.max(anchor,point)]);}
    };
    view.nav.onpointerup=event=>{
      const drag=view.drag;if(!drag||drag.pointer!==event.pointerId)return;
      if(drag.mode==='brush'&&!drag.moved){const center=drag.domain[0]+drag.ratio*(drag.domain[1]-drag.domain[0]),width=drag.window[1]-drag.window[0];view.set([center-width/2,center+width/2]);}
      view.drag=null;view.nav.classList.remove('is-dragging');view.nav.releasePointerCapture?.(event.pointerId);
    };
    view.nav.onpointercancel=event=>{if(view.drag?.pointer===event.pointerId){const previous=view.drag.window;view.drag=null;view.nav.classList.remove('is-dragging');view.set(previous);}};
    view.nav.onlostpointercapture=()=>{view.drag=null;view.nav.classList.remove('is-dragging');};
    view.nav.onkeydown=event=>{
      if(event.key==='Escape'&&view.drag){view.set(view.drag.window);view.drag=null;view.nav.classList.remove('is-dragging');event.preventDefault();return;}
      if(event.key==='Home'){event.preventDefault();reset();return;}
      if(['+','=','-','_'].includes(event.key)){event.preventDefault();zoom(['+','='].includes(event.key) ? .5 : 2);return;}
      if(!['ArrowLeft','ArrowRight'].includes(event.key))return;
      event.preventDefault();const mode=event.target.dataset.drag,[start,end]=view.window,delta=(end-start)*(event.shiftKey ? .25 : .05)*(event.key==='ArrowRight'?1:-1);
      const minimum=Math.min(view.domain[1]-view.domain[0],.001);
      view.set(mode==='start'?[clamp(start+delta,view.domain[0],end-minimum),end]:mode==='end'?[start,clamp(end+delta,start+minimum,view.domain[1])]:[start+delta,end+delta]);
    };
    const wheel=event=>{
      if(!event.altKey||event.ctrlKey||!event.deltaY)return;
      const region=event.target.closest?.('.trace-navigator,.trace-zoom-plot');if(!region)return;
      const rect=(region===view.nav?view.nav:view.plot.querySelector('.trace-track')||view.plot).getBoundingClientRect();if(!rect.width)return;
      event.preventDefault();event.stopPropagation();
      let anchor=clamp((event.clientX-rect.left)/rect.width,0,1);
      if(region===view.nav){const point=view.domain[0]+anchor*(view.domain[1]-view.domain[0]);anchor=clamp((point-view.window[0])/(view.window[1]-view.window[0]),0,1);}
      const pixels=event.deltaY*(event.deltaMode===1?16:event.deltaMode===2?rect.width:1);
      zoom(Math.exp(clamp(pixels,-200,200)*.006),anchor);
    };
    host.addEventListener('wheel',wheel,{passive:false});
    function paint(){
      const [start,end]=view.window,[min,max]=view.domain,extent=max-min;
      host.dataset.windowStart=String(start);host.dataset.windowEnd=String(end);
      const range=host.querySelector('.trace-range-window');range.style.left=`${(start-min)/extent*100}%`;range.style.width=`${(end-start)/extent*100}%`;
      host.querySelector('.trace-window-range').textContent=`${seconds(start)} – ${seconds(end)}`;
      host.querySelector('.trace-zoom-level').textContent=`${Number((extent/(end-start)).toFixed(1))}×`;
      host.querySelector('[data-zoom=out]').disabled=view.full;host.querySelector('[data-zoom=reset]').disabled=view.full;
      host.querySelector('[data-zoom=in]').disabled=end-start<=.001*1.001;
      host.querySelector('[data-zoom=selected]').disabled=!view.trace.spans.some(span=>span.id===view.options.selected());
      const pan=host.querySelector('[data-drag=pan]');pan.setAttribute('aria-label',`时间范围 ${seconds(start)} 至 ${seconds(end)}，左右键平移，加减键缩放，Home 查看全部`);
      for(const [edge,value] of [['start',start],['end',end]]){
        const handle=host.querySelector(`[data-drag=${edge}]`);handle.setAttribute('aria-valuemin',String(min));handle.setAttribute('aria-valuemax',String(max));handle.setAttribute('aria-valuenow',String(value));handle.setAttribute('aria-valuetext',seconds(value));
      }
      const axis=host.querySelector('.trace-navigator-axis');axis.firstElementChild.textContent=seconds(min);axis.lastElementChild.textContent=seconds(max);
      const focus=view.plot.contains(host.ownerDocument.activeElement)?host.ownerDocument.activeElement?.dataset?.span:null;
      const spans=view.trace.spans.filter(span=>span.end_s>=start&&span.start_s<=end);
      const content=view.options.markup({...view.trace,spans,view_start_s:start,view_end_s:end});
      const replaced=view.plot._traceMarkup!==content;
      if(replaced){view.plot.innerHTML=content;view.plot._traceMarkup=content;applyTraceGeometry(view.plot);}
      view.options.onRender(view.plot,{replaced,focus});
    }
    view.paint=paint;
  }
  const valid=(trace?.spans||[]).filter(span=>Number.isFinite(span.start_s)&&Number.isFinite(span.end_s)&&span.end_s>=span.start_s);
  const start=Number.isFinite(trace?.view_start_s)?trace.view_start_s:0;
  const end=Math.max(start+.001,Number.isFinite(trace?.view_end_s)?trace.view_end_s:Number.isFinite(trace?.duration_s)?trace.duration_s:Math.max(start,...valid.map(span=>span.end_s)));
  const domain=[start,end];
  view.trace={...trace,spans:valid};view.options={markup,onRender,selected};view.domain=domain;
  if(view.scope!==scope){view.scope=scope;view.full=true;view.drag=null;view.nav.classList.remove('is-dragging');}
  view.window=view.full?[...domain]:constrainTraceWindow(...view.window,domain);
  const groups=traceGroups(valid,trace?.model_rows);
  const preview=groups.map((group,index)=>{
    const path=group.spans.map(span=>{const left=clamp((span.start_s-start)/(end-start)*1000,0,1000),right=clamp((span.end_s-start)/(end-start)*1000,left,1000);return `M${left.toFixed(2)} ${index*15+8}h${Math.max(.8,right-left).toFixed(2)}`;}).join('');
    return `<path class="trace-preview-${group.lane}" data-model-tone="${group.tone??''}" d="${path}"/>`;
  }).join('');
  const svg=view.nav.querySelector('svg');svg.setAttribute('viewBox',`0 0 1000 ${Math.max(30,groups.length*15+4)}`);if(svg._preview!==preview){svg.innerHTML=preview;svg._preview=preview;}
  view.paint();return view;
}
