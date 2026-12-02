import {installPageNavigation} from '../src/page_navigation.js';

// These containers normally mount in the lab and results modules before the router.
export function mountPageNavigation(document,window,hash=''){
  const lab=document.getElementById('lab-view');
  if(!lab.querySelector('#lab-bench')){
    lab.innerHTML='<section data-lab-pane="bench"><details class="lab-plan-builder"><form id="lab-bench"></form></details><details id="lab-capture-panel"></details><section id="lab-plan-library"></section></section><section id="lab-method-detail"></section>';
  }
  let logs=document.getElementById('logs-view');
  if(!logs){
    logs=document.createElement('section');
    logs.id='logs-view';
    document.body.append(logs);
  }
  if(!logs.querySelector('.log-detail-panel')){
    const panel=document.createElement('div');
    panel.className='log-detail-panel';
    logs.append(panel);
  }

  const location={pathname:'/',search:'?fixture=1',hash};
  const events=new Map();
  const history={
    state:null,
    pushState(state,title,url){this.replaceState(state,title,url);},
    replaceState(state,_title,url){
      this.state=state;
      location.hash=new URL(url,'https://fixture.example').hash;
    }
  };
  Object.defineProperty(document,'defaultView',{value:{
    location,history,
    CustomEvent:window.CustomEvent,
    MutationObserver:window.MutationObserver,
    requestAnimationFrame:callback=>callback(),
    addEventListener:(type,listener)=>events.set(type,listener)
  }});
  const router=installPageNavigation(document);
  return {
    ...router,location,
    restoreHash(hash){
      location.hash=hash;
      events.get('hashchange')();
    }
  };
}
