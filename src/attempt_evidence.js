import {callOutputState,publicJournalEvent,publicOutputText,publicSummaryText,roundPublicEvidence} from './call_output.js';
import {evidenceMarkup, evidenceMessage} from './evidence_values.js';
import {taskGraphMarkup} from './task_graph.js';

export const escapeText = value => String(value ?? '').replace(/[&<>"']/g, char =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'})[char]);
export const list = value => Array.isArray(value) ? value : [];
const numeric = value => typeof value === 'number' && Number.isFinite(value);
export const count = value => numeric(value) ? value.toLocaleString('zh-CN') : '未记录';
export const duration = value => !numeric(value) || value < 0 ? '' : value < 1
  ? `${Math.round(value * 1000)} 毫秒` : value < 60 ? `${value.toFixed(2)} 秒` : `${Math.floor(value / 60)} 分 ${Math.floor(value % 60)} 秒`;
const clock = value => typeof value === 'string' && Number.isFinite(Date.parse(value))
  ? new Date(value).toLocaleTimeString('zh-CN', {hour12:false}) : '';
const toolNames = {
  observe:'观察场景', arm_step:'机械臂控制', execute_action:'执行动作', move_tcp:'移动末端',
  actor_act:'调用动作策略', actor_status:'查询策略进度', actor_poll:'查询策略结果',
  policy_chunk:'执行动作序列', run_policy:'运行策略', update_plan:'更新任务计划',
  verify_task:'请求任务验收', finish:'结束任务', call_tool:'调用外部工具',
  gripper:'控制夹爪', get_status:'查询环境状态', wait:'等待',
};
export const toolTitle = name => Object.hasOwn(toolNames, name) ? toolNames[name] : name || '工具名称未保存';
const stepNames = {
  action:'模型动作', agent_action:'智能体动作', policy_action:'策略动作', execution:'仿真执行反馈',
  execution_error:'动作执行异常', plan:'计划更新', completion_verification:'完成核验',
  task_evaluation:'任务评价', observation_recovery:'重新采集观察', recovery_observation:'恢复后的观察',
  recovery_replan:'恢复后重新规划', recovery_retry:'再次执行', recovery_complete:'恢复完成',
  recovery_skipped:'恢复未启动', recovery_exhausted:'恢复已达上限', decision_result:'决策反馈',
  selection:'动作选择', error:'运行异常', verification:'环境核验', tool_candidate:'候选工具',
  policy_chunk:'动作序列执行', transition:'状态变化', replan_trigger:'重新规划',
  harness_event:'执行框架事件',
};
const fieldNames = {
  instruction:'执行指令', task_instruction:'任务指令', active_groups:'参与的机械臂',
  max_chunks:'动作段上限', actions_per_chunk:'每段动作数', task_progress:'任务进展',
  currently_attempting:'正在执行', remaining:'待完成', verified_completed:'已核验步骤',
  arms:'机械臂指令', left:'左臂', right:'右臂', robot_id:'机械臂', robot_name:'机器人',
  observation_id:'观察序号', generation:'场景代次', progress:'进度', actual_tcp:'实测末端位姿',
  pose_target:'目标位姿', position_m:'位置（米）', quaternion_wxyz:'四元数（w、x、y、z）',
  joint_positions_rad:'关节角（弧度）', joint_names:'关节名称', target_open_fraction:'夹爪目标开度',
  dpos:'位移增量', dpos_m:'位移增量（米）', drot:'旋转增量', duration_s:'指令时长（秒）',
  submitted:'已提交指令', acknowledged:'确认动作', replan_required:'需要重新规划',
  recovered_observation:'已重新观察', status:'状态', checks:'验收检查',
};
const states = {
  running:['进行中','blue'], complete:['已结束','neutral'], completed:['已结束','neutral'],
  round_complete:['已结束','neutral'], returned:['已返回','neutral'], verified:['验收通过','green'],
  error:['异常','red'], failed:['未通过','red'], rejected:['已拒绝','red'], blocked:['无法继续','amber'],
  pending:['等待返回','blue'], queued:['已排队','blue'], waiting:['等待返回','blue'], in_progress:['执行中','blue'],
  cancelled:['已停止','amber'], stopped:['已停止','amber'], limit:['达到时限','amber'],
  interrupted:['已中断','amber'], replan:['重新规划','amber'], unverified:['未通过验收','amber'],
  model_done:['模型自报完成','neutral'], unmeasured:['历史记录','neutral'],
};
export const roundState = status => Object.hasOwn(states, status) ? states[status] : ['状态未记录','neutral'];
export const badge = (text, tone='neutral') => `<span class="attempt-badge" data-tone="${tone}">${escapeText(text)}</span>`;
const placeholder = text => `<p class="attempt-muted">${escapeText(text)}</p>`;
const fact = (title, value) => `<div><dt>${title}</dt><dd>${escapeText(value)}</dd></div>`;
const details = (title, content, key) =>
  `<details class="attempt-disclosure" data-disclosure="${escapeText(key)}"><summary>${escapeText(title)}</summary>${content}</details>`;
const recordLink = run => '/api/runs/' + encodeURIComponent(run) + '/download';
const values = (value, download) => `<div class="attempt-values">${evidenceMarkup(value, {download, labels:fieldNames, detail:true})}</div>`;
const nonempty = value => value != null && value !== '' &&
  (typeof value !== 'object' || Object.keys(value).length > 0);
const asObject = value => value && typeof value === 'object' && !Array.isArray(value) ? value : null;

function prose(content, download, key) {
  if (typeof content !== 'string' || /^\s*(?:\{[\s\S]*\}|\[[\s\S]*\]|```json\b)/i.test(content)) {
    return values(content, download);
  }
  const full = `<p class="attempt-prose">${escapeText(content)}</p>`;
  if (content.length <= 700 && content.split('\n').length < 8) return full;
  const intro = content.split('\n').slice(0, 7).join('\n').slice(0, 650);
  return `<div class="attempt-long-text"><p class="attempt-prose attempt-text-preview">${escapeText(intro)}…</p>${details('展开全文', full, key)}</div>`;
}

function inputMetadata(call) {
  const context = call.context_policy || {};
  const entries = [
    ['输入 Token', call.input_tokens],
    ['随请求估计的图像数', context.estimated_image_count],
    ['裁剪后上下文估算', context.estimated_tokens_after],
  ].filter(([,value]) => numeric(value));
  const facts = entries.length ? `<dl class="attempt-inline-facts">${entries.map(([label,value]) => fact(label,count(value))).join('')}</dl>` : '';
  return facts + placeholder(context.truncated === true
    ? '这次请求裁剪过上下文。完整提示词未归档。'
    : '已记录请求用量与配置。完整模型提示词未归档。');
}

const resultStatus = (tool, row, active) => {
  const result = tool.receipt?.data?.result;
  if (tool.receipt?.event === 'tool_error' || result?.replan_required) return ['工具异常','red'];
  if (['failed','error','rejected','blocked'].includes(result?.status)) return ['执行失败','red'];
  if (result?.accepted === false) return [tool.name==='verify_task'?'未通过核验':'未接受','amber'];
  if (['queued','pending','running','in_progress'].includes(result?.status)) return roundState(result.status);
  if (tool.receipt) return ['已返回','green'];
  return active && row.status === 'running' ? ['等待回执','blue'] : ['无回执','amber'];
};
const toolNote = (tool, row, active) => tool.receipt ? '工具回执只说明该次调用，任务结果见执行后观察。'
  : active && row.status === 'running' ? '工具已经发起，等待执行返回。' : '这条记录只保存了工具请求。';

function toolArguments(value, key, download) {
  if (!nonempty(value)) return placeholder('本次请求没有额外参数。');
  const raw = asObject(value);
  if (!raw) return values(value, download);
  const {instruction, explanation, ...parameters} = raw;
  const task = [instruction, explanation].filter(item => typeof item === 'string' && item.trim()).join('\n');
  return (task ? prose(task, download, key + '-instruction') : '') +
    (Object.keys(parameters).length ? values(parameters, download) : '');
}

export function toolCard(tool, row, {active=false, download}={}) {
  const called = tool.request?.data;
  const received = tool.receipt?.data;
  const args = called?.arguments ?? called?.input ?? called?.parameters;
  const output = received?.result ?? received?.output;
  const status = resultStatus(tool, row, active);
  const began = clock(tool.request?.timestamp);
  const start = Date.parse(tool.request?.timestamp), end = Date.parse(tool.receipt?.timestamp);
  const latency = Number.isFinite(start) && Number.isFinite(end) && end >= start ? duration((end-start)/1000) : '';
  const dispatchName = tool.name === 'call_tool' && typeof args?.name === 'string' ? args.name : tool.name;
  const friendly = toolTitle(tool.name);
  const ident = friendly !== dispatchName ? `<code>${escapeText(dispatchName)}</code>` : '';
  const message = received?.message ?? asObject(output)?.message;
  const displayedOutput = asObject(output) && typeof output.message === 'string'
    ? Object.fromEntries(Object.entries(output).filter(([key]) => key !== 'message')) : output;
  const detail = (nonempty(message) ? prose(message, download, tool.key + '-message') : '') +
    (nonempty(displayedOutput) ? (typeof displayedOutput === 'string' ? prose(displayedOutput, download, tool.key + '-output')
      : values(displayedOutput, download)) : '');
  return `<article class="attempt-card" data-kind="tool" data-focus-key="${escapeText(tool.key)}" tabindex="-1">
    <header><div><span class="attempt-category">${called?'工具调用':'工具回执'}</span><h5>${escapeText(friendly)} ${ident}</h5></div>
      <div class="attempt-card-meta">${badge(...status)}<small>${escapeText([began,latency].filter(Boolean).join(' · '))}</small></div></header>
    <div class="attempt-io"><section><h6>调用参数</h6>${called ? args == null ? placeholder('这条调用的参数未归档。') : toolArguments(args, tool.key, download)
      : placeholder('未保存与此回执对应的请求。')}</section>
    <section><h6>工具返回</h6>${detail || placeholder(received ? '已保存回执状态，未附加返回内容。' : toolNote(tool, row, active))}</section></div>
  </article>`;
}

export function callCard(call, {download, active=false, legacy=false, sequence=0}={}) {
  const ended = !active || call.status !== 'running' || Boolean(call.ended_at);
  const state = callOutputState(call, {ended});
  const key = call.call_id || 'recorded-output-' + sequence;
  const session = call.usage_scope === 'harness_session';
  const stateLabel = call.status === 'complete' ? ['已返回','green'] : roundState(call.status);
  const options = call.reasoning_effort && !['provider_default','not_requested'].includes(call.reasoning_effort)
    ? '推理强度 ' + call.reasoning_effort : '';
  const tokens = [['输入 Token',call.input_tokens],['输出 Token',call.output_tokens],['推理 Token',call.reasoning_tokens]]
    .filter(([,value]) => numeric(value)).map(([label,value]) => fact(label,count(value))).join('');
  const identified = typeof call.model === 'string' && call.model ? call.model : '模型未记录';
  const suggested = state.tools.length ? `<section class="attempt-proposals"><h6>模型提出的工具请求</h6>
    <p class="attempt-muted">工具是否执行，以本页的工具调用和回执为准。</p>
    ${state.tools.map((tool,i) => details(tool.name || '工具名称未保存',
      toolArguments(tool.arguments ?? tool.input, key + '-proposal-' + i, download), key + '-proposal-' + i)).join('')}</section>` : '';
  return `<article class="attempt-card" data-kind="model" data-focus-key="${escapeText(key)}" tabindex="-1">
   <header><div><span class="attempt-category">${legacy?'历史模型输出':session?'会话汇总':call.round === 0?'准备阶段请求':'模型请求'}</span>
     <h5>${escapeText(identified)}</h5></div><div class="attempt-card-meta">${legacy?'':badge(...stateLabel)}
     <small>${escapeText([clock(call.started_at),duration(call.inference_s),options].filter(Boolean).join(' · '))}</small></div></header>
   ${call.error ? `<div class="attempt-issue">${escapeText(evidenceMessage(call.error))}</div>` : ''}
   <div class="attempt-model-text">
    <section><h6>公开推理摘要</h6>${state.reasoning ? prose(state.reasoning,download,key+'-reasoning') : placeholder(state.reasoningMissing)}</section>
    <section><h6>公开输出</h6>${state.text ? prose(state.text,download,key+'-public') : placeholder(state.publicMissing)}</section>
   </div>
   ${suggested}
   ${tokens ? `<dl class="attempt-inline-facts">${tokens}</dl>` : ''}
   ${state.truncated ? placeholder('这里显示已保存的部分，服务返回的内容未完整归档。') : ''}
   ${session ? placeholder('Token 为整次会话汇总。') : legacy?'':details('查看模型请求信息',inputMetadata(call),key+'-input')}
  </article>`;
}

function artifact(runId, relative) {
  if (typeof relative !== 'string' || !relative || relative.includes('\\')) return '';
  const parts = relative.split('/');
  if (parts.some(part => !part || part === '.' || part === '..')) return '';
  return `/api/runs/${encodeURIComponent(runId)}/artifact/${parts.map(encodeURIComponent).join('/')}`;
}

function observationMarkup(value, title, side, runId, download) {
  if (!value) return `<section class="attempt-camera"><h6>${title}</h6>${placeholder('没有保存此处观察。')}</section>`;
  const views = list(value.cameras).map(camera => ({...camera,src:artifact(runId,camera?.image_ref)}))
    .filter(camera => camera.src);
  const figure = camera => `<figure><img loading="lazy" src="${escapeText(camera.src)}" alt="${escapeText(title+' · '+(camera.name||'相机'))}">
    <figcaption>${escapeText(camera.name||'相机画面')}</figcaption></figure>`;
  const local = Object.fromEntries(Object.entries(value).filter(([name]) =>
    ['robots','robot','active_robot','tcp','gripper','joints','hand_joints','generation','observation_id','time','error'].includes(name)));
  const more = views.length>1 ? details(`其余视角 · ${views.length-1}`,
    `<div class="attempt-camera-extra">${views.slice(1).map(figure).join('')}</div>`,side+'-more-cameras') : '';
  return `<section class="attempt-camera"><h6>${title}</h6>
    ${views.length ? figure(views[0])+more : placeholder('这次观察没有保存相机画面。')}
    ${Object.keys(local).length?details('查看机器人状态',values(local,download),side+'-robot'):''}</section>`;
}

const recordedObservation = (events, name) => events.findLast(event => event.event === name && event.data?.observation)?.data.observation;
function observationSection(row, task, runId, download) {
  const events = list(row.events);
  const before = recordedObservation(events,'observation');
  const after = recordedObservation(events,'observation_after');
  const instruction = before?.task_instruction || after?.task_instruction || task;
  const cameraRefs = value => list(value?.cameras).map(camera => camera?.image_ref).filter(Boolean);
  const first = cameraRefs(before), last = cameraRefs(after);
  const same = first.length && first.length === last.length && first.every((ref,i) => ref === last[i]);
  const feedback = row.feedback_error ? `<div class="attempt-issue">${escapeText(evidenceMessage(row.feedback_error))}</div>` : '';
  const verdict = row.after?.evaluation_valid === true && typeof row.after.success === 'boolean'
    ? badge(row.after.success?'环境验收通过':'环境尚未通过',row.after.success?'green':'amber') : '';
  if (!before && !after && !instruction && !feedback && !verdict) return '';
  const graph = row.after?.evaluation_valid === true ? taskGraphMarkup(row.after?.evaluation?.task_graph) : '';
  const appraisal = asObject(row.after?.evaluation);
  return `<section class="attempt-evidence-block" data-round-anchor="observation" tabindex="-1">
    <header><h5>任务指令与仿真观察</h5>${verdict}</header>
    ${instruction ? `<div class="attempt-task-prompt">${prose(instruction,download,'task-instruction')}</div>` : ''}
    ${feedback}
    ${before || after ? `<div class="attempt-observations">${same ? observationMarkup(after,'同步观察','same',runId,download)
      : observationMarkup(before,'交互前观察','before',runId,download)+observationMarkup(after,'交互后观察','after',runId,download)}</div>` : ''}
    ${graph}
    ${row.after?.evaluation_valid === true && appraisal && Object.keys(appraisal).length
      ? details('查看环境验收依据',values(appraisal,download),'evaluator') : ''}
  </section>`;
}

function legacyCalls(row) {
  return list(row.events).filter(event => event.event === 'model_output').map(event => {
    const data = event.data || {};
    const reply = asObject(data.response) || data;
    const choice = reply.choices?.[0]?.message;
    return {
      started_at:event.timestamp, model:reply.model || data.model, status:'complete',
      public_text:publicOutputText(data.public_text ?? (!reply.role || reply.role === 'assistant' ?
        reply.output_text ?? reply.content ?? ((!choice?.role || choice.role === 'assistant') ? choice?.content : null) ?? reply.output : null)),
      reasoning:data.reasoning,
      public_tool_calls:list(data.public_tool_calls),
    };
  }).filter(call => nonempty(call.public_text) || publicSummaryText(call.reasoning) || call.public_tool_calls.length);
}

const journalNames = new Set(Object.keys(stepNames));
function journal(row, download) {
  const extras = list(row.events).filter(event => journalNames.has(event.event)).map(publicJournalEvent);
  if (!extras.length) return '';
  return details(`环境与执行反馈 · ${extras.length} 条`, `<div class="attempt-journal">${extras.map((item,index) => {
    const data = item.data || {}, time = clock(item.timestamp);
    return details([stepNames[item.event],time].filter(Boolean).join(' · '), values(data.result ?? data, download),
      'journal-event-'+index);
  }).join('')}</div>`,'journal');
}

function chronological(calls, tools) {
  return [...calls.map((call,index) => ({call,index,time:Date.parse(call.started_at)})),
    ...tools.map(tool => ({tool,time:Date.parse(tool.request?.timestamp || tool.receipt?.timestamp)}))]
    .sort((a,b) => (numeric(a.time) ? a.time : Infinity) - (numeric(b.time) ? b.time : Infinity));
}

export function roundContent(row, {runId, task, active=false}={}) {
  const download = recordLink(runId);
  const {calls:recorded,unassigned} = roundPublicEvidence(row);
  const historical = legacyCalls(row);
  const archived = recorded.length ? [] : historical;
  const publicTexts = new Set(recorded.map(call => publicOutputText(call.public_text).trim()).filter(Boolean));
  const publicSummaries = new Set(recorded.map(call => publicSummaryText(call.reasoning).trim()).filter(Boolean));
  const roundTexts = [...new Set([...unassigned.map(publicOutputText),
    ...(recorded.length ? historical.map(call => call.public_text) : [])].map(text => text.trim()).filter(text => text && !publicTexts.has(text)))];
  const roundSummaries = recorded.length ? [...new Set(historical
    .map(call => publicSummaryText(call.reasoning).trim()).filter(text => text && !publicSummaries.has(text)))] : [];
  const tools = list(row.tools);
  const flow = chronological([...recorded,...archived],tools);
  const accepted = row.after?.evaluation_valid===true && row.after.success===true;
  const status = row.status==='verified' && !accepted ? ['验收证据待确认','amber'] : roundState(row.status);
  const timing = [clock(row.started_at),duration(row.elapsed_s)].filter(Boolean).join(' · ');
  const callNumber = recorded.length;
  const toolNumber = tools.filter(tool => tool.request).length;
  const toolCount = toolNumber === tools.length ? `${count(toolNumber)} 次工具调用` : `${count(toolNumber)} 次调用 · ${count(tools.length-toolNumber)} 条独立回执`;
  const noModel = archived.length || callNumber || roundTexts.length || roundSummaries.length ? '' : `<div class="attempt-inline-note">${active && row.status==='running'
    ? '本轮尚未写入模型请求。' : '本轮没有保存独立的模型请求。'+(tools.length?'已记录工具调用或回执。':'')}
    <button type="button" data-round-action="model-filter">查看有模型调用的轮次</button></div>`;
  const roundOutput = roundTexts.length || roundSummaries.length ? `<section class="attempt-card round-public-output" aria-label="本轮公开输出">
    <h5>本轮公开输出</h5>
    ${placeholder('文字按轮次保存，未记录与这段输出对应的独立模型请求。')}
    ${roundTexts.map((text,index) => prose(text,download,`round-public-${index}`)).join('')}
    ${roundSummaries.length ? '<h6>公开推理摘要</h6>' + roundSummaries.map((text,index) => prose(text,download,'round-summary-'+index)).join('') : ''}
  </section>` : '';
  return `<div class="attempt-round-heading" tabindex="-1" data-round-anchor="heading">
    <div><h4>第 ${count(row.round)} 轮</h4><p>${escapeText(timing)}</p></div>${badge(...status)}</div>
    <nav class="attempt-round-links" aria-label="本轮内容">
      <button type="button" data-round-anchor-link="model">${count(callNumber)} 次模型请求 <span aria-hidden="true">↓</span></button>
      <button type="button" data-round-anchor-link="tool">${toolCount} <span aria-hidden="true">↓</span></button>
      <button type="button" data-round-anchor-link="observation">观察与验收 <span aria-hidden="true">↓</span></button>
    </nav>
    ${row.error ? `<div class="attempt-issue">${escapeText(evidenceMessage(row.error))}</div>` : ''}
    ${noModel}
    ${roundOutput}
    <section class="attempt-flow" data-round-anchor="flow" tabindex="-1" aria-label="本轮调用顺序">
      ${flow.map(item => item.call ? callCard(item.call,{download,active,legacy:!recorded.length,sequence:item.index})
        : toolCard(item.tool,row,{active,download})).join('')}
      ${flow.length || unassigned.length ? '' : placeholder('这轮未保存模型输出或工具调用。')}
    </section>
    ${observationSection(row,task,runId,download)}
    ${journal(row,download)}`;
}

