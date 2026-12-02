const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const text=value=>typeof value==='string'?value:JSON.stringify(value,null,2);
const duration=value=>Number.isFinite(value)?`${value.toFixed(2)} s`:'未返回';

export function createAutonomyToolEditor(root,addButton,document=globalThis.document){
  let rows=[],disabled=false,nextId=0,dirty=false;
  const make=(tag,className,content)=>{const node=document.createElement(tag);node.className=className;if(content!==undefined)node.textContent=content;return node;};
  const count=document.querySelector('#autonomy-tools-count'),saveNote=document.querySelector('#autonomy-tools-save-note');
  const empty=make('div','autonomy-tools-empty');
  empty.innerHTML='<span class="autonomy-empty-icon" aria-hidden="true"><svg viewBox="0 0 24 24"><rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="14" width="7" height="7" rx="2"/><path d="M14 6h4v4M6 14v4h4"/></svg></span><div><strong>暂未添加工具</strong><p>需要额外的感知或决策能力时，可在这里接入。</p></div>';
  root.append(empty);
  function controls(){
    addButton.disabled=disabled||rows.length>=8;addButton.title=rows.length>=8?'最多添加 8 个工具':'';
    if(count)count.textContent=`${rows.length} / 8`;
    if(saveNote)saveNote.hidden=rows.length===0&&!dirty;
    empty.hidden=rows.length>0;
    for(const row of rows)for(const node of row.nodes)node.disabled=disabled;
  }
  function add(config={}){
    if(disabled||rows.length>=8)return;
    const id=`autonomy-tool-${++nextId}`,card=make('section','autonomy-tool');
    const header=make('header','autonomy-tool-heading'),identity=make('div','autonomy-tool-identity'),icon=make('span','autonomy-tool-icon');
    icon.setAttribute('aria-hidden','true');
    icon.innerHTML='<svg viewBox="0 0 24 24"><path d="M8 4H4v4m12-4h4v4M4 16v4h4m8 0h4v-4"/><circle cx="12" cy="12" r="4"/><path d="M12 10v4m-2-2h4"/></svg>';
    const title=make('h4','autonomy-tool-title'),kindLabel=make('span','autonomy-tool-kind');title.id=id+'-title';card.setAttribute('aria-labelledby',title.id);
    const headingText=make('div','autonomy-tool-heading-text');headingText.append(title,kindLabel);identity.append(icon,headingText);header.append(identity);card.append(header);
    const body=make('div','autonomy-tool-body'),info=make('div','autonomy-tool-grid'),connection=make('div','autonomy-tool-grid');
    card.append(body);body.append(info,make('h5','autonomy-tool-section-title','服务连接'),connection);
    const fields={},nodes=[];
    const field=(parent,key,label,type,value,options,hint)=>{
      const wrap=make('label','autonomy-tool-field',label);wrap.dataset.field=key;
      const node=document.createElement(options?'select':type==='textarea'?'textarea':'input');node.name=`autonomy-tool-${key}`;node.id=id+'-'+key;
      if(options){for(const [id,title] of options){const option=document.createElement('option');option.value=id;option.textContent=title;node.append(option);}}
      else if(type==='textarea')node.rows=2;else node.type=type;
      node.value=String(value);node.required=key!=='api_key';fields[key]=node;nodes.push(node);wrap.append(node);parent.append(wrap);
      if(hint){const note=make('small','autonomy-field-hint',hint);note.id=node.id+'-hint';wrap.append(note);node.setAttribute('aria-describedby',note.id);}
      return node;
    };
    const name=field(info,'name','工具名称','text',config.name||'',null,'小写字母开头，可用数字和下划线');name.pattern='[a-z][a-z0-9_]{0,39}';name.maxLength=40;name.placeholder='例如 vision_locator';name.autocomplete='off';
    field(info,'kind','工具类型','',config.kind||'perception',[['perception','视觉感知'],['decision','决策辅助']]);
    field(info,'description','何时调用','textarea',config.description||'').placeholder='例如：需要定位目标物体时，返回位置与置信度';
    const endpoint=field(connection,'endpoint','推理接口地址','url',config.endpoint||'');endpoint.placeholder='https://your-service.com/predict';endpoint.autocomplete='off';
    endpoint.title='填写服务的完整推理接口地址（POST）';
    field(connection,'model','模型名称','text',config.model||'').placeholder='服务使用的模型标识';
    const key=field(connection,'api_key','API Key（选填）','password','');key.autocomplete='new-password';
    const keyNote=make('small','autonomy-field-hint');keyNote.id=id+'-key-note';key.parentElement.append(keyNote);key.setAttribute('aria-describedby',keyNote.id);
    const sameIdentity=()=>config.name===name.value.trim()&&config.kind===fields.kind.value&&config.endpoint===endpoint.value.trim();
    const sync=()=>{
      const label=name.value.trim();title.textContent=label||'新工具';kindLabel.textContent=fields.kind.value==='decision'?'决策辅助':'视觉感知';
      key.placeholder=config.has_api_key&&sameIdentity()?'已有密钥，留空保留':'服务需要鉴权时填写';
      keyNote.textContent=config.has_api_key?(sameIdentity()?'填写新密钥可替换已保存密钥':'连接信息已更改，请按需重新填写密钥'):'';keyNote.hidden=!keyNote.textContent;
      remove.setAttribute('aria-label',label?`移除工具 ${label}`:'移除此工具');
    };
    const advanced=make('details','autonomy-tool-advanced'),summary=make('summary','autonomy-tool-advanced-heading'),timeoutValue=make('span','autonomy-tool-timeout-value');
    summary.append(make('span','','高级设置'),timeoutValue);advanced.append(summary);
    const advancedBody=make('div','autonomy-tool-advanced-body');advanced.append(advancedBody);body.append(advanced);
    const timeout=field(advancedBody,'timeout_s','请求超时（秒）','number',config.timeout_s??60);timeout.min='1';timeout.max='600';timeout.step='1';
    const syncTimeout=()=>{timeoutValue.textContent=`超时 ${timeout.value||'—'} 秒`;};syncTimeout();timeout.addEventListener('input',syncTimeout);
    timeout.addEventListener('invalid',()=>{advanced.open=true;});
    advancedBody.append(make('p','autonomy-field-hint','超过此时限仍未响应时，结束本次工具请求。'));
    const remove=make('button','autonomy-tool-remove');remove.type='button';remove.title='保存配置后停用此工具';
    remove.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5m4-5v5"/></svg><span>移除</span>';nodes.push(remove);header.append(remove);
    for(const node of [name,fields.kind,endpoint])node.addEventListener('input',sync);fields.kind.addEventListener('change',sync);sync();
    const row={card,fields,nodes};rows.push(row);root.append(card);
    remove.addEventListener('click',()=>{if(disabled)return;dirty=true;const index=rows.indexOf(row);rows=rows.filter(item=>item!==row);card.remove();controls();(rows[Math.min(index,rows.length-1)]?.fields.name||addButton).focus?.({preventScroll:true});});controls();return row;
  }
  addButton.addEventListener('click',()=>{const row=add();if(row){dirty=true;controls();row.fields.name.focus?.();}});
  return {
    load(tools=[]){rows=[];dirty=false;root.replaceChildren(empty);const wasDisabled=disabled;disabled=false;for(const tool of tools)add(tool);disabled=wasDisabled;controls();},
    setDisabled(value){disabled=value;controls();},
    read(){
      const names=new Set();return rows.map(({fields})=>{
        const tool=Object.fromEntries(Object.entries(fields).map(([key,node])=>[key,key==='api_key'?node.value:node.value.trim()]));tool.timeout_s=Number(tool.timeout_s);
        if(!/^[a-z][a-z0-9_]{0,39}$/.test(tool.name))throw new Error('工具名称须以小写字母开头，只包含小写字母、数字或下划线，最长 40 字符。');
        if(names.has(tool.name))throw new Error(`工具名称重复：${tool.name}`);names.add(tool.name);
        if(!tool.model||!tool.description)throw new Error(`工具 ${tool.name} 需要模型名称与用途说明。`);
        let url;try{url=new URL(tool.endpoint);}catch{}if(!url||!['http:','https:'].includes(url.protocol)||url.username||url.password)throw new Error(`工具 ${tool.name} 需要有效的 HTTP(S) 推理地址，鉴权请填 API Key。`);
        if(!Number.isInteger(tool.timeout_s)||tool.timeout_s<1||tool.timeout_s>600)throw new Error(`工具 ${tool.name} 的超时须为 1–600 秒整数。`);
        return tool;
      });
    }
  };
}

