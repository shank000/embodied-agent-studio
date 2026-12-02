import {publicJournalEvent} from './call_output.js';

const escapeEvidence = value => String(value ?? '').replace(/[&<>"']/g, char =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'})[char]);

const fieldNames = {
  agent:'智能体',policy:'策略',data:'数据',skills:'技能',controller:'控制器',change_summary:'变更说明',mode:'执行模式',evolution_generation:'代次',
  action:'动作', actions:'动作序列', actor:'执行策略', attempt:'尝试', arguments:'参数',
  before:'执行前', after:'执行后', observation:'观察', cameras:'相机', proprioception:'本体状态',
  name:'名称', type:'类型', model:'模型', task:'任务', task_id:'任务', seed:'种子', round:'轮次',
  status:'状态', phase:'阶段', message:'说明', error:'原因', detail:'详情', reason:'原因',
  result:'结果', accepted:'已接受', executed:'已执行', execution:'执行反馈', feedback:'反馈',
  success:'任务成功', native_success:'原生验收成功', evaluation_valid:'评价有效', evaluation:'环境验收',
  reward:'奖励', reward_version:'奖励版本', reward_components:'分项奖励', score:'得分',
  before_score:'执行前得分', after_score:'执行后得分', terminated:'任务终止', termination_reason:'终止原因',
  clock_mode:'计时方式', time:'时间', sim_time:'仿真时间', elapsed_s:'耗时（秒）', frame:'帧',
  backend:'仿真后端', engine_id:'引擎', engine_version:'引擎版本', robot:'机器人', environment:'环境',
  tool:'工具', position:'位置', orientation:'朝向', pose:'位姿', joints:'关节', gripper:'夹爪',
  source:'来源', version:'版本', definition:'指标定义', mean:'平均值', count:'样本数',
  planned_episodes:'计划回合', valid_episodes:'有效回合', successes:'通过回合', score_sum:'累计得分',
  mean_score:'平均得分', completed_episode_success_rate:'有效回合成功率', native_metrics:'原生指标',
  metrics:'指标', excluded:'排除项', limitations:'适用限制', split:'数据划分', episodes:'回合',
  denominator:'统计分母', coverage:'覆盖范围', scope:'范围', provenance:'数据来源', summary_differences:'汇总差异',
  protocol:'协议', algorithm:'算法', capabilities:'可用能力', parameters:'参数', supported:'支持',
  checks:'验收条件', actual:'测量值', expected:'要求', passed:'通过', instructions:'指令',
};
const eventNames = {
  start:'实验开始', end:'实验结束', phase:'阶段更新', observation:'采集观察', observation_after:'执行后观察',
  plan:'更新计划', inference:'模型推理', agent_action:'模型动作', policy_action:'策略动作', action:'动作',
  model_request:'模型请求', model_response:'模型响应', model_call:'模型调用', model_output:'模型输出',
  provider_output:'模型输出', tool_call:'工具调用', tool_result:'工具反馈', execution:'执行反馈',
  task_evaluation:'环境评价', completion_verification:'完成核验', error:'运行异常',
  decision:'决策', selection:'选择动作', transition:'状态变化', feedback:'执行反馈',
};
const isFileOnly = key => /(?:^|_)(?:sha(?:1|256|512)?|hash|fingerprint|uuid|image_ref|base64)$/.test(key) ||
  ['id','run_id','session_id','call_id','method_id','request_id','api_key','access_token','parent_id','revision'].includes(key);
const label = key => Object.hasOwn(fieldNames,key) ? fieldNames[key] : String(key).replaceAll('_',' ');
const isGroup = value => value !== null && typeof value === 'object';
const pageSize = 6;
const largeValue=Symbol('large evidence payload');

function unpack(value) {
  if (typeof value !== 'string') return value;
  let trimmed=value.trim();
  const fence=trimmed.match(/^```(?:json)?\s*\n([\s\S]+?)\n```$/i);if(fence)trimmed=fence[1].trim();
  if (!trimmed || !['{','['].includes(trimmed[0]) || !['}',']'].includes(trimmed.at(-1))) return value;
  if (trimmed.length>64_000) return largeValue;
  try { return JSON.parse(trimmed); } catch { return value; }
}

function scalarText(value) {
  if (value==null || value==='') return '未记录';
  if (value===largeValue) return '大型结构化记录';
  if (typeof value==='boolean') return value?'是':'否';
  if (typeof value==='number') return Number.isFinite(value)?String(value):'未记录';
  if (/^data:[\w/+.-]+(?:;[^,]*)?,/i.test(String(value))) return '媒体数据保存在记录文件中';
  return String(value);
}

function readableMessage(text) {
  const message=scalarText(text).trim();
  if (/carb\.crashreporter|librtx\.scenedb/.test(message)) return '仿真渲染进程异常退出，当前任务已中断。';
  const nested=message.indexOf('{"error"');
  if (nested>=0) {
    const error=unpack(message.slice(nested).split('\n')[0]);
    if (isGroup(error)&&typeof error.error?.message==='string') return readableMessage(error.error.message);
  }
  const first=message.split(/\r?\n/).find(Boolean)||'未记录';
  return first.replace(/unexpected status \d{3} [A-Za-z ]+:\s*/i,'').replace(/,\s*url:\s*https?:\/\/\S+/i,'').slice(0,300)+(first.length>300?'…':'');
}

export function evidenceMessage(value) {
  const parsed=unpack(value);
  if (!isGroup(parsed)) return readableMessage(parsed);
  for (const key of ['message','detail','error','reason','description','type']) {
    const item=parsed[key];
    if (typeof item==='string'&&item.trim()) return readableMessage(item);
    if (isGroup(item)) {
      const text=[item.message,item.detail,item.reason,item.type].find(t=>typeof t==='string'&&t.trim());
      if (text) return readableMessage(text);
    }
  }
  return Array.isArray(parsed)?parsed.length+' 项记录':'已有详细记录';
}

function renderGroup(value, state, depth=0) {
  if (value===undefined || value===null) return '<span class="ev-muted">未记录</span>';
  if (!isGroup(value)) {
    const item=scalarText(value), text=item.length>650?item.slice(0,650)+'…':item;
    if (text!==item || value===largeValue) state.limited=true;
    return escapeEvidence(text);
  }
  const list=Array.isArray(value);
  const keys=list?null:Object.keys(value).filter(key=>!isFileOnly(key)&&value[key]!==undefined);
  const length=list?value.length:keys.length;
  if(list&&length>1&&length<=12&&state.left>=length&&value.every(item=>typeof item==='number'&&Number.isFinite(item))){
    state.left-=length;
    return '<ol class="ev-vector" aria-label="数值序列">'+value.map(item=>'<li>'+escapeEvidence(item)+'</li>').join('')+'</ol>';
  }
  if (!length) return '<span class="ev-muted">无记录项</span>';
  if (depth>=state.depth || state.left<1) { state.limited=true; return '<span class="ev-muted">'+length+' 项</span>'; }
  const rows=[];
  for (let i=0;i<Math.min(length,list?state.listLimit:state.objectLimit)&&state.left>0;i++) {
    state.left--;
    const key=list?i:keys[i], item=unpack(value[key]), entry=renderGroup(item,state,depth+1);
    if (list) rows.push('<li>'+entry+'</li>');
    else {
      const title=escapeEvidence(state.labels&&Object.hasOwn(state.labels,key)?state.labels[key]:label(key));
      rows.push(isGroup(item)?'<div class="ev-group"><dt>'+title+'</dt><dd><details><summary>查看详情</summary>'+entry+'</details></dd></div>':
        '<div><dt>'+title+'</dt><dd>'+entry+'</dd></div>');
    }
  }
  let note='';
  if (rows.length<length) { state.limited=true; note='<small class="ev-muted">已列出 '+rows.length+' / '+length+' 项</small>'; }
  return list?'<ol class="ev-list">'+rows.join('')+'</ol>'+note:'<dl class="ev-facts">'+rows.join('')+'</dl>'+note;
}

export function evidenceMarkup(value,{download='',prose=false,labels=null,detail=false}={}) {
  const parsed=unpack(value);
  if (prose&&!isGroup(parsed)&&parsed!==largeValue) return '<pre class="ev-prose">'+escapeEvidence(scalarText(parsed))+'</pre>';
  const state={left:detail?160:42,depth:detail?6:3,listLimit:detail?25:pageSize,objectLimit:detail?24:12,limited:false,labels};
  const body=renderGroup(parsed,state);
  const source=state.limited&&download?'<a class="ev-source" download href="'+escapeEvidence(download)+'">下载完整记录</a>':'';
  return '<div class="ev-value">'+body+source+'</div>';
}

export function downloadEvidence(doc,record,filename) {
  const url=URL.createObjectURL(new Blob([JSON.stringify(record,null,2)],{type:'application/json;charset=utf-8'}));
  const link=doc.createElement('a');link.href=url;link.download=filename;doc.body.append(link);
  try{link.click();}finally{link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);}
}

export function toolEvidenceMarkup(tools,download='') {
  if (!Array.isArray(tools)||!tools.length) return '';
  const rows=tools.slice(0,8).map(tool=>'<details class="ev-tool"><summary>'+escapeEvidence(tool?.name||'工具调用')+'</summary>'+
    evidenceMarkup(tool?.arguments||{}, {download})+'</details>');
  if (tools.length>rows.length) rows.push('<span class="ev-muted">已列出 8 / '+tools.length+' 个工具请求</span>');
  return '<div class="ev-tools">'+rows.join('')+'</div>';
}

// Use a fixed DOM budget. Keep the page and user-opened rows across live refreshes.
export function updateEvidencePages(host, items, {context='', keyFor=(_,i)=>String(i), rowMarkup, empty='暂无记录', newestFirst=false}={}) {
  let state=host._evidencePages;
  if (!state || !host.querySelector('.ev-page-items')) {
    state=host._evidencePages={page:0};
    host.innerHTML='<div class="ev-page-items"></div><div class="ev-pager"><span></span><button type="button" data-ev-step="-1">上一页</button><button type="button" data-ev-step="1">下一页</button></div>';
    for (const button of host.querySelectorAll('[data-ev-step]')) button.addEventListener('click',()=>{
      state.page+=Number(button.dataset.evStep);state.draw();
    });
  }
  const list=host.querySelector('.ev-page-items'),pager=host.querySelector('.ev-pager');
  if (state.context!==context) { state.context=context;state.page=0;list.replaceChildren(); }
  state.draw=()=>{
    const length=items.length,maxPage=Math.max(1,Math.ceil(length/pageSize));
    state.page=Math.min(Math.max(state.page,0),maxPage-1);
    const start=state.page*pageSize, visible=[];
    for (let i=start;i<Math.min(start+pageSize,length);i++) {
      const index=newestFirst?length-1-i:i;
      visible.push([String(keyFor(items[index],index)),rowMarkup(items[index],index)]);
    }
    const prior=new Map([...list.children].map(node=>[node.dataset.evKey,node]));
    if (!visible.length) visible.push(['empty','<p class="ev-muted">'+escapeEvidence(empty)+'</p>']);
    visible.forEach(([key,body],index)=>{
      const row=prior.get(key)||host.ownerDocument.createElement('div');prior.delete(key);
      if (row._evidenceHTML!==body) {
        const open=[...row.querySelectorAll('details')].map(node=>node.open||node.hasAttribute('open'));
        row.className='ev-page-item';row.dataset.evKey=key;row.innerHTML=body;row._evidenceHTML=body;
        row.querySelectorAll('details').forEach((el,i)=>{if(open[i])el.setAttribute('open','');});
      }
      if (list.children[index]!==row) list.insertBefore(row,list.children[index]||null);
    });
    for (const stale of prior.values()) stale.remove();
    pager.hidden=maxPage<2;
    const info=pager.querySelector('span'),title=(start+1)+'–'+Math.min(start+pageSize,length)+' / '+length;
    if(info.textContent!==title)info.textContent=title;
    pager.querySelector('[data-ev-step="-1"]').disabled=state.page===0;
    pager.querySelector('[data-ev-step="1"]').disabled=state.page===maxPage-1;
  };
  state.draw();
}

export function renderEventJournal(host,events,runId) {
  const fold=host.closest('details');
  host._journal={events:Array.isArray(events)?events:[],runId};
  if (!host._drawJournal) {
    host._drawJournal=()=>{
      if (fold&&!fold.open&&!fold.hasAttribute('open')) return;
      const {events,runId}=host._journal, download='/api/runs/'+encodeURIComponent(runId)+'/download';
      updateEvidencePages(host,events,{context:runId,newestFirst:true,empty:'本次实验尚无公开事件。',
        keyFor:(event,i)=>[event?.event,event?.timestamp??event?.time??i,event?.data?.round??''].join('/'),
        rowMarkup:event=>{
          const name=event?.event||event?.type||'事件', rawTime=event?.timestamp, time=rawTime?new Date(rawTime):null;
          const clock=time&&Number.isFinite(time.getTime())?time.toLocaleTimeString('zh-CN',{hour12:false}):'';
          const round=event?.data?.round??event?.round, body=event?.data?publicJournalEvent(event).data:event;
          const title=Object.hasOwn(eventNames,name)?eventNames[name]:String(name).replaceAll('_',' ');
          return '<details class="ev-event"><summary><strong>'+escapeEvidence(title)+'</strong><small>'+
            escapeEvidence([Number.isInteger(round)?'第 '+round+' 轮':'',clock].filter(Boolean).join(' · '))+'</small></summary>'+
            evidenceMarkup(body,{download})+'</details>';
        }});
    };
    fold?.addEventListener('toggle',host._drawJournal);
  }
  host._drawJournal();
}
