const uuid=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const usagePrefix='qwen-code:';
const usageFields=['input_tokens','output_tokens','total_tokens'];
const qwenRequest=call=>call?.harness==='qwen_code'&&call.usage_scope==='request'&&call.usage_source==='qwen_cli_request';
const summarySources=new Set(['provider_public_summary','qwen_cli_public_summary','codex_cli_public_summary']);
const wirePrivate=new Set(['reasoning','reasoning_content','reasoning_summary','returned_reasoning',
  'thinking','redacted_thinking','encrypted_content','signature']);
const wireBlocks=new Set(['message','text','output_text','refusal','function_call','custom_tool_call',
  'tool_use','web_search_call',...wirePrivate]);

export function publicSummaryText(value) {
  return value?.availability==='returned'&&summarySources.has(value.source)&&
    typeof value.text==='string'&&value.text.trim()?value.text:'';
}

function typedText(value) {
  if(typeof value==='string')return value;
  if(Array.isArray(value))return value.map(typedText).filter(text=>text.trim()).join('\n');
  if(!value||typeof value!=='object')return '';
  if(value.type==='text'||value.type==='output_text')return typeof value.text==='string'?value.text:'';
  if(value.type==='refusal')return typeof value.refusal==='string'?value.refusal:'';
  if(value.type==='message')return !value.role||value.role==='assistant'?typedText(value.content):'';
  return '';
}

function hasPrivateWireFields(value) {
  const pending=[value];
  while(pending.length){
    const item=pending.pop();
    if(!item||typeof item!=='object')continue;
    if(wirePrivate.has(item.type)||Object.keys(item).some(key=>wirePrivate.has(key)))return true;
    for(const part of Object.values(item))pending.push(part);
  }
  return false;
}

