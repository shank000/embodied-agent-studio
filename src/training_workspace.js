import {workspaceFetch} from './connection_state.js';

const trainingRoot='lab/training';
const moduleAPI='/api/lab/training-workspace';
const records='/api/lab/records';
const navigation=[
  ['projects','训练项目'],['datasets','数据资产'],['jobs','训练作业'],['artifacts','模型产物'],
  ['reports','评测报告'],['services','算力与服务'],
];
const states={queued:'排队中',waiting_resource:'等待执行资源',verifying:'核验检查点',submitting:'提交中',running:'运行中',completed:'已完成',failed:'失败',
  cancelled:'已取消',not_passed:'未通过',timed_out:'达到时限',succeeded:'已通过',blocked:'条件不足',cancelling:'正在取消',unconfirmed:'待核对',interrupted:'已中断'};
const kinds={collection:'采集草稿',training:'训练草稿'};
const trainingRoles=[['planner','Planner / Agent SFT'],['router','Router'],['llm','通用 LLM / VLM'],['smolvla','SmolVLA'],
  ['pi0','π0'],['pi05','π0.5'],['pi0_fast','π0-FAST']];
const partOptions=[['development','开发'],['validation','验证'],['test','最终测试']];
const safeId=value=>/^[A-Za-z0-9_-]{1,160}$/.test(value||'');
const time=value=>value&&Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleString('zh-CN') : '未记录';
const partLabel=value=>partOptions.find(([id])=>id===value)?.[1]||'未登记';
const roleLabel=value=>trainingRoles.find(([id])=>id===value)?.[1]||'未选择';
const isSmolvlaBaseModel=value=>['lerobot/smolvla_base','smolvla-base','/opt/tieract-models/lerobot/smolvla_base'].includes(value);
const isReportJob=row=>row?.kind==='evaluation'||row?.kind==='benchmark';

