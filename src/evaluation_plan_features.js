const segmenters=new Map();
const metrics={
  length:{sampleUnit:'条生效指令',words:true},
  switches:{sampleUnit:'项试验'},
  specificity:{sampleUnit:'条生效指令'},
  vocabulary:{sampleUnit:'个词',words:true},
};
const detailRules=[
  ['明确数值或单位', /(?:[+-]?\d+(?:[.,]\d+)?)\s*(?:毫米|厘米|米|度|牛顿|秒|°|%|(?:mm|cm|m|deg(?:rees?)?|radians?|seconds?|newtons?)\b)/iu],
  ['指定执行部件', /\b(?:left|right|both)\s+(?:robot\s+)?(?:grippers?|arms?|hands?|jaws?|fingers?)\b|(?:左|右|双)(?:臂|手|夹爪|夹指)/iu],
  ['指定目标位置或空间关系', /\b(?:inside|into|in|onto|on|above|below|under|behind|beside|next to|left of|right of|in front of|against)\s+(?:the\s+|a\s+|its\s+)?(?:[\w-]+\s+){0,2}(?:basket|bowl|tray|shelf|drawer|cabinet|table|plate|door|bin|sink|stove|burner|microwave|box|caddy|gripper|cup|mug|pot)\b|(?:放进|放到|插入|进入|推到|移到|放入|摆到|对齐|对准)(?:[\p{L}\p{N}]{0,9})(?:篮|碗|盘|盒|柜|抽屉|筐|微波炉|桌|架|灶|锅|杯)|(?:篮|碗|盘|盒|柜|抽屉|筐|微波炉|桌|架|灶|锅|杯)(?:中|内|里|上方|下方|左侧|右侧|前方|后方)/iu],
  ['明确执行或停止条件', /\b(?:until|stop\s+when|only\s+if)\s+[^.,;]{0,56}\b(?:touch(?:es)?|contact|collid(?:e|es)|clos(?:e|es|ed)|opens?|latch(?:es|ed)?|grasp(?:ed)?|flush|release(?:s|d)?|stable|clear)\b|(?:直到|直至|仅当)[^，。；]{0,24}(?:接触|碰撞|闭合|关闭|打开|夹紧|释放|稳定|松开|锁住)/iu],
];

function canonical(text){
  return text.normalize('NFKC').toLowerCase().replace(/\s+/gu,' ').trim().replace(/[.!?。！？;；]+$/u,'').trim();
}

function languageProfile(text){
  if(/[\p{Script=Hiragana}\p{Script=Katakana}]/u.test(text))return 'ja';
  if(/\p{Script=Hangul}/u.test(text))return 'ko';
  if(/\p{Script=Han}/u.test(text))return 'zh';
  if(/\p{Script=Cyrillic}/u.test(text))return 'ru';
  if(/\p{Script=Arabic}/u.test(text))return 'ar';
  if(/\p{Script=Devanagari}/u.test(text))return 'hi';
  if(/\p{Script=Thai}/u.test(text))return 'th';
  return /\p{Script=Latin}/u.test(text)?'en':'und';
}
function wordsFor(directive,language){
  if(typeof Intl.Segmenter!=='function')return null;
  if(!segmenters.has(language))segmenters.set(language,new Intl.Segmenter(language,{granularity:'word'}));
  return [...segmenters.get(language).segment(directive.normalize('NFKC').toLowerCase())]
    .filter(part=>part.isWordLike&&/\p{L}/u.test(part.segment)).map(part=>part.segment);
}

function acceptedPlan(event){
  const data=event?.data;
  const round=Number.isSafeInteger(data?.round)?data.round:event?.round;
  const cursor=data?.current_step;
  if(!Number.isSafeInteger(round)||round<0||!Array.isArray(data?.steps)||
    !Number.isSafeInteger(cursor)||cursor<0||cursor>data.steps.length)return null;
  if(cursor===data.steps.length)return {round,completed:true};
  const directive=data.steps[cursor];
  if(typeof directive!=='string'||!canonical(directive))return null;
  return {round,directive:directive.trim(),key:canonical(directive)};
}

function observedRun({runId,seed,repeat},taskLabel,payload){
  if(!payload||payload.unreadable||!Array.isArray(payload.events))
    return {runId,readable:false,complete:false,sources:[],observations:[]};
  const plans=[];
  const written=new Set();
  let complete=payload.complete===true;
  for(const event of payload.events){
    if(event?.event!=='plan')continue;
    const plan=acceptedPlan(event);
    if(!plan){complete=false;continue;}
    if(event.timestamp!=null){
      const id=JSON.stringify([event.timestamp,plan.round,plan.completed===true,plan.key]);
      if(written.has(id))continue;
      written.add(id);
    }
    plans.push(plan);
  }
  plans.sort((a,b)=>a.round-b.round);
  const sources=[],observations=[];
  let previous=null, inactive=true;
  for(const plan of plans){
    if(plan.completed){inactive=true;continue;}
    // Rewriting a plan around the same current instruction is not a new instruction.
    const changed=previous!=null&&plan.key!==previous.key;
    const language=languageProfile(plan.directive);
    const terms=wordsFor(plan.directive,language);
    const reasons=detailRules.filter(([,pattern])=>pattern.test(plan.directive)).map(([label])=>label);
    const source={runId,round:plan.round,taskLabel,seed,repeat,directive:plan.directive,words:terms?.length??null,
      specific:reasons.length>0,reasons,changed,partial:!complete,language,terms,
      ...(changed?{priorDirective:previous.directive,priorRound:previous.round}:{})};
    observations.push(source);
    if(inactive||changed)sources.push(source);
    inactive=false;
    previous=plan;
  }
  return {runId,readable:true,complete,sources,observations};
}