export function publicOutputText(input) {
  if(input==null)return '';
  let value=input;
  if(typeof input==='string') {
    if(!input.trim())return '';
    if(!/^[{\[]/.test(input.trimStart()))return input;
    try{value=JSON.parse(input);}
    catch{
      // Old adapters sometimes truncated encoded wire objects midway through
      // a reasoning block. Only ordinary prose may fall through unchanged.
      return /"(?:reasoning[\w]*|returned_reasoning|(?:redacted_)?thinking|encrypted_content|signature)"\s*:/.test(input)?'':input;
    }
  }
  if(Array.isArray(value)&&value.some(item=>wireBlocks.has(item?.type)))return typedText(value);
  if(value&&typeof value==='object'&&!Array.isArray(value)){
    if(wireBlocks.has(value.type))return typedText(value);
    if(Array.isArray(value.choices)){
      const message=value.choices[0]?.message;
      return message&&(!message.role||message.role==='assistant')?
        typedText(message.content)||typedText(message.refusal):'';
    }
    if(Array.isArray(value.output))return typedText(value.output);
    if(typeof value.output_text==='string')return value.output_text;
    if(typeof value.content==='string'||Array.isArray(value.content))return typedText(value.content);
  }
  if(hasPrivateWireFields(value))return '';
  return typeof input==='string'?input:JSON.stringify(value,null,2);
}

export function publicJournalEvent(event) {
  const data=event.data;
  if(!data||typeof data!=='object')return event;
  if(event.event==='model_output'||event.event==='inference'||event.event==='inference_start'||
      (event.event==='harness_event'&&['model_output','model_usage','reasoning','thinking','thinking_delta','text'].includes(data.type))){
    const publicText=publicOutputText(data.public_text ?? (data.type==='text'?data.text:null) ??
      data.response?.output_text ??
      data.response?.output ?? data.response?.choices?.[0]?.message?.content ?? data.response?.content ?? data.content);
    const summary=publicSummaryText(data.reasoning);
    return {...event,data:{
      ...(publicText?{'公开输出':publicText}:{}),
      ...(summary?{'公开推理摘要':summary}:{}),
    }};
  }
  return event;
}

const recordedText=value=>Boolean(publicOutputText(value).trim());
const sameMetadata=(call,event)=>event.round===call.round&&call.total_tokens>0&&
  call.input_tokens+call.output_tokens===call.total_tokens&&usageFields.every(key=>
  Number.isSafeInteger(call[key])&&call[key]>=0&&event.usage?.[key]===call[key]);
const harnessEvent=record=>record?.event==='harness_event'?record.data:null;
const isPublicTextEvent=(event,round)=>event?.type==='text'&&event.round===round&&
  typeof event.call_id==='string'&&uuid.test(event.call_id);
const textValue=block=>typeof block.text==='string'?block.text.trim():'';
const failedStatuses=new Set(['error','failed','cancelled','interrupted','stopped']);
const terminalStatuses=new Set(['complete','completed','returned',...failedStatuses]);

function adjacentText(events,index,direction,round) {
  const blocks=[];
  for(let cursor=index+direction;cursor>=0&&cursor<events.length;cursor+=direction) {
    const event=harnessEvent(events[cursor]);
    if(!isPublicTextEvent(event,round))break;
    blocks.push(event);
  }
  return direction<0?blocks.reverse():blocks;
}

export function projectPublicCallOutputs(calls,events,linkedText) {
  if(!Array.isArray(calls))return [];
  if(!Array.isArray(events)||!events.length)return calls;
  const eligible=new Map(calls.filter(call=>qwenRequest(call)&&call.status==='complete'&&
    Number.isInteger(call.round)&&typeof call.call_id==='string'&&call.call_id.startsWith(usagePrefix)&&
    uuid.test(call.call_id.slice(usagePrefix.length)))
    .map(call=>[call.call_id,call]));
  if(!eligible.size)return calls;

  // The pinned old CLI reported text pieces before the usage-bearing assistant
  // block. A usage record anchors the association, never the timestamps alone.
  const usageEvents=new Map(),assignedIds=new Set(calls
    .filter(call=>qwenRequest(call)&&typeof call.call_id==='string'&&call.call_id.startsWith(usagePrefix))
    .map(call=>call.call_id.slice(usagePrefix.length)));
  for(const [index,record] of events.entries()) {
    const event=harnessEvent(record);
    if(event?.type!=='model_usage'||typeof event.call_id!=='string'||!event.call_id.startsWith(usagePrefix))continue;
    assignedIds.add(event.call_id.slice(usagePrefix.length));
    usageEvents.set(event.call_id,usageEvents.has(event.call_id)?null:{event,index});
  }
  const additions=new Map();
  for(const [id,call] of eligible) {
    const match=usageEvents.get(id);
    if(!match||!sameMetadata(call,match.event))continue;
    const before=adjacentText(events,match.index,-1,call.round);
    const after=adjacentText(events,match.index,1,call.round);
    const exact=[...before,...after].filter(block=>usagePrefix+block.call_id===id);
    const legacy=before.length>0&&!after.length&&
      before.every(block=>block.call_id===before[0].call_id&&!assignedIds.has(block.call_id));
    const blocks=exact.length?exact:legacy?before:[];
    const text=blocks.map(textValue).map(publicOutputText).filter(Boolean).join('\n');
    const saved=recordedText(call.public_text);
    if(saved||call.output_capture) {
      if(saved&&(exact.length||typeof call.public_text==='string'&&text===call.public_text.trim())) {
        for(const block of blocks)linkedText?.add(block);
      }
      continue;
    }
    if(text) {
      additions.set(call,{public_text:text,public_text_source:'qwen_code_public_output_event'});
      for(const block of blocks)linkedText?.add(block);
    } else if(!before.length&&!after.length&&harnessEvent(events[match.index-1])?.type!=='text') {
      const next=harnessEvent(events[match.index+1]);
      if(next?.round===call.round&&next.type==='tool_call'&&typeof next.name==='string'&&next.name) {
        additions.set(call,{public_output_status:'tool_dispatch'});
      }
    }
  }
  return additions.size?calls.map(call=>additions.has(call)?{...call,...additions.get(call)}:call):calls;
}

export function roundPublicEvidence(row) {
  const linkedText=new Set();
  const recordedCalls=Array.isArray(row.calls)?row.calls:[];
  const calls=projectPublicCallOutputs(recordedCalls,row.events,linkedText);
  if(!Number.isInteger(row.round)||!Array.isArray(row.events))return {calls,unassigned:[]};
  const persistedIds=new Set();
  for(const call of recordedCalls) {
    if(!qwenRequest(call)||call.round!==row.round||!recordedText(call.public_text))continue;
    if(typeof call.call_id==='string'&&call.call_id.startsWith(usagePrefix)) {
      persistedIds.add(call.call_id.slice(usagePrefix.length));
    }
    if(typeof call.public_text_event_id==='string'&&uuid.test(call.public_text_event_id)) {
      persistedIds.add(call.public_text_event_id);
    }
  }
  // Old Qwen Code records can contain public text events with no per-request usage entry.
  // Keep their order and round association without attributing them to a request.
  const unassigned=row.events.map(harnessEvent)
    .filter(event=>isPublicTextEvent(event,row.round)&&!linkedText.has(event)&&!persistedIds.has(event.call_id))
    .map(textValue).map(publicOutputText).filter(Boolean);
  return {calls,unassigned};
}

export function callOutputState(call,{ended=false}={}) {
  const text=publicOutputText(call.public_text);
  const reasoning=publicSummaryText(call.reasoning);
  const tools=Array.isArray(call.public_tool_calls)?call.public_tool_calls:[];
  const finished=ended||Boolean(call.ended_at)||terminalStatuses.has(call.status);
  const waiting=!finished&&call.status==='running';
  const failed=failedStatuses.has(call.status);
  const qwen=qwenRequest(call);
  const legacy=Boolean(!qwen&&call.upstream_protocol&&!call.trace_schema_version&&call.response_returned!==true&&
    !call.output_capture&&!text&&!reasoning);
  const limited=['limit','unparsed','partial'].includes(call.output_capture?.status);
  const toolDispatch=tools.length>0||call.public_output_status==='tool_dispatch';
  const publicMissing=waiting?'等待服务返回公开输出。':
    limited?'本次响应未能完整保存公开文本。':
    failed?'本次调用未正常完成，未取得公开输出。':
    toolDispatch?'本次调用发起了工具请求，未附加公开文字。':
    legacy?'这条历史请求未保存公开输出；可查看该轮已有的工具记录。':
    qwen&&!call.output_capture&&call.response_returned!==true?'此处未记录公开文字，可到逐轮记录查看已保存的公开动态。':
    finished?'本次调用已结束，未返回公开输出。':'未记录公开输出。';
  const unverifiedSummary=!reasoning&&typeof call.reasoning?.text==='string'&&Boolean(call.reasoning.text.trim());
  const reasoningMissing=waiting?'服务尚未返回可展示的推理文字或摘要。':
    unverifiedSummary?'历史记录未标明这段内容为公开推理摘要。':
    limited?'本次响应未能完整保存推理摘要。':
    failed?'本次调用未正常完成，未取得推理摘要。':
    legacy?'这条历史请求未保存推理摘要。':
    finished?'本次调用已结束，未返回推理摘要。':
    '未记录可展示的推理文字或摘要。';
  return {text,reasoning,tools,publicMissing,reasoningMissing,legacy,limited,qwen,toolDispatch,
    truncated:call.output_capture?.truncated===true};
}