export function autonomyActivityMarkup(agent){
  const plan=agent.plan,events=agent.harness_events||[];
  const steps=Array.isArray(plan?.steps)?`<ol class="autonomy-plan">${plan.steps.map((step,index)=>`<li${index===plan.current_step?' aria-current="step"':''}>${esc(step)}${index===plan.current_step?' <strong>当前步骤</strong>':''}</li>`).join('')}</ol>${plan.reason?`<p>${esc(plan.reason)}</p>`:''}`:'<p>等待 Harness 提交任务计划。</p>';
  const labels={model_start:'模型请求开始',model_output:'模型输出',text:'公开输出',reasoning:'公开推理摘要',tool_call:'调用工具',tool_result:'工具反馈',session_end:'会话结束',runtime:'原生 Harness 运行时',router_gateway:'概率 Router 网关',hybrid_actor:'Hybrid Actor',tool_queue:'动作队列'};
  const activity=events.slice(-50).map(event=>{
    const title=labels[event.type]||event.type||'活动',stamp=event.at?new Date(event.at).toLocaleTimeString('zh-CN',{hour12:false}):'';
    const output=event.type==='runtime'?{实现:event.implementation,版本:event.version}:event.type==='router_gateway'?{协议:event.protocol,目标:event.targets,实现:event.implementation}:event.type==='hybrid_actor'?{协议:event.protocol,模型:event.model,运行时:event.runtime,动作契约:event.profile,Reviewer:event.reviewer?'启用':event.reviewer_reason||'关闭'}:event.type==='tool_queue'?event.snapshot:event.type==='model_start'?'等待模型返回。':event.type==='model_output'?{公开输出:event.content,推理摘要:event.reasoning,工具调用:event.tool_calls,用量:event.usage}:event.type==='tool_call'?event.arguments:event.type==='tool_result'?event.result:event.text??event.content??event.reason??event.status;
    return `<details class="autonomy-event"><summary>${esc(title)}${event.name?` / ${esc(event.name)}`:''}${stamp?` <time>${esc(stamp)}</time>`:''}</summary>${event.type==='model_output'?`<p>本次模型请求耗时：${duration(event.inference_s)}${!Number.isFinite(event.inference_s)?'（服务未提供请求级计时）':''}</p>${event.usage_scope==='harness_session'?'<p>Token 用量为完整会话汇总，不按工具交互拆分。</p>':''}`:''}<pre>${esc(text(output)??'暂无附加信息')}</pre></details>`;
  }).join('');
  const timing=agent.harness_timing;
  return `<h4>自主任务计划</h4>${steps}${timing?`<p class="autonomy-timing">会话 ${duration(timing.harness_session_s)} / 工具执行 ${duration(timing.tool_wall_s)}</p>${timing.usage_note?`<p>${esc(timing.usage_note)}</p>`:''}`:''}<h4>Harness 活动 / 最近 ${events.slice(-50).length} 项</h4>${activity||'<p>开始后显示公开输出、工具调用与环境反馈。完整记录保存在实验结果中。</p>'}`;
}

export function renderAutonomyActivity(root,agent){
  if(!root)return;root.hidden=agent.harness_mode!=='autonomous';if(root.hidden)return;
  const key=JSON.stringify([agent.run_id,agent.plan,agent.harness_events,agent.harness_timing]);if(root._autonomyKey===key)return;
  const opened=new Set([...root.querySelectorAll('details[open]')].map(node=>node.querySelector('summary')?.textContent));
  root.innerHTML=autonomyActivityMarkup(agent);root._autonomyKey=key;
  root.querySelectorAll('details').forEach(node=>node.open=opened.has(node.querySelector('summary')?.textContent));
}
