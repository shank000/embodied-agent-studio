import {createLabEvidenceView} from './lab_evidence.js';
import {evidenceMarkup,evidenceMessage} from './evidence_values.js';
import './lab_evidence.css';
import {createLoadingStatus} from './loading_status.js';
import {workspaceFetch} from './connection_state.js';
import {isEvaluationJob,labJobName,renderLabJobCard} from './job_card.js';
import {createLabJobDialog} from './lab_job_dialog.js';
import {createLabJobMethods} from './lab_job_methods.js';
import {createJobFavoriteButton,createJobFavorites,createLabEvaluationQueue,createLabRecordTools,filterLabRecords,labRecordStatusGroup,paintLabRecordGroups,queuedEvaluations,reconcileRecordQueue} from './lab_record_organizer.js';
import './lab_job_cards.css';
import {attachLabPriceContext,callCostSummary,publishLabCosts,renderLabCostMetric,renderSavedLabCostMetric} from './lab_costs.js';
import {labResponseTimes,publishLabJob} from './lab_job_state.js';
import {summarizeTaskTokens} from './lab_task_tokens.js';
import {installLiveEvalEvidence} from './lab_live_evidence.js';
import './lab.css';
import './lab_public_updates.css';
import {createLabMethodEditor,labMethodOverview,labCredentialEditor,createLabOfficialAdapters} from './lab_method_editor.js';
import './lab_method_editor.css';
import './method_limits.css';
import {createHarnessRecommendation,createPlanLibrary} from './lab_plans.js';
import {createPlanMethodDialog} from './lab_plan_methods.js';
import './lab_plans.css';
import {createEvaluationSetup,parseSeedList} from './lab_evaluation_setup.js';
import {openRepeatRetest} from './lab_repeats.js';
import {uniLiberoHarness} from './agent_harness.js';
import {attemptRepeatLabel} from './lab_repeat_labels.js';
import './lab_evaluation_setup.css';
import {resumeSummary,evaluationExecutions} from './lab_resume.js';
import {LIBERO_AGENT,labProtocolLabel,liberoAgentMethod,liberoAgentProfile,liberoAgentProfileLabel} from './lab_libero_agent.js';

// Usage charts retain accounting/timing scalars only. Public outputs, images,
// raw responses and environment snapshots belong to the paginated inspector.
// Keeping those payloads for every subtask also made each paint stringify them.
export function compactLabChartPage(data={}){
 const pick=(value,keys)=>Object.fromEntries(keys.filter(key=>value?.[key]!==undefined).map(key=>[key,value[key]]));
 const call=value=>{
  const row=pick(value,['call_id','run_id','round','provider','harness','model','requested_model','status','started_at','ended_at','usage_scope','usage_source','billing_scope','protocol','upstream_protocol','upstream_endpoint','service_tier','input_tokens','output_tokens','total_tokens','model_usage_models','cli_model_usage']);
  if(value?.usage){
   row.usage=pick(value.usage,['input_tokens','prompt_tokens','output_tokens','completion_tokens','total_tokens']);
   for(const key of ['input_tokens_details','prompt_tokens_details']){
    const detail=value.usage[key];if(!detail)continue;
    row.usage[key]=pick(detail,['cached_tokens','cache_write_tokens','cache_creation_input_tokens']);
    if(detail.cache_creation)row.usage[key].cache_creation=pick(detail.cache_creation,['ephemeral_5m_input_tokens','ephemeral_1h_input_tokens']);
    if(detail.cache_write_tokens_details)row.usage[key].cache_write_tokens_details=pick(detail.cache_write_tokens_details,['ttl_5m_tokens','ttl_1h_tokens']);
   }
  }
  if(value?.pricing)row.pricing=pick(value.pricing,['provider','model','region','status','basis','billing_kind','reference_kind','source_url','updated_at','currency','price_origin','source_protocol','configured_price_source','input_per_million','output_per_million','cached_input_per_million']);
  if(value?.routing)row.routing=pick(value.routing,['resolved_model']);
  if(value?.probability_router)row.probability_router=pick(value.probability_router,['target_id']);
  if(value?.cost)row.cost=pick(value.cost,['status','evidence_type','excluded_from_total','has_reference','known_amount_available','known_amount_usd','amount_usd','known_reference_amount_available','known_reference_amount_usd','reference_amount_usd','amount_min_usd','amount_max_usd','reference_amount_min_usd','reference_amount_max_usd','source_amount_cny','source_known_amount_cny','source_reference_amount_cny','source_known_reference_amount_cny','source_amount_min_cny','source_amount_max_cny','source_reference_amount_min_cny','source_reference_amount_max_cny']);
  return row;
 };
 return {run_id:data.run_id,active:data.active,total:data.total,
  rounds:(Array.isArray(data.rounds)?data.rounds:[]).map(row=>({...pick(row,['round','status','started_at','ended_at']),calls:(Array.isArray(row.calls)?row.calls:[]).map(call)})),
  preparation_calls:(Array.isArray(data.preparation_calls)?data.preparation_calls:[]).map(call),
  session_calls:(Array.isArray(data.session_calls)?data.session_calls:[]).map(call)};
}

const terminalAttemptStatuses=new Set(['completed','failed','timed_out','blocked','cancelled','interrupted']);
const liveAttemptStatuses=new Set(['loading','waiting_resource','running','cancelling']);
const jobLiveStatuses=new Set(['queued','loading','waiting_resource','running','submitting','unconfirmed','cancelling']);
export const WALL_TIME_LIMIT_ERROR='单任务墙钟预算已耗尽。';
export function labErrorMessage(data,status){
 const detail=data?.detail??data?.error??data?.message;
 if(typeof detail==='string'&&detail.trim())return detail.trim();
 if(Array.isArray(detail)){
  const messages=detail.map(item=>{
   if(typeof item==='string')return item;
   if(!item||typeof item!=='object')return '';
   const field=Array.isArray(item.loc)?item.loc.filter(part=>part!=='body').map(String).join('.'):'';
   const text=item.msg||item.message||item.detail||'';
   return text?`${field?field+'：':''}${text}`:'';
  }).filter(Boolean);
  if(messages.length)return messages.join('；');
 }
 if(detail&&typeof detail==='object'){
  const message=detail.message||detail.msg||detail.detail;
  if(typeof message==='string'&&message.trim())return message.trim();
 }
 if(status===400||status===422)return '提交内容未通过校验；请展开具体字段后重试。';
 if(status===401)return '登录已失效，请重新进入工作区。';
 if(status===403)return '当前工作区没有执行此操作的权限。';
 if(status===409)return '当前状态已变化，请刷新后重试。';
 if(status===413)return '提交内容过大，请减少内容后重试。';
 if(status===429)return '请求较多，请稍后重试。';
 if(status>=500)return '服务暂时不可用，请稍后刷新状态。';
 return `请求未完成（HTTP ${status}）。`;
}
export const isWallTimeLimit = item => item?.status==='timed_out' || item?.limit_reached==='max_wall_time'
  || (item?.status==='failed' && String(item?.error||'').trim()===WALL_TIME_LIMIT_ERROR);
export const isRetestFailure = item => item?.status==='failed' && !isWallTimeLimit(item);
export const attemptDisplayStatus = item => isWallTimeLimit(item)&&item?.status==='failed'?'timed_out':item?.status||'not_run';
export const labStatus = value => ({invalid:'记录损坏',queued:'排队',loading:'加载环境',waiting_resource:'等待仿真资源',running:'运行中',cancelling:'停止中',completed:'已结束',failed:'失败',timed_out:'达到时限',cancelled:'已停止',canceled:'已停止',paused:'已暂停',stopped:'已停止',interrupted:'运行中断',not_run:'未运行',blocked:'运行条件不足',unconfirmed:'结果未确认',submitting:'提交中'}[value] || value || '未记录');
export const labJobLabel = row => {
  const aggregate=row.aggregate,statuses=aggregate?.statuses,done=statuses?Object.entries(statuses).reduce((sum,[status,count])=>sum+(terminalAttemptStatuses.has(status)?count:0),0):null;
  const progress=aggregate?.planned&&done!=null?` / 已处理 ${done} / ${aggregate.planned}`:'';
  const created=new Date(row.created_at),when=Number.isNaN(created.getTime())?'时间未记录':created.toLocaleString('zh-CN',{hour12:false,month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});
  return `${labJobName(row)} / ${labStatus(row.status)}${progress} / ${isEvaluationJob(row)?'任务评测':'训练记录'} / ${when}`;
};
const methodModelLabel = method => method?.router?.length ? method.router.map(target=>`${target.model} ${target.weight}`).join(' / ') : method?.model||'未记录';
export function evaluationProgress(row){
  const attempts=Array.isArray(row?.attempts)?row.attempts:[],counts={done:0,active:0,pending:0,failed:0,timed_out:0,blocked:0,cancelled:0,interrupted:0,unknown:0};
  let active=null,pending=null;
  for(const item of attempts){const status=attemptDisplayStatus(item);if(terminalAttemptStatuses.has(status)){counts.done++;if(status in counts)counts[status]++;}else if(liveAttemptStatuses.has(status)){counts.active++;active??=item;}else if(status==='not_run'){counts.pending++;pending??=item;}else counts.unknown++;}
  const current=active||pending,index=current?attempts.indexOf(current)+1:0,total=attempts.length;
  return {total,done:counts.done,percent:total?counts.done/total*100:0,current,currentIndex:index,
    running:['queued','loading','running','cancelling'].includes(row?.status),counts,
    errors:attempts.filter(item=>item.error&&item.status!=='completed'&&!isWallTimeLimit(item))};
}
const benchmarkNames={robodojo:'RoboDojo',libero:'LIBERO',libero_pro:'LIBERO-Pro',omnigibson:'BEHAVIOR / OmniGibson',robocasa365:'RoboCasa365',maniskill:'ManiSkill',mujoco:'MuJoCo',mujoco4:'MuJoCo 4',genesis:'Genesis',isaac:'Isaac Lab',isaacsim:'Isaac Sim',alfworld:'ALFWorld',alfworld_thor:'ALFWorld 视觉',ai2thor:'AI2-THOR'};
export function benchmarkIdentity(row){
 const id=String(row?.spec?.backend||row?.backend?.engine_id||row?.backend||'').toLowerCase();
 const research=row?.spec?.protocol===LIBERO_AGENT||row?.suite===LIBERO_AGENT;
 return {id:id||'unknown',label:benchmarkNames[id]||id||'基准未记录',
  ...(research?{research}:{}),
  official:!research&&(row?.suite==='official-protocol'||row?.official_benchmark===true),
  equivalent:!research&&row?.benchmark_equivalent===true};
}
export function benchmarkSeries(row){
 if(row?.kind&&row.kind!=='evaluation')return [];
 const number=value=>typeof value==='number'&&Number.isFinite(value)?value:null;
 const methods=row?.methods&&typeof row.methods==='object'?row.methods:{};
 const methodName=id=>methods?.[id]?.recipe?.name||methods?.[id]?.name||id||'历史方法';
 const attempts=Array.isArray(row?.attempts)?row.attempts:[],attemptCounts=new Map();
 for(const item of attempts){
  const key=item?.method_id||'all',counts=attemptCounts.get(key)||{failed:0,blocked:0,timedOut:0};
  const status=attemptDisplayStatus(item);
  if(status==='failed')counts.failed++;
  if(status==='blocked')counts.blocked++;
  if(status==='timed_out')counts.timedOut++;
  attemptCounts.set(key,counts);
 }
 const tasks=Array.isArray(row?.tasks)?row.tasks.filter(item=>item&&item.method_id):[];
 if(tasks.length){
  const grouped=new Map();
  for(const task of tasks){
   const id=task.method_id,series=grouped.get(id)||{id,name:methodName(id),valid:0,successes:0,planned:0,executed:0,
    failed:attemptCounts.get(id)?.failed||0,blocked:attemptCounts.get(id)?.blocked||0,timedOut:attemptCounts.get(id)?.timedOut||0};
   series.valid+=number(task.valid_evaluations)||0;series.successes+=number(task.successes)||0;
   series.planned+=number(task.planned)||0;series.executed+=number(task.executed)||0;grouped.set(id,series);
  }
  return [...grouped.values()].map(item=>({...item,rate:item.valid?item.successes/item.valid:null,
   coverage:item.planned?item.executed/item.planned:null}))
   .sort((a,b)=>(b.rate??-1)-(a.rate??-1));
 }
 const aggregate=row?.aggregate;
 if(!aggregate)return [];
 const counts=attemptCounts.get('all')||{failed:0,blocked:0,timedOut:0};
 const valid=number(aggregate.valid_evaluations),successes=number(aggregate.successes),planned=number(aggregate.planned),executed=number(aggregate.executed);
 return [{id:'all',name:Object.keys(methods).length===1?methodName(Object.keys(methods)[0]):'作业汇总',
  valid:valid??0,successes:successes??0,planned:planned??0,executed:executed??0,rate:valid?successes/valid:null,
  coverage:planned&&executed!=null?executed/planned:number(aggregate.coverage_rate),...counts}];
}
export const percentage = value => typeof value==='number' && Number.isFinite(value) ? `${(value*100).toFixed(1)}%` : '未记录';
export const parseSeeds = parseSeedList;
export function datasetPayload(text){const value=JSON.parse(text);if(value.schema_version!=='tieract-selector-data-v1'||!Array.isArray(value.samples)||!value.samples.length)throw Error('请选择含有效样本的 tieract-selector-data-v1 JSON。');return value;}

const markup=`<header class="lab-heading"><div class="lab-tabs" role="tablist" aria-label="实验室"><button type="button" role="tab" aria-selected="true" data-lab-tab="bench">任务评测</button><button type="button" role="tab" aria-selected="false" data-lab-tab="training">训练工作台</button><button type="button" role="tab" aria-selected="false" data-lab-tab="train">选择策略训练</button><button type="button" role="tab" aria-selected="false" data-lab-tab="remote">训练服务</button><button type="button" role="tab" aria-selected="false" data-lab-tab="history">本工作区实测</button><button type="button" role="tab" aria-selected="false" data-lab-tab="references">公开参考</button></div><div class="lab-actions"><button id="lab-guide" type="button" class="secondary">操作指南</button><button id="lab-refresh" type="button" class="secondary">刷新</button></div></header>
<div class="lab-feedback">
 <p id="lab-request-loading" class="request-loading" hidden></p>
 <div class="lab-feedback-message"><p id="lab-message" role="status" hidden></p><button type="button" aria-label="关闭提示">×</button></div>
</div>
<section data-lab-pane="training" class="lab-pane" hidden></section>
<section data-lab-pane="train" class="lab-pane" hidden><div class="lab-columns"><div><h3>数据集</h3><form id="lab-import-runs"><label>子实验编号<textarea name="runs" rows="2" placeholder="每行一个 run_id" required></textarea></label><button>导入实验记录</button></form><label>导入数据契约 JSON<input id="lab-file" type="file" accept="application/json,.json"></label><a href="/api/lab/schema" target="_blank" rel="noopener">数据格式说明</a><form id="lab-train"><label>数据集<select name="dataset_id" required><option value="" disabled>尚未读取数据集</option></select></label><label>训练对象<select name="selection_kind"><option value="router_target">Router 目标选择</option><option value="capability">能力选择</option><option value="tool">工具选择</option></select></label><label>关联方法版本<select name="method_id"><option value="">不关联</option></select></label><label>训练任务<select name="task_keys" multiple size="4"></select></label><div class="lab-fields"><label>随机种子<input name="seed" type="number" value="42" min="0" max="4294967295" required></label><label>留出比例<input name="holdout_fraction" type="number" value="0.25" step="0.05" min="0.05" max="0.95" required></label><label>奖励权重<input name="reward_weight" type="number" value="1" min="0" max="1000" step="any" required></label><label>费用权重 / USD<input name="cost_weight" type="number" value="0" min="0" max="1000" step="any" required></label><label>耗时权重 / 秒<input name="time_weight" type="number" value="0" min="0" max="1000" step="any" required></label></div><button type="submit">训练选择策略</button></form></div><div><h3>策略版本</h3><label>训练产物<select id="lab-policy"><option value="" disabled>尚未读取策略版本</option></select></label><div id="lab-policy-info"></div><form id="lab-predict"><div class="lab-fields"><label>环境<input name="backend" required placeholder="mujoco"></label><label>机器人<input name="robot" required placeholder="panda"></label><label>任务 ID<input name="task_id" required placeholder="lift_red"></label></div><label>候选动作 ID<textarea name="actions" rows="2" placeholder="每行一个目标 ID" required></textarea></label><label>采用权重的测评方法<select id="lab-policy-method"><option value="">选择启用了路由的方法</option></select></label><div class="lab-actions"><button type="submit">预测选择</button><button id="lab-router-current" class="secondary" type="button">读取方法目标</button><button id="lab-adopt" class="secondary" type="button" disabled>另存为测评方法</button></div></form><output id="lab-prediction"></output><p id="lab-adoption-note" hidden>所选目标将获得全部权重，保存后可在新计划中使用。</p></div></div></section>
<section data-lab-pane="bench" class="lab-pane"><details id="lab-capture-panel" class="lab-capture-panel"><summary>新建测评方法</summary><form id="lab-capture" class="lab-capture"><label>方法名称<input name="name" maxlength="120" required placeholder="为这组测评配置命名"></label><div id="lab-capture-editor"></div><label>关联训练产物（可选）<select name="training_origin"><option value="">无</option></select></label><button type="submit">保存测评方法</button></form></details><form id="lab-bench"><fieldset class="lab-methods"><legend>方法版本</legend><div id="lab-method-list"><p>尚未读取方法版本</p></div></fieldset><div class="lab-fields lab-environment-fields"><label>仿真环境<select name="backend"><option value="mujoco">MuJoCo</option><option value="mujoco4">MuJoCo 4</option><option value="genesis">Genesis</option><option value="maniskill">ManiSkill</option><optgroup label="LIBERO"><option value="libero">LIBERO</option><option value="libero_pro">LIBERO-Pro</option></optgroup><option value="alfworld">ALFWorld 文字</option><option value="alfworld_thor">ALFWorld 视觉</option><option value="ai2thor">AI2-THOR</option><option value="isaac">Isaac Lab / Newton</option><option value="isaacsim">Isaac Sim</option><option value="robocasa365">RoboCasa365</option><option value="robodojo">RoboDojo</option><option value="omnigibson">BEHAVIOR / OmniGibson</option></select></label><label>机器人<select name="robot" required><option value="" disabled>尚未读取机器人目录</option></select></label><label>评测协议<select name="protocol"><option value="platform-catalog">平台目录评测</option><option value="official-protocol">官方协议评测</option><option value="libero-agent" hidden disabled>LIBERO-Agent 研究协议</option></select></label><label><span id="lab-seed-label">种子</span><input name="seeds" value="42" required></label></div><p id="lab-protocol-note" hidden></p><details class="lab-budget"><summary>执行预算与录制</summary><div class="lab-fields"><label>控制轮次 / 工具交互上限<input name="max_steps" type="number" value="30" min="1" step="1" required></label><label>仿真预算 / 秒<input name="max_sim_time_s" type="number" value="60" min="1" max="7200" required></label><label>执行墙钟预算 / 秒<input name="max_wall_time_s" type="number" value="3600" min="1" max="7200" required></label><label class="lab-check"><input name="record_video" type="checkbox" checked>记录视频</label></div></details><p id="lab-catalog-scope"></p><label>套件<select id="lab-suite"><option value="">全部套件</option></select></label><details id="lab-adapter-panel" class="lab-config-section" hidden><summary>官方策略适配器</summary><div id="lab-official-adapter-fields" class="lab-config-grid"></div></details><div class="lab-actions"><button id="lab-all" type="button" class="secondary">全选当前套件</button><button id="lab-none" type="button" class="secondary">清空选择</button><span id="lab-coverage"></span></div><div id="lab-task-list" class="lab-task-list"></div><div class="lab-actions lab-plan-actions"><button id="lab-generate-plan" class="secondary">生成并保存计划</button><button id="lab-evaluate" type="button" aria-disabled="true">开始独立评测</button><button id="lab-official" type="button" class="secondary">官方基准通道</button></div><p id="lab-plan-note">配置任务后生成计划，已保存的计划可重复选择。</p></form></section>
<section data-lab-pane="remote" class="lab-pane" hidden><div class="lab-columns"><form id="lab-remote-config"><h3>自定义服务</h3><label>HTTPS 地址<input name="endpoint" type="url" required></label><label>API Key<input name="api_key" type="password" autocomplete="off"></label><div class="lab-actions"><button>连接并检查</button><a href="/api/lab/vla/protocol" target="_blank" rel="noopener">服务协议</a></div></form><form id="lab-remote-submit"><h3>远程训练</h3><label>关联方法版本<select name="method_id"><option value="">不关联</option></select></label><label>任务引用<textarea name="task_keys" rows="2" placeholder="每行一个场景/任务 ID（可选）"></textarea></label><label>训练对象<select name="training_type"><option value="vla">VLA</option><option value="wam">WAM</option><option value="llm">LLM</option><option value="router">Router</option></select></label><label>服务端数据集引用<input name="dataset_ref" required></label><label>基础模型<input name="base_model" required></label><div class="lab-fields"><label>Epochs<input name="epochs" type="number" min="1" max="10000" value="1" required></label><label>随机种子<input name="seed" type="number" min="0" max="4294967295" value="42" required></label></div><label>服务声明参数 JSON<textarea name="parameters" rows="3" placeholder="{}"></textarea></label><details><summary>服务能力与参数</summary><div id="lab-remote-capabilities">尚未检查服务</div></details><button disabled id="lab-remote-start">提交训练</button></form></div></section>
<section data-lab-pane="history" class="lab-pane" hidden><div class="lab-columns lab-history"><div class="lab-history-side"><div id="lab-live-panel" class="lab-live-panel" hidden><div class="lab-live-head"><span class="lab-live-dot"></span><strong>评测实时视图</strong><span id="lab-live-caption"></span></div><div class="lab-live-stage"><img id="lab-live-image" alt="当前评测任务实时视图"><span id="lab-live-placeholder">等待评测画面…</span></div></div><div class="lab-history-heading"><h3 id="lab-history-title">测评任务</h3><div class="lab-history-kind" role="group" aria-label="记录类型"><button type="button" data-record-kind="evaluation" aria-pressed="true">测评</button><button type="button" data-record-kind="training" aria-pressed="false">训练</button></div></div><div id="lab-jobs"><p>尚未读取测评任务</p></div></div><div><div class="lab-actions"><div class="lab-job-identity"><h3 id="lab-job-title">选择测评任务</h3><span id="lab-job-state" class="lab-status-badge" hidden></span></div><button id="lab-resume" type="button" hidden>继续测评</button><button id="lab-stop" type="button" class="lab-stop" hidden>停止作业</button><button id="lab-retest-failed" type="button" class="secondary" title="仅重测失败的子任务，不含达到时限、运行条件不足或已停止项" hidden>仅重测报错任务</button><button id="lab-retest-all" type="button" class="secondary" hidden>全部任务重测</button><button id="lab-remote-query" type="button" class="secondary" hidden>查询远程状态</button><a id="lab-csv" hidden>导出 CSV</a></div><p id="lab-resume-note" class="lab-resume-note" hidden></p><div id="lab-job-summary"></div><section id="lab-benchmark-chart" class="lab-benchmark-chart" aria-label="基准实测结果图" hidden></section><div id="lab-results"></div><details class="lab-evidence-export" hidden><summary>导出运行证据</summary><a id="lab-export-evidence" class="text-button" download hidden>下载完整测评记录</a></details></div></div></section><section data-lab-pane="references" class="lab-pane" hidden><h3>官方公开快照</h3><div id="lab-reference-list"></div></section>`;

