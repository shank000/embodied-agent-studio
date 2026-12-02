import {isEvaluationJob, labJobName} from './job_card.js';

export function createLabJobDialog(host,{rename,remove}) {
  const doc=host.ownerDocument;
  const dialog=doc.createElement('dialog');
  dialog.className='lab-job-dialog';
  dialog.id='lab-job-dialog';
  dialog.hidden=true;
  dialog.setAttribute('aria-labelledby','lab-job-dialog-title');
  dialog.innerHTML=`<form><header><h3 id="lab-job-dialog-title"></h3></header>
    <div class="lab-job-dialog-body"><label><span>测评任务名称</span><input type="text" maxlength="80" autocomplete="off"></label>
      <div data-job-delete-preview hidden><p>原始运行证据与录像仍可在结果分析中访问。</p><ul></ul></div>
      <p class="lab-job-dialog-error" role="alert" hidden></p></div>
    <footer><button type="button" data-job-dialog-cancel>取消</button><button type="submit" data-job-dialog-save></button></footer></form>`;
  host.append(dialog);
  const title=dialog.querySelector('h3'),field=dialog.querySelector('label'),input=field.querySelector('input');
  const preview=dialog.querySelector('[data-job-delete-preview]'),error=dialog.querySelector('.lab-job-dialog-error');
  const cancel=dialog.querySelector('[data-job-dialog-cancel]'),save=dialog.querySelector('[data-job-dialog-save]');
  let operation=null,busy=false,returnFocus=null;
  function setError(text) {error.textContent=text;error.hidden=!text;}
  function open(next,origin) {
    if(busy||!dialog.hidden)return;
    operation=next;returnFocus=origin||doc.activeElement;
    const editing=operation.kind==='rename';
    dialog.dataset.mode=operation.kind;
    title.textContent=editing?'重命名测评任务':`删除 ${operation.rows.length} 条${operation.rows.every(isEvaluationJob)?'测评':'训练'}记录`;
    field.hidden=!editing;input.disabled=!editing;input.required=editing;
    preview.hidden=editing;
    save.textContent=editing?'保存名称':'确认删除';
    setError('');
    if(editing){
      input.value=labJobName(operation.job).slice(0,80);
    }else{
      const entries=operation.rows.slice(0,5).map(row=>{
        const li=doc.createElement('li');li.textContent=labJobName(row);return li;
      });
      if(operation.rows.length>5){const tail=doc.createElement('li');tail.textContent=`另有 ${operation.rows.length-5} 条记录`;entries.push(tail);}
      preview.querySelector('ul').replaceChildren(...entries);
    }
    dialog.hidden=false;
    if(typeof dialog.showModal==='function')dialog.showModal();else dialog.setAttribute('open','');
    if(editing){input.focus?.({preventScroll:true});input.select?.();}
    else cancel.focus?.({preventScroll:true});
  }
  function close() {
    if(busy||dialog.hidden)return;
    if(typeof dialog.close==='function')dialog.close();else dialog.removeAttribute('open');
    dialog.hidden=true;operation=null;
    if(returnFocus?.isConnected)returnFocus.focus?.({preventScroll:true});
    returnFocus=null;
  }
  cancel.addEventListener('click',close);
  dialog.addEventListener('cancel',event=>{event.preventDefault();close();});
  dialog.querySelector('form').addEventListener('submit',async event=>{
    event.preventDefault();
    if(busy||!operation)return;
    const editing=operation.kind==='rename',name=input.value.trim();
    if(editing&&(!name||name.length>80)){setError('请输入 1–80 字的测评任务名称。');return;}
    busy=true;cancel.disabled=save.disabled=true;input.disabled=true;
    save.textContent=editing?'正在保存…':'正在删除…';setError('');
    try{
      if(editing)await rename(operation.job,name);
      else await remove(operation.rows);
      busy=false;close();
    }catch(cause){setError(cause.message||'操作未完成，请重试。');}
    finally{
      busy=false;cancel.disabled=save.disabled=false;
      input.disabled=!editing;save.textContent=editing?'保存名称':'确认删除';
    }
  });
  return {rename:(job,origin)=>open({kind:'rename',job},origin),
    remove:(rows,origin)=>{if(rows.length)open({kind:'delete',rows},origin);}};
}

