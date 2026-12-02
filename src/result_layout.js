import {createSectionTabs} from './section_tabs.js';
import {refreshRoundTimeline} from './rounds.js';

export function installResultLayout(doc=document){
 const host=doc.querySelector('.log-detail-panel');if(!host||host.dataset.layeredResults)return ()=>{};
 host.dataset.layeredResults='true';
 const get=id=>doc.getElementById(id),create=(tag,className,text)=>{const node=doc.createElement(tag);if(className)node.className=className;if(text)node.textContent=text;return node;};
 const hide=(node,value)=>{if(node.hidden!==value)node.hidden=value;};
 const root=create('div','result-layered');host.append(root);
 const tabs=createSectionTabs(root,'result-detail',[['overview','结果概览'],['execution','执行过程'],['usage','用量与费用'],['evidence','视频与证据']]);
 const overview=tabs.panels.get('overview');
 const findings=create('section','result-key-findings');findings.id='result-key-findings';findings.innerHTML='<div><h3>结果要点</h3><span class="result-verdict"></span></div><ul></ul>';overview.append(findings);
 function move(target,ids){for(const id of ids){const node=get(id);if(node&&!target.contains(node))target.append(node);}}
 function disclosure(title){const details=create('details','surface-disclosure');details.append(create('summary',null,title));return details;}
 move(overview,['result-task-text','result-summary','result-data-issues']);
 const more=create('button','result-metrics-toggle','展开全部指标');more.type='button';more.setAttribute('aria-expanded','false');get('result-summary').after(more);
 more.addEventListener('click',()=>{const expanded=host.classList.toggle('result-metrics-expanded');more.textContent=expanded?'收起次要指标':'展开全部指标';more.setAttribute('aria-expanded',String(expanded));});
 move(overview,['result-robotics-panel']);
 const validation=disclosure('验收条件与证据'),metadata=disclosure('实验信息与配置');
 const outcomeDetails=disclosure('完整运行说明');move(outcomeDetails,['result-outcome-message']);
 move(validation,['result-evaluation']);move(metadata,['result-description']);overview.append(outcomeDetails,validation,metadata);move(overview,['result-children']);
 move(tabs.panels.get('execution'),['result-round-timeline']);
 tabs.buttons.get('execution').addEventListener('click',()=>refreshRoundTimeline(get('result-round-timeline')));
 move(tabs.panels.get('usage'),['result-round-charts','result-chart-note','result-cost-panel','result-experiment-costs']);
 move(tabs.panels.get('evidence'),['log-video']);
 for(const id of ['result-calls','log-detail']){const details=get(id)?.closest('.result-raw');if(details)tabs.panels.get('evidence').append(details);}
 const pricing=host.querySelector('.pricing-monitor');if(pricing){const details=disclosure('价格来源与更新');pricing.before(details);details.append(pricing);}
 let runId=null,last='';
 function update(){
   const id=get('log-detail-id')?.textContent||'';
   // IDs are an internal change signal, never a visible headline.
   if(runId!==id){runId=id;tabs.set('overview');host.classList.remove('result-metrics-expanded');more.textContent='展开全部指标';more.setAttribute('aria-expanded','false');validation.open=false;metadata.open=false;last='';}
   hide(root,!id);
   const evaluation=get('result-evaluation'),badge=get('result-evaluation-result'),outcome=get('result-outcome-message');
   const verdict=!evaluation?.hidden?badge?.textContent||'验收结果未记录':outcome&&!outcome.hidden&&outcome.classList.contains('error')?'运行出现问题':'等待结果';
   const problems=[...host.querySelectorAll('#result-evaluation-evidence .evaluation-failures li')].map(node=>node.textContent.trim());
   if(!problems.length)for(const row of host.querySelectorAll('#result-evaluation-evidence tr')){if(row.querySelector('.evaluation-check.failed')){const cells=row.querySelectorAll('td');problems.push(`${cells[0]?.textContent}：实际 ${cells[1]?.textContent}，要求 ${cells[2]?.textContent}`);}}
   if(!problems.length&&!evaluation?.hidden)problems.push(badge?.classList.contains('success')?'已通过环境验收，具体判据和测量值可在下方展开查看。':'当前记录未确认任务通过，请结合验收证据判断。');
   if(outcome&&!outcome.hidden&&outcome.classList.contains('error'))problems.unshift(outcome.textContent.trim());
   const visible=problems.filter(Boolean).slice(0,3).map(text=>text.length>160?text.slice(0,157)+'…':text),key=JSON.stringify([verdict,visible,badge?.className]);
   if(key!==last){last=key;findings.querySelector('.result-verdict').textContent=verdict;findings.dataset.success=String(!evaluation?.hidden&&!!badge?.classList.contains('success'));const list=findings.querySelector('ul');list.replaceChildren();for(const text of visible)list.append(create('li',null,text));}
   hide(more,get('result-summary').children.length<=4);
   hide(validation,!!evaluation?.hidden);hide(outcomeDetails,!!outcome?.hidden);
   // The native benchmark section is created lazily by the original renderer.
   const benchmark=get('result-native-benchmark');if(benchmark&&benchmark.parentElement!==overview)more.after(benchmark);
   const program=get('result-harnesspai');if(program&&!overview.contains(program))overview.append(program);
 }
 const observer=new doc.defaultView.MutationObserver(records=>{
   if(records.some(record=>{const node=record.target.nodeType===3?record.target.parentElement:record.target;return !node.closest?.('#result-key-findings,.surface-section-tabs,.result-metrics-toggle,#result-robotics-panel');}))update();
 });
 observer.observe(host,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:['hidden']});update();
 return ()=>observer.disconnect();
}