export function labRequestError(error,path,isWrite=false,timeoutMs=15000){
 const timeout=error?.name==='TimeoutError'||/signal timed out|request timed out/i.test(error?.message||'');
 if(!timeout)return error;
 path=path.split('?')[0];
 if(isWrite&&/\/records\/plans\/[^/]+\/configuration$/.test(path)){
  const result=Error('保存计划配置超时。请载入最新配置，确认是否已保存。',{cause:error});result.name='LabRequestError';return result;
 }
 const label=/\/jobs\/delete$/.test(path)?'删除作业':/records\/jobs\//.test(path)?'作业详情':/records\/jobs$/.test(path)?'作业列表':/records\/datasets/.test(path)?'数据集':/records\/policies/.test(path)?'策略版本':/\/methods/.test(path)?'方法版本':/\/catalog/.test(path)?'任务目录':/\/references/.test(path)?'公开参考':'训练与测评';
 const limit=error?.name==='TimeoutError'?`（${timeoutMs/1000} 秒）`:'';
 const message=isWrite?`${label}提交请求超时${limit}；结果尚未确认，请先刷新作业状态，勿重复提交。`:`${label}读取超时${limit}；连接暂未返回结果，不代表作业失败。请刷新重试。`;
 const result=new Error(message,{cause:error});result.name='LabRequestError';if(error?.status!==undefined)result.status=error.status;return result;
}

// Enlarge the existing frame node: one observation stream and no extra capture.
function createLabLiveZoom(panel,image,caption){
 const doc=panel.ownerDocument,stage=image.parentElement;
 const button=doc.createElement('button');button.type='button';button.id='lab-live-expand';button.className='lab-live-expand';
 button.setAttribute('aria-label','放大实时视图');button.setAttribute('aria-haspopup','dialog');button.setAttribute('aria-controls','lab-live-dialog');button.disabled=true;
 button.innerHTML='<svg viewBox="0 0 20 20" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M7 3H3v4m10-4h4v4M3 13v4h4m10-4v4h-4"/></svg><span>放大</span>';
 panel.querySelector('.lab-live-head').append(button);
 const dialog=doc.createElement('dialog');dialog.id='lab-live-dialog';dialog.setAttribute('aria-labelledby','lab-live-dialog-title');
 dialog.innerHTML='<header class="lab-live-dialog-head"><div><h2 id="lab-live-dialog-title"><span class="lab-live-dot" aria-hidden="true"></span>评测实时视图</h2><p class="lab-live-dialog-caption"></p></div><button type="button" class="lab-live-close" aria-label="关闭放大视图" autofocus><svg viewBox="0 0 20 20" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="m5 5 10 10M15 5 5 15"/></svg></button></header><footer class="lab-live-dialog-foot"><span>画面随评测自动更新</span><span>按 Esc 返回</span></footer>';
 doc.body.append(dialog);
 const detail=dialog.querySelector('.lab-live-dialog-caption'),foot=dialog.querySelector('footer');
 let spacer=null,opener=null,restoreFocus=true;
 const available=()=>!panel.hidden&&image.complete&&image.naturalWidth>0;
 function target(enabled){
  if(enabled){stage.setAttribute('role','button');stage.setAttribute('aria-haspopup','dialog');stage.setAttribute('aria-label','放大实时视图');stage.tabIndex=available()?0:-1;stage.setAttribute('aria-disabled',String(!available()));}
  else{for(const name of ['role','aria-haspopup','aria-label','aria-disabled','tabindex'])stage.removeAttribute(name);}
 }
 function sync(){
  button.disabled=!available();
  button.title=available()?'放大查看实时画面':'等待评测画面';
  if(detail.textContent!==caption.textContent)detail.textContent=caption.textContent;
  if(!dialog.open)target(true);
 }
 function restore(){
  if(!spacer)return;
  spacer.replaceWith(stage);spacer=null;sync();
  if(restoreFocus&&opener?.isConnected&&!panel.hidden)opener.focus({preventScroll:true});
  opener=null;
 }
 function close(focus=true){restoreFocus=focus;if(dialog.open)dialog.close();restore();}
 function open(event){
  if(dialog.open||!available())return;
  opener=event.currentTarget;restoreFocus=true;sync();
  spacer=doc.createElement('div');spacer.className='lab-live-stage';spacer.setAttribute('aria-hidden','true');
  stage.before(spacer);dialog.insertBefore(stage,foot);target(false);
  dialog.showModal();
 }
 button.addEventListener('click',open);stage.addEventListener('click',open);
 stage.addEventListener('keydown',event=>{if(!dialog.open&&['Enter',' '].includes(event.key)){event.preventDefault();open(event);}});
 dialog.querySelector('.lab-live-close').addEventListener('click',()=>close());
 dialog.addEventListener('cancel',event=>{event.preventDefault();close();});
 dialog.addEventListener('close',()=>{if(!dialog.open)restore();});
 dialog.addEventListener('click',event=>{
  if(event.target!==dialog)return;
  const rect=dialog.getBoundingClientRect();
  if(event.clientX<rect.left||event.clientX>rect.right||event.clientY<rect.top||event.clientY>rect.bottom)close();
 });
 // The image fits the viewport; wheel/touch gestures must not move the page behind it.
 dialog.addEventListener('wheel',event=>event.preventDefault(),{passive:false});
 dialog.addEventListener('touchmove',event=>event.preventDefault(),{passive:false});
 sync();return {sync,close};
}