function trialsOf(report,evidence){
  const observations=new Map();
  const pairs=[];
  for(const task of report.tasks||[]){
    if(task.cells?.length!==report.series.length)continue;
    const first=task.cells[0]?.runs||[];
    const lookup=task.cells.map(cell=>{
      const index=new Map();
      for(const run of cell.runs||[]){
        const key=JSON.stringify([run.seed,run.repeat]);
        index.set(key,index.has(key)?null:run);
      }
      return index;
    });
    for(const run of first){
      const key=JSON.stringify([run.seed,run.repeat]);
      const runs=lookup.map(index=>index.get(key));
      if(runs.some(item=>!item?.runId)||new Set(runs.map(item=>item.runId)).size!==runs.length)continue;
      pairs.push(runs.map(item=>{
        if(!observations.has(item.runId)){
          const payload=Object.hasOwn(evidence,item.runId)?evidence[item.runId]:null;
          observations.set(item.runId,observedRun(item,task.label,payload));
        }
        return observations.get(item.runId);
      }));
    }
  }
  return pairs;
}

function metricSources(run,key){
  if(key==='switches')return run.complete&&run.observations.length>=2?run.observations:[];
  if(metrics[key].words)return run.sources.filter(source=>source.words>0);
  return run.sources;
}

function sameLanguage(inputs){
  const profiles=inputs.map(sources=>[...new Set(sources.map(source=>source.language))].sort().join('|'));
  return profiles.every(profile=>profile===profiles[0]);
}

function aggregate(key,byRun){
  const sources=byRun.flat();
  let numerator=0, denominator=0;
  if(key==='switches'){
    denominator=byRun.length;
    numerator=sources.filter(source=>source.changed).length;
  }else if(key==='length'){
    denominator=sources.length;
    numerator=sources.reduce((sum,source)=>sum+source.words,0);
  }else if(key==='specificity'){
    denominator=sources.length;
    numerator=sources.filter(source=>source.specific).length;
  }else{
    const terms=sources.flatMap(source=>source.terms);
    denominator=terms.length;
    numerator=new Set(terms).size;
  }
  return {value:denominator?numerator/denominator:null,numerator:denominator?numerator:null,denominator};
}

function pairedMetric(pairs,key){
  return pairs.map(pair=>{
    const inputs=pair.map(run=>metricSources(run,key));
    const eligible=inputs.every(sources=>sources.length);
    const paired=eligible&&pair.every(run=>run.complete)&&(!metrics[key].words||sameLanguage(inputs));
    return {inputs,paired};
  });
}

function metricForSeries(pairs,index,key){
  const paired=pairs.filter(item=>item.paired).map(item=>item.inputs[index]);
  const observed=pairs.map(item=>item.inputs[index]).filter(sources=>sources.length);
  const measured=aggregate(key,paired), total=aggregate(key,observed);
  return {...measured,pairedRuns:paired.length,sampleUnit:metrics[key].sampleUnit,
    observedValue:total.value,observedNumerator:total.numerator,observedDenominator:total.denominator,
    sources:pairs.flatMap(item=>item.inputs[index].map(({terms,...source})=>({...source,paired:item.paired})))};
}

function coverageFor(runs,planned){
  return {planned,withPlan:runs.filter(run=>run.sources.length).length,
    missing:runs.filter(run=>run.complete&&!run.sources.length).length,
    unreadable:planned-runs.filter(run=>run.readable).length,
    partial:runs.filter(run=>run.readable&&!run.complete).length,
    activeInstructions:runs.reduce((sum,run)=>sum+run.sources.length,0)};
}

/** Consume only run pairs already approved by the benchmark and budget verifier. */
export function summarizePlanningFeatures(report,evidenceByRun={}){
  if(!['aligned','observational'].includes(report?.status)||!Array.isArray(report.series)||report.series.length<2)
    return {matchedTrials:0,series:[]};
  const pairs=trialsOf(report,evidenceByRun||{});
  const queries=Object.keys(metrics);
  const measured=Object.fromEntries(queries.map(key=>[key,pairedMetric(pairs,key)]));
  const planned=Number.isSafeInteger(report.matchedTrials)?Math.max(pairs.length,report.matchedTrials):pairs.length;
  return {matchedTrials:planned,series:report.series.map(({id,label},index)=>({
    id,label,coverage:coverageFor(pairs.map(pair=>pair[index]),planned),
    metrics:Object.fromEntries(queries.map(key=>[key,metricForSeries(measured[key],index,key)])),
  }))};
}
