import {previewDeliveryProfile,previewDeliveryDescription,previewDeliveryMetadata,supportsPreviewDelivery} from './video_delivery.js';
// Main-view delivery only. These GETs read the renderer's existing JPEG;
// they never render, advance physics, observe, select an engine or retry a command.
export function createMainViewer({frame,onStatus,fetchFrame=fetch,decode=async url=>{
  const image=new Image();image.src=url;await image.decode();
},urls=URL,streamWaitMs=8000,reconnectMs=1000,connection=globalThis.navigator?.connection}){
  const originalTitle=frame.getAttribute('title'),originalDescription=frame.getAttribute('aria-description');
  let baseTitle=originalTitle;
  let capability=null;
  const selectedProfile=()=>previewDeliveryProfile(connection,capability);
  const selectedProfileKey=()=>JSON.stringify([supportsPreviewDelivery(capability),selectedProfile()]);
  let currentProfile=selectedProfile();
  const refreshDelivery=()=>{
    currentProfile=selectedProfile();
    const description=previewDeliveryDescription(currentProfile,capability);
    const nextTitle=baseTitle?`${baseTitle}\n${description}`:description;
    const nextDescription=originalDescription?`${originalDescription}\n${description}`:description;
    if(frame.getAttribute('title')!==nextTitle)frame.setAttribute('title',nextTitle);
    if(frame.getAttribute('aria-description')!==nextDescription)frame.setAttribute('aria-description',nextDescription);
  };
  const poster=frame.ownerDocument.createElement('img');
  poster.id='sim-poster';poster.alt='';poster.setAttribute('aria-hidden','true');
  poster.hidden=true;frame.before(poster);
  let profileKey='',disposed=false;
  let key='',serial=0,abort=null,pending=false,objectURL='',directURL='',live=false,cached=false,problem='',active=false,available=false,streamTimer,reconnectTimer;
  const decoded=image=>image.naturalWidth>0&&image.naturalHeight>0;
  const hidden=()=>frame.ownerDocument.hidden===true||!!frame.closest?.('[hidden]');
  const status=()=>{
    const usableLive=live&&decoded(frame),usableCache=cached&&!poster.hidden&&decoded(poster);
    return {visible:usableLive||usableCache,mode:usableLive?'live':usableCache?'cached':problem?'error':'loading',error:problem};
  };
  const publish=()=>{
    const current=status();frame.style.opacity=current.mode==='live'?'1':'0';onStatus(current);
  };
  const clearPoster=()=>{poster.onload=null;poster.onerror=null;poster.hidden=true;poster.removeAttribute('src');cached=false;directURL='';if(objectURL)urls.revokeObjectURL(objectURL);objectURL='';};
  function mountDirectPoster(ticket){
    if(ticket!==serial||!active)return;
    const previous=objectURL;objectURL='';cached=false;
    const fallback=`/api/frame.jpg?ts=${Date.now()}-${ticket}`;
    directURL=fallback;
    poster.onload=()=>{if(ticket!==serial||directURL!==fallback||!decoded(poster))return;cached=true;publish();};
    poster.onerror=()=>{if(ticket!==serial||directURL!==fallback)return;clearPoster();if(!live)problem='主视图缓存图像无法显示。';publish();};
    poster.src=fallback;poster.hidden=false;
    if(previous)urls.revokeObjectURL(previous);
  }
  async function snapshot(){
    if(pending||!active)return;
    pending=true;const ticket=serial,controller=new AbortController();abort=controller;
    const timeout=setTimeout(()=>controller.abort(),8000);
    let nextURL='';
    try{
      const response=await fetchFrame('/api/frame.jpg',{cache:'no-store',credentials:'same-origin',signal:controller.signal});
      if(!response.ok){
        let detail='';try{const body=await response.json();detail=typeof body.detail==='string'?body.detail:body.error||'';}catch{}
        if(ticket===serial&&[401,403].includes(response.status))clearPoster();
        throw new Error(`主视图 HTTP ${response.status}${detail?'：'+detail:''}`);
      }
      if(!response.headers.get('content-type')?.startsWith('image/jpeg'))throw new Error('主视图未返回 JPEG 图像。');
      const blob=await response.blob();
      try{
        nextURL=urls.createObjectURL(blob);await decode(nextURL);
      }catch{
        if(nextURL){urls.revokeObjectURL(nextURL);nextURL='';}
        if(ticket===serial&&active)mountDirectPoster(ticket);
        return;
      }
      if(ticket!==serial||!active)return;
      const previous=objectURL;objectURL=nextURL;nextURL='';directURL='';cached=false;
      const expected=objectURL;
      poster.onload=()=>{if(ticket!==serial||expected!==objectURL||!decoded(poster))return;cached=true;publish();};
      poster.onerror=()=>{
        if(ticket!==serial||expected!==objectURL)return;
        if(!cached&&expected.startsWith('blob:')){mountDirectPoster(ticket);return;}
        clearPoster();if(!live)problem='主视图缓存图像无法显示。';publish();
      };
      poster.src=objectURL;poster.hidden=false;
      if(previous)urls.revokeObjectURL(previous);
    }catch(error){
      if(ticket===serial&&active&&!live)problem=controller.signal.aborted?'主视图首帧请求超时。':error.message;
    }finally{
      clearTimeout(timeout);if(nextURL)urls.revokeObjectURL(nextURL);
      if(ticket===serial){pending=false;abort=null;publish();}
    }
  }
  const halt=()=>{active=false;serial++;clearTimeout(streamTimer);clearTimeout(reconnectTimer);reconnectTimer=null;abort?.abort();abort=null;pending=false;live=false;frame.onload=null;frame.onerror=null;frame.removeAttribute('src');};
  function streamFailed(ticket,reason){
    if(ticket!==serial||!active)return;
    live=false;problem=reason;clearTimeout(streamTimer);publish();snapshot();
    // Event and silent terminal-image failure share one pending GET reconnect.
    if(reconnectTimer==null)reconnectTimer=setTimeout(()=>{reconnectTimer=null;if(ticket===serial&&active&&!live)start(key);},reconnectMs);
  }
  function start(nextKey){
    if(disposed||hidden())return;
    const changed=key!==nextKey;halt();key=nextKey;if(changed)clearPoster();
    active=true;problem='';const ticket=serial;publish();
    frame.onload=()=>{if(ticket!==serial||!active||!decoded(frame))return;clearTimeout(streamTimer);clearTimeout(reconnectTimer);reconnectTimer=null;live=true;problem='';publish();};
    frame.onerror=()=>streamFailed(ticket,'主视图流未连接。');
    refreshDelivery();const profile=currentProfile;profileKey=selectedProfileKey();
    const bandwidth=profile.maxKbps==null?'':`&max_kbps=${profile.maxKbps}`;
    frame.src=`/api/stream?session=${Date.now()}-${ticket}&fps=${profile.fps}${bandwidth}`;
    streamTimer=setTimeout(()=>{if(ticket===serial&&active&&!live){problem||='主视图流尚未就绪。';publish();}},streamWaitMs);
    snapshot();
  }
  const networkChanged=()=>{
    refreshDelivery();
    if(active&&selectedProfileKey()!==profileKey)start(key);
  };
  connection?.addEventListener?.('change',networkChanged);
  return {
    update(state){
      if(disposed)return;
      capability=state?.preview_delivery;refreshDelivery();
      available=state?.ready===true&&!state.backend_switching;
      if(hidden()){if(active){halt();publish();}return;}
      if(!available){if(active)halt();publish();return;}
      const nextKey=JSON.stringify([state.session_id,state.backend?.engine_id,state.model,state.generation]);
      if(!active||key!==nextKey||selectedProfileKey()!==profileKey)start(nextKey);
      else if(live&&frame.complete===true&&!decoded(frame))streamFailed(serial,'主视图流已失效，未收到有效图像。');
      else publish();
    },
    status,
    setBaseTitle(value){if(disposed)return;const next=value||null;if(baseTitle===next)return;baseTitle=next;refreshDelivery();},
    deliveryStatus(){return previewDeliveryMetadata(currentProfile);},
    retry(){if(key&&available)start(key);},
    suspend({forget=false}={}){available=false;halt();if(forget)clearPoster();publish();},
    dispose(){
      disposed=true;connection?.removeEventListener?.('change',networkChanged);halt();clearPoster();poster.remove();
      for(const [name,value] of [['title',originalTitle],['aria-description',originalDescription]]){
        if(value===null)frame.removeAttribute(name);else frame.setAttribute(name,value);
      }
    },
  };
}
