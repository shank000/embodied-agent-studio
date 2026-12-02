import {evidenceMarkup} from './evidence_values.js';

const labels={passed:'通过',blocked:'阻断',warning:'警告',unverified:'未验证',eligible:'可晋升',
  complete:'已完成',error:'运行错误',running:'运行中',stopping:'正在停止',stopped:'已停止',
  limit:'达到时限',interrupted:'已中断',queued:'待运行',verified:'环境验收通过'};
const runStatus=value=>value==='unverified'?'未通过环境验收':labels[value]||'待确认';
const localDate=value=>value?new Date(value).toLocaleString('zh-CN',
  {month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}):'';
const percent=value=>Number.isFinite(value)?(value*100).toLocaleString('zh-CN',{maximumFractionDigits:1}):'—';

export function createHarnessEvidence(root,{make,button,go,selectNode,selectReport,start,stop,promote,rollback}) {
  const doc=root.ownerDocument;
  const makeBadge=(value,text=labels[value]||'待确认')=>{const badge=make('span','rh-badge',text);badge.dataset.status=value;return badge;};
  const back=button('← 返回装配台',()=>go('rsi'),'rh-button');
  const heading=make('header','rh-stage-title'),headingCopy=make('div');
  headingCopy.append(make('p','rh-breadcrumb','智能体工作流 / 验证与对比'),make('h2','', '验证与对比'));
  heading.append(headingCopy,back);
  const config=make('section','rh-card rh-run-config');
  const configHeading=make('div','rh-card-heading');
  configHeading.append(make('h3','', '试验配置'),make('span','rh-scope','MuJoCo · Franka Panda'));
  const intro=make('p','rh-muted');
  const form=make('div','rh-run-form');
  const baseline=make('select');baseline.setAttribute('aria-label','配对基线');
  const split=make('select');split.setAttribute('aria-label','试验范围');
  const options=[['smoke','原生仿真冒烟'],['validation','验证集 · 任务与扰动'],['test','封存测试']];
  for(const [value,text] of options)split.add(new Option(text,value));
  const field=(text,control)=>{const label=make('label','rh-field');label.append(make('span','',text),control);return label;};
  const capture=make('input');capture.type='checkbox';
  const captureLabel=field('保存轨迹视频',capture);captureLabel.classList.add('rh-check');
  const run=button('冻结版本并运行',()=>start({split:split.value,baseline_id:baseline.value||null,video:capture.checked}),'rh-button primary-button');
  const cancel=button('停止运行',stop,'rh-button rh-danger');
  const control=make('div','rh-controls');control.append(captureLabel,run,cancel);
  form.append(field('试验范围',split),field('配对基线',baseline),control);
  config.append(configHeading,intro,form);
  const live=make('p','rh-live-note');
  live.setAttribute('role','status');config.append(live);
  const stages=make('section','rh-validation-stages');stages.setAttribute('aria-label','鲁棒验证步骤');
  const result=make('section','rh-card rh-report');
  const history=make('section','rh-card rh-report-history');
  const reportsSelect=make('select');reportsSelect.setAttribute('aria-label','运行报告');
  reportsSelect.addEventListener('change',()=>selectReport(reportsSelect.value));
  const registry=make('section','rh-card rh-registry');
  root.append(heading,config,stages,result,history,registry);

  function show({check,report,versions,reports,active,busy,selectedVersion,name,task,protocol,dirty,bias,checking,inFlight}) {
    const working=report?.status==='running'||report?.status==='stopping';
    intro.textContent=`${name||'未命名 Harness'} · ${task?.name||'末端定位'}`;
    const baselineName=baseline.value,disabled=split.value==='smoke';
    baseline.replaceChildren(new Option('单版本验证',''),...versions.filter(item=>item.id!==selectedVersion)
      .map(item=>new Option(item.name+' · G'+item.generation,item.id)));
    if(Array.from(baseline.options).some(option=>option.value===baselineName))baseline.value=baselineName;
    baseline.disabled=disabled||working;
    if(disabled)baseline.value='';
    run.disabled=Boolean(!check?.runnable||working||busy||inFlight);
    run.textContent=dirty?'冻结版本并运行':'运行此版本';
    split.disabled=working||inFlight;
    capture.disabled=working||inFlight;
    split.querySelector('option[value=test]').disabled=!active?.active_id||active.active_id!==selectedVersion||dirty;
    if(split.selectedOptions[0]?.disabled)split.value='smoke';
    cancel.hidden=!working;cancel.disabled=report?.status==='stopping';
    const seedLabel=split.value==='smoke'?'开发种子 '+protocol?.development_seeds.join('、'):
      (split.value==='test'?'封存种子 '+protocol?.test_seeds.join('、'):'验证种子 '+protocol?.validation_seeds.join('、'));
    live.textContent=working?`已处理 ${report.rows.filter(row=>!['running','queued'].includes(row.status)).length} / ${report.rows.length} 次 · ${report.status==='stopping'?'正在释放仿真':'独立仿真执行中'}`:
      checking?'正在核对装配图…':`${seedLabel} · ${split.value==='smoke'?'检查闭环与物理回执':`正常观测与 ±${Math.round(bias*1000)} mm 观测偏差`}`;
    if(!checking&&check&&!check.runnable)live.textContent='处理阻断项后可以运行。';
    const assessment=report?.evidence;
    const current=report?.version_id===selectedVersion&&!dirty?assessment:null;
    stages.replaceChildren(...(check?.stages||[]).map(stage=>{
      let value=stage.status,description=stage.message;
      if(stage.id==='smoke'&&current){value=current.simulation;description=value==='passed'?'已记录真实位移、控制回执和实例关闭。':'等待完整执行链路证据。';}
      if(stage.id==='tasks'&&current&&report.split!=='smoke'){value=current.task.status;description=`${current.task.successes} / ${current.task.assigned} 次环境验收通过。`;}
      const card=make('article','rh-stage-check');card.dataset.status=value;
      const title=make('div');title.append(make('h4','',stage.label),makeBadge(value));
      card.append(title,make('p','rh-muted',description));
      if(stage.issues.length){
        const list=make('ul','rh-issues');
        for(const issue of stage.issues){
          const item=make('li');
          item.append((issue.node||Number.isInteger(issue.edge))
            ?button(issue.message+' ↗',()=>selectNode(issue),'rh-text-button')
            :make('span','',issue.message));
          list.append(item);
        }
        card.append(list);
      }
      return card;
    }));
    history.replaceChildren(make('h3','','验证报告'));
    reportsSelect.replaceChildren(new Option('选择已存报告',''),...reports.map(entry=>{
      const method=versions.find(item=>item.id===entry.version_id);
      return new Option(`${method?.name||'已归档版本'} · ${options.find(row=>row[0]===entry.split)?.[1]} · ${localDate(entry.created_at)}`,entry.id);
    }));
    reportsSelect.value=report?.id||'';
    history.append(reportsSelect);
    result.hidden=!report;
    const reportKey=report?JSON.stringify([report.id,report.status,report.rows,assessment]):'';
    if(result.dataset.reportKey!==reportKey){
      const keepOpen=result.dataset.reportId===report?.id&&Boolean(result.querySelector('details[open]'));
      result.dataset.reportKey=reportKey;result.dataset.reportId=report?.id||'';
      result.replaceChildren();
      if(report){presentReport(result,report,assessment);result.querySelector('details').open=keepOpen;}
    }
    registry.replaceChildren();
    const h=make('h3','','RSI 版本晋升');
    const activeName=versions.find(item=>item.id===active?.active_id);
    registry.append(h,make('p','rh-muted',activeName?`当前版本 ${activeName.name} · G${activeName.generation}`:
      '保存候选版本，用独立验证集与父代配对比较。'));
    const actions=make('div','rh-controls');
    const accept=button('晋升此候选',()=>promote(report.id),'rh-button primary-button');
    accept.disabled=assessment?.promotion!=='eligible'||working||inFlight||active?.active_id===report?.version_id;
    const revert=button('回退上一版本',rollback,'rh-button');
    revert.disabled=working||inFlight||!active?.history?.some(item=>item.action==='promote'&&item.version_id===active.active_id);
    actions.append(accept,revert);registry.append(actions);
    if(active?.history?.length){
      const details=make('details','rh-report-details'),lineage=make('ol');
      details.append(make('summary','','查看版本变更历史'));
      for(const entry of active.history.slice(-8).reverse()){
        const item=versions.find(version=>version.id===entry.version_id);
        lineage.append(make('li','',`${entry.action==='promote'?'晋升':'回退'} · ${item?.name||entry.version_id} · ${localDate(entry.created_at)}`));
      }
      details.append(lineage);registry.append(details);
    }
  }
  split.addEventListener('change',()=>{
    if(split.value==='smoke')baseline.value='';
    baseline.disabled=split.value==='smoke';
    root.dispatchEvent(new CustomEvent('harness-options',{bubbles:true}));
  });

  function presentReport(container,report,assessment){
    const title=make('div','rh-card-heading');
    const method=report.rows.find(row=>row.method_id===report.version_id);
    const identity=make('div');
    identity.append(make('h3','','独立验证结果'),make('p','rh-muted',method?.method_name||'已冻结版本'));
    title.append(identity,makeBadge(report.status,runStatus(report.status)));
    container.append(title);
    if(report.error)container.append(make('p','rh-callout',report.error));
    if(assessment){
      const grid=make('div','rh-result-strip');
      for(const [label,value] of [
        ['结构有效',makeBadge(assessment.structure)],['仿真可执行',makeBadge(assessment.simulation)],
        ['任务成功',make('strong','',`${assessment.task.successes} / ${assessment.task.assigned}`)],
        ['基线对比',Number.isFinite(assessment.comparison.success_rate_delta)
          ?make('strong','',`${assessment.comparison.success_rate_delta>0?'+':''}${percent(assessment.comparison.success_rate_delta)} 个百分点`)
          :makeBadge(assessment.comparison.status)],
        ['晋升资格',makeBadge(assessment.promotion)],
      ]){
        const group=make('div');group.append(make('span','rh-muted',label),value);grid.append(group);
      }
      container.append(grid);
      if(report.baseline_id)container.append(make('p','rh-muted',
        `${assessment.comparison.message}${assessment.comparison.pairs? ` ${assessment.comparison.pairs} 组配对 · ${assessment.comparison.independent_initial_states} 个物理初态 · 探索性结果`:''}`));
    }
    const details=make('details','rh-report-details');
    details.append(make('summary','',`查看逐次结果 · ${report.rows.length} 次`));
    const rows=make('div','rh-attempts');
    for(const row of report.rows){
      const item=make('article','rh-attempt');
      const description=make('div');
      description.append(make('strong','',row.method_name),make('p','rh-muted',
        `种子 ${row.seed} · ${row.disturbance==='bias'?'观测偏差':'正常观测'}${row.metrics?` · ${row.metrics.actions} 次动作`:''}`));
      const status=makeBadge(row.status,runStatus(row.status));
      item.append(description,status);
      if(row.message)item.append(make('p','rh-run-error',row.message));
      if(row.run_id){
        item.append(button('运行证据 ↗',()=>window.dispatchEvent(new CustomEvent('embodiworks:open-result',
          {detail:{run_id:row.run_id}})),'rh-text-button'));
      }
      rows.append(item);
    }
    details.append(rows);container.append(details);
    if(report.aggregate?.length){
      const list=make('div','rh-comparison-summary');
      for(const item of report.aggregate){
        const tile=make('article','rh-comparison-tile');
        tile.append(make('strong','',item.name),make('span','rh-muted',
          `成功 ${item.successes} / ${item.assigned} · ${percent(item.success_rate)}%`));list.append(tile);
      }
      container.append(list);
    }
  }
  return {show};
}

export function harnessEventMarkup(event){
  const observation=event?.input?.state;
  const dispatch=event?.output?.pose?.command||event?.output?.goal;
  const receipt=event?.output?.receipt;
  const readable={};
  if(observation)readable['当前末端 / 米']=observation.current;
  if(dispatch)readable['目标末端 / 米']=dispatch.position_m;
  if(receipt)readable['实测末端 / 米']=receipt.tcp?.position_m;
  if(Number.isFinite(event?.output?.residual_m))readable['实测偏差 / 米']=event.output.residual_m.toFixed(4);
  if(typeof event?.output?.again==='boolean')readable['反馈决策']=event.output.again?'继续观察':'进入环境验收';
  if(event?.error)readable['原因']=event.error;
  return Object.keys(readable).length?evidenceMarkup(readable):'';
}