export function initLab({toast=()=>{},getState=()=>null}={}){
 const host=document.querySelector('#lab-view');if(!host)return;
 host.innerHTML=markup;const $=s=>host.querySelector(s);$('#lab-bench [name=max_wall_time_s]').value='3600';let busy=false,activeAction=null,pendingRead=null,catalogVersion=0,plan=null,planRunnable=true,selectedJob=null,jobViewVersion=0,policy=null,router=null,timer=null,remoteConnected=false,methodState=null,planGeneration=0,currentCatalog=null,remoteCapabilities=null,loadedJobs=[],selectedJobs=new Set(),methodDeleteArmed=false,methodDeleteTimer=null;
 let callChartContext=null,callChartData=null,callChartJob=null,callChartError=null,callChartLoading=false,callChartRequest=0,callChartAbort=null,callChartCache=new Map(),callChartUsageMode='time',callChartUsageMetric=null,callChartPaintKey='';
 let costMetricValue=null,costMetricNote=null;
 let jobProgressKey='',jobSummaryKey='',benchmarkChartKey='',labLiveFrameRef='';
 const navigate=path=>document.dispatchEvent(new CustomEvent('tieract:navigate',{detail:{path}}));
 const formObject=form=>Object.fromEntries(new FormData(form));
 let messageTimer=null,jobGroup='evaluation',historyUnreadable=false;
 let jobListRequest=null,historyLoaded=false,queueSnapshotKey=null,retestOriginRefresh=null;
 const jobDetailRequests=new Map();
 const jobTransitionVersions=new Map(),pendingStops=new Set(),jobRecordRevisions=new WeakMap();
 let jobRecordRevision=0;
 const deletedJobIds=new Set();
 const jobFavorites=createJobFavorites(()=>window.localStorage);
 const message=(text,error=false)=>{
  if(messageTimer!==null){clearTimeout(messageTimer);messageTimer=null;}
  const node=$('#lab-message');node.textContent=text;node.hidden=!text;node.dataset.error=String(error);
  if(text&&!error)messageTimer=setTimeout(()=>message(''),5200);
 };
 $('.lab-feedback-message button').addEventListener('click',()=>message(''));
 async function requestJson(path,body,method='POST',signal){
  const timeout=path.startsWith('/api/lab/methods/check/')?45000:
   body===undefined&&/^\/api\/lab\/records\/datasets(?:\/|\?|$)/.test(path)?25000:15000;
  try{
   const deadline=AbortSignal.timeout(timeout);
   const response=await workspaceFetch(path,{...(body===undefined?{}:{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}),signal:signal?AbortSignal.any([signal,deadline]):deadline});
   const receivedAt=performance.now();
   let data=null;try{data=await response.json();}catch(error){if(error?.name==='TimeoutError'||error?.name==='AbortError')throw error;}
   if(!response.ok){
    const routeMissing=response.status===404&&(!data?.detail||data.detail==='Not Found');
    const detail=routeMissing?'请求的训练与评测接口不存在。':labErrorMessage(data,response.status);
    const error=Error(detail);error.status=response.status;error.routeMissing=routeMissing;
    if(data?.detail?.preflight)error.preflight=data.detail.preflight;
    throw error;
   }
   if(data===null)throw Error('服务返回了无效响应。');
   if(data.kind==='evaluation'&&Array.isArray(data.attempts)){
    const serverTime=Date.parse(response.headers?.get?.('date'));
    labResponseTimes.set(data,{serverTime:Number.isFinite(serverTime)?serverTime:null,receivedAt});
   }
   return data;
  }catch(error){throw labRequestError(error,path,body!==undefined,timeout);}
 }

 const api=(path,body)=>requestJson('/api/lab/'+path,body);
 // Keep the live status outside the busy panes so its announcement is not deferred.
 const historyPane=$('[data-lab-pane=history]');
 const requestLoading=createLoadingStatus($('#lab-request-loading'),{region:[...host.querySelectorAll('[data-lab-pane]:not([data-lab-pane=history])')]});
 async function act(fn){
  if(busy)return;
  busy=true;activeAction=fn;message('');
  const label=fn===open?'正在读取测评计划、方法与任务目录…':fn===refreshTraining?'正在读取训练方法与策略…':fn===catalog?'正在读取机器人与任务目录…':fn===references?'正在读取公开参考…':'正在处理请求，等待服务返回…';
  const pending=requestLoading.begin(label);
  try{await fn();}catch(e){message(e.name==='TimeoutError'?'读取或提交请求超过 15 秒；请刷新核对状态，写操作不会自动重发。':e.name==='AbortError'?'本次请求已取消；服务端作业状态请以记录为准。':e.message,true);}
  finally{busy=false;activeAction=null;pending.finish();const next=pendingRead;pendingRead=null;if(next&&!host.hidden)void act(next);}
 }
 function read(fn){if(busy){if(fn!==activeAction)pendingRead=fn;return;}return act(fn);}
 function el(tag,text){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;}
 function selectOptions(select,rows){const prior=select.value;select.replaceChildren();if(!rows.length){const empty=el('option','暂无可选项');empty.value='';empty.disabled=true;select.append(empty);}for(const row of rows){const o=el('option',row.name||row.id);o.value=row.id;select.append(o);}if(rows.some(r=>r.id===prior))select.value=prior;}
 const planBuilder=el('details');planBuilder.className='lab-plan-builder';
 const builderSummary=el('summary','新建测评计划 · 配置方法、环境与任务');planBuilder.append(builderSummary);
 const benchForm=$('#lab-bench'),planRoot=el('section');planRoot.id='lab-plan-library';
 const taskList=$('#lab-task-list'),suiteField=$('#lab-suite'),taskDrafts=new Map();
 let priorResearchBudget=null;
 benchForm.before(planRoot,planBuilder);planBuilder.append(benchForm);
 const officialAdapters=createLabOfficialAdapters($('#lab-official-adapter-fields'),()=>invalidatePlan());
 let evaluationSetup=null;
 const editPlanMethod=createPlanMethodDialog(document,{
  getMethod:(id,pid)=>api('methods/'+encodeURIComponent(id)+'?plan_id='+encodeURIComponent(pid)),
  derive:(pid,id,body)=>api('methods/'+encodeURIComponent(id)+'/derive?plan_id='+encodeURIComponent(pid),body),
  createPlan:(spec,sourceId)=>api('plans?source_plan_id='+encodeURIComponent(sourceId),spec),
  check:(kind,body,pid)=>api('methods/check/'+kind+'?plan_id='+encodeURIComponent(pid),body),
  qwenRouterAvailable:method=>qwenRouterAvailable(method),
  routerStrategiesAvailable:method=>routerStrategiesAvailable(method),
  directTokenPriceAvailable:method=>directTokenPriceAvailable(method),
  selectPlan:value=>{planLibrary.add(value);navigate('lab/plan/'+encodeURIComponent(value.id));},
  onSaved:()=>methods({preserveSelection:true}).catch(e=>message(e.message,true)),
 });
  let preflightSupported=true;
  const planLibrary=createPlanLibrary({root:planRoot,editMethod:editPlanMethod,loadList:()=>api('records/plans'),
  loadPlan:id=>api('records/plans/'+encodeURIComponent(id)+'?include_configuration_revision=true'),
  loadPreflight:(id,signal)=>{
   if(!preflightSupported||getState()?.features?.lab_preflight===false){
    const error=Error('当前工作区暂不支持测评前检查。');error.status=404;error.unsupported=true;return Promise.reject(error);
   }
   return requestJson('/api/lab/records/plans/'+encodeURIComponent(id)+'/preflight',undefined,'GET',signal).catch(error=>{
    if(error?.routeMissing===true){preflightSupported=false;error.unsupported=true;}
    throw error;
   });
  },
  onPreflightChange:()=>syncEvaluate(),
  saveConfiguration:(id,values)=>requestJson('/api/lab/records/plans/'+encodeURIComponent(id)+'/configuration',values,'PATCH'),
  loadTaskCatalog:row=>api('catalog?'+new URLSearchParams({backend:row.spec.backend,protocol:row.spec.protocol||row.suite||'platform-catalog'})),
  saveTasks:(id,values)=>requestJson('/api/lab/records/plans/'+encodeURIComponent(id)+'/tasks',values,'PATCH'),
  manageCredentials:async(mid,pid)=>{
   const path='methods/'+encodeURIComponent(mid),context='?plan_id='+encodeURIComponent(pid);
   const m=await api(path+context);
   const form=labCredentialEditor(m,async values=>{
    const updated=await api(path+'/credentials'+context,values);
    planLibrary.refreshPreflight(pid);
    return updated;
   });
   if(form.hidden){
    const agent=m.recipe?.agent;
    const slots=[agent,...(agent?.router?.targets||[])];
    if(!slots.some(slot=>slot?.catalog_ref?.managed))return el('p','此方法无需单独绑定服务密钥。');
    const message=el('p','此方法使用模型 API 目录的凭据。');
    const link=el('a','管理连接 ↗');link.href='#/model-api/models';link.target='_blank';link.rel='noopener';
    message.append(' ',link);return message;
   }
   form.open=true;return form;
  },
  renamePlan:(id,name,expected_name)=>api('plans/'+encodeURIComponent(id)+'/rename',{name,expected_name}),
  deletePlans:plan_ids=>api('plans/delete',{plan_ids}),
  startButton:$('#lab-evaluate'),onSelect:value=>{plan=value;planRunnable=!!value?.attempts?.some(item=>item.supported!==false);syncEvaluate();},
  onCreate:({empty=false}={})=>{if(!empty){invalidatePlan();navigate('lab/new/methods');}},onOpen:value=>navigate('lab/plan/'+encodeURIComponent(value.id))});
 const methodDetail=el('div');methodDetail.id='lab-method-detail';methodDetail.className='lab-method-detail';methodDetail.setAttribute('aria-live','polite');methodDetail.hidden=true;$('#lab-method-list').parentElement.append(methodDetail);
 methodDetail.addEventListener('keydown',event=>{if(event.key==='Enter'&&event.target.tagName!=='TEXTAREA'){event.preventDefault();event.stopPropagation();}});
 const methodToolbar=el('div');methodToolbar.className='lab-method-toolbar';const methodSelectAll=el('button','全选');methodSelectAll.id='lab-methods-all';methodSelectAll.type='button';methodSelectAll.className='secondary';methodSelectAll.disabled=true;const methodDelete=el('button','删除所选');methodDelete.id='lab-methods-delete';methodDelete.type='button';methodDelete.className='lab-job-delete';methodDelete.disabled=true;methodToolbar.append(methodSelectAll,methodDelete);$('#lab-method-list').before(methodToolbar);
 evaluationSetup=createEvaluationSetup({form:benchForm,onChange:()=>{resetMethodDeleteArm();invalidatePlan();}});
 const taskHarnessRecommendation=createHarnessRecommendation(document,()=>navigate('lab/new/methods'));
 const methodHarnessRecommendation=createHarnessRecommendation(document);
 $('#lab-protocol-note').after(taskHarnessRecommendation.card);
 $('#lab-method-list').before(methodHarnessRecommendation.card);
 const jobMethods=createLabJobMethods(document);
 $('#lab-job-title').closest('.lab-actions').append(jobMethods.root);
 const jobProgress=el('div');jobProgress.id='lab-job-progress';jobProgress.className='lab-progress';jobProgress.setAttribute('aria-live','polite');jobProgress.hidden=true;const jobSummary=$('#lab-job-summary');jobSummary.parentElement.insertBefore(jobProgress,jobSummary);
 const callChart=el('section');callChart.id='lab-call-chart';callChart.className='lab-call-chart';callChart.setAttribute('aria-label','模型调用与用量');callChart.hidden=true;jobSummary.parentElement.insertBefore(callChart,jobSummary);
 const retestBanner=el('div');retestBanner.className='lab-retest-banner';retestBanner.hidden=true;
 const retestMessage=el('span'),retestOriginLink=el('a','查看原测评');
 retestMessage.setAttribute('role','status');
 retestBanner.append(retestMessage,retestOriginLink);$('#lab-resume-note').after(retestBanner);
 retestOriginLink.addEventListener('click',event=>{
  const id=retestOriginLink.dataset.originJob;
  if(id&&event.button===0&&!event.metaKey&&!event.ctrlKey&&!event.shiftKey&&!event.altKey){
   event.preventDefault();void openJob(id,true,{refreshUsage:true});
  }
 });
 const jobList=$('#lab-jobs');
 const recordTools=createLabRecordTools(document,()=>{jobList.scrollTop=0;paintJobs();});
 const evaluationQueue=createLabEvaluationQueue(document,id=>openJob(id,true));
 jobList.before(evaluationQueue.root,recordTools.root);
 window.addEventListener('storage',event=>{if(jobFavorites.matchesStorageEvent(event))paintJobs();});
 const jobToolbar=el('div');jobToolbar.className='lab-jobs-toolbar';const jobSelectAll=el('button','全选可删除');jobSelectAll.id='lab-jobs-all';jobSelectAll.type='button';jobSelectAll.className='secondary';jobSelectAll.disabled=true;const jobDelete=el('button','删除所选');jobDelete.id='lab-jobs-delete';jobDelete.type='button';jobDelete.className='lab-job-delete';jobDelete.disabled=true;jobToolbar.append(jobSelectAll,jobDelete);jobList.before(jobToolbar);
 jobDelete.setAttribute('aria-haspopup','dialog');jobDelete.setAttribute('aria-controls','lab-job-dialog');
 const jobDialog=createLabJobDialog(host,{
  rename:async (job,name)=>{
   const result=await api('jobs/'+encodeURIComponent(job.id)+'/rename',{name,expected_name:job.display_name??null});
   if(result?.id!==job.id||typeof result.display_name!=='string'||!result.renamed_at)throw Error('名称保存状态待确认，请刷新记录。');
   loadedJobs=loadedJobs.map(row=>row.id===job.id?{...row,...result}:row);
   if(selectedJob?.id===job.id){
    const renamed={...selectedJob,...result};
    const receipt=labResponseTimes.get(selectedJob);if(receipt)labResponseTimes.set(renamed,receipt);
    renderJob(renamed);
   }
   paintJobs();
   message('测评任务名称已更新。');
  },
  remove:async rows=>{
   const ids=rows.map(row=>row.id);
   const result=await api('jobs/delete',{job_ids:ids});
   const removed=new Set(Array.isArray(result?.deleted)?result.deleted:[]);
   if(!removed.size)throw Error('删除结果待确认，请刷新列表。');
   for(const id of removed){selectedJobs.delete(id);deletedJobIds.add(id);jobFavorites.set(id,false);}
   loadedJobs=loadedJobs.filter(row=>!removed.has(row.id));
   if(removed.has(selectedJob?.id))clearJobDetail();
   paintJobs();
   const next=visibleJobs()[0];
   if(!selectedJob&&next)openJob(next.id,true);
   message(`已删除 ${removed.size} 条记录。`);
  },
 });
 const evidenceView=createLabEvidenceView($('#lab-results'),{
  onRetest:retestTask,
  onTimeline:(index,jobId,round,runId)=>document.dispatchEvent(new window.CustomEvent('tieract:evidence-timeline',{detail:{index,jobId,round,runId}})),
  onResult:run_id=>window.dispatchEvent(new window.CustomEvent('embodiworks:open-result',{detail:{run_id}})),
 });
 const labLivePanel=$('#lab-live-panel'),labLiveImage=$('#lab-live-image'),labLiveCaption=$('#lab-live-caption'),labLivePlaceholder=$('#lab-live-placeholder');
 const labLiveZoom=createLabLiveZoom(labLivePanel,labLiveImage,labLiveCaption);
 const liveFrameNote=el('p');liveFrameNote.className='lab-live-frame-note';liveFrameNote.hidden=true;labLivePanel.append(liveFrameNote);
 let labLiveJob=null,labLiveRun=null,labLiveAbort=null,labLiveFetching=false,labLiveFetchedAt=0,labLiveRequest=0,labLiveRetryRef='',labLiveFrame=null,labLivePendingFrame=null;
 function updateFrameCaption(){
  labLiveCaption.title=labLiveCaption.textContent+(labLiveFrame?` / 第 ${labLiveFrame.round} 轮`:'');
 }
 function showFrame(frame){
  const previous=labLiveFrame;labLiveFrame=frame;updateFrameCaption();
  if(previous?.round===frame?.round&&previous?.phase===frame?.phase)return;
  liveFrameNote.hidden=!frame;
  liveFrameNote.textContent=frame?`画面第 ${frame.round} 轮${frame.phase==='before'?' · 执行前':frame.phase==='after'?' · 执行后':''}`:'';
  if(frame){
   labLivePanel.dataset.frameRun=labLiveRun;
   labLivePanel.dataset.frameRound=String(frame.round);
   labLivePanel.dataset.framePhase=frame.phase??'';
  }else{
   delete labLivePanel.dataset.frameRun;delete labLivePanel.dataset.frameRound;delete labLivePanel.dataset.framePhase;
  }
  document.dispatchEvent(new window.CustomEvent('tieract:lab-frame-rendered'));
 }
 labLiveImage.addEventListener('load',()=>{
  if(!labLiveRun||!labLiveFrameRef||!labLiveImage.hasAttribute('src'))return;
  labLiveImage.dataset.loaded='true';labLiveRetryRef='';labLivePlaceholder.hidden=true;
  showFrame(labLivePendingFrame);labLiveZoom.sync();
 });
 labLiveImage.addEventListener('error',()=>{
  if(!labLiveRun||!labLiveFrameRef||!labLiveImage.hasAttribute('src'))return;
  labLiveRetryRef=labLiveFrameRef;labLiveFrameRef='';labLivePendingFrame=null;labLiveImage.dataset.loaded='false';
  labLivePlaceholder.hidden=false;labLivePlaceholder.textContent='评测画面暂不可用，正在重试…';
  showFrame(null);labLiveZoom.sync();
 });
 function resetLiveFrame(){
  labLiveAbort?.abort();labLiveAbort=null;labLiveFrameRef='';labLiveRetryRef='';labLivePendingFrame=null;
  labLiveRequest++;labLiveFetching=false;labLiveFetchedAt=0;labLiveImage.removeAttribute('src');labLiveImage.dataset.loaded='false';
  showFrame(null);
 }
 function stopLiveView(){labLiveZoom.close(false);labLivePanel.hidden=true;labLiveJob=null;labLiveRun=null;resetLiveFrame();}
 let trainingPromise=null,trainingPath='projects';
 function openTraining(path=trainingPath,force=false){
  trainingPath=path;
  const pane=$('[data-lab-pane=training]');
  if(!trainingPromise){
   pane.textContent='正在加载训练工作台…';
   trainingPromise=Promise.all([import('./training_workspace.js'),import('./training_workspace.css')])
    .then(([module])=>module.installTrainingWorkspace(pane))
    .catch(()=>{trainingPromise=null;pane.textContent='训练工作台加载失败，请点击刷新重试。';});
  }
  return trainingPromise.then(workspace=>{
   if(workspace&&!pane.hidden&&path===trainingPath)return workspace.open(path,{force});
  });
 }
 document.addEventListener('tieract:training-route',event=>void openTraining(event.detail.path));
 function tab(name){for(const n of host.querySelectorAll('[data-lab-tab]'))n.setAttribute('aria-selected',String(n.dataset.labTab===name));for(const n of host.querySelectorAll('[data-lab-pane]'))n.hidden=n.dataset.labPane!==name;if(name!=='history')stopLiveView();}
 for(const button of host.querySelectorAll('[data-lab-tab]'))button.addEventListener('click',()=>{
  pendingRead=null;const name=button.dataset.labTab;tab(name);
  if(name==='history')void readHistory();
  if(name==='train'&&!host.hidden)read(refreshTraining);
  if(name==='remote'&&!host.hidden&&!methodState)read(refreshRemote);
  if(name==='references')read(references);
 });
 function downloadLink(kind,key,label){const a=el('a',label);a.href=`/api/lab/records/${kind}/${encodeURIComponent(key)}`;a.download=`${kind}-${key}.json`;return a;}
 async function policyInfo(){policy=null;$('#lab-adopt').disabled=true;$('#lab-policy-info').replaceChildren();if(!$('#lab-policy').value)return;const row=await api('records/policies/'+$('#lab-policy').value);policy=row.policy;const n=$('#lab-policy-info');n.append(el('p',`${policy.algorithm} / 训练 ${policy.train_count} / 留出 ${policy.holdout_count}`));const details=el('details'),metrics=el('div'),download=downloadLink('policies',$('#lab-policy').value,'下载策略记录');metrics.innerHTML=evidenceMarkup({metrics:policy.metrics,excluded:policy.excluded,limitations:policy.limitations,split:policy.split},{download:download.href});details.append(el('summary','指标与适用范围'),metrics);n.append(details,download);}
 function statusBadge(status,text=labStatus(status)){const badge=el('span',text);badge.className='lab-status-badge';badge.dataset.status=status||'unknown';return badge;}
 function attemptTiming(item){return item?.timing&&typeof item.timing==='object'?item.timing:null;}
 function callFacts(item){
  const timing=attemptTiming(item),facts=[];
  if(Number.isInteger(item?.round)&&item.round>=1)facts.push(`第 ${item.round} 轮`);
  if(Number.isInteger(timing?.inference_calls))facts.push(`模型调用 ${timing.inference_calls} 次`);
  else if(item?.run_id&&!['loading','not_run','blocked'].includes(item.status))facts.push('调用数未记录');
  if(Number.isInteger(timing?.active_calls)&&timing.active_calls>0)facts.push(`进行中 ${timing.active_calls}`);
  return facts;
 }
 function callChartTargets(row,progress){
  const attempts=evaluationExecutions(row),runs=[];
  for(const item of attempts){
   if(!item?.run_id||runs.some(run=>run.runId===item.run_id))continue;
   runs.push({runId:item.run_id,live:progress.running&&['running','cancelling'].includes(item.status)});
  }
  const current=progress?.current;
  if(progress?.running&&current?.run_id&&!runs.some(run=>run.runId===current.run_id))runs.push({runId:current.run_id,live:true});
  if(!runs.length)return progress?.running||row.kind==='evaluation'?{runs:[],live:progress.running,waiting:progress.running}:null;
  return {runs,live:runs.some(run=>run.live)||progress?.running===true,waiting:false};
 }
 function waitDuration(wait){const numeric=Number(wait?.started_at),started=Number.isFinite(numeric)&&numeric>0?numeric:Date.parse(wait?.started_at)/1000,elapsed=Number.isFinite(started)?Date.now()/1000-started:Number(wait?.elapsed_s)||0,total=Math.max(0,Math.round(elapsed));if(total<60)return `${total} 秒`;if(total<3600)return `${Math.floor(total/60)} 分 ${total%60} 秒`;return `${Math.floor(total/3600)} 小时 ${Math.floor(total%3600/60)} 分`;}
 function resourceWait(row,item){const state=getState();if(!row||!state||!item||item.run_id||!['loading','waiting_resource','queued'].includes(item.status))return null;if(state.lab?.job_id&&state.lab.job_id!==row.id)return null;const direct=item.resource_wait?.status==='waiting'?item.resource_wait:null;if(direct)return direct;const requests=(Array.isArray(state.resource_requests)?state.resource_requests:[]).filter(request=>request?.status==='waiting');if(!requests.length)return null;const engine=row.spec?.backend||row.spec?.engine_id||item.engine;return requests.find(request=>!engine||request.engine===engine)||requests[0];}
 function waitFacts(wait){const facts=[];if(Number.isInteger(wait.position)&&wait.position>0)facts.push(`队列第 ${wait.position} 位`);facts.push(`已等待 ${waitDuration(wait)}`);return facts;}
 const usagePalette=['#5869d4','#32a49b','#8293b5','#c69b53','#9b7bc0','#c77e95','#7a9c77','#c38b6d','#687da8','#579b87','#ba7479','#8c92a0'];
 function usageNumber(value){return typeof value==='number'&&Number.isFinite(value)?value:null;}
 function usageModelName(call){return call?.model||call?.routing?.resolved_model||call?.requested_model||'模型未记录';}
 function usageTokenCount(call){
  const usage=call?.usage&&typeof call.usage==='object'?call.usage:{};
  const total=usageNumber(call?.total_tokens)??usageNumber(usage.total_tokens);
  if(total!==null)return total;
  const input=usageNumber(call?.input_tokens)??usageNumber(usage.input_tokens??usage.prompt_tokens);
  const output=usageNumber(call?.output_tokens)??usageNumber(usage.output_tokens??usage.completion_tokens);
  return input!==null&&output!==null?input+output:null;
 }
 function usageTimestamp(value){const parsed=Date.parse(value);return Number.isFinite(parsed)?parsed/1000:null;}
 function usageDurationLabel(seconds){
  const total=Math.max(0,Math.round(seconds||0));
  if(total<60)return `${total} 秒`;
  if(total<3600)return `${Math.floor(total/60)} 分${total%60?` ${total%60} 秒`:''}`;
  return `${Math.floor(total/3600)} 小时 ${Math.floor(total%3600/60)} 分`;
 }
 function usageClock(seconds){
  const total=Math.max(0,Math.round(seconds||0)),hours=Math.floor(total/3600),minutes=Math.floor(total%3600/60),rest=total%60;
  return hours?`${hours}:${String(minutes).padStart(2,'0')}:${String(rest).padStart(2,'0')}`:`${minutes}:${String(rest).padStart(2,'0')}`;
 }
 function usageShortTokens(value){
  const number=usageNumber(value);if(number===null)return '未知';
  if(number>=1e8)return `${(number/1e8).toFixed(1)}亿`;
  if(number>=1e4)return `${(number/1e4).toFixed(1)}万`;
  return number.toLocaleString('zh-CN');
 }
 function usageCalls(series){
  return [
   ...series.preparationCalls.map(call=>({...call,round:0})),
   ...series.rounds.flatMap(row=>row.calls.map(call=>({...call,round:row.round}))),
   ...series.sessionCalls.map(call=>({...call,session:true}))
  ].map(call=>({model:usageModelName(call),tokens:usageTokenCount(call),
   start:usageTimestamp(call.started_at),end:usageTimestamp(call.ended_at),round:Number.isInteger(call.round)?call.round:null,
   session:call.session===true||call.usage_scope==='harness_session',active:call.status==='running',
   target:call.probability_router?.target_id||call.routing?.resolved_model||null}));
 }
 function addUsageBucket(bucket,call){
  const row=bucket.models.get(call.model)||{calls:0,tokens:0,unknown:0};bucket.calls++;row.calls++;
  if(call.tokens===null){bucket.unknown++;row.unknown++;}else{bucket.tokens+=call.tokens;row.tokens+=call.tokens;}
  bucket.models.set(call.model,row);
 }
 function usageSeries(series,live,view='time'){
  const calls=usageCalls(series);
  const models=new Map(),times=[];
  let knownTokens=0,unknownCalls=0,pendingUsage=0;
  for(const call of calls){
   if(!models.has(call.model))models.set(call.model,{model:call.model,color:usagePalette[models.size%usagePalette.length],calls:0,tokens:0,unknown:0,pending:0,session:0});
   const model=models.get(call.model);model.calls++;if(call.tokens===null)model.unknown++;else{model.tokens+=call.tokens;knownTokens+=call.tokens;}if(call.session)model.session++;
   if(call.start!==null)times.push(call.start);if(call.end!==null)times.push(call.end);
   if(call.tokens===null){unknownCalls++;if(live&&call.active){pendingUsage++;model.pending++;}}
  }
  const now=Date.now()/1000,timeAvailable=times.length>0;
  const summary={calls:calls.length,knownTokens,unknownCalls,pendingUsage,models:[...models.values()].sort((a,b)=>b.tokens-a.tokens||b.calls-a.calls||a.model.localeCompare(b.model)),live:Boolean(live),timeAvailable};
  if(view!=='time'||!timeAvailable){
   const ordered=[...calls];
   if(ordered.every(call=>call.start!==null))ordered.sort((a,b)=>a.start-b.start);
   const count=ordered.length,bucketCount=count?Math.min(count,Math.max(4,Math.min(8,Math.ceil(count/3)))):0;
   const base=bucketCount?Math.floor(count/bucketCount):0,extra=bucketCount?count%bucketCount:0,buckets=[];
   let cursor=0,maxTokens=0,maxCalls=0;
   for(let index=0;index<bucketCount;index++){
    const size=base+(index<extra?1:0),first=cursor+1,last=cursor+size;
    const bucket={label:first===last?`#${first}`:`#${first}–${last}`,title:`调用 #${first}${last>first?`–${last}`:''}`,models:new Map(),calls:0,tokens:0,unknown:0,callStart:first,callEnd:last};
    for(const call of ordered.slice(cursor,cursor+size))addUsageBucket(bucket,call);
    maxTokens=Math.max(maxTokens,bucket.tokens);maxCalls=Math.max(maxCalls,bucket.calls);buckets.push(bucket);cursor+=size;
   }
   const sizes=buckets.map(bucket=>bucket.calls);
   return {...summary,axis:'calls',buckets,maxTokens,maxCalls,bucketWidth:null,span:null,bucketSizeMin:sizes.length?Math.min(...sizes):0,bucketSizeMax:sizes.length?Math.max(...sizes):0};
  }
  let start=timeAvailable?Math.min(...times):null,end=timeAvailable?Math.max(...times):null;
  if(live&&end!==null)end=Math.max(end,now);
  if(end<=start)end=start+1;
  const span=end-start,bucketCount=Math.max(4,Math.min(8,Math.ceil(span/30)||4)),width=span/bucketCount;
  const buckets=Array.from({length:bucketCount},(_,index)=>({start:start+index*width,end:start+(index+1)*width,label:usageClock(index*width),title:`时间段 ${usageClock(index*width)}`,models:new Map(),calls:0,tokens:0,unknown:0}));
  for(const call of calls){const index=Math.min(bucketCount-1,Math.max(0,Math.floor(((call.start??start)-start)/width)));addUsageBucket(buckets[index],call);}
  return {...summary,axis:'time',buckets,maxTokens:Math.max(0,...buckets.map(bucket=>bucket.tokens)),maxCalls:Math.max(0,...buckets.map(bucket=>bucket.calls)),bucketWidth:width,span,bucketSizeMin:null,bucketSizeMax:null};
 }
 function usageChartBlock(title,subtitle,usage,field,max){
  const block=el('div');block.className='lab-usage-chart-block';block.dataset.metric=field;block.id=`lab-usage-panel-${field}`;block.setAttribute('role','tabpanel');block.setAttribute('aria-labelledby',`lab-usage-tab-${field}`);
  const heading=el('div');heading.className='lab-usage-chart-heading';heading.append(el('strong',title),el('span',subtitle));
  block.append(heading);
  if(!max){block.append(el('p',usage.unknownCalls===usage.calls?'服务尚未返回 Token 用量，可切换查看调用次数。':`已返回的 Token 用量为 0${usage.unknownCalls?`，另有 ${usage.unknownCalls} 次未返回用量`:''}。`));return block;}
  const viewport=el('div');viewport.className='lab-usage-plot-viewport';
  const plot=el('div');plot.className='lab-usage-plot';plot.dataset.field=field;plot.dataset.axis=usage.axis;plot.style.setProperty('--usage-columns',String(usage.buckets.length));plot.setAttribute('role','group');
  plot.setAttribute('aria-label',`${title}，${usage.axis==='time'?`${usage.buckets.length} 个时间段`:`${usage.buckets.length} 个调用区间`}，${usage.models.length} 个模型`);
  const grid=el('div');grid.className='lab-usage-grid';grid.setAttribute('aria-hidden','true');
  for(const ratio of [1,.5,0]){const line=el('div');line.style.top=`${(1-ratio)*100}%`;line.append(el('span',field==='tokens'?usageShortTokens(max*ratio):Number((max*ratio).toFixed(1)).toLocaleString('zh-CN')));grid.append(line);}plot.append(grid);
  for(const bucket of usage.buckets){
   const column=el('div');column.className='lab-usage-column';column.tabIndex=0;column.style.setProperty('--usage-ratio',String(bucket[field]/max));
   const value=field==='tokens'?(bucket.tokens?usageShortTokens(bucket.tokens):bucket.unknown?'—':'0'):String(bucket.calls);
   const valueNode=el('span',value);valueNode.className='lab-usage-value';
   const bar=el('div');bar.className='lab-usage-bar';
   for(const model of usage.models){const row=bucket.models.get(model.model),amount=row?.[field]||0;if(!amount)continue;const segment=el('span');segment.className='lab-usage-segment';segment.style.background=model.color;segment.style.height=`${amount/max*100}%`;segment.title=`${bucket.label} / ${model.model}${model.session?`${model.session===model.calls?'（会话汇总）':'（含会话汇总）'}`:''} / ${field==='tokens'?`${amount.toLocaleString('zh-CN')} tokens`:`${amount} 次调用`}`;bar.append(segment);}
   if(!bar.childNodes.length)bar.dataset.empty='true';
   const label=el('span',bucket.label);label.className='lab-usage-label';
   column.title=`${bucket.title||bucket.label}${bucket.start!==undefined?` · ${new Date(bucket.start*1000).toLocaleTimeString('zh-CN',{hour12:false})}`:''} / ${bucket.calls} 次调用${bucket.tokens?` / ${bucket.tokens.toLocaleString('zh-CN')} tokens`:''}${bucket.unknown?` / ${bucket.unknown} 次用量未知`:''}`;
   column.setAttribute('aria-label',column.title);
   column.append(valueNode,bar,label);plot.append(column);
  }
  viewport.append(plot);block.append(viewport);return block;
 }
 function usageViewSwitch(usage,actualMode){
  const group=el('div');group.className='lab-usage-view-switch';group.setAttribute('role','group');group.setAttribute('aria-label','用量横轴');
  for(const [view,label] of [['time','按时间'],['calls','按调用序号']]){
   const button=el('button',label);button.type='button';button.dataset.view=view;button.setAttribute('aria-pressed',String(actualMode===view));
   if(view==='time'&&!usage.timeAvailable){button.disabled=true;button.title='调用记录没有可用时间戳';}
   else button.addEventListener('click',()=>{if(callChartUsageMode===view)return;const focused=document.activeElement===button;callChartUsageMode=view;paintCallChart();if(focused)callChart.querySelector(`.lab-usage-view-switch [data-view=${view}]`)?.focus({preventScroll:true});});
   group.append(button);
  }
  return group;
 }
 function modelUsagePanel(series){
  const usage=usageSeries(series,callChartContext?.live===true,callChartUsageMode);const actualMode=usage.axis==='time'?'time':'calls';
  if(!usage.calls)return null;
  const panel=el('section');panel.className='lab-usage-panel';
  const kpis=el('div');kpis.className='lab-usage-kpis';
  const metric=(label,value,note,tone)=>{const box=el('div');if(tone)box.dataset.tone=tone;box.append(el('span',label),el('strong',value));if(note)box.append(el('small',note));kpis.append(box);};
  metric('调用次数',usage.calls.toLocaleString('zh-CN'));
  metric('Token 用量',usage.unknownCalls<usage.calls?usage.knownTokens.toLocaleString('zh-CN'):'未返回','已返回的用量','primary');
  metric('参与模型',String(usage.models.length));
  const missing=usage.unknownCalls-usage.pendingUsage;
  const coverage=missing?`${missing} 次未返回`:usage.pendingUsage?`${usage.pendingUsage} 次待返回`:'完整';
  metric('用量记录',coverage,missing?(usage.pendingUsage?`另有 ${usage.pendingUsage} 次待返回`:'缺失用量不计入 Token'):usage.pendingUsage?'请求结束后更新':'所有调用均已返回',missing?'attention':usage.pendingUsage?'':'complete');
  const main=el('div');main.className='lab-usage-main';
  const charts=el('div');charts.className='lab-usage-charts';
  const axisLabel=usage.axis==='time'?`每段约 ${usageDurationLabel(usage.bucketWidth)}`:`每段 ${usage.bucketSizeMin===usage.bucketSizeMax?usage.bucketSizeMin:`${usage.bucketSizeMin}–${usage.bucketSizeMax}`} 次调用`;
  const controls=el('div');controls.className='lab-usage-controls';
  const tabs=el('div');tabs.className='lab-usage-metric-tabs';tabs.setAttribute('role','tablist');tabs.setAttribute('aria-label','选择用量指标');
  const blocks=[usageChartBlock('Token 用量',axisLabel,usage,'tokens',usage.maxTokens),usageChartBlock('调用次数',axisLabel,usage,'calls',usage.maxCalls)];
  callChartUsageMetric??=usage.unknownCalls===usage.calls?'calls':'tokens';
  function selectMetric(field){callChartUsageMetric=field;for(const button of tabs.children){const active=button.dataset.metric===field;button.setAttribute('aria-selected',String(active));button.tabIndex=active?0:-1;}for(const block of blocks)block.hidden=block.dataset.metric!==field;}
  for(const [field,label] of [['tokens','Token 用量'],['calls','调用次数']]){const button=el('button',label);button.type='button';button.dataset.metric=field;button.id=`lab-usage-tab-${field}`;button.setAttribute('role','tab');button.setAttribute('aria-controls',`lab-usage-panel-${field}`);button.addEventListener('click',()=>selectMetric(field));button.addEventListener('keydown',event=>{if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();const next=event.key==='Home'?'tokens':event.key==='End'?'calls':field==='tokens'?'calls':'tokens';selectMetric(next);tabs.querySelector(`[data-metric=${next}]`).focus({preventScroll:true});});tabs.append(button);}
  selectMetric(callChartUsageMetric);controls.append(tabs,usageViewSwitch(usage,actualMode));charts.append(controls,...blocks);
  const models=el('aside');models.className='lab-usage-models';
  const heading=el('div');heading.className='lab-usage-models-heading';heading.append(el('strong','模型分布'),el('span',`${usage.models.length} 个模型`));
  const list=el('ul');
  for(const model of usage.models){
   const item=el('li'),top=el('div'),dot=el('i'),values=el('div'),bar=el('div'),fill=el('span');
   top.className='lab-usage-model-top';dot.style.background=model.color;
   const name=el('strong',model.model),calls=el('span',`${model.calls} 次`);
   top.append(dot,name,calls);
   values.className='lab-usage-model-values';
   const missing=model.unknown-model.pending,notes=[model.session?`会话 ${model.session}`:null,model.pending?`${model.pending} 次待返回`:null,missing?`${missing} 次用量未知`:null].filter(Boolean),hasKnown=model.unknown<model.calls,share=usage.knownTokens>0?model.tokens/usage.knownTokens*100:null;
   values.append(el('span',hasKnown?`${usageShortTokens(model.tokens)} tokens`:model.pending&&!missing?'等待用量':'用量未知'));
   const fraction=el('strong',share===null?'—':`${share.toFixed(1)}%`);fraction.title='占已返回 Token 总量的比例';values.append(fraction);
   bar.className='lab-usage-model-bar';fill.style.width=`${share??0}%`;fill.style.background=model.color;bar.append(fill);
   item.title=[model.model,`${model.calls} 次调用`,hasKnown?`${model.tokens.toLocaleString('zh-CN')} tokens`:null,...notes].filter(Boolean).join(' · ');
   item.append(top,values,bar);if(notes.length){const note=el('small',notes.join(' · '));note.className='lab-usage-model-note';item.append(note);}list.append(item);
  }
  const foot=el('p','占比基于已返回的 Token');foot.className='lab-usage-model-foot';models.append(heading,list,foot);main.append(charts,models);panel.append(kpis,main);
  return panel;
 }
 function updateLiveCost(){
   const runs=Object.fromEntries((callChartContext?.runs||[]).map(({runId})=>{
    const cached=callChartCache.get(runId);
    return [runId,{summary:cached?.data?callCostSummary(cached.data):null,
     tokens:summarizeTaskTokens(cached?.data),error:cached?.error||null}];
   }));
   publishLabCosts(document,{jobId:selectedJob?.id,runs});
  if(!costMetricValue||!costMetricNote)return;
  const live=callCostSummary(callChartData),active=jobLiveStatuses.has(selectedJob?.status);
  if(live.calls){
   const unavailable=(callChartContext?.runs||[]).filter(({runId})=>!callChartCache.get(runId)?.data).length;
   renderLabCostMetric(costMetricValue,costMetricNote,live,{scope:active?'实时':'调用记录',unloaded:unavailable,terminal:!active});
   return;
  }
  renderSavedLabCostMetric(costMetricValue,costMetricNote,selectedJob?.aggregate);
 }
 function paintCallChart(){
  if(!callChartContext){callChart.hidden=true;callChart.replaceChildren();return;}
  const paintKey=JSON.stringify([callChartContext,callChartData,callChartError,!callChartData&&callChartLoading,callChartUsageMode]);
  if(paintKey===callChartPaintKey&&!callChart.hidden)return;
  const focused=callChart.contains(document.activeElement)?document.activeElement:null;
  const focusSelector=focused?.matches('button[data-view]')?`button[data-view="${focused.dataset.view}"]`:focused?.matches('button[data-metric]')?`button[data-metric="${focused.dataset.metric}"]`:null;
  const focusColumn=focused?.matches('.lab-usage-column')?[focused.closest('[data-field]').dataset.field,[...focused.parentElement.querySelectorAll('.lab-usage-column')].indexOf(focused)]:null;
  callChartPaintKey=paintKey;
  callChart.hidden=false;callChart.replaceChildren();callChart.dataset.state=callChartError?'stale':callChartData?'ready':'loading';callChart.dataset.waiting=String(Boolean(callChartContext.wait));
  updateLiveCost();
  const head=el('div');head.className='lab-call-chart-head';head.append(el('strong','模型调用与用量'));
  const stats=el('div');stats.className='lab-call-chart-stats';let series=null;
  if(callChartData){
   const rounds=(Array.isArray(callChartData.rounds)?callChartData.rounds:[]).map(row=>({...row,calls:Array.isArray(row.calls)?row.calls:[]})).sort((a,b)=>a.round-b.round);
   const preparationCalls=callChartData.preparation_calls||[],sessionCalls=callChartData.session_calls||[],calls=[...preparationCalls,...rounds.flatMap(row=>row.calls),...sessionCalls];
   series={rounds,preparationCalls,sessionCalls,calls,active:calls.filter(call=>call.status==='running').length};
  }
  if(callChartError&&series?.calls.length)stats.append(el('span','部分记录暂未更新'));
  else if(callChartContext.live){const live=el('span');live.className='lab-call-live';live.append(el('i'),document.createTextNode(series?.active?`实时更新 · ${series.active} 次进行中`:'实时更新'));stats.append(live);}
  stats.hidden=!stats.childNodes.length;
  head.append(stats);callChart.append(head);
  const body=el('div');body.className='lab-call-chart-body';
  if(!series){
   callChart.dataset.empty='true';
   if(callChartContext?.wait){const wait=callChartContext.wait,box=el('div'),head=el('div');box.className='lab-call-wait';head.className='lab-call-wait-head';head.append(el('strong','等待仿真资源'),el('span',waitFacts(wait).join(' · ')));box.append(head,el('p',wait.reason||'等待可用仿真资源。'));body.append(box);}
   else body.append(el('p',callChartError?'调用记录读取失败':!callChartContext.runs.length?(callChartContext.live?'仿真环境加载中，模型尚未调用。':'这次测评没有模型调用记录。'):callChartLoading?'读取调用记录…':'等待运行记录…'));
  }
  else if(!series.calls.length){callChart.dataset.empty='true';body.append(el('p',callChartError?'调用记录读取失败，刷新后重试。':'尚无模型调用记录。'));}
  else{
   callChart.dataset.empty='false';
   const usage=modelUsagePanel(series);if(usage)body.append(usage);
  }
  callChart.append(body);
  if(focusSelector)callChart.querySelector(focusSelector)?.focus({preventScroll:true});
  if(focusColumn)callChart.querySelectorAll(`[data-field="${focusColumn[0]}"] .lab-usage-column`)[focusColumn[1]]?.focus({preventScroll:true});
 }
 let usageEndpointAvailable,usageEndpointProbe;
 async function fetchRunChart(runId,signal){
  const id=encodeURIComponent(runId);
  const request=url=>workspaceFetch(url,{cache:'no-store',signal:AbortSignal.any([signal,AbortSignal.timeout(10000)])});
  const payload=async response=>{
   let data;try{data=await response.json();}catch{throw Error('调用记录暂时无法读取。');}
   if(!response.ok)throw Error(typeof data?.detail==='string'?data.detail:'调用记录暂时无法读取。');
   return data;
  };
  const readCompact=async()=>{
   const response=await request(`/api/lab/runs/${id}/usage`);
   if(response.status===404){
    const absent=await response.json().catch(()=>null);
    // The new endpoint names a missing run. An old FastAPI deployment has no such route.
    if(!absent?.detail||absent.detail==='Not Found')usageEndpointAvailable=false;
    else usageEndpointAvailable=true;
    return null;
   }
   if(response.ok&&response.headers?.get('content-type')?.includes('text/html')){
    usageEndpointAvailable=false;
    return null;
   }
   const data=await payload(response);
   usageEndpointAvailable=data?.compact===true&&Array.isArray(data.rounds);
   return usageEndpointAvailable?data:null;
  };
  let compact;
  if(usageEndpointProbe)await usageEndpointProbe;
  if(usageEndpointAvailable===undefined){
   const firstRequest=readCompact();
   usageEndpointProbe=firstRequest.then(()=>{},()=>{});
   try{compact=await firstRequest;}finally{usageEndpointProbe=null;}
  }else if(usageEndpointAvailable)compact=await readCompact();
  if(compact)return attachLabPriceContext(compact,selectedJob,runId);
  const read=async offset=>payload(await request(`/api/runs/${id}/rounds?limit=200&offset=${offset}`));
  const first=await read(0);
  // Older servers sort newest-first and repeat session calls on every page.
  // Fix the initial range and reconcile overlapping pages while new rounds arrive.
  let page=compactLabChartPage(first),offset=0;
  const upper=Math.max(...page.rounds.map(row=>row.round).filter(Number.isInteger)),target=Number.isInteger(page.total)?page.total:null;
  const rounds=new Map(),tracked=new Map();
  function remember(calls,group){
   return calls.filter(call=>{
    const id=call?.call_id;
    if(!id)return true;
    const previous=tracked.get(id);
    if(!previous||previous.call.status==='running'||call.status!=='running')tracked.set(id,{call,group});
    return false;
   });
  }
  const preparation=remember(page.preparation_calls,'preparation'),sessions=remember(page.session_calls,'session');
  while(true){
   const chunk=page.rounds,before=rounds.size;
   for(const row of chunk){
    if(!Number.isInteger(row.round)||(Number.isInteger(upper)&&row.round>upper))continue;
    rounds.set(row.round,{...row,calls:remember(row.calls,row.round)});
   }
   offset+=chunk.length;
   if(target!==null?rounds.size>=target:chunk.length<200)break;
   if(!chunk.length||rounds.size===before)throw Error('测评记录正在更新，稍后将重新读取用量。');
   page=compactLabChartPage(await read(offset));
   remember(page.preparation_calls,'preparation');remember(page.session_calls,'session');
  }
  for(const {call,group} of tracked.values()){
   const bucket=group==='preparation'?preparation:group==='session'?sessions:rounds.get(group)?.calls;
   if(bucket)bucket.push(call);
  }
  return attachLabPriceContext({run_id:runId,active:page.active,total:rounds.size,rounds:[...rounds.values()],preparation_calls:preparation,session_calls:sessions},selectedJob,runId);
 }
 function mergeRunCharts(runs){
  const rounds=[],preparationCalls=[],sessionCalls=[];let active=false;
  for(const {runId} of runs){const data=callChartCache.get(runId)?.data;if(!data)continue;
   for(const row of data.rounds||[])rounds.push({...row,run_id:runId});
   for(const call of data.preparation_calls||[])preparationCalls.push({...call,run_id:runId});
   for(const call of data.session_calls||[])sessionCalls.push({...call,run_id:runId});
   active=active||data.active===true;
  }
  rounds.sort((a,b)=>(Date.parse(a.started_at)||0)-(Date.parse(b.started_at)||0));
  return {rounds,preparation_calls:preparationCalls,session_calls:sessionCalls,active,total:rounds.length};
 }
 function readCachedChart(){
  const runs=callChartContext.runs;
  callChartData=mergeRunCharts(runs);
  callChartError=runs.map(({runId})=>callChartCache.get(runId)?.error).find(Boolean)||null;
 }
 function renderCallChart(row,progress,{refresh=false}={}){
  const context=callChartTargets(row,progress);
  if(!context){callChartAbort?.abort();callChartAbort=null;callChartContext=null;callChartJob=null;callChartRequest++;callChartData=null;callChartError=null;callChartLoading=false;callChartPaintKey='';callChartCache.clear();callChart.hidden=true;callChart.replaceChildren();return;}
  if(callChartJob!==row.id){callChartAbort?.abort();callChartAbort=null;callChartRequest++;callChartJob=row.id;callChartData=null;callChartError=null;callChartLoading=false;callChartPaintKey='';callChartCache.clear();callChartUsageMode='time';callChartUsageMetric=null;}
  const retained=new Set(context.runs.map(run=>run.runId));for(const runId of callChartCache.keys())if(!retained.has(runId))callChartCache.delete(runId);
  context.wait=resourceWait(row,progress.current);
  callChartContext=context;callChart.hidden=false;
  if(!context.runs.length){callChartData=null;callChartError=null;callChartLoading=false;paintCallChart();return;}
  if(callChartLoading){paintCallChart();return;}
  const now=Date.now(),pending=context.runs.filter(({runId,live})=>{
   const cached=callChartCache.get(runId);
   if(refresh||!cached)return true;
   if(cached.error)return now-cached.fetchedAt>=15000;
   return live?now-cached.fetchedAt>=1400:cached.liveAtFetch;
  });
  if(!pending.length){
   readCachedChart();paintCallChart();return;
  }
  callChartLoading=true;if(!callChartData)callChartError=null;paintCallChart();
  const request=++callChartRequest;
  const controller=new AbortController();callChartAbort=controller;
  const queue=[...pending],current=()=>request===callChartRequest&&!controller.signal.aborted;
  async function load(){
   while(current()&&queue.length){
    const {runId,live}=queue.shift();let data=callChartCache.get(runId)?.data||null,error=null;
    try{data=await fetchRunChart(runId,controller.signal);}
    catch(cause){error=cause?.message||'调用记录读取失败。';}
    if(current()&&callChartContext?.runs.some(run=>run.runId===runId))callChartCache.set(runId,{data,error,fetchedAt:Date.now(),liveAtFetch:live});
   }
  }
  // History can include dozens of runs; do not decode all of them concurrently.
  Promise.all(Array.from({length:Math.min(2,queue.length)},load)).then(()=>{
   if(request!==callChartRequest)return;
   callChartAbort=null;callChartLoading=false;
   readCachedChart();paintCallChart();
   // A subtask may have finished while its last live snapshot was in flight.
   const needsFinalRead=callChartContext.runs.some(({runId,live})=>{
    const cached=callChartCache.get(runId);return !cached||(!live&&cached.liveAtFetch&&!cached.error);
   });
   if(needsFinalRead&&selectedJob)renderCallChart(selectedJob,evaluationProgress(selectedJob));
  });
 }
 function renderProgress(row,progress=evaluationProgress(row)){
  const box=$('#lab-job-progress');
  if(!progress.total){jobProgressKey='';box.replaceChildren();box.hidden=true;return;}
  const counts=progress.counts,item=progress.current,wait=item?resourceWait(row,item):null;
  const progressKey=JSON.stringify([row.id,row.status,progress.total,progress.done,progress.percent,progress.currentIndex,counts,
   item&&[item.method_id,item.name,item.task_id,item.key,item.seed,item.status,item.phase,item.round,item.elapsed_s,
    item.timing?.inference_calls,item.timing?.active_calls],wait&&[wait.id,wait.reason,wait.position,waitDuration(wait)],
   progress.errors.map(failed=>[failed.method_id,failed.name,failed.task_id,failed.key,failed.seed,failed.status,failed.error])]);
  if(progressKey===jobProgressKey&&!box.hidden)return;
  jobProgressKey=progressKey;box.replaceChildren();box.hidden=false;
  box.dataset.state=(counts.failed||row.status==='failed')?'failed':counts.blocked?'blocked':wait?'waiting':progress.running?'active':'complete';
  const head=el('div');head.className='lab-progress-head';head.append(el('strong',progress.running?'评测进行中':row.status==='completed'?'评测已结束':'评测进度'),el('span',`已处理 ${progress.done} / ${progress.total}`));box.append(head);
  const bar=el('div');bar.className='lab-progress-bar';bar.setAttribute('role','progressbar');bar.setAttribute('aria-valuemin','0');bar.setAttribute('aria-valuemax',String(progress.total));bar.setAttribute('aria-valuenow',String(progress.done));bar.setAttribute('aria-label',`已处理 ${progress.done} / ${progress.total}`);const fill=el('span');fill.className='lab-progress-fill';fill.style.width=`${progress.percent.toFixed(1)}%`;bar.append(fill);box.append(bar);
  if(item){const methodName=row.methods?.[item.method_id]?.recipe?.name||item.method_id||'历史方法',task=item.name||item.task_id||item.key||'任务未记录';const current=el('p');current.className='lab-progress-current';current.append(el('strong',`当前第 ${progress.currentIndex} / ${progress.total} 项：`),document.createTextNode(`${methodName} / ${task} / seed ${item.seed??'未记录'}`));const facts=[labStatus(item.status)];if(item.phase&&!(item.status==='loading'&&['queued','running'].includes(item.phase)))facts.push(`阶段 ${item.phase}`);facts.push(...callFacts(item));if(wait)facts.push('等待仿真资源',...waitFacts(wait));if(typeof item.elapsed_s==='number')facts.push(`${item.elapsed_s.toFixed(1)} 秒`);current.append(document.createElement('br'),document.createTextNode(facts.join(' / ')));box.append(current);if(wait){const note=el('p',wait.reason||'等待可用仿真资源。');note.className='lab-progress-wait';box.append(note);}}
  const tally=el('p');tally.className='lab-progress-counts';tally.textContent=`失败 ${counts.failed}${counts.timed_out?` · 达到时限 ${counts.timed_out}`:''} · 阻塞 ${counts.blocked} · 运行中 ${counts.active} · 待运行 ${counts.pending}${counts.unknown?` · 未知状态 ${counts.unknown}`:''}`;box.append(tally);
  if(progress.errors.length){const errorBox=el('div');errorBox.className='lab-progress-errors';errorBox.append(el('strong',`错误与阻塞原因（${progress.errors.length}）`));const list=el('ul');for(const failed of progress.errors.slice(-3)){const name=row.methods?.[failed.method_id]?.recipe?.name||failed.method_id||'历史方法';list.append(el('li',`${name} / ${failed.name||failed.task_id||failed.key||'任务未记录'} / seed ${failed.seed??'未记录'} / ${labStatus(failed.status)}：${failed.error}`));}if(progress.errors.length>3)list.append(el('li',`另有 ${progress.errors.length-3} 项，见下方逐项证据。`));errorBox.append(list);box.append(errorBox);}
 }
 async function refreshLabLiveFrame(runId){
  if(labLiveFetching||!runId)return;
  const request=++labLiveRequest;labLiveFetching=true;labLiveFetchedAt=Date.now();
  const controller=new AbortController();labLiveAbort=controller;
  try{
   const response=await workspaceFetch(`/api/runs/${encodeURIComponent(runId)}/artifact/observations/manifest.jsonl?t=${Date.now()}`,{cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(5000)])});
   if(response.status===404){if(request===labLiveRequest&&runId===labLiveRun)labLivePlaceholder.textContent='等待首个评测画面…';return;}
   if(!response.ok)throw Error(`HTTP ${response.status}`);
   const lines=(await response.text()).split(/\r?\n/).filter(Boolean);let latest=null;
   for(let index=lines.length-1;index>=0;index--){try{const row=JSON.parse(lines[index]);if(row&&Array.isArray(row.cameras)&&row.cameras.length){latest=row;break;}}catch{}}
   if(!latest){if(request===labLiveRequest&&runId===labLiveRun)labLivePlaceholder.textContent='等待首个评测画面…';return;}
   const camera=['head','front','main','side'].map(name=>latest.cameras.find(item=>item?.name===name&&item.image_ref)).find(Boolean)||latest.cameras.find(item=>item?.image_ref);
   if(!camera?.image_ref){if(request===labLiveRequest&&runId===labLiveRun)labLivePlaceholder.textContent='当前评测没有可用图像。';return;}
   if(request!==labLiveRequest||runId!==labLiveRun)return;
   const path=camera.image_ref.split('/').map(encodeURIComponent).join('/');
   const round=latest.round??latest.step,frameKey=`${runId}/${path}`;
   if(frameKey===labLiveFrameRef)return;
   labLiveFrameRef=frameKey;
   const firstFrame=labLiveImage.dataset.loaded!=='true';
   if(firstFrame){labLivePlaceholder.hidden=false;labLivePlaceholder.textContent='正在载入评测画面…';}
   labLivePendingFrame=Number.isSafeInteger(round)&&round>=0?{round,phase:latest.phase}:null;
   const retry=labLiveRetryRef===frameKey?`?retry=${Date.now()}`:'';
   labLiveImage.src=`/api/runs/${encodeURIComponent(runId)}/artifact/${path}${retry}`;
  }catch{
   if(request===labLiveRequest&&runId===labLiveRun&&labLiveImage.dataset.loaded!=='true')labLivePlaceholder.textContent='评测画面暂不可用，正在重试…';
  }finally{if(request===labLiveRequest){labLiveAbort=null;labLiveFetching=false;}}
 }
 function renderLiveView(row,active,progress){
  const local=active&&row.kind!=='vla_remote';
  if(!local){stopLiveView();return;}
  labLivePanel.hidden=false;
  const current=progress?.current,task=current?.name||current?.task_id||current?.key||row.spec?.backend||'当前任务',seed=current?.seed,runId=current?.run_id||null;
  labLiveCaption.textContent=[task,seed==null?'':`seed ${seed}`,attemptRepeatLabel(current)].filter(Boolean).join(' / ');
  labLiveImage.alt=`${labLiveCaption.textContent}评测实时视图`;
  if(labLiveJob!==row.id||labLiveRun!==runId){
   labLiveJob=row.id;labLiveRun=runId;resetLiveFrame();labLivePlaceholder.hidden=false;
   labLivePlaceholder.textContent=runId?'等待首个评测画面…':'等待评测任务开始…';
  }
  updateFrameCaption();
  if(runId&&!labLiveFetching&&Date.now()-labLiveFetchedAt>=1200)void refreshLabLiveFrame(runId);
  labLiveZoom.sync();
 }
 function renderBenchmarkChart(row){
  const chart=$('#lab-benchmark-chart'),identity=benchmarkIdentity(row),series=benchmarkSeries(row);
  const chartKey=JSON.stringify([row?.id,identity,series]);
  if(chartKey===benchmarkChartKey&&!chart.hidden)return;
  benchmarkChartKey=chartKey;
  if(!row||row.kind!=='evaluation'){chart.hidden=true;chart.replaceChildren();return;}
  chart.hidden=false;chart.replaceChildren();
  const head=el('div');head.className='lab-benchmark-head';
  const heading=el('div');heading.append(el('strong','基准实测'),el('span',identity.label));
  const protocol=el('span',`${identity.research?labProtocolLabel(LIBERO_AGENT):identity.official?'官方协议':'平台目录'} / ${identity.equivalent?'官方等价':'非官方等价'}`);protocol.className='lab-benchmark-protocol';
  head.append(heading,protocol);chart.append(head);
  if(!series.length){
   const empty=el('p');empty.textContent='该作业没有可计算的任务级成功／失败记录，未生成推测结果。';chart.append(empty);
   return;
  }
  const rows=el('div');rows.className='lab-benchmark-rows';
  series.forEach((item,index)=>{
   const rowNode=el('div'),label=el('div'),name=el('strong',item.name),meta=el('span');
   rowNode.className='lab-benchmark-row';rowNode.dataset.tone=String(index%4);
   label.className='lab-benchmark-method';name.title=item.name;
   const coverage=item.coverage==null?'覆盖率未记录':`已执行 ${percentage(item.coverage)}`;
   const gaps=[];
   const unclassified=Math.max(0,(item.planned||0)-(item.valid||0)-(item.failed||0)-(item.blocked||0)-(item.timedOut||0));
   if(unclassified)gaps.push(`未评价 ${unclassified}`);
   if(item.timedOut)gaps.push(`时限 ${item.timedOut}`);
   if(item.failed)gaps.push(`失败 ${item.failed}`);
   if(item.blocked)gaps.push(`阻塞 ${item.blocked}`);
   meta.textContent=`有效评价 ${item.valid}${item.planned?` / ${item.planned}`:''}${gaps.length?` · ${gaps.join(' · ')}`:''}`;
   label.append(name,meta);
   const track=el('div'),fill=el('span'),value=el('strong',item.rate==null?'无有效评价':percentage(item.rate));
   track.className='lab-benchmark-track';fill.style.width=`${item.rate==null?0:Math.max(0,Math.min(100,item.rate*100))}%`;fill.className='lab-benchmark-fill';
   track.setAttribute('role','img');track.setAttribute('aria-label',`${item.name}：${item.rate==null?'无有效评价':`任务成功率 ${percentage(item.rate)}`}，${meta.textContent}，${coverage}`);
   track.append(fill);value.className='lab-benchmark-value';
   rowNode.append(label,track,value);rows.append(rowNode);
  });
  chart.append(rows);
  const note=el('p');note.className='lab-benchmark-note';
  note.textContent='成功率 = 成功任务 / 有效评价；未执行、失败、阻塞和达到时限的尝试不进入分母。';
  chart.append(note);
 }
 function renderJob(row,{select=true,refreshUsage=false}={}){
  if(deletedJobIds.has(row.id))return;
  row=withRecentJobTitle(row);
  const previous=loadedJobs.findIndex(job=>job.id===row.id);
  const previousRow=loadedJobs[previous];
  jobRecordRevisions.set(row,++jobRecordRevision);
  if(previous>=0)loadedJobs[previous]=row;
  else loadedJobs=[row,...loadedJobs];
  if(!select){paintJobs();syncEvaluate();return;}
  const newlyLive=jobLiveStatuses.has(row.status)&&
   (row.id!==selectedJob?.id||!jobLiveStatuses.has(selectedJob?.status));
  if(row.id!==selectedJob?.id)jobViewVersion++;
  const nextGroup=recordGroup(row);
  const needsList=nextGroup!==jobGroup||previous<0||
   previousRow.retest_merge_status!==row.retest_merge_status||
   (nextGroup==='evaluation'&&labRecordStatusGroup(previousRow.status)!==labRecordStatusGroup(row.status));
  if(nextGroup!==jobGroup){jobGroup=nextGroup;selectedJobs.clear();}
  selectedJob=row;
  if(needsList)paintJobs();
  else{
   const card=[...jobList.children].find(node=>node.dataset.jobRow===row.id);
   if(card)paintJobCard(card,row);
   if(nextGroup==='evaluation'){
    paintRecordTools();
    paintEvaluationQueue();
   }
  }
  const resume=resumeSummary(row);
  $('#lab-resume').hidden=!resume.available;$('#lab-resume').textContent=`继续测评 · ${resume.remaining} 项`;
  const resumeNote=$('#lab-resume-note');resumeNote.hidden=!resume.available&&!row.resume_count;
  resumeNote.textContent=resume.available?`保留 ${resume.preserved} 项已结束结果，继续 ${resume.pending} 项未运行任务${resume.interrupted?`，重新开始 ${resume.interrupted} 项中断任务`:''}。`:`第 ${row.resume_count||0} 次续测 · 已完成结果保留，累计用量包含停止前的调用。${row.maintenance_changed?' 环境维护更新已记录。':''}`;
  paintRetestBanner(row);
  $('#lab-job-title').textContent=labJobName(row);
  jobMethods.update(row);
  const stateBadge=$('#lab-job-state');stateBadge.textContent=labStatus(row.status);stateBadge.dataset.status=row.status;stateBadge.hidden=false;
  const download=$('#lab-export-evidence');download.href='/api/lab/records/jobs/'+encodeURIComponent(row.id);download.download='测评记录-'+row.id+'.json';download.closest('details').hidden=false;download.hidden=false;
  $('#lab-stop').textContent=row.status==='cancelling'?'正在停止…':['evaluation','benchmark'].includes(row.kind)?'停止测评':['training','selector_training','vla_remote'].includes(row.kind)?'停止训练':'停止任务';
  const active=['queued','loading','running','submitting','unconfirmed','cancelling'].includes(row.status);$('#lab-stop').hidden=!active;$('#lab-stop').disabled=row.status==='cancelling'||pendingStops.has(row.id);$('#lab-retest-failed').hidden=!(!row.retest_origin_job_id&&row.kind==='evaluation'&&!jobLiveStatuses.has(row.status)&&(row.attempts||[]).some(isRetestFailure));$('#lab-retest-all').hidden=!(!row.retest_origin_job_id&&row.kind==='evaluation'&&!jobLiveStatuses.has(row.status)&&(row.attempts||[]).length);$('#lab-remote-query').hidden=row.kind!=='vla_remote';$('#lab-csv').hidden=!row.attempts;$('#lab-csv').href='/api/lab/jobs/'+row.id+'/csv';
  const progress=evaluationProgress(row);renderProgress(row,progress);renderLiveView(row,active,progress);renderCallChart(row,progress,{refresh:refreshUsage});
  const aggregate=row.aggregate,summaryMetrics=aggregate?{
   unfinished:aggregate.unfinished,final_success_rate:aggregate.final_success_rate,completed_success_rate:aggregate.completed_success_rate,
   executed:aggregate.executed,planned:aggregate.planned,coverage_rate:aggregate.coverage_rate,valid_evaluations:aggregate.valid_evaluations,
   successes:aggregate.successes,cost_known_usd:aggregate.cost_known_usd,cost_unknown_attempts:aggregate.cost_unknown_attempts,
   request_records:aggregate.request_records,tokens:aggregate.tokens}:null;
  const summary=$('#lab-job-summary'),summaryKey=JSON.stringify([row.id,row.error,summaryMetrics,row.policy_id]);
  if(summaryKey!==jobSummaryKey){
   jobSummaryKey=summaryKey;summary.replaceChildren();if(row.error)summary.append(el('p',evidenceMessage(row.error)));
   if(row.aggregate){
    const a=row.aggregate,metrics=el('dl');metrics.className='lab-summary-grid';
    const metric=(label,value,note)=>{const item=el('div'),valueNode=el('dd',value),noteNode=note?el('p',note):null;item.append(el('dt',label),valueNode);if(noteNode)item.append(noteNode);if(label==='本次测评累计费用'){costMetricValue=valueNode;costMetricNote=noteNode;item.dataset.currencyHost='lab';}metrics.append(item);};
    metric('最终成功率',a.unfinished?'待完成':percentage(a.final_success_rate),`有效评价成功率 ${percentage(a.completed_success_rate)}`);
    metric('已执行 / 计划',`${a.executed??'未记录'} / ${a.planned}`,`计划覆盖率 ${percentage(a.coverage_rate)}`);
    metric('有效评价',String(a.valid_evaluations??'未记录'),`成功 ${a.successes} 次`);
    metric('本次测评累计费用',`${a.cost_known_usd??'未知'} USD`,`${a.cost_unknown_attempts??'未记录'} 次费用未知`);
    summary.append(metrics);const usage=el('div');usage.className='lab-usage-row';
    if(a.request_records)usage.append(el('span',`调用记录 ${a.request_records.known??'未记录'} / ${a.request_records.missing_attempts} 次缺失（可能含会话汇总）`));
    if(a.tokens)usage.append(el('span',`Token 已记录 ${a.tokens.total_tokens.known??'未知'} / ${a.tokens.total_tokens.missing_attempts} 次缺失`));
    if(usage.childNodes.length)summary.append(usage);
    updateLiveCost();
   }
   if(row.policy_id)summary.append(downloadLink('policies',row.policy_id,'下载训练策略'));
  }
  renderBenchmarkChart(row);
  evidenceView.update(row);
  publishLabJob(document,row);
  syncEvaluate();
  if(newlyLive)scheduleJobPoll(row.kind==='vla_remote'?15000:2000);
 }

