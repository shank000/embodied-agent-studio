const states={
  not_called:['未调用','quiet'], queued:['已排队','waiting'], reviewing:['已推理 · 等待回执','waiting'],
  inferred:['已推理但未执行','review'], executed:['已执行','done'], failed:['调用失败','error'],
  unconfirmed:['回执待确认','unknown'], unavailable:['证据暂不可用','unknown'], idle:['尚未运行','quiet'], loading:['读取中','quiet']
};
const priority=['executed','reviewing','queued','inferred','unconfirmed','failed','unavailable','loading','not_called','idle'];
const number=n=>Number(n).toLocaleString('zh-CN');
const ended=s=>['cancelled','completed','failed','interrupted','timed_out','blocked','unsupported'].includes(s);
const node=(doc,tag,text,cls)=>{const el=doc.createElement(tag);if(text!=null)el.textContent=text;if(cls)el.className=cls;return el;};

export function actorStore(host,refresh,load){
 const cache=new Map(),doc=host.ownerDocument;
 const fetchBatch=load||((ids,signal)=>fetch('/api/lab/pi-evidence?'+new URLSearchParams(ids.map(id=>['run_id',id])),{signal}).then(r=>{if(!r.ok)throw Error('读取失败');return r.json();}));
 let wanted=[],flight=null,timer=null,epoch=0;
 function schedule(ms){clearTimeout(timer);timer=setTimeout(pump,ms);timer.unref?.();}
 function visible(){return host.isConnected&&!doc.hidden&&!host.closest('[hidden]');}
 async function pump(){
  clearTimeout(timer);if(flight||!visible())return;
  const now=Date.now(),ids=[...new Set(wanted.filter(x=>x.run_id).map(x=>x.run_id))];
  const batch=ids.filter(id=>!cache.has(id)||cache.get(id).until<=now).slice(0,12);
  if(!batch.length){const next=Math.min(...ids.map(id=>cache.get(id)?.until??Infinity));if(Number.isFinite(next))schedule(Math.max(100,next-now));return;}
  const token=epoch;flight=new AbortController();
  try{
   const values=await fetchBatch(batch,flight.signal);if(token!==epoch)return;
   for(const id of batch){const evidence=values.runs?.[id];const attempt=wanted.find(x=>x.run_id===id);
    cache.set(id,{value:evidence||{state:'unavailable'},until:!evidence||evidence.state==='unavailable'?Date.now()+15000:evidence.finished||ended(attempt?.status)&&!evidence.live?Infinity:Date.now()+3500});}
  }catch{if(token===epoch)for(const id of batch)cache.set(id,{value:{state:'unavailable'},until:Date.now()+15000});}
  finally{if(token===epoch){flight=null;refresh();schedule(0);}}
 }
 function reset(){epoch++;flight?.abort();flight=null;clearTimeout(timer);cache.clear();wanted=[];}
 return {get:item=>item?.run_id?cache.get(item.run_id)?.value||{state:'loading'}:{state:'idle',acknowledged:0},
  watch(items){wanted=items;schedule(0);},wake:()=>schedule(0),reset};
}

export function actorBadge(doc,items,store){
 const records=items.map(x=>store.get(x)),status=priority.find(s=>records.some(r=>r.state===s))||'idle';
 const mixed=records.length>1&&new Set(records.map(r=>r.state)).size>1;
 const root=node(doc,'span',null,'pi-cell'),badge=node(doc,'span',mixed?'分次查看':states[status][0],'pi-badge');
 badge.dataset.tone=mixed?'review':states[status][1];root.append(badge);
 const known=records.filter(r=>Number.isInteger(r.acknowledged)),sum=known.reduce((a,r)=>a+r.acknowledged,0);
 if(known.length&&(sum||['inferred','failed','executed'].includes(status))){
  const partial=records.some(r=>r.partial||['unconfirmed','unavailable','loading'].includes(r.state));
  root.append(node(doc,'small',`已确认 ${number(sum)} 条${partial?' · 部分回执':''}`));
 }
 return root;
}

export function actorDetail(parent,record,go){
 const doc=parent.ownerDocument,stamp=JSON.stringify(record);if(parent.dataset.piContent===stamp)return;
 parent.dataset.piContent=stamp;parent.replaceChildren();
 const header=node(doc,'div',null,'pi-detail-head');header.append(node(doc,'strong','π0.5 动作证据'));
 const confirmed=Number.isInteger(record.acknowledged);
 if(confirmed)header.append(node(doc,'span',`仿真端已确认 ${number(record.acknowledged)} 条`));
 parent.append(header);
 if(!record.calls?.length){
  const hint={not_called:'本次执行没有提交 π0.5 请求。',idle:'子任务开始后显示调用记录。',loading:'正在读取运行记录…',unavailable:'暂时无法读取运行记录。',unconfirmed:'现有记录不足以判断调用情况。'};
  parent.append(node(doc,'p',hint[record.state]||'暂无调用明细。'));return;
 }
 const list=node(doc,'ol',null,'pi-calls');parent.append(list);
 for(const [index,call] of record.calls.entries()){
  const line=node(doc,'li'),title=node(doc,'span',`调用 ${index+1}`),badge=node(doc,'span',states[call.state]?.[0]||'回执待确认','pi-badge');
  badge.dataset.tone=states[call.state]?.[1]||'unknown';line.append(title,badge);
  const count=Number.isInteger(call.acknowledged)?`${number(call.acknowledged)} 条已确认`:'确认数待核实';
  line.append(node(doc,'span',count,'pi-count'));
  const nav=node(doc,'span',null,'pi-links');
  function link(round,label){if(!Number.isInteger(round)||round<1)return;const b=node(doc,'button',`${label} · 第 ${round} 轮`);b.type='button';b.addEventListener('click',()=>go(round));nav.append(b);}
  link(call.round,'请求');if(call.receipt_round!==call.round)link(call.receipt_round,'回执');line.append(nav);
  const detail=({reviewer_error:'复核请求出错',invalid_request:'请求参数未通过校验',actor_error:'动作服务返回错误',stop:'复核决定停止',actor_yield:'动作模型交回控制'})[call.reason];
  if(detail||call.uncertain)line.append(node(doc,'small',[detail,call.uncertain?'仍有指令缺少回执':''].filter(Boolean).join(' · ')));
  list.append(line);
 }
}

