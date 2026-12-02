// Identity and presence UI only; no model or simulation mutations.
import {createPresenceTab} from '../web/portal/presence_tab.js';
let session=null;
export const workspaceSession=()=>session;

export async function initWorkspaceSession(){
  const heading=document.querySelector('.page-heading');
  if(!heading)return;
  try{
    const response=await fetch('/api/session',{cache:'no-store'});
    if(!response.ok)return; // Direct local workbenches keep their existing behavior.
    session=await response.json();
    const link=document.createElement('a');link.className='workspace-account-link';link.href='/account';link.textContent='个人中心';heading.append(link);
    const presence=createPresenceTab({onChange:()=>heartbeat()});
    const heartbeat=()=>{if(document.hidden)return;fetch('/api/presence',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({tab:presence.id,page:document.querySelector('.workspace-nav .selected')?.dataset.page||'workspace'}),keepalive:true}).catch(()=>{});};
    let timer=null;
    const stopTimer=()=>{if(timer!==null){clearInterval(timer);timer=null;}};
    const syncTimer=()=>{
      if(document.hidden){stopTimer();return;}
      heartbeat();
      if(timer===null)timer=setInterval(heartbeat,30000);
    };
    document.addEventListener('visibilitychange',syncTimer);
    window.addEventListener('pagehide',stopTimer);
    window.addEventListener('pageshow',syncTimer);
    syncTimer();
    const parts=location.hash.replace(/^#\/?/,'').split('/').filter(Boolean);
    const page=parts[0]||'';
    const current=document.querySelector('.workspace-nav .selected')?.dataset.page;
    if(parts.length===1&&['workspace','rsi','routing','comparison','logs','benchmarks','manual','lab','skills','model-api'].includes(page)&&current!==page){
      document.querySelector(`.workspace-nav [data-page="${page}"]`)?.click();
    }
  }catch{ /* Session UI cannot interrupt a working local simulation client. */ }
}