function paintRetestBanner(row){
 const id=row?.retest_origin_job_id;
 const present=typeof id==='string'&&Boolean(id);
 retestBanner.hidden=!present;
 if(!present)return;
 retestBanner.dataset.mergeStatus=row.retest_merge_status||'pending';
 retestOriginLink.dataset.originJob=id;
 retestOriginLink.href='#/lab/job/'+encodeURIComponent(id)+'/progress';
 const count=row.retest_merged_attempt_count;
 const merged=Number.isInteger(count)&&count>0?'已回写 '+count+' 次执行到原测评。':'重测结果已回写到原测评。';
 const notes={
  merged:merged+' 原结果保留在子任务的历史尝试中。',
  partial:merged+' 其余执行未回写。',
  not_merged:'本次重测没有产生可回写的结果。',
  conflict:'本次重测未能回写。核对原测评后可重新发起重测。',
 };
 const note=notes[row.retest_merge_status]||'重测完成后，结果将回写到原测评的对应子任务。';
 if(retestMessage.textContent!==note)retestMessage.textContent=note;
}
function startRetest(row,endpoint,payload,legacyMessage){
 return act(async()=>{
  const created=await api('jobs/'+encodeURIComponent(row.id)+'/'+endpoint,payload);
  renderJob(created);
  tab('history');if(selectedJob)navigate('lab/job/'+encodeURIComponent(selectedJob.id)+'/'+(selectedJob.kind==='evaluation'?'progress':'analysis'));
  message(created.retest_origin_job_id?'已提交重测，完成后将更新原测评的对应子任务。':legacyMessage);
  scheduleJobPoll(2000);
  loadJobList().catch(error=>message('重测已创建，但历史列表刷新失败：'+error.message,true));
 });
}
function retestTask(row,task,{sourceAttemptIndex}={}){
 if(row.retest_origin_job_id||!task?.method_id||!task?.key)return;
 const merge=row.features?.retest_merge===true, sameSeed=Number.isInteger(task.seed);
 const exact=merge&&Number.isInteger(sourceAttemptIndex)&&sourceAttemptIndex>=0&&sameSeed;
 const submit=repeats=>{
  const payload={method_id:task.method_id,task_key:task.key};
  if(repeats!==undefined)payload.repeats=repeats;
  if((exact||!merge&&repeats!==undefined)&&sameSeed)payload.seed=task.seed;
  if(exact)payload.source_attempt_index=sourceAttemptIndex;
  return startRetest(row,'retest',payload,'已创建该任务的重测作业；原记录保留。');
 };
 if(!merge&&row.features?.task_repeats!==true)return submit();
 const scope=merge
  ?exact?'沿用种子 '+task.seed+'。结果回写当前执行，旧结果保留在历史尝试。':
   '沿用此任务已有的种子和执行次数。结果按执行位置回写原测评。'
  :sameSeed?'沿用原方法与种子 '+task.seed+'，每次从初始状态独立执行。':'沿用原方法及该任务已有的种子，对每个种子分别执行。';
 openRepeatRetest(document,{title:task.name||task.task_id||task.key,scope,fixedCount:merge&&!exact,onSubmit:submit});
}

