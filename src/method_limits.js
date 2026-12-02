const node=(tag,text)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;return el;};
const definitions={
 timeout_s:{label:'单次模型请求',unit:'秒',min:15,max:600,fallback:120,help:'一次 API 调用等待完整响应的最长时间。'},
 max_output_tokens:{label:'单次输出上限',unit:'tokens',min:512,fallback:16384,help:'限制一次响应的输出量，包含服务计入的推理用量。'},
 autonomy_timeout_s:{label:'工作台自主会话',unit:'秒',min:15,fallback:900,help:'工作台演示中，模型规划与工具执行共享的时限。'},
};

export function checkedLimit(key,value){
 const rule=definitions[key],number=Number(value);
 if(!rule||String(value).trim()===''||!Number.isSafeInteger(number)||number<rule.min||(rule.max&&number>rule.max))
  throw Error(`${rule?.label||key}须为${rule?.max?`${rule.min}–${rule.max}`:`不小于 ${rule?.min??1}`}的整数。`);
 return number;
}

export function checkedReasoning(value){
 const level=String(value??'').trim();
 if(level&&!/^[A-Za-z0-9_.-]{1,64}$/.test(level))throw Error('推理强度须为服务支持的等级名称。');
 return level||null;
}

export function createMethodLimits(recipe,{editable=false,onChange=()=>{}}={}){
 const root=node('section');root.className='method-limits';
 const base=structuredClone(recipe||{}),agent=base.agent,fields=[];
 if(!agent){root.hidden=true;return {root,read:()=>base};}
 const heading=node('div');heading.className='method-limits-heading';
 const title=node('div');title.append(node('h4','请求与执行设置'),node('p','随方法版本保存，生成计划时锁定。'));
 const badge=node('span',agent.router?.enabled?'逐模型配置':'模型直连');badge.className='method-limits-badge';
 heading.append(title,badge);root.append(heading);
 function field(parent,object,key,override){
  const rule=override?{...definitions[key],...override}:definitions[key],label=node('label');label.className='method-limit-field';
  label.append(node('span',rule.label));
  const value=object[key]??rule.fallback,line=node('div');line.className='method-limit-value';
  if(editable){
   const input=node('input');input.type='number';input.value=value;input.min=rule.min;input.step='1';input.required=true;
   if(rule.max)input.max=rule.max;input.setAttribute('aria-label',rule.label);input.dataset.limit=key;
   input.addEventListener('input',()=>{try{onChange(read());input.setCustomValidity('');}catch(error){input.setCustomValidity(error.message);}});
   fields.push({input,object,key});line.append(input);
  }else line.append(node('strong',Number(value).toLocaleString()));
  line.append(node('span',rule.unit));label.append(line,node('small',rule.help));parent.append(label);
 }
 function modelRow(target,label){
  const row=node('div');row.className='method-limit-model';
  const name=node('div');name.className='method-limit-model-name';name.append(node('strong',label));
  if(target.weight===0)name.append(node('span','未启用'));
  row.append(name);const grid=node('div');grid.className='method-limit-grid';
  const kimi=agent.harness==='kimi_code'&&target===agent;
  const qwen=agent.harness==='qwen_code'&&target===agent;
  field(grid,target,'timeout_s',kimi?{label:'模型响应头等待上限',help:'等待上游开始返回响应的最长时间。流式推理与工具执行由任务总预算约束。'}:null);
  if(target.provider==='codex'){
   const native=node('div');native.className='method-limit-field';
   native.append(node('span','单次输出上限'),node('strong','原生服务'),node('small','由 Codex 登录服务管理输出额度。'));grid.append(native);
  }else field(grid,target,'max_output_tokens');
  const effort=node('label');effort.className='method-limit-field';effort.append(node('span',qwen?'推理强度请求值':'推理强度'));
  const line=node('div');line.className='method-limit-value';
  if(editable&&!qwen){
   const input=node('input');input.type='text';input.value=target.reasoning||'';input.maxLength=64;input.placeholder='服务默认';
   input.dataset.limit='reasoning';input.setAttribute('aria-label','推理强度');
   input.addEventListener('input',()=>{try{onChange(read());input.setCustomValidity('');}catch(error){input.setCustomValidity(error.message);}});
   fields.push({input,object:target,key:'reasoning'});line.append(input);
  }else line.append(node('strong',target.reasoning||'服务默认'));
  effort.append(line,node('small',qwen?'在方法配置中读取服务声明的等级。实际生效取决于模型与服务。':'填写该模型支持的等级，留空使用服务默认。'));grid.append(effort);
  row.append(grid);root.append(row);
 }
 if(agent.router?.enabled){
  for(const target of agent.router.targets||[])modelRow(target,target.model||target.id||'未命名模型');
  root.append(node('p','Router 使用每个模型自己的请求时限；不会沿用工作台直连配置。'));
 }else modelRow(agent,agent.model||'当前模型');
 if(agent.harness_mode==='autonomous'){
  const session=node('div');session.className='method-limit-session';field(session,agent,'autonomy_timeout_s');
  const note=node('div');note.className='method-limit-plan-note';
  note.append(node('strong','测评任务预算'),node('p','任务总时限、仿真时长与交互次数在测评计划中设置。测评时使用计划预算，工作台会话时限不会提前结束测评。'));
  session.append(note);root.append(session);
 }
 function read(){
  for(const {input,object,key} of fields){
   if(key==='reasoning'){
    const value=checkedReasoning(input.value);
    if(object===agent&&value!==object.reasoning)object.reasoning_native=true;
    object[key]=value;
   }else object[key]=checkedLimit(key,input.value);
  }
  return structuredClone(base);
 }
 return {root,read};
}
