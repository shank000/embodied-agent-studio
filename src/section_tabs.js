export function createSectionTabs(host,id,entries){
  const doc=host.ownerDocument,nav=doc.createElement('div');nav.className='surface-section-tabs';nav.setAttribute('role','tablist');
  const panels=new Map(),buttons=new Map();
  for(const [key,label] of entries){
    const button=doc.createElement('button'),panel=doc.createElement('section');
    button.type='button';button.id=`${id}-tab-${key}`;button.textContent=label;button.setAttribute('role','tab');button.setAttribute('aria-controls',`${id}-panel-${key}`);
    panel.id=`${id}-panel-${key}`;panel.className='surface-section-panel';panel.setAttribute('role','tabpanel');panel.setAttribute('aria-labelledby',button.id);
    buttons.set(key,button);panels.set(key,panel);nav.append(button);host.append(panel);
    button.addEventListener('click',()=>set(key));
    button.addEventListener('keydown',event=>{const available=[...buttons].filter(([,node])=>!node.hidden&&!node.disabled);const index=available.findIndex(([name])=>name===key);let next;
      if(event.key==='ArrowRight')next=(index+1)%available.length;
      if(event.key==='ArrowLeft')next=(index-1+available.length)%available.length;
      if(event.key==='Home')next=0;if(event.key==='End')next=available.length-1;
      if(next!==undefined){event.preventDefault();available[next][1].click();available[next][1].focus();}
    });
  }
  host.prepend(nav);
  function set(key){if(!panels.has(key))return;for(const [name,button] of buttons){const active=name===key;button.setAttribute('aria-selected',String(active));button.tabIndex=active?0:-1;panels.get(name).hidden=!active;}}
  set(entries[0][0]);return {nav,panels,buttons,set};
}