function recordGroup(row){return isEvaluationJob(row)?'evaluation':'training';}
function groupJobs(){
 const ids=new Set(loadedJobs.map(row=>row.id));
 const rows=jobGroup==='evaluation'?reconcileRecordQueue(loadedJobs,getState()?.lab):loadedJobs;
 return rows.filter(row=>recordGroup(row)===jobGroup&&
  !(jobGroup==='evaluation'&&(row.status==='queued'||
   row.retest_merge_status==='merged'&&!jobLiveStatuses.has(row.status)&&ids.has(row.retest_origin_job_id))));
}
function evaluationQueueEntries(rows=loadedJobs){
 const scheduler=getState()?.lab;
 return queuedEvaluations(reconcileRecordQueue(rows,scheduler),scheduler?.pending_jobs);
}
function paintEvaluationQueue(){
 evaluationQueue.root.hidden=jobGroup!=='evaluation';
 if(!evaluationQueue.root.hidden)evaluationQueue.paint(evaluationQueueEntries(),selectedJob?.id);
}
function refreshEvaluationQueue(){
 const lab=getState()?.lab;
 if(!Array.isArray(lab?.pending_jobs))return;
 const key=JSON.stringify([lab.job_id,lab.status,lab.pending_jobs.map(job=>[job.id,job.queue_position])]);
 if(key===queueSnapshotKey)return;
 queueSnapshotKey=key;
 if(historyLoaded||loadedJobs.length)paintJobs();
 else paintEvaluationQueue();
 void loadJobList().catch(()=>{if(queueSnapshotKey===key)queueSnapshotKey=null;});
}
function currentRecordView(group=groupJobs()){
 return jobGroup==='evaluation'
  ?filterLabRecords(group,recordTools.filter(),jobFavorites)
  :{rows:group,groups:[{rows:group}],favoriteCount:0};
}
function visibleJobs(){return currentRecordView().rows;}
function paintRecordTools(group=groupJobs(),{rows,favoriteCount,totals}=currentRecordView(group)){
 recordTools.root.hidden=jobGroup!=='evaluation';
 if(recordTools.root.hidden)return;
 const outside=Boolean(selectedJob&&recordTools.filtered()&&!rows.some(row=>row.id===selectedJob.id));
 recordTools.paint({total:group.length,visible:rows.length,favorites:favoriteCount,outside,totals});
}
function jobDeletable(j){return Boolean(j)&&!jobLiveStatuses.has(j.status);}
function withRecentJobTitle(row){
 const prior=loadedJobs.find(job=>job.id===row.id);
 if(prior?.renamed_at&&Date.parse(prior.renamed_at)>(Date.parse(row.renamed_at)||0)){
  const merged={...row,display_name:prior.display_name,renamed_at:prior.renamed_at};
  const receipt=labResponseTimes.get(row);if(receipt)labResponseTimes.set(merged,receipt);
  return merged;
 }
 return row;
}
function syncJobSelection(){
 const eligible=visibleJobs().filter(jobDeletable),allowed=new Set(eligible.map(row=>row.id));
 for(const id of selectedJobs)if(!allowed.has(id))selectedJobs.delete(id);
 const firstBatch=eligible.slice(0,100),all=firstBatch.length>0&&firstBatch.every(job=>selectedJobs.has(job.id));
 jobDelete.disabled=!selectedJobs.size;jobSelectAll.disabled=!eligible.length;
 jobSelectAll.textContent=all?'清空所选':eligible.length>100?'选择前 100 条':'全选可删除';
}
function paintJobSelection(){
 syncJobSelection();
 for(const input of $('#lab-jobs').querySelectorAll('[data-job-select]'))input.checked=selectedJobs.has(input.dataset.jobSelect);
}
function clearJobDetail(){
 callChartAbort?.abort();callChartAbort=null;callChartRequest++;callChartContext=null;callChartJob=null;callChartData=null;callChartError=null;callChartLoading=false;callChartCache.clear();costMetricValue=null;costMetricNote=null;
 jobViewVersion++;selectedJob=null;paintRetestBanner(null);$('#lab-job-title').textContent=jobGroup==='evaluation'?'选择测评任务':'选择训练记录';
 jobMethods.update(null);
 $('#lab-job-state').hidden=true;$('#lab-job-summary').replaceChildren();evidenceView.update(null);$('#lab-export-evidence').hidden=true;$('#lab-export-evidence').closest('details').hidden=true;publishLabJob(document,null);
 $('#lab-benchmark-chart').replaceChildren();$('#lab-benchmark-chart').hidden=true;
 jobProgressKey='';jobSummaryKey='';benchmarkChartKey='';callChartPaintKey='';
 $('#lab-csv').hidden=true;$('#lab-resume').hidden=true;$('#lab-resume-note').hidden=true;$('#lab-stop').hidden=true;$('#lab-retest-failed').hidden=true;$('#lab-retest-all').hidden=true;$('#lab-remote-query').hidden=true;jobProgress.hidden=true;callChart.hidden=true;callChart.replaceChildren();stopLiveView();
}
async function openJob(id,changeRoute=false,{refreshUsage=false}={}){
 const version=++jobViewVersion;
 const sameRecordRoute=(window.location?.hash||'').startsWith('#/lab/job/'+encodeURIComponent(id)+'/');
 if(changeRoute&&!sameRecordRoute)navigate('lab/job/'+encodeURIComponent(id)+(jobGroup==='evaluation'?'/progress':'/analysis'));
 try{
  await updateJobDetail(id,version,{refreshUsage});
 }catch(error){if(version===jobViewVersion)message(error.message,true);}
}
function historyRoute(){
 return (window.location?.hash||'').match(/^#\/?lab\/(?:records$|job\/([\w.:-]+)(?:\/|$))/);
}
async function historyGet(path){
 try{return await api(path);}
 catch(error){
  if(error.cause?.name!=='TimeoutError'&&error.name!=='TypeError'&&![502,503,504].includes(error.status))throw error;
  // Only the record GET may retry. Never resubmit an execution or a mutation.
  return api(path);
 }
}
function jobDetail(id){
 if(!jobDetailRequests.has(id)){
  const transition=jobTransitionVersions.get(id);
  const request=historyGet('records/jobs/'+encodeURIComponent(id)+'?include_outcomes=true').then(row=>({row,transition}))
   .finally(()=>{if(jobDetailRequests.get(id)===request)jobDetailRequests.delete(id);});
  jobDetailRequests.set(id,request);
 }
 return jobDetailRequests.get(id);
}
async function updateJobDetail(id,version,{refreshUsage=false}={}){
 while(version===jobViewVersion){
  const {row,transition}=await jobDetail(id);
  if(version!==jobViewVersion)return;
  if(transition!==jobTransitionVersions.get(id))continue;
  renderJob(row,{refreshUsage});
  return;
 }
}
function applyJobTransition(row,id,version){
 if(row?.id!==id)throw Error('作业状态待确认，请刷新记录。');
 jobTransitionVersions.set(id,Symbol());
 jobDetailRequests.delete(id);
 const select=version===jobViewVersion&&selectedJob?.id===id;
 renderJob(row,{select});
 return select;
}
function loadJobList(){
 if(jobListRequest)return jobListRequest;
 const revision=jobRecordRevision;
 if(!historyLoaded&&!loadedJobs.length)$('#lab-jobs').replaceChildren(el('p','正在读取记录…'));
 $('#lab-jobs').setAttribute('aria-busy','true');
 jobListRequest=historyGet('records/jobs?view=summary').then(jobs=>{
  if(!Array.isArray(jobs))throw Error('服务返回了无效的记录列表。');
  const source=selectedJob&&jobs.find(row=>row.id===selectedJob.id);
  if(typeof source?.retest_merged_at==='string'&&
   (!selectedJob.retest_merged_at||source.retest_merged_at>selectedJob.retest_merged_at)){
   retestOriginRefresh={id:source.id,stamp:source.retest_merged_at};
  }
  const current=new Map(loadedJobs.map(row=>[row.id,row]));
  const rows=jobs.filter(row=>!deletedJobIds.has(row.id)).map(row=>{
   const prior=current.get(row.id);current.delete(row.id);
   // The selected detail is authoritative. A list fetched earlier also cannot
   // roll back an updated row or hide a newly created job.
   return prior&&(row.id===selectedJob?.id||(jobRecordRevisions.get(prior)||0)>revision)?prior:withRecentJobTitle(row);
  });
  for(const row of current.values())if((jobRecordRevisions.get(row)||0)>revision)rows.push(row);
  loadedJobs=rows.sort((a,b)=>(Date.parse(b.created_at)||0)-(Date.parse(a.created_at)||0));
  historyLoaded=true;historyUnreadable=false;paintJobs();syncEvaluate();
  return loadedJobs;
 }).catch(error=>{
  historyUnreadable=true;paintJobs();throw error;
 }).finally(()=>{
  jobListRequest=null;$('#lab-jobs').removeAttribute('aria-busy');
 });
 return jobListRequest;
}
async function refreshJobDetail(jobs,version,{refreshUsage=false}={}){
 if(version!==jobViewVersion)return;
 if(selectedJob&&!jobs.some(job=>job.id===selectedJob.id)){
  clearJobDetail();version=jobViewVersion;
 }
 const list=groupJobs(),latest=list.find(x=>jobLiveStatuses.has(x.status))||list[0]||
  (jobGroup==='evaluation'?evaluationQueueEntries(jobs)[0]?.job:null);
 const id=selectedJob?.id||latest?.id;
 if(!id){clearJobDetail();return;}
 await updateJobDetail(id,version,{refreshUsage});
}
async function readHistory({force=false}={}){
 const version=jobViewVersion,routeId=historyRoute()?.[1];
 if(!force&&historyLoaded&&!historyUnreadable&&!jobListRequest&&selectedJob)return;
 try{
  const jobs=historyLoaded&&!force&&!historyUnreadable&&!jobListRequest?loadedJobs:await loadJobList();
  if(historyPane.hidden||host.hidden||version!==jobViewVersion)return;
  if(routeId){
   if(force)await openJob(routeId,false,{refreshUsage:true});
  }else await refreshJobDetail(jobs,version,{refreshUsage:force});
 }catch(error){
  if(!historyPane.hidden&&!host.hidden){
   message(loadedJobs.length?'记录暂时无法刷新，已保留上次读取的列表。'+error.message:error.message,true);
  }
 }
}
function paintJobCard(row,j){
 const b=row.querySelector('[data-job-id]'),select=row.querySelector('[data-job-select]');
 const renameButton=row.querySelector('[data-job-rename]'),favoriteButton=row.querySelector('[data-job-favorite]');
 renderLabJobCard(b,j,labStatus(j.status),labJobLabel(j));
 const name=labJobName(j),evaluation=isEvaluationJob(j);
 select.disabled=!jobDeletable(j);select.setAttribute('aria-label',`选择 ${name}`);
 select.title=select.disabled?'运行、排队或待确认的记录暂不可删除。':'';
 renameButton.hidden=!evaluation;renameButton.setAttribute('aria-label',`重命名 ${name}`);
 favoriteButton.hidden=!evaluation;
 if(evaluation){
  const favorite=jobFavorites.has(j.id);
  favoriteButton.setAttribute('aria-pressed',String(favorite));
  favoriteButton.setAttribute('aria-label',`收藏 ${name}`);
  favoriteButton.title=favorite?'取消收藏':'收藏测评';
 }
 row.dataset.canRename=String(evaluation);
}
function jobButton(j){
 const row=el('div'),b=el('button'),select=el('input'),renameButton=el('button','重命名');
 const favoriteButton=createJobFavoriteButton(document);
 row.className='lab-job-row';row.dataset.jobRow=j.id;
 b.dataset.jobId=j.id;b.type='button';b.className='secondary';b.addEventListener('click',()=>openJob(j.id,true));
 select.type='checkbox';select.dataset.jobSelect=j.id;
 select.addEventListener('change',()=>{
  if(select.checked&&!selectedJobs.has(j.id)&&selectedJobs.size>=100){select.checked=false;message('每次最多管理 100 条记录。',true);return;}
  if(select.checked)selectedJobs.add(j.id);else selectedJobs.delete(j.id);syncJobSelection();
 });
 renameButton.type='button';renameButton.className='lab-job-rename';renameButton.dataset.jobRename='';
 renameButton.setAttribute('aria-haspopup','dialog');renameButton.setAttribute('aria-controls','lab-job-dialog');
 renameButton.addEventListener('click',()=>{const current=loadedJobs.find(row=>row.id===j.id);if(current)jobDialog.rename(current,renameButton);});
 favoriteButton.addEventListener('click',()=>{
  const favorite=!jobFavorites.has(j.id),focused=document.activeElement===favoriteButton;
  const saved=jobFavorites.set(j.id,favorite);
  paintJobs();
  if(focused){
   if(row.isConnected)favoriteButton.focus({preventScroll:true});
   else recordTools.focusView();
  }
  if(!saved)message('浏览器未允许保存收藏，此次更改仅在当前页面有效。');
 });
 row.append(select,b,renameButton,favoriteButton);paintJobCard(row,j);return row;
}
function paintJobs(){
 const list=jobList,group=groupJobs(),view=currentRecordView(group),{rows,groups}=view;
 paintEvaluationQueue();
 paintRecordTools(group,view);
 $('#lab-history-title').textContent=jobGroup==='evaluation'?'测评任务':'训练任务';
 for(const button of host.querySelectorAll('[data-record-kind]')){
  button.setAttribute('aria-pressed',String(button.dataset.recordKind===jobGroup));
 }
 if(!rows.length){
  const filtered=jobGroup==='evaluation'&&group.length&&recordTools.filtered();
  const favoritesOnly=filtered&&recordTools.filter().view==='favorites'&&!view.favoriteCount;
  const text=filtered?(favoritesOnly?'暂无收藏，点击记录右上角的星标即可加入。':'没有符合筛选条件的测评。'):
   historyUnreadable?'记录读取失败，请刷新重试。':jobGroup==='evaluation'?
   (evaluationQueueEntries().length?'暂无历史记录，排队测评见上方队列。':'暂无测评记录'):'暂无训练记录';
  if(list.firstElementChild?.dataset.emptyText!==text){
   const empty=el('div');empty.className='lab-record-empty';empty.dataset.emptyText=text;empty.append(el('p',text));
   if(filtered){
    const reset=el('button',favoritesOnly?'查看全部':'重置筛选');
    reset.type='button';reset.addEventListener('click',recordTools.reset);empty.append(reset);
   }
   list.replaceChildren(empty);
  }
 }else{
  paintLabRecordGroups(list,groups,(job,previous)=>{
   if(!previous)return jobButton(job);
   paintJobCard(previous,job);
   return previous;
  });
 }
 paintJobSelection();
}
const datasetPicker=$('#lab-train [name=dataset_id]'),trainSubmit=$('#lab-train button[type=submit]');
const datasetNotice=el('p'),originPicker=$('#lab-capture [name=training_origin]'),originNotice=el('p');
for(const [picker,notice] of [[datasetPicker,datasetNotice],[originPicker,originNotice]]){
 notice.className='lab-plan-config-feedback';notice.setAttribute('role','status');notice.hidden=true;
 picker.closest('label').after(notice);
}
let datasetRows=null,datasetListRequest=null,datasetDetailKey=null,datasetDetailRequest=null;
let datasetRevision=0,policyListRequest=null,originRequest=null;
trainSubmit.disabled=true;
function localNotice(node,value='',error=Boolean(value)){
 node.textContent=value;node.hidden=!value;node.dataset.error=String(error);
}
function installDatasets(rows){
 datasetRows=rows;
 selectOptions(datasetPicker,rows.map(row=>({id:row.id,name:`${row.count} 条 / ${row.id}`})));
 trainSubmit.disabled=!datasetPicker.value||datasetPicker.value!==datasetDetailKey;
}
function loadDatasets(){
 if(datasetListRequest)return datasetListRequest;
 const revision=datasetRevision;
 localNotice(datasetNotice,'正在读取数据集…',false);
 datasetListRequest=api('records/datasets').then(async rows=>{
  if(revision!==datasetRevision)return;
  if(!Array.isArray(rows))throw Error('服务未返回数据集列表。');
  installDatasets(rows);localNotice(datasetNotice);
  if(!$('[data-lab-pane=train]').hidden)await datasetInfo();
 }).catch(error=>{
  if(revision!==datasetRevision)return;
  localNotice(datasetNotice,(datasetRows?'已保留上次读取的数据集。':'')+error.message);
  if(!datasetRows)trainSubmit.disabled=true;
 }).finally(()=>{datasetListRequest=null;});
 return datasetListRequest;
}
function loadPolicies(){
 if(!policyListRequest)policyListRequest=api('records/policies').then(rows=>{
  if(!Array.isArray(rows))throw Error('服务未返回策略列表。');
  return rows;
 }).finally(()=>{policyListRequest=null;});
 return policyListRequest;
}
function datasetInfo(){
 const key=datasetPicker.value;
 if(datasetDetailRequest?.key===key)return datasetDetailRequest.promise;
 datasetDetailRequest?.controller.abort();
 datasetDetailRequest=null;
 if(key!==datasetDetailKey){
  datasetDetailKey=null;trainSubmit.disabled=true;
  selectOptions($('#lab-train [name=task_keys]'),[]);
 }
 if(!key)return;
 const request={key,controller:new AbortController()};
 datasetDetailRequest=request;
 request.promise=requestJson('/api/lab/records/datasets/'+encodeURIComponent(key),undefined,'GET',request.controller.signal).then(({data})=>{
  if(datasetDetailRequest!==request||datasetPicker.value!==key)return;
  const taskKeys=[...new Set(data.samples.map(sample=>`${sample.context.backend}/${sample.context.robot}/${sample.context.task_id}`))];
  $('#lab-train [name=selection_kind]').value=data.selection_kind;
  selectOptions($('#lab-train [name=task_keys]'),taskKeys.map(id=>({id})));
  datasetDetailKey=key;trainSubmit.disabled=false;localNotice(datasetNotice);
 }).catch(error=>{
  if(datasetDetailRequest===request&&datasetPicker.value===key)localNotice(datasetNotice,error.message);
 }).finally(()=>{if(datasetDetailRequest===request)datasetDetailRequest=null;});
 return request.promise;
}
async function selectImportedDataset(row){
 datasetRevision++;
 installDatasets([row,...(datasetRows||[]).filter(item=>item.id!==row.id)]);
 datasetPicker.value=row.id;
 await datasetInfo();
}
function loadOrigins(){
 if(originRequest)return originRequest;
 originRequest=Promise.all([loadPolicies(),loadJobList()]).then(([policies,jobs])=>{
  selectOptions(originPicker,[{id:'',name:'无'},...policies.map(row=>({id:row.id,name:'选择策略 / '+row.id})),
   ...jobs.filter(row=>row.kind==='vla_remote'&&row.status==='completed'&&row.artifact_ref)
    .map(row=>({id:row.id,name:'远程产物 / '+row.artifact_ref}))]);
  localNotice(originNotice);
 }).catch(error=>localNotice(originNotice,error.message)).finally(()=>{originRequest=null;});
 return originRequest;
}
originPicker.addEventListener('focus',loadOrigins);

async function refreshTraining(){
 const state=getState(),form=$('#lab-predict');
 if(state){form.elements.backend.value=state.backend?.engine_id||'';form.elements.robot.value=state.model||'';form.elements.task_id.value=state.evaluation?.task_id||'';}
 void loadDatasets();
 const policies=loadPolicies().then(rows=>{
  selectOptions($('#lab-policy'),rows);$('#lab-predict button[type=submit]').disabled=!rows.length;
  return policyInfo();
 });
 const results=await Promise.allSettled([policies,methods({preserveSelection:true})]);
 const failure=results.find(result=>result.status==='rejected');
 if(failure&&!$('[data-lab-pane=train]').hidden)throw failure.reason;
}
async function refreshRemote(){await methods({preserveSelection:true});}
function invalidatePlan({preserveSelection=false}={}){planGeneration++;if(!preserveSelection){plan=null;planRunnable=true;planLibrary.clearSelection();}$('#lab-plan-note').textContent='草稿配置已更新；生成新计划后再开始，已保存的计划不受影响。';coverage();}
function evaluationQueueActive(){
 return loadedJobs.some(row=>row.kind==='evaluation'&&jobLiveStatuses.has(row.status))||(selectedJob?.kind==='evaluation'&&jobLiveStatuses.has(selectedJob?.status))||Boolean(getState()?.lab?.active);
}
function evaluationBlocker(){
 if(planLibrary.editingConfiguration())return '请先保存或取消计划编辑。';
 const trainingLive=loadedJobs.some(row=>row.kind==='training'&&jobLiveStatuses.has(row.status))||(selectedJob?.kind==='training'&&jobLiveStatuses.has(selectedJob?.status));
 if(trainingLive)return '当前本地训练尚未结束；请等待或停止后再开始评测。';
 const pendingCount=Number(getState()?.lab?.pending_jobs?.length||0);
 if(pendingCount>=32)return '测评排队已满（最多 32 项），请等待部分作业完成后再加入队列。';
 return !plan?'请选择已生成的测评计划。':planLibrary.preflightBlocker()||(!planRunnable?'此计划没有可运行任务，请查看运行条件。':'');
}
function syncEvaluate(){
 const button=$('#lab-evaluate'),blocker=evaluationBlocker();
 button.textContent=evaluationQueueActive()?'加入测评队列':'开始独立评测';
 button.disabled=Boolean(blocker);button.setAttribute('aria-disabled',String(Boolean(blocker)));button.title=blocker;planLibrary.setLaunchHint(blocker);
}
function catalogContext(){return JSON.stringify([benchForm.elements.backend.value,benchForm.elements.protocol.value]);}
function taskSuite(item){return item.suite||item.scene_id;}
function scopedTaskInputs(){return taskList.querySelectorAll('[name=tasks]');}
function selectedTaskKeys(){return [...scopedTaskInputs()].filter(input=>input.checked).map(input=>input.value);}
function rememberTaskSelection(){
 if(!currentCatalog)return;
 const {draft}=currentCatalog;
 draft.selections.set(draft.suite,new Set(selectedTaskKeys()));
}
function renderTaskScope(){
 const {items,draft}=currentCatalog;
 const research=benchForm.elements.protocol.value===LIBERO_AGENT;
 const profile=research?liberoAgentProfile(currentCatalog.catalog):null;
 const rows=research?items.filter(item=>item.key===profile?.task_key&&taskSuite(item)===profile.suite):draft.suite?items.filter(item=>taskSuite(item)===draft.suite):items;
 const remembered=draft.selections.get(draft.suite);
 const labels=rows.map(item=>{
  const label=el('label');label.dataset.suite=taskSuite(item);
  const input=el('input');input.type='checkbox';input.name='tasks';input.value=item.key;
  input.checked=research||remembered===undefined||remembered.has(item.key);input.disabled=research;
  label.append(input,el('span',`${item.scene_name||item.scene_id} / ${item.name}`+(item.supported===false?' / 运行条件不足':'')));
  if(item.reason)label.title=item.reason;
  return label;
 });
 taskList.replaceChildren(...(labels.length?labels:[el('p','当前目录没有可用任务。')]));
 $('#lab-all').textContent=draft.suite?'全选当前套件':'全选全部套件';
}
function researchBudget(profile){
 const fields=benchForm.elements;
 const wall=profile?.wall_time_s;
 const pinnedWall=Number.isFinite(wall)&&wall>0&&wall<=7200;
 const steps=profile?.max_steps,pinnedSteps=Number.isSafeInteger(steps)&&steps>0;
 const fixed={max_wall_time_s:pinnedWall?wall:null,max_sim_time_s:pinnedWall?wall:null,max_steps:pinnedSteps?steps:null};
 fields.max_sim_time_s.closest('label').hidden=fields.protocol.value===LIBERO_AGENT;
 if(profile&&!priorResearchBudget)priorResearchBudget={record_video:fields.record_video.checked,
  ...Object.fromEntries(Object.keys(fixed).map(key=>[key,fields[key].value]))};
 for(const [key,value] of Object.entries(fixed)){
  fields[key].readOnly=value!==null;
  if(value!==null)fields[key].value=String(value);
  else if(priorResearchBudget)fields[key].value=priorResearchBudget[key];
 }
 fields.record_video.disabled=!!profile;
 if(profile)fields.record_video.checked=true;
 else if(priorResearchBudget){fields.record_video.checked=priorResearchBudget.record_video;priorResearchBudget=null;}
}
function coverage(){
 if(!$('#lab-adapter-panel').hidden){
  const ids=evaluationSetup?.methodIds()||[],known=new Map((methodState?.methods||[]).map(m=>[m.id,m]));
  officialAdapters.refresh(ids.map(id=>({id,name:known.get(id)?.name||'测评方法'})),benchForm.elements.backend.value);
 }
 const ready=currentCatalog!==null&&currentCatalog.context===catalogContext();
 const {backend,robot,protocol}=benchForm.elements;
 const context=ready?{backend:backend.value,robot:robot.value,protocol:protocol.value,catalog:currentCatalog.catalog}:{};
 const research=protocol.value===LIBERO_AGENT;
 const researchStatus=context.catalog?.protocols?.[LIBERO_AGENT];
 const profile=research?liberoAgentProfile(context.catalog):null;
 researchBudget(profile);
 const eligible=new Set((methodState?.methods||[]).filter(liberoAgentMethod).map(method=>method.id));
 for(const input of $('#lab-method-list').querySelectorAll('[name=method_ids]')){
  input.disabled=research&&!eligible.has(input.value);
  input.closest('.lab-method-card').hidden=input.disabled;
 }
 methodSelectAll.hidden=research;
 const chosenIds=new Set(evaluationSetup?.methodIds()||[]);
 const chosenMethods=(methodState?.methods||[]).filter(method=>chosenIds.has(method.id));
 taskHarnessRecommendation.update(context,chosenMethods);
 methodHarnessRecommendation.update(context);
 const total=ready?scopedTaskInputs().length:0;
 const selected=new Set(ready?selectedTaskKeys():[]);
 const selectedTasks=ready?currentCatalog.items.filter(item=>selected.has(item.key)):[];
 const count=selected.size;
 suiteField.disabled=research||!total;$('#lab-all').disabled=research||!total;$('#lab-none').disabled=research||!total;
 $('#lab-coverage').textContent=`已选 ${count} / ${total} 项任务`;
 const protocolWarning=research&&(!profile||researchStatus?.planning_available!==true)?
  researchStatus?.reason||'当前工作区无法准备 LIBERO-Agent 研究计划。':'';
 evaluationSetup?.refresh({tasks:count,selectedTasks,totalTasks:total,lockedSeed:profile?.seed??null,singleMethod:research,protocolWarning,
  official:protocol.value==='official-protocol',repeatEnabled:context.catalog?.features?.task_repeats===true});syncEvaluate();
}
 const checkMethod=(kind,body)=>api('methods/check/'+kind,body);
 const qwenRouterAvailable=method=>(method?.features??methodState?.features)?.qwen_code_router===true;
 const routerStrategiesAvailable=method=>(method?.features?.model_router_strategies??methodState?.features?.model_router_strategies)===true;
 const directTokenPriceAvailable=method=>(method?.features?.direct_token_price??methodState?.features?.direct_token_price)===true;
 let detailEditor=null;
 function renderMethodDetail(m,edit=false){
  detailEditor?.destroy();detailEditor=null;
  methodDetail.hidden=false;methodDetail.replaceChildren();methodDetail.dataset.methodId=m.id;methodDetail.dataset.mode=edit?'edit':'view';
  const head=el('div');head.className='lab-method-detail-head';const title=el('div');title.append(el('strong',edit?'编辑方法配置（派生新版本）':'方法完整配置'),el('span',`${m.name} / G${m.evolution_generation??0}`));const close=el('button','关闭');close.type='button';close.className='secondary';close.addEventListener('click',()=>document.dispatchEvent(new CustomEvent('tieract:back')));head.append(title,close);methodDetail.append(head);
  const facts=el('dl');facts.className='lab-method-facts';const fact=(label,value)=>{const item=el('div');item.append(el('dt',label),el('dd',String(value??'未记录')));facts.append(item);};
  fact('版本关系',m.parent_id?'从已有方法派生':'初始版本');fact('代次',`G${m.evolution_generation??0}`);fact('创建时间',m.created_at?new Date(m.created_at).toLocaleString():'未记录');fact('类型',m.uni_recipe_profile?.label||m.type||m.mode);fact('Harness / 模型',`${m.harness||'原生策略'} / ${methodModelLabel(m)}`);fact('模型版本状态',m.model_revision_status==='declared_unverified'?'声明未验证':'已记录');
  const versionInfo=el('details');versionInfo.className='lab-method-version';versionInfo.append(el('summary','版本信息'),facts);methodDetail.append(versionInfo);
  if(m.change_summary){const summary=el('p',`变更说明：${m.change_summary}`);summary.className='lab-method-change';versionInfo.append(summary);}
  const actions=el('div');actions.className='lab-method-actions';
  if(edit&&m.mode!=='subtask_router'){
   const editor=el('div');editor.className='lab-method-editor';
   const nameLabel=el('label','新版本名称'),nameInput=el('input');nameInput.id='lab-method-name';nameInput.value=m.name;nameInput.maxLength=120;nameLabel.append(nameInput);
   const changeLabel=el('label','变更说明（可选）'),changeInput=el('input');changeInput.id='lab-method-change';changeInput.maxLength=2000;changeLabel.append(changeInput);
   detailEditor=createLabMethodEditor({recipe:m.recipe,flags:m.credential_flags,sourceId:m.id,onCheck:checkMethod,
    allowLibero:methodState?.features?.uni_robot_agent_libero===true,allowQwenRouter:qwenRouterAvailable(m),allowRouterStrategies:routerStrategiesAvailable(m),allowDirectTokenPrice:directTokenPriceAvailable(m)});
   const save=el('button','保存为新版本');save.id='lab-method-derive-save';save.type='button';
   save.addEventListener('click',()=>act(async()=>{
    const name=nameInput.value.trim();if(!name)throw Error('请填写新版本名称。');
    const body=detailEditor.read(name);body.change_summary=changeInput.value.trim();
    const saved=await api('methods/'+encodeURIComponent(m.id)+'/derive',body);
    await methods();chooseSavedMethod(saved.id,m.id);renderMethodDetail(saved);message('已保存测评方法的新版本。');
   }));
   const cancel=el('button','取消');cancel.type='button';cancel.className='secondary';cancel.addEventListener('click',()=>renderMethodDetail(m));
   actions.append(save,cancel);editor.append(nameLabel,detailEditor.root,changeLabel,actions);methodDetail.append(editor);
  }else if(m.mode==='subtask_router'){
   const routeNote=el('p','子任务路由方法的阶段编排与候选绑定请在「路由决策」页面维护，并在对应候选方法或模型 API 目录管理凭据。');
   routeNote.className='lab-method-change';
   const gotoRouting=el('button','前往路由决策编辑');gotoRouting.type='button';gotoRouting.className='secondary';
   gotoRouting.addEventListener('click',()=>navigate('routing'));
   actions.append(gotoRouting);
   methodDetail.append(labMethodOverview(m.recipe),routeNote,actions);
  }else{
   const editButton=el('button','编辑并派生新版本');editButton.type='button';editButton.addEventListener('click',()=>renderMethodDetail(m,true));actions.append(editButton);
   methodDetail.append(labMethodOverview(m.recipe),labCredentialEditor(m,async keys=>{
    m.credential_flags=await api('methods/'+encodeURIComponent(m.id)+'/credentials',keys);
   }),actions);
  }
  navigate('lab/method/'+encodeURIComponent(m.id)+(edit&&m.mode!=='subtask_router'?'/edit':''));
 }
 let methodReadVersion=0;
 document.addEventListener('click',event=>{if(event.target.closest?.('.workspace-nav [data-page],[data-lab-tab],.page-back,[data-plan-step],.page-breadcrumb button'))methodReadVersion++;},true);
 async function openMethod(id,edit=false){const ticket=++methodReadVersion;const method=await api('methods/'+encodeURIComponent(id));if(ticket===methodReadVersion)renderMethodDetail(method,edit);}
 function chooseSavedMethod(id,source){
  for(const input of methodInputs()){if(input.value===source)input.checked=false;if(input.value===id)input.checked=true;}
  invalidatePlan();syncMethodSelection();
 }
 function methodInputs(){return [...host.querySelectorAll('[name=method_ids]')].filter(input=>!input.disabled);}
 function syncMethodSelection(){const inputs=methodInputs(),count=inputs.filter(input=>input.checked).length,all=inputs.length>0&&count===inputs.length;methodDelete.disabled=!count;methodDelete.textContent=methodDeleteArmed?`确认删除 ${count} 项`:'删除所选';methodDelete.dataset.armed=String(methodDeleteArmed);methodSelectAll.disabled=!inputs.length;methodSelectAll.textContent=all?'清空选择':'全选';}
 function resetMethodDeleteArm(){methodDeleteArmed=false;if(methodDeleteTimer!==null){clearTimeout(methodDeleteTimer);methodDeleteTimer=null;}syncMethodSelection();}
 async function methods({preserveSelection=false}={}){
  const list=$('#lab-method-list');
  try{
   methodState=await api('methods');captureEditor?.setLiberoAvailability(methodState.features?.uni_robot_agent_libero===true);
   captureEditor?.setQwenRouterAvailability(qwenRouterAvailable());
   detailEditor?.setQwenRouterAvailability(qwenRouterAvailable());
   captureEditor?.setRouterStrategyAvailability(routerStrategiesAvailable());
   detailEditor?.setRouterStrategyAvailability(routerStrategiesAvailable());
   captureEditor?.setDirectTokenPriceAvailability(directTokenPriceAvailable());
   detailEditor?.setDirectTokenPriceAvailability(directTokenPriceAvailable());
   const prior=new Set([...list.querySelectorAll('input:checked')].map(n=>n.value));const defaultMethod=prior.size?null:methodState.methods[0]?.id||null;list.replaceChildren();
   for(const m of methodState.methods){
    const card=el('article'),label=el('label'),input=el('input'),body=el('span');card.className='lab-method-card';card.dataset.methodId=m.id;label.title=m.id;input.type='checkbox';input.name='method_ids';input.value=m.id;input.checked=prior.has(m.id)||m.id===defaultMethod;
    body.append(el('strong',m.name),el('span',`G${m.evolution_generation??0} / ${m.uni_recipe_profile?.label||m.type} / ${m.harness||'原生策略'} / ${methodModelLabel(m)}`));label.append(input,body);
    const actions=el('div');actions.className='lab-method-actions';
    const view=el('button','查看完整配置');view.type='button';view.className='secondary';view.dataset.methodAction='view';view.addEventListener('click',()=>read(()=>openMethod(m.id)));
    const rebind=el('button','登记当前环境');rebind.type='button';rebind.className='secondary';rebind.dataset.methodAction='rebind';rebind.title='用相同动作配方为当前代码、提示和运行环境登记新版本';rebind.addEventListener('click',()=>act(async()=>{
     const detail=await api('methods/'+encodeURIComponent(m.id));const saved=await api(`methods/${encodeURIComponent(m.id)}/derive`,{name:m.name,change_summary:'当前代码、提示与运行环境重新登记；动作配方不变。',recipe:detail.recipe});
     await methods();const source=list.querySelector(`input[name=method_ids][value="${m.id}"]`),current=list.querySelector(`input[name=method_ids][value="${saved.id}"]`);if(source)source.checked=false;if(current)current.checked=true;invalidatePlan();coverage();message(saved.id===m.id?'该方法已是当前环境版本。':`已登记当前环境版本 ${saved.id}；请重新生成计划。`);
    }));
    if(m.mode!=='subtask_router'){
     const edit=el('button','编辑并派生');edit.type='button';edit.className='secondary';edit.dataset.methodAction='edit';edit.addEventListener('click',()=>read(()=>openMethod(m.id,true)));
     actions.append(view,edit,rebind);
    }else{
     actions.append(view,rebind);
    }
    card.append(label,actions);list.append(card);
   }
   if(!methodState.methods.length){list.append(el('p','尚无方法版本。'));$('#lab-capture-panel').open=true;methodDetail.hidden=true;}else if(!methodDetail.hidden&&!methodState.methods.some(m=>m.id===methodDetail.dataset.methodId)){methodDetail.hidden=true;}
   selectOptions($('#lab-policy-method'),[{id:'',name:'选择启用了路由的方法'},...methodState.methods.filter(m=>m.router?.length)]);
   selectOptions($('#lab-train [name=method_id]'),[{id:'',name:'不关联'},...methodState.methods]);selectOptions($('#lab-remote-submit [name=method_id]'),[{id:'',name:'不关联'},...methodState.methods]);
   if(defaultMethod)invalidatePlan({preserveSelection});else coverage();syncMethodSelection();
  }catch(e){methodState={methods:[]};list.replaceChildren();list.append(el('p','方法版本读取失败，请显式重试。'));selectOptions($('#lab-train [name=method_id]'),[{id:'',name:'不关联'}]);selectOptions($('#lab-remote-submit [name=method_id]'),[{id:'',name:'不关联'}]);syncMethodSelection();throw e;}
 }
 function renderProtocolStatus(cat,selected){
  const statuses=cat.protocols||{},select=benchForm.elements.protocol;
  const libero=benchForm.elements.backend.value==='libero',profile=liberoAgentProfile(cat);
  for(const option of select.options){
   const status=statuses[option.value],research=option.value===LIBERO_AGENT;
   if(selected===LIBERO_AGENT&&!research&&!status)continue;
   if(research)option.hidden=!libero;
   option.disabled=research?(!libero||status?.planning_available!==true||!profile):status?.planning_available===false;
   option.textContent=labProtocolLabel(option.value);
   if(option.disabled)option.textContent+='（当前不可用）';
   else if(status?.available===false)option.textContent+='（仅可准备计划）';
  }
  const current=statuses[selected],official=statuses['official-protocol'],runtime=cat.runtime||{},parts=[];
  if(runtime.profile)parts.push(`运行时 ${runtime.profile}${runtime.isaacsim_version?' / '+runtime.isaacsim_version:''}`);
  if(current?.runnable_items!=null&&current?.total_items!=null)parts.push(`当前协议可运行 ${current.runnable_items} / ${current.total_items} 项`);
  if(current?.reason)parts.push(current.reason);
  if(selected===LIBERO_AGENT){
   if(profile)parts.push(liberoAgentProfileLabel(profile));
   parts.push('请选择一份直连的 Qwen Code 测评方法。研究结果单独记录。');
   if(profile?.wall_time_s)parts.push(`墙钟时间上限 ${profile.wall_time_s} 秒，仿真按研究协议推进。`);
   if(current?.planning_available===true&&current?.available!==true)parts.push('当前仅可准备计划。请在开始前核对运行条件。');
  }else{
   if(selected==='platform-catalog'&&official?.planning_available===false&&official.reason)parts.push(`官方协议不可用：${official.reason}`);
   if(current?.available===false&&current?.planning_available!==false)parts.push('当前只能生成计划，不能开始评测；请先配置对应官方运行时。');
   if(selected==='platform-catalog'&&current?.available!==false)parts.push('平台目录结果不等价官方基准。');
   const research=statuses[LIBERO_AGENT];
   if(libero&&research?.planning_available===false&&research.reason)parts.push(`LIBERO-Agent 暂不可用。 ${research.reason}`);
  }
  const note=$('#lab-protocol-note');note.textContent=parts.join(' ');note.hidden=!note.textContent;note.dataset.level=current?.available===false?'warn':'info';
 }
 function disableUnsupportedBackend(engine){
  const option=benchForm.elements.backend?.querySelector?.(`option[value="${engine}"]`);
  if(option){option.disabled=true;option.hidden=true;}
 }
 function syncBackendCapabilities(){
  const features=getState()?.features;
  if(features?.libero_pro===false){
   disableUnsupportedBackend('libero_pro');
   if(benchForm.elements.backend?.value==='libero_pro')benchForm.elements.backend.value='libero';
  }
 }
 async function catalog({preserveSelection=false}={}){
  syncBackendCapabilities();
  const context=catalogContext(),ticket=++catalogVersion;
  const isCurrent=()=>ticket===catalogVersion&&context===catalogContext();
  const {backend,protocol,seeds,robot}=benchForm.elements;
  const engine=backend.value,requestedProtocol=protocol.value;
  rememberTaskSelection();
  invalidatePlan({preserveSelection});
  try{
   const cat=await api('catalog?backend='+encodeURIComponent(engine)+'&protocol='+requestedProtocol);
   if(!isCurrent())return;
   const status=cat.protocols?.[requestedProtocol];
   if(status?.planning_available===false&&requestedProtocol==='official-protocol'&&cat.protocols?.['platform-catalog']?.planning_available!==false){
    protocol.value='platform-catalog';seeds.value='42';renderProtocolStatus(cat,'platform-catalog');
    message(`${status.label||'官方协议评测'}当前不可用：${status.reason||'运行条件不足。'} 已切换为平台目录评测；平台结果不等价官方基准。`);
    await catalog({preserveSelection});return;
   }
   const suites=new Map();
   for(const item of cat.items){
    const id=taskSuite(item);
    if(id&&!suites.has(id))suites.set(id,engine==='libero_pro'||id==='libero_10'?item.scene_name||id:id);
   }
   const defaultSuite=(engine==='libero'||engine==='libero_pro')?(suites.keys().next().value||''):'';
   rememberTaskSelection();
   const draft=taskDrafts.get(context)||{suite:defaultSuite,selections:new Map()};
   const profile=requestedProtocol===LIBERO_AGENT?liberoAgentProfile(cat):null;
   if(profile)draft.suite=profile.suite;
   if(draft.suite&&!suites.has(draft.suite))draft.suite=defaultSuite;
   taskDrafts.set(context,draft);
   currentCatalog={context,items:cat.items,draft,catalog:cat};
   selectOptions(robot,cat.models.map(id=>({id})));
   $('#lab-catalog-scope').textContent=cat.error||cat.scope;
   $('#lab-seed-label').textContent=cat.seed_label||'种子';
   renderProtocolStatus(cat,requestedProtocol);
   $('#lab-adapter-panel').hidden=requestedProtocol!=='official-protocol';
   selectOptions(suiteField,[{id:'',name:'全部套件'},...[...suites].map(([id,name])=>({id,name}))]);
   suiteField.value=draft.suite;
   renderTaskScope();coverage();
  }catch(e){
   if(!isCurrent())return;
   currentCatalog=null;
   if(engine==='libero_pro'&&(e?.status===400||e?.status===404)){
    disableUnsupportedBackend('libero_pro');
    const unavailable='当前工作区未启用 LIBERO-Pro 后端，请选择其他仿真环境。';
    $('#lab-catalog-scope').textContent=unavailable;
    const option=el('option','当前环境未启用');option.value='';option.disabled=true;
    robot.replaceChildren(option);
    taskList.replaceChildren(el('p',unavailable));
    coverage();message(unavailable);return;
   }
   $('#lab-catalog-scope').textContent='任务目录读取失败，请刷新重试。';
   const option=el('option','机器人目录读取失败，请显式重试');option.value='';option.disabled=true;
   robot.replaceChildren(option);
   taskList.replaceChildren(el('p','任务目录读取失败，请显式重试。'));
   coverage();throw e;
  }
 }
 async function open(){
  const results=await Promise.allSettled([loadJobList(),methods({preserveSelection:true}),catalog({preserveSelection:true}),planLibrary.load()]);
  const failure=results.find(result=>result.status==='rejected');
  if(failure&&!$('[data-lab-pane=bench]').hidden)throw failure.reason;
 }
 async function references(){
  const data=await api('references'),host=$('#lab-reference-list');host.replaceChildren();
  if(data.discovery){
   const discovery=data.discovery,box=el('section'),head=el('div'),title=el('strong','来源自动核对'),summary=el('span');
   box.className='lab-reference-discovery';head.className='lab-reference-discovery-head';
   summary.textContent=discovery.status==='not_checked'?'等待首次后台核对':`核对 ${discovery.checked_at?new Date(discovery.checked_at).toLocaleString('zh-CN',{hour12:false}):'时间未记录'}`;
   head.append(title,summary);box.append(head);
   const note=el('p');note.textContent=discovery.status==='not_checked'?'现有参考表照常可用；后台完成首次核对后会显示来源哈希与变化。':`已核对 ${discovery.sources?.length||0} 个来源；来源变化只标记，不自动改写表格。`;box.append(note);
   if(discovery.sources?.length){
    const list=el('ul');list.className='lab-reference-sources';
    for(const source of discovery.sources){
     const item=el('li'),row=el('div'),status=el('span'),link=el('a',source.benchmark||source.id||'未命名来源');
     const statusLabels={baseline:'首次记录',changed:'来源有更新',unchanged:'无变化',error:'核对失败'};
     item.dataset.status=source.status||'unknown';row.className='lab-reference-source-head';
     status.className='lab-reference-source-status';status.textContent=statusLabels[source.status]||source.status||'未记录';
     link.href=source.url;link.target='_blank';link.rel='noopener';row.append(link,status);item.append(row);
     const facts=[source.http_status!=null?`HTTP ${source.http_status}`:null,source.sha256?`SHA-256 ${source.sha256.slice(0,12)}`:null,source.error].filter(Boolean);
     const detail=el('p');detail.textContent=facts.join(' / ')||'尚无核对证据';item.append(detail);
     const audit=el('details'),auditSummary=el('summary','核对证据'),auditText=el('p');
     auditText.className='lab-reference-audit';
     auditText.textContent=[`首次记录 ${source.first_seen_at||'未记录'}`,`最近变化 ${source.last_changed_at||'未记录'}`,`ETag ${source.etag||'未返回'}`,`Last-Modified ${source.last_modified||'未返回'}`].join('\n');
     audit.append(auditSummary,auditText);item.append(audit);list.append(item);
    }
    box.append(list);
   }
   host.append(box);
  }
  for(const g of data.groups){
   const section=el('section');section.append(el('h3',[g.benchmark,g.year,g.track].filter(Boolean).join(' / ')));
   const source=el('a',`官方来源 / ${g.version}`);source.href=g.source;source.target='_blank';source.rel='noopener';
   section.append(source,el('p',`核对 ${g.verified_at||data.verified_at}`));
   const table=el('table');if(g.columns.length>6)table.className='lab-reference-table';
   const head=el('tr');for(const c of g.columns)head.append(el('th',({method:'方法',team:'团队',model:'模型',harness:'Harness'})[c]||c));table.append(head);
   for(const r of g.rows){
    const row=el('tr');
    if(r.group){row.className='lab-reference-group';const cell=el('th',r.group);cell.colSpan=g.columns.length;row.append(cell);table.append(row);continue;}
    if(r.kind)row.dataset.kind=r.kind;
    for(const c of g.columns){const value=r[c],numeric=typeof value==='number'&&Number.isFinite(value);const cell=el('td',numeric?value.toLocaleString('en-US',{maximumFractionDigits:4,useGrouping:false}):String(value??'未记录'));if(numeric)cell.title=String(value);row.append(cell);}
    table.append(row);
   }
   const scroll=el('div');scroll.className='lab-reference-table-scroll';scroll.append(table);
   const details=el('details');details.append(el('summary','指标与协议'),el('p',g.protocol));
   section.append(scroll,details);host.append(section);
  }
 }

 document.querySelector('[data-page="lab"]')?.addEventListener('click',()=>{
  if(!historyRoute()&&!/^#\/?lab\/(?:training|train|remote|references)(?:$|\/)/.test(window.location?.hash||''))read(open);
 });
 $('#lab-guide').addEventListener('click',()=>{document.querySelector('[data-page=manual]')?.click();document.querySelector('#manual-topics [data-topic=training]')?.click();});
 function refreshVisible(){
  if(!historyPane.hidden||historyRoute())return readHistory({force:true});
  const pane=host.querySelector('[data-lab-pane]:not([hidden])')?.dataset.labPane;
  if(pane==='training')return openTraining(trainingPath,true);
  return read(({train:refreshTraining,remote:refreshRemote,references})[pane]||open);
 }
 $('#lab-refresh').addEventListener('click',refreshVisible);
 $('#lab-method-list').addEventListener('change',()=>resetMethodDeleteArm());
 methodSelectAll.addEventListener('click',()=>{const inputs=methodInputs(),all=inputs.length>0&&inputs.every(input=>input.checked);for(const input of inputs)input.checked=!all;resetMethodDeleteArm();invalidatePlan();coverage();});
 methodDelete.addEventListener('click',()=>{
  const ids=methodInputs().filter(input=>input.checked).map(input=>input.value);if(!ids.length)return;
  if(!methodDeleteArmed){methodDeleteArmed=true;syncMethodSelection();methodDeleteTimer=setTimeout(()=>{methodDeleteArmed=false;methodDeleteTimer=null;syncMethodSelection();},4000);return;}
  methodDeleteArmed=false;if(methodDeleteTimer!==null){clearTimeout(methodDeleteTimer);methodDeleteTimer=null;}syncMethodSelection();
  act(async()=>{const result=await api('methods/delete',{method_ids:ids});for(const input of methodInputs())input.checked=false;if(ids.includes(methodDetail.dataset.methodId)){methodDetail.hidden=true;methodDetail.replaceChildren();}invalidatePlan();await methods();message(`已从测评方法库移除 ${result.deleted.length} 个版本。`);});
 });
 for(const button of host.querySelectorAll('[data-record-kind]'))button.addEventListener('click',()=>{
  if(jobGroup===button.dataset.recordKind)return;
  jobGroup=button.dataset.recordKind;selectedJobs.clear();clearJobDetail();paintJobs();
  const first=visibleJobs()[0]||groupJobs()[0]||
   (jobGroup==='evaluation'?evaluationQueueEntries()[0]?.job:null);
  if(first)openJob(first.id,true);
  else navigate('lab/records');
 });
 jobSelectAll.addEventListener('click',()=>{
  const selectable=visibleJobs().filter(jobDeletable).slice(0,100);
  const all=selectable.length>0&&selectable.every(job=>selectedJobs.has(job.id));selectedJobs.clear();
  if(!all)for(const job of selectable)selectedJobs.add(job.id);
  paintJobSelection();
 });
 jobDelete.addEventListener('click',()=>jobDialog.remove(visibleJobs().filter(row=>selectedJobs.has(row.id)&&jobDeletable(row)),jobDelete));
 $('#lab-import-runs').addEventListener('submit',e=>{e.preventDefault();act(async()=>{const runs=formObject(e.currentTarget).runs.split(/\s+/).filter(Boolean);const row=await api('datasets/from-runs',{run_ids:runs});await selectImportedDataset(row);message(`已导入 ${row.count} 条样本。`);});});
 $('#lab-file').addEventListener('change',e=>act(async()=>{const file=e.target.files[0];if(!file)return;if(file.size>8*1024*1024)throw Error('JSON 文件最多 8 MiB。');const row=await api('datasets',datasetPayload(await file.text()));await selectImportedDataset(row);message(`已导入 ${row.count} 条样本；外部证据来源未经平台验证。`);}));
 $('#lab-train').addEventListener('submit',e=>{e.preventDefault();const form=e.currentTarget;act(async()=>{const body=formObject(form);body.method_id=body.method_id||null;body.task_keys=[...form.querySelectorAll('[name=task_keys] option:checked')].map(n=>n.value);if(!body.task_keys.length)body.task_keys=null;for(const k of ['seed','holdout_fraction','reward_weight','cost_weight','time_weight'])body[k]=Number(body[k]);renderJob(await api('train',body));void loadJobList().catch(error=>message('历史列表刷新失败：'+error.message,true));tab('history');if(selectedJob)navigate('lab/job/'+encodeURIComponent(selectedJob.id)+'/'+(selectedJob.kind==='evaluation'?'progress':'analysis'));});});
 datasetPicker.addEventListener('change',()=>void datasetInfo());
 $('#lab-policy').addEventListener('change',()=>act(policyInfo));
 const predictionBody=()=>{const f=formObject($('#lab-predict'));return {context:{backend:f.backend,robot:f.robot,task_id:f.task_id},actions:f.actions.split(/\s+/).filter(Boolean)};};
 $('#lab-predict').addEventListener('submit',e=>{e.preventDefault();act(async()=>{const result=await api(`policies/${$('#lab-policy').value}/predict`,predictionBody());$('#lab-prediction').textContent=`选择 ${result.action} / ${result.context_seen?'已见上下文':'全局估计'}`;});});
 function resetPolicyRouter(){router=null;$('#lab-adopt').disabled=true;$('#lab-adoption-note').hidden=true;}
 $('#lab-policy-method').addEventListener('change',resetPolicyRouter);
 $('#lab-policy').addEventListener('change',resetPolicyRouter);
 $('#lab-router-current').addEventListener('click',()=>act(async()=>{
  const mid=$('#lab-policy-method').value;if(!mid)throw Error('请先选择启用了路由的测评方法。');
  const selectedPolicy=$('#lab-policy').value,data=await api('router?method_id='+encodeURIComponent(mid));
  if($('#lab-policy-method').value!==mid||$('#lab-policy').value!==selectedPolicy)return;
  router=data;$('#lab-predict [name=actions]').value=router.router.targets.map(t=>t.id).join('\n');
  $('#lab-adopt').disabled=policy?.selection_kind!=='router_target';$('#lab-adoption-note').hidden=false;
 }));
 $('#lab-adopt').addEventListener('click',()=>act(async()=>{
  const mid=$('#lab-policy-method').value;
  if(!router||router.method_id!==mid)throw Error('请重新读取此方法的路由目标。');
  const result=await api('policies/'+encodeURIComponent($('#lab-policy').value)+'/adopt',{...predictionBody(),method_id:mid,router_hash:router.hash});
  resetPolicyRouter();await methods();$('#lab-policy-method').value=result.method.id;message('已采用 '+result.selected+' 的权重，保存为独立测评方法。');
 }));
 let captureEditor;
 function newCaptureEditor(presetHarness){
  captureEditor?.destroy();captureEditor=createLabMethodEditor({onCheck:checkMethod,presetHarness,
   allowLibero:presetHarness===uniLiberoHarness||methodState?.features?.uni_robot_agent_libero===true,
   allowQwenRouter:qwenRouterAvailable(),allowRouterStrategies:routerStrategiesAvailable(),allowDirectTokenPrice:directTokenPriceAvailable()});
  $('#lab-capture-editor').replaceChildren(captureEditor.root);
 }
 newCaptureEditor();
 $('#lab-capture').addEventListener('submit',e=>{e.preventDefault();const f=e.currentTarget;act(async()=>{
  const name=f.elements.name.value.trim();if(!name)throw Error('请填写测评方法名称。');
  const body=captureEditor.read(name),origin=f.elements.training_origin.value;
  if(origin)body[origin.startsWith('policy-')?'training_policy_id':'training_job_id']=origin;
  const saved=await api('methods',body);newCaptureEditor();f.elements.name.value='';f.elements.training_origin.value='';
  await methods();chooseSavedMethod(saved.id);renderMethodDetail(saved);message('已保存，可在测评计划中选择此方法。');
 });});
 document.addEventListener('tieract:configure-libero-harness',()=>{
  newCaptureEditor(uniLiberoHarness);
  $('#lab-capture [name=name]').value='uni-robot-agent / LIBERO';
  const {backend,protocol,seeds}=benchForm.elements;
  backend.value='libero';protocol.value='platform-catalog';seeds.value='42';
  readCatalog();
 });
 function readCatalog(){
  const {backend,protocol,seeds}=benchForm.elements,research=protocol.querySelector(`option[value="${LIBERO_AGENT}"]`);
  research.hidden=backend.value!=='libero';
  if(research.hidden){
   research.disabled=true;
   if(protocol.value===LIBERO_AGENT){protocol.value='platform-catalog';seeds.value='42';}
  }else if(currentCatalog?.catalog?.backend!=='libero')research.disabled=true;
  if(currentCatalog?.context!==catalogContext()){
   rememberTaskSelection();
   currentCatalog=null;
   taskList.replaceChildren(el('p','正在读取任务目录…'));
  }
  invalidatePlan();
  read(()=>catalog());
 }
 $('#lab-bench [name=backend]').addEventListener('change',readCatalog);
 $('#lab-bench [name=protocol]').addEventListener('change',()=>{
  const {seeds,protocol}=benchForm.elements;
  if(protocol.value!==LIBERO_AGENT)seeds.value=protocol.value==='official-protocol'?'0':'42';
  readCatalog();
 });
 const onBenchFormEdit=event=>{
  if(!['backend','protocol'].includes(event.target.name)&&event.target!==suiteField&&!event.target.hasAttribute('data-lab-repeat'))invalidatePlan();
 };
 benchForm.addEventListener('input',onBenchFormEdit);
 benchForm.addEventListener('change',onBenchFormEdit);
 suiteField.addEventListener('change',()=>{
  if(currentCatalog?.context!==catalogContext())return;
  rememberTaskSelection();
  currentCatalog.draft.suite=suiteField.value;
  renderTaskScope();invalidatePlan();
 });
 for(const [id,checked] of [['lab-all',true],['lab-none',false]])$('#'+id).addEventListener('click',()=>{
  if(currentCatalog?.context!==catalogContext())return;
  for(const input of scopedTaskInputs())input.checked=checked;
  invalidatePlan();
 });
 function benchPayload(f){
  const tasks=currentCatalog?.context===catalogContext()?selectedTaskKeys():[];
  if(!tasks.length)throw Error('请在当前套件中至少选择一项任务。');
  const b=formObject(f);
  b.method_ids=evaluationSetup.methodIds();b.execution_order='method_first';b.seeds=parseSeeds(b.seeds);b.tasks=tasks;
  if(currentCatalog.catalog.features?.task_repeats===true)Object.assign(b,evaluationSetup.repeats());
  if(b.protocol===LIBERO_AGENT){
   const catalog=currentCatalog?.catalog,status=catalog?.protocols?.[LIBERO_AGENT],profile=liberoAgentProfile(catalog);
   if(b.backend!=='libero'||b.robot!=='panda'||status?.planning_available!==true||!profile)throw Error('LIBERO-Agent 研究协议的运行条件尚未确认。');
   if(b.method_ids.length!==1||!methodState?.methods.some(method=>method.id===b.method_ids[0]&&liberoAgentMethod(method)))
    throw Error('请选择一份直连的 Qwen Code 测评方法。');
   if(tasks.length!==1||tasks[0]!==profile.task_key||b.seeds.length!==1||b.seeds[0]!==profile.seed)
    throw Error('研究计划须使用协议指定的任务、初始状态和种子。');
  }
  b.official_adapters=b.protocol==='official-protocol'?officialAdapters.read(b.method_ids,b.backend):{};
  b.record_video=f.elements.record_video.checked;
  for(const k of ['max_steps','max_sim_time_s','max_wall_time_s'])b[k]=Number(b[k]);
  return b;
 }
 async function freezePlan(f){
  const generation=planGeneration;let frozen;
  try{frozen=await api('plans',benchPayload(f));}
  catch(error){if(/登记新版本|不一致/.test(error.message||''))throw Error('所选方法版本早于当前评测环境；请在方法卡片点击「登记当前环境」，然后重新生成计划。');throw error;}
  if(generation!==planGeneration){planLibrary.add(frozen,{select:false});message('生成期间配置已变化；计划已保存，但未选中。请核对后选择。',true);syncEvaluate();return null;}
  planLibrary.add(frozen);const blocked=frozen.attempts.filter(x=>x.supported===false).length;
  $('#lab-plan-note').textContent=`已保存计划：${frozen.selected_count} 项任务，${frozen.attempts.length} 次执行。`;
  if(!planRunnable){$('#lab-plan-note').textContent+=' 没有可运行尝试，请查看计划中的运行条件。';message('计划已保存，但当前运行条件不足。');}
  else message(blocked?`计划已保存并选中，${blocked} 次执行的运行条件不足。`:'计划已保存并选中，可直接开始测评。');
  planBuilder.open=false;navigate('lab/plan/'+encodeURIComponent(frozen.id));syncEvaluate();return frozen;
 }
 $('#lab-bench').addEventListener('submit',e=>{e.preventDefault();const f=e.currentTarget;act(async()=>{await freezePlan(f);});});
 $('#lab-evaluate').addEventListener('click',()=>act(async()=>{
  const button=$('#lab-evaluate'),blocker=evaluationBlocker();if(blocker){message(blocker);return;}
  const frozen=plan;
  try{
   button.disabled=true;button.textContent='正在创建测评…';message('正在按所选计划创建测评…');
   const name=planLibrary.launchName();
   const row=await api('evaluate',name?{plan_id:frozen.id,name}:{plan_id:frozen.id});renderJob(row);
   tab('history');if(selectedJob)navigate('lab/job/'+encodeURIComponent(selectedJob.id)+'/'+(selectedJob.kind==='evaluation'?'progress':'analysis'));message('测评已创建；正在等待运行环境。');
   loadJobList().catch(error=>message('测评已创建，但记录刷新失败：'+error.message,true));
  }catch(error){
   if(error.preflight)planLibrary.revealPreflight(frozen.id,error.preflight);
   throw error;
  }finally{button.textContent='开始测评';syncEvaluate();}
 }));
 $('#lab-official').addEventListener('click',()=>document.querySelector('[data-page=benchmarks]')?.click());
 $('#lab-stop').addEventListener('click',async()=>{
  const job=selectedJob,version=jobViewVersion;
  if(!job||pendingStops.has(job.id)||!jobLiveStatuses.has(job.status)||job.status==='cancelling')return;
  const {id,kind}=job;
  pendingStops.add(id);$('#lab-stop').disabled=true;
  try{
   message('正在停止，等待所属执行器释放。');
   const row=await api(kind==='vla_remote'?`vla/jobs/${id}/cancel`:`jobs/${id}/stop`,{});
   if(applyJobTransition(row,id,version))message('');
  }catch(e){if(version===jobViewVersion)message(e.message+' 可刷新作业状态，不自动重复停止请求。',true);}
  finally{
   pendingStops.delete(id);
   if(selectedJob?.id===id)$('#lab-stop').disabled=selectedJob.status==='cancelling';
  }
 });
 $('#lab-retest-failed').addEventListener('click',()=>{
  if(selectedJob)startRetest(selectedJob,'retest-failed',{},'已创建报错任务重测作业；原记录保留。');
 });
 let resumePending=false;
 $('#lab-resume').addEventListener('click',()=>{
  if(resumePending||!resumeSummary(selectedJob).available)return;
  const id=selectedJob.id,version=jobViewVersion;
  act(async()=>{
   resumePending=true;$('#lab-resume').disabled=true;
   try{
    const resumed=await api(`jobs/${id}/resume`,{});
    if(!applyJobTransition(resumed,id,version))return;
    tab('history');navigate('lab/job/'+encodeURIComponent(id)+'/progress');
    message('已继续测评；已结束结果和停止前的执行记录均保留。');scheduleJobPoll(1000);
   }
   finally{resumePending=false;$('#lab-resume').disabled=false;}
  });
 });
 $('#lab-retest-all').addEventListener('click',()=>{
  if(selectedJob)startRetest(selectedJob,'retest-all',{},'已创建全部任务重测作业；原记录保留。');
 });
 $('#lab-remote-query').addEventListener('click',()=>act(async()=>renderJob(await api(`vla/jobs/${selectedJob.id}/query`,{}))));
 $('#lab-remote-config').addEventListener('submit',e=>{e.preventDefault();const form=e.currentTarget;act(async()=>{await api('vla/config',formObject(form));form.elements.api_key.value='';remoteCapabilities=await api('vla/readiness',{});remoteConnected=true;$('#lab-remote-capabilities').innerHTML=evidenceMarkup(remoteCapabilities);remoteAvailability();message('训练服务协议已就绪。');});});
 $('#lab-remote-submit').addEventListener('submit',e=>{e.preventDefault();const form=e.currentTarget;act(async()=>{const b=formObject(form);b.method_id=b.method_id||null;b.task_keys=b.task_keys.split(/\s+/).filter(Boolean);b.parameters=b.parameters.trim()?JSON.parse(b.parameters):{};b.epochs=Number(b.epochs);b.seed=Number(b.seed);$('#lab-remote-start').disabled=true;try{renderJob(await api('vla/jobs',b));tab('history');if(selectedJob)navigate('lab/job/'+encodeURIComponent(selectedJob.id)+'/'+(selectedJob.kind==='evaluation'?'progress':'analysis'));}finally{void loadJobList().catch(error=>message('历史列表刷新失败：'+error.message,true));remoteAvailability();}});});
 function remoteAvailability(){const type=$('#lab-remote-submit [name=training_type]').value;$('#lab-remote-start').disabled=!remoteConnected||!remoteCapabilities?.training_types?.includes(type);}
 $('#lab-remote-config').addEventListener('input',()=>{remoteConnected=false;remoteCapabilities=null;remoteAvailability();});
 $('#lab-remote-submit [name=training_type]').addEventListener('change',remoteAvailability);
 function scheduleJobPoll(delay){
  if(timer!==null)clearTimeout(timer);
  timer=setTimeout(poll,delay);
 }
 async function poll(){
  timer=null;
  const version=jobViewVersion,id=selectedJob?.id;
  const live=selectedJob?.kind!=='vla_remote'&&['queued','loading','running','cancelling'].includes(selectedJob?.status);
  const remoteLive=remoteConnected&&selectedJob?.kind==='vla_remote'&&['queued','running','unconfirmed'].includes(selectedJob?.status);
  if(!host.hidden&&!historyPane.hidden&&!document.hidden&&jobGroup==='evaluation')refreshEvaluationQueue();
  const refreshOrigin=id&&retestOriginRefresh?.id===id&&
   (!selectedJob?.retest_merged_at||selectedJob.retest_merged_at<retestOriginRefresh.stamp);
  if(!host.hidden&&!document.hidden&&id&&!busy&&(live||remoteLive||refreshOrigin)){
   try{
    if(remoteLive){
     const transition=jobTransitionVersions.get(id),value=await api(`vla/jobs/${id}/query`,{});
     if(version===jobViewVersion&&selectedJob?.id===id&&transition===jobTransitionVersions.get(id))renderJob(value);
    }else await updateJobDetail(id,version,{refreshUsage:refreshOrigin});
   }
   catch(e){if(version===jobViewVersion)message(e.message,true);}
  }else if(!host.hidden&&!document.hidden&&id&&!busy&&callChartError&&selectedJob.kind==='evaluation'){
   renderCallChart(selectedJob,evaluationProgress(selectedJob));
  }
  if(timer===null)scheduleJobPoll(selectedJob?.kind==='vla_remote'?15000:jobLiveStatuses.has(selectedJob?.status)?2000:
   !host.hidden&&!historyPane.hidden&&jobGroup==='evaluation'?5000:selectedJob?30000:5000);
 }
 timer=setTimeout(poll,5000);
 window.addEventListener('pagehide',()=>{if(timer!==null){clearTimeout(timer);timer=null;}callChartAbort?.abort();stopLiveView();});
 window.addEventListener('pageshow',()=>{if(timer===null)scheduleJobPoll(1000);});
 installLiveEvalEvidence(document,host,workspaceFetch);
 document.addEventListener('tieract:open-lab-page',event=>{
  const {kind,id,edit=false}=event.detail||{};
  if(kind==='method')read(()=>openMethod(id,edit));
  if(kind==='plan')planLibrary.select(id);
  if(kind==='job')openJob(id);
 });
 return {refresh:refreshVisible,tab};
}


export function initLabDeepLinks({win=window,doc=document}={}){
 const supported=new Set(['lab','skills','manual']);
 const read=()=>{const page=win.location.hash.slice(1);if(supported.has(page))doc.querySelector(`[data-page="${page}"]`)?.click();};
 const bindings=[];
 for(const button of doc.querySelectorAll('[data-page]')){
  const onClick=()=>{const page=button.dataset.page,prior=win.location.hash.slice(1);if(supported.has(page)||supported.has(prior))win.history.replaceState(win.history.state,'',win.location.pathname+win.location.search+(supported.has(page)?'#'+page:''));};
  button.addEventListener('click',onClick);bindings.push([button,onClick]);
 }
 win.addEventListener('hashchange',read);read();
 return ()=>{win.removeEventListener('hashchange',read);for(const [button,listener]of bindings)button.removeEventListener('click',listener);};
}
