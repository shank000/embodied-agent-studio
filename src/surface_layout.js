export function installSurfaceLayout(doc=document){
  const context=doc.querySelector('.tieract-context-line'),tools=doc.querySelector('.shell-page-actions'),resources=doc.getElementById('studio-resources');
  if(context&&tools&&!context.contains(tools)){
    const group=doc.createElement('div');group.className='workspace-context-actions';
    if(resources)group.append(resources);group.append(tools);context.append(group);
  }
  const dialog=doc.getElementById('policy-config-dialog'),form=doc.getElementById('policy-config-form');
  if(!dialog||!form||dialog.dataset.surfaceLayout)return;
  const title=dialog.querySelector('h2'),close=doc.getElementById('close-policy-config'),submit=form.querySelector('button[type=submit]'),error=doc.getElementById('policy-config-error');
  if(!title||!close||!submit||!error)return;
  const header=doc.createElement('header'),fields=doc.createElement('div'),actions=doc.createElement('footer');
  header.className='surface-dialog-header';fields.className='surface-dialog-fields';actions.className='surface-dialog-actions';
  title.id||='policy-config-title';dialog.setAttribute('aria-labelledby',title.id);
  header.append(title,close);dialog.prepend(header);
  for(const node of [...form.children])if(node!==error&&node!==submit)fields.append(node);
  actions.append(error,submit);form.append(fields,actions);dialog.dataset.surfaceLayout='ready';
}