export function installTrainingWorkspace(host,{fetcher=workspaceFetch}={}){
  const doc=host.ownerDocument;
  const el=(tag,value,cls)=>{
    const node=doc.createElement(tag);
    if(value!==undefined&&value!==null)node.textContent=value;
    if(cls)node.className=cls;
    return node;
  };
  const title=(heading,copy,action)=>{
    const header=el('header',null,'train-heading');
    const content=el('div'); content.append(el('h2',heading));
    if(copy)content.append(el('p',copy));
    header.append(content);
    if(action)header.append(action);
    return header;
  };
  const link=(label,path,primary=false)=>{
    const anchor=el('a',label,primary?'train-action primary':'train-action');
    anchor.href='#/'+path;
    return anchor;
  };
  const button=(label,action)=>{
    const node=el('button',label,'train-action');
    node.type='button';node.addEventListener('click',action);
    return node;
  };
  const container=el('div',null,'training-workspace');
  const nav=el('nav',null,'train-nav');nav.setAttribute('aria-label','训练工作台');
  const body=el('div',null,'train-content');
  const breadcrumb=el('nav',null,'train-crumb');
  breadcrumb.setAttribute('aria-label','返回上一级');
  const navLinks=navigation.map(([key,label])=>{
    const item=link(label,trainingRoot+'/'+key);
    nav.append(item);
    return [key,item];
  });
  container.append(nav,breadcrumb,body);host.replaceChildren(container);
  let revision=0,abort=null,activePath='',pending=null,pollTimer=null,activeJobNeedsPoll=false;
  const show=(...nodes)=>body.replaceChildren(...nodes);
  const panel=(...nodes)=>{
    const node=el('section',null,'train-panel');node.append(...nodes);return node;
  };
  const empty=(headline,detail,action)=>{
    const node=el('div',null,'train-empty');
    node.append(el('h3',headline),el('p',detail));
    if(action)node.append(action);
    return node;
  };
  const facts=items=>{
    const list=el('dl',null,'train-facts');
    for(const [key,val] of items){
      const row=el('div');row.append(el('dt',key),el('dd',String(val??'未记录')));list.append(row);
    }
    return list;
  };
  const badge=label=>el('span',label,'train-badge');
  const recordRow=(headline,meta,href,status)=>{
    const row=el('a',null,'train-row');
    row.href='#/'+href;
    const label=el('span');label.append(el('strong',headline),el('small',meta));
    row.append(label);
    if(status)row.append(badge(status));
    row.append(el('span','›','train-row-chevron'));
    row.lastChild.setAttribute('aria-hidden','true');
    return row;
  };
  function listView(rows,card,none,{search='搜索名称或编号'}={}){
    if(!rows.length)return none;
    const cardList=el('div',null,'train-list');
    if(rows.length<=7){cardList.append(...rows.map(card));return cardList;}
    const box=el('div',null,'train-list-box'),searchLabel=el('label',null,'train-search');
    const input=el('input');input.type='search';input.placeholder=search;input.setAttribute('aria-label',search);
    const status=el('p');status.setAttribute('role','status');
    const footer=el('div',null,'train-pagination');
    let page=0;
    const update=()=>{
      const keyword=input.value.trim().toLocaleLowerCase();
      const visible=rows.filter(row=>[row.name,row.id,row.run_id,row.display_name,row.artifact_ref]
        .some(value=>String(value||'').toLocaleLowerCase().includes(keyword)));
      const maxPage=Math.max(0,Math.ceil(visible.length/12)-1);
      page=Math.min(page,maxPage);
      cardList.replaceChildren(...visible.slice(page*12,(page+1)*12).map(card));
      status.textContent=visible.length+' 条记录';
      const prev=button('上一页',()=>{page--;update();});
      const next=button('下一页',()=>{page++;update();});
      prev.disabled=page===0;next.disabled=page===maxPage;
      footer.replaceChildren(prev,el('span',(page+1)+' / '+(maxPage+1)),next);
      footer.hidden=maxPage===0;
      if(!visible.length)cardList.append(empty('未找到记录','试试其他名称或编号。'));
    };
    input.addEventListener('input',()=>{page=0;update();});
    searchLabel.append(input);box.append(searchLabel,status,cardList,footer);update();return box;
  }
  async function request(path,{method='GET',data,signal}={}){
    const deadline=AbortSignal.timeout(20000);
    const response=await fetcher(path,{
      method,cache:'no-store',signal:signal?AbortSignal.any([signal,deadline]):deadline,
      ...(data===undefined?{}:{headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}),
    });
    const decoded=await response.json().catch(()=>null);
    if(!response.ok||decoded===null){
      const detail=decoded?.detail;
      const message=typeof detail==='string'?detail:Array.isArray(detail)?detail.map(item=>item.msg).slice(0,3).join('；'):
        response.ok?'返回的数据格式不正确。':'读取失败（HTTP '+response.status+'）。';
      const error=Error(message);error.status=response.status;throw error;
    }
    return decoded;
  }
  const api=(suffix,options)=>request(moduleAPI+suffix,options);
  const getRecord=(kind,id,signal)=>request(records+'/'+kind+(id?'/'+encodeURIComponent(id):''),{signal});
  const getJobs=signal=>request(records+'/jobs?view=summary',{signal});
  function field(name,label,value='',choices=null){
    const node=el('label',null,'train-field'),control=el(choices?'select':'input');
    node.append(el('span',label),control);
    control.name=name;
    if(choices)for(const [key,text] of choices){
      const option=el('option',text);option.value=key;control.append(option);
    }
    control.value=value??'';
    return {node,control};
  }
  function operation(form,onSave,target){
    const status=el('p',null,'train-form-status');status.setAttribute('role','status');
    const footer=el('footer',null,'train-actions');
    const cancel=link('取消',target);
    const save=el('button','保存','train-action primary');save.type='submit';
    footer.append(cancel,save);form.append(status,footer);
    form.addEventListener('submit',async event=>{
      event.preventDefault();
      if(pending||!form.reportValidity())return;
      const values=Object.fromEntries(new FormData(form));
      const ticket=revision;
      pending=form;save.disabled=true;cancel.setAttribute('aria-disabled','true');
      status.textContent='正在保存…';
      try{
        const next=await onSave(values);
        if(ticket===revision&&form.isConnected&&!host.hidden&&doc.body.dataset.routePage==='lab')
          doc.defaultView.location.hash='#/'+next;
      }catch(error){
        if(ticket!==revision)return;
        status.textContent=error.name==='TimeoutError'?'保存回执暂未返回，请返回列表核对后再试。':error.message;
        status.dataset.error='true';
        if(error.status===409)status.append(' ',button('载入最新版本',()=>open(activePath,{force:true})));
      }finally{
        pending=null;save.disabled=false;cancel.removeAttribute('aria-disabled');
      }
    });
    cancel.addEventListener('click',event=>{if(pending===form)event.preventDefault();});
  }
  function projectCreation(){
    const form=el('form',null,'train-form');
    const name=field('name','项目名称');name.control.required=true;name.control.maxLength=120;
    const label=el('label',null,'train-field');
    const description=el('textarea');description.name='description';description.maxLength=500;description.rows=3;
    label.append(el('span','项目说明（可选）'),description);form.append(name.node,label);
    operation(form,async values=>{
      const project=await api('/projects',{method:'POST',data:{name:values.name.trim(),description:values.description.trim()}});
      return trainingRoot+'/projects/'+project.id;
    },trainingRoot+'/projects');
    show(title('新建训练项目','项目组织仿真采集草稿、训练草稿与后续证据。'),panel(form));
  }
  function draftEditor(project,kind,draft,datasets){
    const base=trainingRoot+'/projects/'+project.id;
    const form=el('form',null,'train-form');
    const settings=draft?.settings||{};
    const name=field('name','草稿名称',draft?.name);name.control.required=true;name.control.maxLength=120;
    form.append(name.node);
    if(kind==='collection'){
      const environment=field('backend','仿真环境',settings.backend||'mujoco',
        [['mujoco','MuJoCo'],['libero','LIBERO'],['robodojo','RoboDojo']]);
      const task=field('task_id','仿真任务 ID（可选）',settings.task_id||draft?.source?.task_key);
      task.control.maxLength=160;
      task.control.placeholder='例如 tabletop/reach_up';
      const part=field('split','数据用途',settings.split||draft?.source?.split_role||'development',partOptions);
      if(draft?.source){
        environment.control.disabled=task.control.disabled=part.control.disabled=true;
      }
      const target=field('episode_count','计划采集回合',settings.episode_count??1);
      target.control.type='number';target.control.min=1;target.control.max=100;target.control.required=true;
      form.append(environment.node,task.node,part.node,target.node);
    }else{
      const role=field('role','训练对象',settings.role||settings.algorithm||'planner',trainingRoles);
      const dataset=field('dataset_id','数据集（可选）',settings.dataset_id,
        [['','待选择'],...datasets.map(item=>[item.id,item.name||('冻结数据集 · '+item.id.slice(-8))])]);
      const seed=field('seed','训练种子',settings.seed??42);
      seed.control.type='number';seed.control.min=0;seed.control.max=4294967295;seed.control.required=true;
      form.append(role.node,dataset.node,seed.node);
    }
    if(draft?.source?.run_id)form.append(link('查看草稿来源', 'logs/run/'+draft.source.run_id+'/evidence'));
    const back=draft?base+'/drafts/'+draft.id:base;
    operation(form,async values=>{
      const {name,...next}=values;
      if(kind==='collection'){
        if(draft?.source){
          next.backend=settings.backend||'mujoco';
          next.task_id=settings.task_id||draft.source.task_key||'';
          next.split=settings.split||draft.source.split_role||'development';
        }
        next.episode_count=Number(next.episode_count);
      }
      else {next.seed=Number(next.seed);next.algorithm=next.role;}
      const data={name:name.trim(),settings:next};
      const result=draft?await api('/projects/'+project.id+'/drafts/'+draft.id,
        {method:'PATCH',data:{...data,expected_revision:draft.revision}}):
        await api('/projects/'+project.id+'/drafts',{method:'POST',data:{...data,kind}});
      return base+'/drafts/'+result.id;
    },back);
    show(title(draft?'编辑'+kinds[kind]:'新建'+kinds[kind],project.name),panel(form));
  }
  function draftDetail(project,draft,capabilities,jobs,collections,datasets=[]){
    const base=trainingRoot+'/projects/'+project.id+'/drafts/'+draft.id;
    const cfg=draft.settings||{};
    const summary=draft.kind==='collection'?
      [['仿真环境',cfg.backend],['任务 ID',cfg.task_id||draft.source?.task_key||'未选择'],['数据用途',partLabel(cfg.split||draft.source?.split_role)],['计划回合',cfg.episode_count]]:
      [['训练对象',roleLabel(cfg.role||cfg.algorithm)],['数据集',cfg.dataset_id||'未选择'],['训练种子',cfg.seed]];
    const section=panel(facts([['草稿 ID',draft.id],['项目',project.name],['版本',draft.revision],
      ['最近保存',time(draft.updated_at)],...summary]));
    if(draft.source?.run_id)section.append(el('h3','补采来源'),facts([
      ['失败报告',draft.source.report_id],['原始运行',draft.source.run_id],['方法版本',draft.source.method_id],
      ['冻结计划',draft.source.plan_id],['种子',draft.source.seed],['数据用途',partLabel(draft.source.split_role)],
    ]),link('查看原始运行', 'logs/run/'+draft.source.run_id+'/evidence'),
    link('返回来源报告',trainingRoot+'/reports/'+draft.source.report_id));
    if(safeId(cfg.dataset_id)){
      const parent=datasets.some(item=>item.id===cfg.dataset_id)?trainingRoot+'/projects/'+project.id:trainingRoot;
      section.append(link('查看数据集',parent+'/datasets/'+cfg.dataset_id));
    }
    const panels=[section];
    if(capabilities&&draft.kind==='collection'){
      const ops=panel(title('仿真采集与构建'));
      const eligible=!cfgUnsupported(draft,capabilities);
      if(capabilities.capture?.ready&&eligible)ops.append(link('提交小批采集',base+'/capture',true));
      else ops.append(el('p',capabilities.capture?.ready?'当前采集器支持 '+capabilities.task_key+' 的开发或验证草稿，每批 1 至 4 个回合。':
        capabilities.capture?.reason||'采集执行器尚未就绪。'));
      const available=(collections||[]).filter(item=>item.status==='completed'&&item.episodes?.length);
      if(capabilities.freeze?.ready&&available.length)ops.append(link('构建并冻结数据集',base+'/freeze'));
      else if(!capabilities.freeze?.ready)ops.append(el('p',capabilities.freeze?.reason||'数据读取器尚未就绪。'));
      const own=(jobs||[]).filter(job=>job.draft_id===draft.id);
      if(own.length)ops.append(el('h3','此草稿的采集与构建作业'),listView(own,job=>recordRow(
        job.kind==='capture'?'仿真采集':'数据集构建',time(job.created_at),
        trainingRoot+'/projects/'+project.id+'/jobs/'+job.id,states[job.status]||job.status)));
      panels.push(ops);
    }
    if(draft.kind==='training'&&capabilities?.smolvla_train){
      const readiness=capabilities.smolvla_train;
      const assigned=datasets.find(item=>item.id===cfg.dataset_id);
      const options=panel(title('训练作业'));
      if((cfg.algorithm||cfg.role)!=='smolvla')options.append(el('p','此训练对象可保存为草稿，工作区暂无可调用的训练器。'));
      else if(!readiness.ready)options.append(el('p',readiness.reason||'SmolVLA 训练器暂不可用。'));
      else if(!assigned)options.append(el('p','请在草稿中选择本项目已冻结的数据集。'));
      else options.append(link('核对并提交训练',base+'/train-smolvla',true));
      const history=(jobs||[]).filter(job=>job.draft_id===draft.id&&job.kind==='smolvla_train');
      if(history.length)options.append(listView(history,job=>recordRow('SmolVLA 训练',time(job.created_at),
        trainingRoot+'/projects/'+project.id+'/jobs/'+job.id,states[job.status]||job.status)));
      panels.push(options);
    }
    show(title(draft.name,kinds[draft.kind],link('编辑草稿',base+'/edit',true)),...panels);
  }
  function projectDetail(project,collections=[],datasets=[]){
    const base=trainingRoot+'/projects/'+project.id;
    const groups=['collection','training'].map(kind=>{
      const items=(project.drafts||[]).filter(item=>item.kind===kind);
      const create=link('新建'+kinds[kind],base+'/drafts/'+kind+'/new',true);
      return panel(title(kinds[kind],null,create),
        listView(items,item=>recordRow(item.name,'更新于 '+time(item.updated_at),base+'/drafts/'+item.id,'草稿'),
          empty('暂无'+kinds[kind],kind==='collection'?'新建一份草稿，登记仿真任务、数据用途和采集规模。':'新建一份草稿，登记训练对象与数据集。')));
    });
    if(collections.length)groups.push(panel(el('h3','采集批次'),listView(collections,row=>recordRow(
      row.task_key||row.id,(row.episodes?.length??0)+' 个回合 · '+partLabel(row.split),
      base+'/collections/'+row.id,states[row.status]||row.status))));
    if(datasets.length)groups.push(panel(el('h3','冻结数据集'),listView(datasets,row=>recordRow(
      row.id,'已通过目标读取器',base+'/datasets/'+row.id,'冻结'))));
    show(title(project.name,project.description||'仿真训练项目'),...groups);
  }
  function datasetDetail(row,id){
    const data=row.data||{};
    const section=panel(facts([['数据集 ID',id],['样本数',row.count??data.samples?.length],
      ['数据契约',data.schema_version],['保存时间',time(row.created_at)],['摘要',row.data_hash]]));
    if(row.source==='workspace_run_export')section.prepend(badge('从工作区运行导出'));
    if(data.samples?.length){
      const sampleRows=data.samples.slice(0,8).map(sample=>{
        const id=sample.episode_id;
        return {...sample,id,name:sample.context?.task_id||id};
      });
      section.append(el('h3','样本来源'),listView(sampleRows,sample=>safeId(sample.episode_id)&&/^\d{8}T\d{6}-/.test(sample.episode_id)?
        recordRow(sample.name,sample.episode_id,'logs/run/'+sample.episode_id+'/evidence',sample.action):
        facts([['任务',sample.name],['episode',sample.episode_id],['选择',sample.action]]),
        empty('暂无可查看来源','该数据集没有可回读的 episode。')));
    }
    show(title(row.name||id,'选择策略数据集'),section);
  }
  function jobDetail(row,id,report=false){
    const methods=Object.entries(row.frozen_plan?.methods||row.methods||{});
    const attempts=row.attempts||[];
    const data=panel(facts([['作业 ID',id],['状态',states[row.status]||row.status],['创建时间',time(row.created_at)],
      ...report?[['已保存尝试',attempts.length],['计划 ID',row.plan_id||row.frozen_plan?.id]]:[['训练类型',row.spec?.training_type||row.kind],
        ['数据集',row.spec?.dataset_id||row.spec?.dataset_ref],['产物引用',row.artifact_ref],['产物状态',row.artifact_ref?'训练服务报告':'尚无产物回执']]]));
    if(safeId(row.plan_id||row.frozen_plan?.id))data.append(link('核对冻结计划','lab/plan/'+(row.plan_id||row.frozen_plan.id)));
    const groups=[data];
    if(report){
      const rows=methods.filter(([method])=>safeId(method)).map(([method,value])=>({
        id:method,name:value.recipe?.name||value.name||method,origin:value.recipe?.controller||{},
      }));
      groups.push(panel(el('h3','冻结方法'),listView(rows,item=>{
        const origin=item.origin.training_job_id||item.origin.training_policy_id;
        const detail=recordRow(item.name,item.id,'lab/method/'+item.id);
        if(!safeId(origin))return detail;
        return panel(detail,link('查看方法登记的训练来源',trainingRoot+'/artifacts/'+origin));
      },empty('没有显式方法关联','可在原测评记录中检查该作业保存的配置。'))));
      const runs=attempts.map((item,index)=>({...item,index})).filter(item=>safeId(item.run_id));
      groups.push(panel(el('h3','原始运行'),listView(runs,item=>{
        const detail=recordRow(item.name||item.task_id||item.run_id,item.run_id,'logs/run/'+item.run_id+'/evidence',
          states[item.status]||item.status);
        if(item.success!==false||item.evaluation_valid!==true)return detail;
        const group=el('div',null,'train-source-row');
        group.append(detail,link('核对补采来源',trainingRoot+'/reports/'+id+'/supplemental/'+item.index));
        return group;
      },empty('暂无已保存的运行','此评测尚无可回读的 run ID。'))));
    }
    show(title(row.display_name||id,report?'评测报告':'训练作业',link('打开原作业记录','lab/job/'+id+'/progress')), ...groups);
  }
  function supplementalEditor(report,id,index,projects){
    const attempt=report.attempts?.[index];
    if(!attempt?.run_id)throw Error('该报告中找不到可回读的失败运行。');
    const route=trainingRoot+'/reports/'+id;
    const heading=title('核对补采来源',attempt.name||attempt.task_id);
    const source=facts([['报告作业',id],['原始运行',attempt.run_id],['方法版本',attempt.method_id],['种子',attempt.seed]]);
    if(!projects.length){
      show(heading,panel(source,empty('暂无目标项目','先创建训练项目，再从该报告核对允许回流的来源。',
        link('创建训练项目',trainingRoot+'/projects/new'))));
      return;
    }
    const form=el('form',null,'train-form');
    const project=field('project','目标训练项目','',[['','请选择项目'],...projects.map(item=>[item.id,item.name])]);
    project.control.required=true;
    const reason=el('p','选择项目后核对来源分区。','train-form-status');
    reason.setAttribute('role','status');
    form.append(project.node,reason);
    let approved=null,check=0;
    operation(form,async values=>{
      if(approved!==values.project)throw Error('请先核对目标项目与来源分区。');
      const saved=await api('/projects/'+values.project+'/supplemental-drafts',{
        method:'POST',data:{report_id:id,attempt_index:index},
      });
      return trainingRoot+'/projects/'+values.project+'/drafts/'+saved.id;
    },route);
    const submit=form.querySelector('[type=submit]');submit.textContent='保存补采草稿';submit.disabled=true;
    project.control.addEventListener('change',async()=>{
      const picked=project.control.value,ticket=++check;
      submit.disabled=true;approved=null;reason.removeAttribute('data-error');
      if(!safeId(picked)){reason.textContent='请选择目标项目。';return;}
      reason.textContent='正在核对冻结报告及分区…';
      try{
        const source=await api('/projects/'+picked+'/supplemental-source?'+new URLSearchParams({
          report_id:id,attempt_index:String(index),
        }));
        if(ticket!==check||!form.isConnected)return;
        if(source.eligible){
          approved=picked;submit.disabled=false;
          reason.textContent='允许回流 · '+partLabel(source.source.split_role);
        }else{
          reason.dataset.error='true';reason.textContent=source.reason;
        }
      }catch(error){
        if(ticket!==check||!form.isConnected)return;
        reason.dataset.error='true';reason.textContent=error.message;
      }
    });
    show(heading,panel(source,form));
  }
  const featureUnavailable=error=>error.status===404&&error.message==='Not Found';
  async function captureCapabilities(signal){
    try{return await api('/capture-capabilities',{signal});}
    catch(error){if(featureUnavailable(error))return null;throw error;}
  }
  function cfgUnsupported(draft,capabilities){
    const cfg=draft.settings||{};
    return cfg.backend!==capabilities.backend||cfg.task_id!==capabilities.task_key||
      !['development','validation'].includes(cfg.split)||!Number.isInteger(cfg.episode_count)||
      cfg.episode_count<1||cfg.episode_count>4;
  }
  function captureEditor(project,draft,capabilities){
    const base=trainingRoot+'/projects/'+project.id;
    const back=base+'/drafts/'+draft.id;
    if(!capabilities?.capture?.ready||cfgUnsupported(draft,capabilities)){
      show(title('小批仿真采集'),panel(empty('采集执行器未就绪',capabilities?.capture?.reason||'请在草稿中保存相符的仿真环境、任务和数据用途。')));
      return;
    }
    const cfg=draft.settings||{};
    const form=el('form',null,'train-form');
    const purpose=field('split','数据用途',partLabel(cfg.split));
    purpose.control.readOnly=true;
    const count=Math.max(1,Math.min(4,cfg.episode_count||1));
    const start=cfg.split==='validation'?43:42;
    const seeds=field('seeds','初态种子（逗号分隔）',Array.from({length:count},(_,index)=>start+index*2).join(', '));
    seeds.control.required=true;
    const steps=field('steps','每回合采集步数','4');
    steps.control.type='number';steps.control.min=1;steps.control.max=100;steps.control.required=true;
    form.append(purpose.node,seeds.node,steps.node);
    operation(form,async values=>{
      const raw=values.seeds.split(/[，,]/).map(x=>x.trim());
      const seeds=raw.map(Number);
      if(raw.some(x=>!/^\d+$/.test(x))||raw.length!==count||new Set(seeds).size!==seeds.length
        ||seeds.some(x=>!Number.isSafeInteger(x)||x<0||x>4294967295))
        throw Error('请填写 '+count+' 个不同的整数种子，与保存的回合数一致。');
      const job=await api('/projects/'+project.id+'/drafts/'+draft.id+'/capture',{method:'POST',data:{
        expected_revision:draft.revision,seeds,split:cfg.split,steps_per_episode:Number(values.steps),
      }});
      return base+'/jobs/'+job.id;
    },back);
    form.querySelector('[type=submit]').textContent='提交采集';
    show(title('小批仿真采集',draft.name),panel(facts([['任务',capabilities.task_key],['环境',capabilities.backend],
      ['机器人',capabilities.robot],['用途','动作与读取契约检查']]),form));
  }
  function freezeEditor(project,draft,capabilities,collections){
    const base=trainingRoot+'/projects/'+project.id;
    const back=base+'/drafts/'+draft.id;
    const rows=collections.filter(row=>row.status==='completed'&&row.episodes?.length);
    if(!capabilities?.freeze?.ready||!rows.length){
      show(title('构建并冻结'),panel(empty('数据集还无法构建',capabilities?.freeze?.reason||'请先完成小批采集并保存运行记录。')));
      return;
    }
    const form=el('form',null,'train-form');
    const chosen=new Map();
    const pools=[
      ['development','训练来源'],
      ['validation','验证来源'],
    ];
    for(const [split,label] of pools){
      const set=el('fieldset',null,'train-source-set');
      set.append(el('legend',label));
      for(const item of rows.filter(row=>row.split===split)){
        for(const episode of item.episodes){
          const row=el('label'),control=el('input');
          control.type='checkbox';
          control.name=split;control.value=episode.run_id;
          row.append(control,el('span','种子 '+episode.seed+' · '+episode.run_id));set.append(row);
          chosen.set(episode.run_id,{collection_id:item.id,run_id:episode.run_id});
        }
      }
      if(set.childNodes.length===1)set.append(el('p','此分区暂无完整回合。'));
      form.append(set);
    }
    operation(form,async ()=>{
      const data=new FormData(form);
      const train=data.getAll('development').map(id=>chosen.get(id));
      const validation=data.getAll('validation').map(id=>chosen.get(id));
      if(!train.length||!validation.length)throw Error('至少选择一个训练回合和一个独立验证回合。');
      const job=await api('/projects/'+project.id+'/drafts/'+draft.id+'/freeze',{method:'POST',data:{
        expected_revision:draft.revision,train_sources:train,validation_sources:validation,
      }});
      return base+'/jobs/'+job.id;
    },back);
    form.querySelector('[type=submit]').textContent='构建并冻结';
    show(title('构建并冻结数据集',draft.name),panel(form));
  }
  function trainSmolVla(project,draft,capabilities,datasets){
    const base=trainingRoot+'/projects/'+project.id;
    const back=base+'/drafts/'+draft.id;
    const dataset=datasets.find(item=>item.id===draft.settings?.dataset_id);
    if(draft.settings?.algorithm!=='smolvla'||!capabilities?.smolvla_train?.ready||!dataset||!(/^[a-f0-9]{64}$/).test(dataset.manifest_sha256||'')){
      show(title('提交 SmolVLA 训练'),panel(empty('当前草稿未就绪',capabilities?.smolvla_train?.reason||'请保存 SmolVLA 草稿并选择本项目的冻结数据集。',link('返回草稿',back))));
      return;
    }
    const form=el('form',null,'train-form');
    form.append(facts([['数据集版本',dataset.id],['训练种子',draft.settings.seed],
      ['训练内容','更新动作输出层，执行一次优化'],['产物验证','独立初态固定输入、权重重载与优化器恢复']]));
    operation(form,async ()=>{
      const job=await api('/projects/'+project.id+'/drafts/'+draft.id+'/train-smolvla',{method:'POST',data:{
        expected_revision:draft.revision,dataset_manifest_sha256:dataset.manifest_sha256,
      }});
      return base+'/jobs/'+job.id;
    },back);
    form.querySelector('[type=submit]').textContent='提交验证训练';
    show(title('提交 SmolVLA 训练',draft.name),panel(form));
  }
  function captureJob(project,job){
    const base=trainingRoot+'/projects/'+project.id;
    const content=panel(facts([['作业 ID',job.id],['状态',states[job.status]||job.status],['来源草稿',job.draft_id],
      ['草稿版本',job.draft_revision],['最近更新',time(job.updated_at)]]));
    if(job.error)content.append(el('p',job.error,'train-form-status'));
    if(safeId(job.collection_id))content.append(link('查看采集回合',base+'/collections/'+job.collection_id,true));
    if(safeId(job.dataset_id))content.append(link('查看冻结数据集',base+'/datasets/'+job.dataset_id,true));
    if(safeId(job.policy_artifact_id)){
      const verification=job.verification||{};
      content.append(el('h3','检查点与验证'),facts([['验证产物 ID',job.policy_artifact_id],
        ['训练作业 ID',job.training_job_id],['检查点',job.checkpoint_step],
        ['训练损失',Number.isFinite(verification.loss)?verification.loss.toFixed(4):null],
        ['固定输入',verification.fixed_input_split==='validation'?'独立验证初态':null],
        ['固定输出重载误差',verification.fixed_output_reload_max_abs],
        ['优化器恢复',verification.resume_second_step_matches_continuous?'与连续更新一致':null]]));
      content.append(link('派生测评方法',base+'/jobs/'+job.id+'/derive-policy',true),
        link('创建同初态对照',base+'/jobs/'+job.id+'/pair-methods'));
    }
    if(['queued','waiting_resource','running','verifying','cancelling'].includes(job.status)){
      activeJobNeedsPoll=true;
      content.append(button('刷新作业状态',()=>open(activePath,{force:true})));
      if(['capture','freeze','smolvla_train'].includes(job.kind)&&!['cancelling','verifying'].includes(job.status))content.append(button(
        job.kind==='capture'?'取消采集':job.kind==='freeze'?'取消构建':'取消训练',async event=>{
        const control=event.currentTarget;control.disabled=true;
        try{await api('/projects/'+project.id+'/jobs/'+job.id+'/cancel',{method:'POST'});await open(activePath,{force:true});}
        catch(error){content.append(el('p',error.message));control.disabled=false;}
      }));
      scheduleJobUpdate();
    }else{
      activeJobNeedsPoll=false;
    }
    show(title(job.kind==='capture'?'采集作业':job.kind==='smolvla_train'?'SmolVLA 训练作业':'构建作业',project.name),content);
  }
  function derivePolicy(project,job,methods){
    const base=trainingRoot+'/projects/'+project.id+'/jobs/'+job.id;
    const eligible=methods.filter(item=>item.mode==='policy'&&safeId(item.id)&&isSmolvlaBaseModel(item.model));
    if(!job.policy_artifact_id||job.status!=='completed'||!eligible.length){
      show(title('派生测评方法'),panel(empty('暂无可用的基座方法',
        '需要已通过核验的训练产物，以及测评库中的本地 SmolVLA 基座方法。',link('返回训练作业',base))));
      return;
    }
    const form=el('form',null,'train-form');
    const model=field('method_id','基座方法',eligible[0].id,eligible.map(item=>[item.id,item.name+' · '+item.id.slice(-6)]));
    const name=field('name','候选方法名称','SmolVLA · 训练候选');
    name.control.required=true;name.control.maxLength=120;
    form.append(facts([['已核验产物',job.policy_artifact_id],['冻结数据集',job.dataset_id],
      ['检查点',job.checkpoint_step]]),model.node,name.node);
    operation(form,async values=>{
      const methodPath='/api/lab/methods/'+values.method_id;
      const baseline=await request(methodPath);
      if(!baseline.recipe)throw Error('基座方法缺少可读的执行配置，请刷新后再试。');
      const saved=await request(methodPath+'/derive',{method:'POST',data:{
        name:values.name.trim(),recipe:baseline.recipe,verified_policy_artifact_id:job.policy_artifact_id,
      }});
      if(!safeId(saved.id))throw Error('派生接口未返回有效方法。');
      return 'lab/method/'+saved.id;
    },base);
    form.querySelector('[type=submit]').textContent='保存候选方法';
    show(title('派生测评方法',project.name),panel(form));
  }
  function pairMethods(project,job,methods,dataset,collections){
    const back=trainingRoot+'/projects/'+project.id+'/jobs/'+job.id;
    const paired=methods.filter(method=>method.model==='verified-policy:'+job.policy_artifact_id&&
      methods.some(base=>base.id===method.parent_id&&isSmolvlaBaseModel(base.model)));
    const runs=new Map(collections.flatMap(item=>(item.episodes||[]).map(episode=>[episode.run_id,item.id])));
    const possible=[['train','开发'],['validation','验证']].flatMap(([key,label])=>(dataset.sources?.[key]||[])
      .filter(source=>runs.has(source.run_id)).map(source=>[source.run_id,label+' · 种子 '+source.seed+' · '+source.run_id]));
    if(!paired.length||!possible.length){
      show(title('同初态对照'),panel(empty('对照条件尚未满足','先从此训练产物派生本地 SmolVLA 方法，并核对冻结数据的原始回合。',link('返回训练作业',back))));
      return;
    }
    const form=el('form',null,'train-form');
    const candidate=field('candidate','候选方法',paired[0].id,paired.map(item=>[item.id,item.name+' · '+item.id.slice(-6)]));
    const source=field('run','冻结来源',possible[0][0],possible);
    form.append(candidate.node,source.node,facts([['环境','MuJoCo · SO-101 · 抬升末端'],
      ['共同预算','10 控制步 · 1 秒仿真 · 120 秒墙钟'],['补采','只接受开发分区的原生未通过结果']]));
    operation(form,async values=>{
      const selected=paired.find(method=>method.id===values.candidate);
      const saved=await api('/projects/'+project.id+'/evaluation-plans',{method:'POST',data:{
        dataset_id:dataset.id,dataset_manifest_sha256:dataset.manifest_sha256,
        collection_id:runs.get(values.run),source_run_id:values.run,
        base_method_id:selected.parent_id,candidate_method_id:selected.id,max_steps:10,
      }});
      if(!safeId(saved.id))throw Error('未取得冻结计划 ID。');
      return 'lab/plan/'+saved.id;
    },back);
    form.querySelector('[type=submit]').textContent='保存冻结对照计划';
    show(title('同初态对照',project.name),panel(form));
  }
  function scheduleJobUpdate(){
    if(pollTimer!=null){doc.defaultView.clearTimeout(pollTimer);pollTimer=null;}
    const path=activePath,ticket=revision;
    pollTimer=doc.defaultView.setTimeout(()=>{
      pollTimer=null;
      if(ticket===revision&&path===activePath&&!host.hidden&&doc.body.dataset.routePage==='lab')void open(path,{force:true,quiet:true});
    },2200);
  }
  function collectionDetail(project,collection){
    const base=trainingRoot+'/projects/'+project.id+'/collections/'+collection.id;
    show(title('采集批次',collection.task_key),
      panel(facts([['采集批次 ID',collection.id],['状态',states[collection.status]||collection.status],
        ['实际回合数',collection.episodes?.length??0],['计划回合数',collection.planned_episodes],
        ['记录频率',collection.fps ? collection.fps+' Hz' : null],['数据用途',partLabel(collection.split)]])),
      panel(el('h3','采集回合'),listView(collection.episodes||[],row=>recordRow('种子 '+row.seed,
        row.run_id,base+'/runs/'+row.run_id,row.native_success===true?'原生验收通过':'原生验收未通过'),
        empty('暂无回合','采集结束后可抽查观测、动作和回执。'))));
  }
  function episodeDetail(project,episode){
    const list=el('div',null,'train-frames');
    for(const row of (episode.pairs||[]).slice(0,8)){
      const frame=panel(el('h3','动作 '+row.round),facts([['动作前时刻',row.before_time],['动作后时刻',row.after_time],
        ['实际控制步',row.control_steps]]));
      const images=el('div',null,'train-views');
      for(const view of row.views||[]){
        if(typeof view.url!=='string'||!view.url.startsWith('/api/'))continue;
        const cell=el('figure'),img=el('img');img.src=view.url;img.loading='lazy';img.alt=view.name;
        cell.append(img,el('figcaption',view.name));images.append(cell);
      }
      frame.append(images);list.append(frame);
    }
    show(title('回合样本',project.name),panel(facts([['运行 ID',episode.run_id],['初态摘要',episode.state_id],
      ['种子',episode.seed],['有效动作',episode.transitions],['数据用途',partLabel(episode.split)],
      ['原生验收',episode.native_success===true?'通过':'未通过']])),list);
  }
  function frozenDatasetDetail(project,row){
    const loader=row.loader_receipt||{};
    const shape=loader.batch_shapes||loader.tensor_shapes||loader.shapes||{};
    const display={'observation.state':'机器人状态','action':'动作块','observation.images.camera1':'正面图像',
      'observation.images.camera2':'侧面图像','observation.images.camera3':'腕部图像'};
    const tensors=Object.entries(display).filter(([key])=>Array.isArray(shape[key]))
      .map(([key,label])=>[label,shape[key].join(' × ')]);
    const additional=Object.entries(shape).filter(([key,value])=>!Object.hasOwn(display,key)&&Array.isArray(value))
      .map(([key,value])=>[key,value.join(' × ')]);
    const info=panel(facts([['数据集 ID',row.id],['构建摘要',row.identity],['状态',row.status==='loader_verified'?'已冻结 · 读取通过':row.status],
      ['读取器',loader.loader||loader.version||(row.technical?.lerobot?'LeRobot '+row.technical.lerobot:null)],
      ['训练 / 验证回合',(row.sources?.train?.length??0)+' / '+(row.sources?.validation?.length??0)],
      ['最终测试',row.final_test==='not_in_training_dataset'?'此数据集未包含最终测试回合':'未记录']]));
    const panels=[info];
    if(tensors.length){
      const batch=panel(el('h3','训练器实读第一个 batch'),facts(tensors));
      if(additional.length){const extra=el('details');extra.append(el('summary','其他张量和掩码'),facts(additional));batch.append(extra);}
      panels.push(batch);
    }
    show(title('冻结数据集',project.name),...panels);
  }
  async function render(path,signal,ticket){
    const [section='projects',id,part,draftId,action]=path.split('/').filter(Boolean);
    const alive=()=>!signal.aborted&&revision===ticket;
    if(section==='projects'){
      if(id==='new'){projectCreation();return;}
      if(!id){
        const rows=await api('/projects',{signal});if(!alive())return;
        show(title('训练项目',null,link('新建项目',trainingRoot+'/projects/new',true)),
          panel(listView(rows,item=>recordRow(item.name,'创建于 '+time(item.created_at),trainingRoot+'/projects/'+item.id),
            empty('从一个仿真项目开始','创建项目后即可登记采集与训练草稿。'))));return;
      }
      if(!safeId(id))throw Error('项目编号无效。');
      const project=await api('/projects/'+id,{signal});if(!alive())return;
      const projectAPI='/projects/'+id;
      const capabilities=await captureCapabilities(signal);if(!alive())return;
      if(part==='jobs'&&safeId(draftId)){
        const job=await api(projectAPI+'/jobs/'+draftId,{signal});
        if(action==='derive-policy'){
          const payload=await request('/api/lab/methods',{signal});
          if(alive())derivePolicy(project,job,payload.methods||[]);
        }else if(action==='pair-methods'&&safeId(job.dataset_id)){
          const [payload,dataset,collections]=await Promise.all([
            request('/api/lab/methods',{signal}),api(projectAPI+'/datasets/'+job.dataset_id,{signal}),api(projectAPI+'/collections',{signal}),
          ]);
          if(alive())pairMethods(project,job,payload.methods||[],dataset,collections);
        }else if(alive())captureJob(project,job);
        return;
      }
      if(part==='collections'&&safeId(draftId)){
        const target=projectAPI+'/collections/'+draftId;
        if(action==='runs'){
          const runId=path.split('/')[5];
          if(!safeId(runId))throw Error('运行编号无效。');
          const episode=await api(target+'/runs/'+runId,{signal});
          if(alive())episodeDetail(project,episode);
        }else{const collection=await api(target,{signal});if(alive())collectionDetail(project,collection);}
        return;
      }
      if(part==='datasets'&&safeId(draftId)){
        const row=await api(projectAPI+'/datasets/'+draftId,{signal});
        if(alive())frozenDatasetDetail(project,row);
        return;
      }
      if(part!=='drafts'){
        const [batches,versions]=capabilities?await Promise.all([
          api(projectAPI+'/collections',{signal}),api(projectAPI+'/datasets',{signal}),
        ]):[[],[]];
        if(alive())projectDetail(project,batches,versions);return;
      }
      if(Object.hasOwn(kinds,draftId)&&action==='new'){
        const datasets=draftId==='training'?await (capabilities?.smolvla_train?api(projectAPI+'/datasets',{signal}):getRecord('datasets',null,signal)):[];
        if(alive())draftEditor(project,draftId,null,datasets);return;
      }
      if(!safeId(draftId))throw Error('草稿编号无效。');
      const draft=await api('/projects/'+id+'/drafts/'+draftId,{signal});if(!alive())return;
      if(action==='edit'){
        const datasets=draft.kind==='training'?await (capabilities?.smolvla_train?api(projectAPI+'/datasets',{signal}):getRecord('datasets',null,signal)):[];
        if(alive())draftEditor(project,draft.kind,draft,datasets);
      }else if(action==='capture'){
        captureEditor(project,draft,capabilities);
      }else if(draft.kind==='collection'&&capabilities){
        const [jobs,collections]=await Promise.all([api(projectAPI+'/jobs',{signal}),api(projectAPI+'/collections',{signal})]);
        if(alive()){
          if(action==='freeze')freezeEditor(project,draft,capabilities,collections);
          else draftDetail(project,draft,capabilities,jobs,collections);
        }
      }else if(draft.kind==='training'&&capabilities?.smolvla_train){
        const [jobs,datasets]=await Promise.all([api(projectAPI+'/jobs',{signal}),api(projectAPI+'/datasets',{signal})]);
        if(alive()){
          if(action==='train-smolvla')trainSmolVla(project,draft,capabilities,datasets);
          else draftDetail(project,draft,capabilities,jobs,[],datasets);
        }
      }else draftDetail(project,draft);
      return;
    }
    if(section==='datasets'){
      if(id){
        if(!safeId(id))throw Error('数据集编号无效。');
        const row=await getRecord('datasets',id,signal);if(alive())datasetDetail(row,id);
      }else{
        const rows=await getRecord('datasets',null,signal);if(!alive())return;
        show(title('数据资产',null,link('导入选择策略数据','lab/train')),
          panel(listView(rows,row=>recordRow(row.name||row.id,'保存于 '+time(row.created_at),trainingRoot+'/datasets/'+row.id,
            (row.count??0)+' 条样本'),empty('暂无数据集','可以在现有选择策略入口导入受支持的运行记录。'))));
      }
      return;
    }
    if(section==='jobs'||section==='reports'){
      const report=section==='reports';
      if(id){
        if(!safeId(id))throw Error('作业编号无效。');
        const row=await getRecord('jobs',id,signal);
        if(isReportJob(row)!==report)throw Error('找不到此类别的作业。');
        if(report&&part==='supplemental'){
          if(!/^\d{1,6}$/.test(draftId||''))throw Error('子任务编号无效。');
          const projects=await api('/projects',{signal});
          if(alive())supplementalEditor(row,id,Number(draftId),projects);
        }else if(alive())jobDetail(row,id,report);
        return;
      }
      const rows=(await getJobs(signal)).filter(row=>isReportJob(row)===report);if(!alive())return;
      show(title(report?'评测报告':'训练作业',null,link(report?'查看测评计划':'打开训练服务',report?'lab/plans':'lab/remote')),
        panel(listView(rows,item=>recordRow(item.display_name||item.name||item.id,'创建于 '+time(item.created_at),
          trainingRoot+'/'+section+'/'+item.id,states[item.status]||item.status),
          empty(report?'暂无评测报告':'暂无训练作业',report?'冻结并运行测评计划后，可按真实作业 ID 查看报告。':'现有训练服务提交的作业将在这里显示。'))));
      return;
    }
    if(section==='artifacts'){
      if(id){
        if(!safeId(id))throw Error('产物编号无效。');
        const selector=id.startsWith('policy-')&&!id.startsWith('policy-artifact-');
        const row=await getRecord(selector?'policies':'jobs',id,signal);if(!alive())return;
        if(!selector&&(isReportJob(row)||(!row.artifact_ref&&!row.policy_artifact_id)))throw Error('此作业没有已记录的训练产物。');
        const jobs=await getJobs(signal);if(!alive())return;
        const reports=jobs.filter(job=>{
          if(!isReportJob(job))return false;
          const methodList=[...Object.values(job.methods||{}),...Object.values(job.frozen_plan?.methods||{})];
          return methodList.some(method=>{
            const origin=method?.recipe?.controller;
            if(!origin)return false;
            return selector?origin.training_policy_id===id:(origin.training_job_id===id||origin.verified_policy_artifact?.artifact_id===id);
          });
        });
        show(title(row.name||row.display_name||id,selector?'选择策略':'训练服务报告的产物',
          selector?link('查看选择策略','lab/train'):link('查看来源作业',trainingRoot+'/jobs/'+id)),
          panel(facts([['记录 ID',id],['算法或引用',row.policy?.algorithm||row.artifact_ref||row.policy_artifact_id],
            ['加载回执',row.load_receipt?.id||'暂无加载回执']])),
          panel(el('h3','方法关联的评测'),listView(reports,item=>recordRow(item.display_name||item.name||item.id,item.id,
            trainingRoot+'/reports/'+item.id,'方法登记来源'),
          empty('暂无关联报告','有相同训练来源 ID 的冻结评测报告会显示在这里。'))));

      }else{
        const [policies,jobs]=await Promise.all([getRecord('policies',null,signal),getJobs(signal)]);if(!alive())return;
        const rows=[...policies,...jobs.filter(item=>!isReportJob(item)&&(item.artifact_ref||item.policy_artifact_id))];
        show(title('模型产物',null,link('模型 API 目录','model-api/models')),
          panel(listView(rows,row=>recordRow(row.name||row.display_name||row.id,row.id,trainingRoot+'/artifacts/'+row.id,
            row.id.startsWith('policy-')&&!row.id.startsWith('policy-artifact-')?'选择策略':'服务报告'),empty('暂无已记录产物','训练服务回传产物，或保存选择策略版本后会显示在这里。'))));
      }
      return;
    }
    show(title('算力与服务','从现有训练服务检查连通性及支持的操作。'),
      panel(link('打开训练服务','lab/remote',true), link('查看选择策略基线','lab/train')));
  }
  async function open(path='',{force=false,quiet=false}={}){
    if(path===activePath&&!force&&body.childNodes.length){
      if(activeJobNeedsPoll&&pollTimer==null)scheduleJobUpdate();
      return;
    }
    if(pollTimer!=null){doc.defaultView.clearTimeout(pollTimer);pollTimer=null;}
    activeJobNeedsPoll=false;
    activePath=path;
    abort?.abort();
    abort=new AbortController();const signal=abort.signal,ticket=++revision;
    const [section='projects',id,part,draftId,action]=path.split('/');
    const base=trainingRoot+'/'+section;
    let parent=id?base:null;
    let parentLabel=navigation.find(([key])=>key===section)?.[1]||'列表';
    if(section==='projects'&&id&&part==='drafts'){
      const inDraftAction=['edit','capture','freeze','train-smolvla'].includes(action);
      parent=base+'/'+id+(inDraftAction?'/drafts/'+draftId:'');
      parentLabel=inDraftAction?'草稿详情':'项目详情';
    }
    if(section==='projects'&&id&&part&&part!=='drafts'){
      parent=base+'/'+id;parentLabel='项目详情';
      if(part==='jobs'&&draftId&&['derive-policy','pair-methods'].includes(action)){parent+='/jobs/'+draftId;parentLabel='作业详情';}
      if(part==='collections'&&draftId&&action==='runs'){parent+='/collections/'+draftId;parentLabel='采集批次';}
    }
    if(section==='reports'&&id&&part==='supplemental'){parent=base+'/'+id;parentLabel='评测报告';}
    breadcrumb.hidden=!parent;
    breadcrumb.replaceChildren(...(parent?[link('← 返回'+parentLabel,parent)]:[]));
    for(const [key,item] of navLinks){
      if(section===key)item.setAttribute('aria-current','page');
      else item.removeAttribute('aria-current');
    }
    if(!quiet){const loading=el('p','正在读取训练工作台…','train-loading');loading.setAttribute('role','status');show(loading);}
    try{await render(path,signal,ticket);}
    catch(error){
      if(signal.aborted||ticket!==revision)return;
      const unavailable=error.status===404&&error.message==='Not Found'&&section==='projects'&&!path.split('/')[1];
      show(panel(empty(unavailable?'当前工作区尚未启用训练项目':'读取失败',
        unavailable?'数据、作业和报告可从上方各栏继续查看。':error.message,
        button('重新读取',()=>open(path,{force:true})))));
    }
  }
  return {open,refresh:()=>open(activePath,{force:true})};
}
