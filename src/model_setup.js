import {createModelServicePicker} from './model_services.js';

// Progressive disclosure around the existing controls. Their listeners, values,
// form ownership and payload serializers remain owned by the business modules.
export function installModelSetup(doc=document){
  const form=doc.querySelector('#agent-config-form'),dialog=doc.querySelector('#agent-config-dialog');
  if(!form||!dialog||form.dataset.modelSetup)return;
  const get=id=>doc.getElementById(id);
  const provider=get('config-provider'),url=get('config-base-url'),key=get('config-api-key'),model=get('config-model');
  if(!provider||!url||!key||!model)return;
  form.dataset.modelSetup='ready';
  // Studio has already put the controls in a scrolling fields container. Work
  // inside it, and reuse the single-model section observed by Router visibility.
  const fields=form.querySelector('.tieract-config-fields')||form;
  const section=form.querySelector('.tieract-single-model')||doc.createElement('section');
  section.classList.add('model-setup-basics');section.setAttribute('aria-label','连接模型');
  const headings=[...fields.children].filter(node=>node.matches('h3.agent-config-section'));
  const heading=headings.at(-1)||doc.createElement('h3');heading.textContent='连接模型';
  const title=dialog.querySelector('h2');if(title)title.textContent='模型与执行设置';
  function details(title,className){const el=doc.createElement('details');el.className=className;const summary=doc.createElement('summary');summary.textContent=title;const body=doc.createElement('div');body.className='model-setup-group';el.append(summary,body);return el;}
  const execution=details('执行与工具设置','model-setup-execution'),advanced=details('推理与运行参数','model-setup-advanced');
  const executionBody=execution.lastElementChild,advancedBody=advanced.lastElementChild;
  const executionFields=doc.createElement('div');executionFields.className='model-execution-fields';executionBody.append(executionFields);
  const move=(parent,nodes)=>{for(const node of nodes)if(node&&form.contains(node))parent.append(node);};
  move(executionFields,['config-harness','config-harness-mode','config-rounds'].map(id=>get(id)?.closest('label')));
  const issue=get('harness-compatibility');
  move(executionBody,[issue?.closest('.harness-issue')||issue,get('harness-http-fields'),get('autonomy-settings'),get('harness-help'),get('harness-mode-help'),get('config-rounds-help')]);
  move(advancedBody,[get('reasoning-field')?.parentElement,get('custom-reasoning-field'),get('api-budget-fields'),get('output-budget-help')]);
  const directory=doc.createElement('div');
  directory.id='workbench-model-directory';
  const legacy=details('旧版直连与外部 Harness','model-setup-legacy');
  legacy.id='workbench-legacy-model';
  const legacyBody=legacy.lastElementChild;
  move(legacyBody,[provider.closest('label'),model.closest('label'),get('api-config-fields'),
    get('refresh-model-capabilities')?.parentElement,get('connection-validation'),get('provider-help')]);
  const picker=createModelServicePicker({provider,url,key,model,mount:legacyBody,allowManaged:true,allowLogin:true});
  section.append(heading,directory,legacy);
  move(section,[get('model-capability-help')]);
  section.append(advanced);fields.prepend(section);section.after(execution);
  for(const node of headings)if(node!==heading)node.remove();
  const selectedHarness=doc.createElement('span');selectedHarness.className='model-setup-selection';execution.querySelector('summary').append(selectedHarness);
  const routerRoot=get('probability-router-editor'),routerPickers=new Map();
  function enhanceRouter(){
    for(const [node,instance] of routerPickers)if(!routerRoot.contains(node)){instance.destroy();routerPickers.delete(node);}
    for(const card of routerRoot?.querySelectorAll('.router-target')||[]){
      if(routerPickers.has(card)||card.hasAttribute('data-catalog-managed'))continue;
      const field=name=>card.querySelector(`[data-field="${name}"]`),connection=card.querySelector('.router-connection');
      if(!connection)continue;
      const mount=doc.createElement('div');mount.className='router-service-setup';
      card.insertBefore(mount,card.firstChild);
      const instance=createModelServicePicker({provider:field('provider'),url:field('base_url'),key:field('api_key'),model:field('model'),mount});
      // A new target should expose its key immediately, not behind an extra click.
      connection.open=true;
      routerPickers.set(card,instance);
    }
  }
  function updateExecution(){
    const harness=get('config-harness'),mode=get('config-harness-mode');
    const selected=el=>[...el.options].find(option=>option.value===el.value)?.textContent||'';
    const text=harness?.value?selected(harness).split(' / ')[0]:'选择实验执行方式';
    if(selectedHarness.textContent!==text)selectedHarness.textContent=text;
    if(!harness?.value||get('harness-compatibility')?.hidden===false)execution.open=true;
    const routerEnabled=routerRoot?.querySelector('[data-router=enabled]')?.checked===true;
    const unavailable=routerEnabled||provider.disabled&&!directory.hasAttribute('data-bound');
    if(section.hidden!==unavailable)section.hidden=unavailable;
    if(mode?.disabled)execution.dataset.running='true';else delete execution.dataset.running;
  }
  form.addEventListener('change',updateExecution);
  form.addEventListener('input',event=>{
    if([provider,url,key,model].includes(event.target)&&get('connection-validation'))get('connection-validation').hidden=true;
  });
  form.addEventListener('invalid',event=>{for(let group=event.target.closest('details');group&&form.contains(group);group=group.parentElement?.closest('details'))group.open=true;},true);
  const observer=new doc.defaultView.MutationObserver(records=>{
    if(records.some(record=>record.target===dialog&&record.attributeName==='open')&&dialog.hasAttribute('open')){
      picker.sync({reset:true});updateExecution();
    }
    if(records.some(record=>record.target===provider||record.target===issue||issue?.contains(record.target)))updateExecution();
    enhanceRouter();
  });
  observer.observe(dialog,{attributes:true,attributeFilter:['open']});
  observer.observe(provider,{attributes:true,attributeFilter:['disabled']});
  if(issue)observer.observe(issue,{attributes:true,attributeFilter:['hidden'],childList:true,subtree:true,characterData:true});
  if(routerRoot)observer.observe(routerRoot,{childList:true,subtree:true});
  enhanceRouter();updateExecution();
  const extra=installAdditionalModelPickers(doc);
  return {picker,disconnect(){observer.disconnect();picker.destroy();for(const instance of routerPickers.values())instance.destroy();extra();}};
}

function installAdditionalModelPickers(doc){
  const instances=[],observers=[];
  const get=id=>doc.getElementById(id);
  const source=get('rsi-agent-source');
  if(source){
    const instance=createModelServicePicker({provider:source,url:get('rsi-agent-url'),model:get('rsi-agent-model'),mount:get('rsi-agent-config-fields'),allowLogin:true,urlEvent:'change'});
    instances.push(instance);
    const summary=get('rsi-config-summary');
    if(summary){const observer=new doc.defaultView.MutationObserver(()=>instance.sync({reset:true}));observer.observe(summary,{childList:true,subtree:true});observers.push(observer);}
  }
  return ()=>{for(const observer of observers)observer.disconnect();for(const instance of instances)instance.destroy();};
}
