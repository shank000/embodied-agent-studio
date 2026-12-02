import test from 'node:test';import assert from 'node:assert/strict';import fs from 'node:fs';import vm from 'node:vm';import {marked} from 'marked';import {dom} from './dom_fixture.mjs';
import postcss from 'postcss';
const root='';
function setup(navigator={}){
 const {document,window}=dom('<nav class="workspace-nav"><button data-page="workspace">工作台</button></nav><section id="workspace-view"></section>');
 const ctx={document,marked,navigator};let jumps=0;document.querySelector('[data-page="workspace"]').addEventListener('click',()=>jumps++);
 const names={firstTask:'docs/manual/FIRST_TASK.md',apis:'docs/manual/MODEL_APIS.md',qwen:'docs/manual/QWEN_CLOSED_LOOP.md',choices:'docs/manual/HARNESS_CHOICES.md',troubleshooting:'docs/manual/RESULTS_HELP.md',usage:'docs/USAGE.md',router:'docs/PROBABILITY_ROUTER.md',harnesses:'docs/NATIVE_ROBOT_HARNESSES.md',autonomy:'docs/AUTONOMOUS_HARNESS.md',training:'docs/manual/TRAINING_EVALUATION.md',community:'docs/manual/SKILLS_PROFILE.md'};
 for(const [name,p] of Object.entries(names))ctx[name]=fs.readFileSync(fs.existsSync(root+p)?root+p:p,'utf8');
 const context=vm.createContext(ctx);vm.runInContext(fs.readFileSync(root+'src/manual.js','utf8').replace(/^import .*;$/gm,'').replace(/export /g,''),context);vm.runInContext('initManual({content:{documents:{start:firstTask,apis,qwen,harness:choices,router,troubleshooting,training,community,native:harnesses,autonomy,usage},parseManual:source=>marked.parse(source)}})',context);
 return {document,window,get jumps(){return jumps;}};
}
test('guide supports task-to-provider navigation with an aligned table of contents',()=>{
 const ui=setup(),$=s=>ui.document.querySelector(s);
 assert.match($('.manual-article-body h1').textContent,/第一次/);assert.equal($('.guide-flow').children.length,6);
 const link=$('a[href="#manual-apis"]');link.click();assert.match($('.manual-article-body h1').textContent,/申请/);
 assert.equal($('.manual-outline nav').children.length,$('.manual-article-body').querySelectorAll('h2').length);
 for(const a of $('.manual-article-body').querySelectorAll('a[href^="http"]')){assert.equal(a.target,'_blank');assert.match(a.rel,/noopener/);}
 assert.equal($('#manual-reference').hidden,true);$('[data-topic="autonomy"]').click();assert.equal($('#manual-reference').hidden,false);
});
test('search can find Qwen, exact error codes, and recover from an empty result without changing experiment controls',()=>{
 const ui=setup(),$=s=>ui.document.querySelector(s),input=$('#manual-search');
 input.value='Qwen';input.dispatchEvent(new ui.window.Event('input'));assert.equal($('[data-topic="qwen"]').hidden,false);
 input.value='401';input.dispatchEvent(new ui.window.Event('input'));assert.match($('.manual-article-body').textContent,/401/);assert.equal($('.manual-topic-group').hidden,true);
 input.value='nonexistentzzzz';input.dispatchEvent(new ui.window.Event('input'));assert.match($('#manual-search-status').textContent,/没有匹配/);
 input.value='';input.dispatchEvent(new ui.window.Event('input'));$('[data-topic="start"]').click();$('[data-guide-action="workbench"]').click();assert.equal(ui.jumps,1);
});
test('internal chapter links resolve and no illustrative model endpoint is presented as a live preset',()=>{
 const ui=setup();for(const button of ui.document.querySelectorAll('[data-topic]')){button.click();for(const a of ui.document.querySelectorAll('.manual-article-body a[href^="#manual-"]'))assert.ok(ui.document.querySelector('[data-topic="'+a.getAttribute('href').slice(8)+'"]'),a.outerHTML);}
 const doc=ui.document;doc.querySelector('[data-topic="qwen"]').click();
 doc.querySelector('[data-guide-route="next"]').click();
 const addressRow=[...doc.querySelectorAll('.guide-connection-values>div')].find(row=>row.firstElementChild.textContent.trim().endsWith('API 地址'));
 assert.ok(addressRow,'The setup reference must state where the API address comes from');
 const shown=[...addressRow.querySelectorAll('[data-route-panel]')].filter(panel=>!panel.hidden);
 assert.equal(shown.length,1);assert.match(shown[0].textContent,/部署方提供的 Base URL/);assert.doesNotMatch(shown[0].textContent,/https?:\/\//);
 assert.equal(doc.querySelector('.manual-article-body input,.manual-article-body select,.manual-article-body textarea'),null);
 assert.equal(doc.querySelector('#config-model'),null);
});


test('Qwen guide opens the existing configuration without changing or submitting it',()=>{
 const ui=setup(),doc=ui.document;let agent=0,model=0;
 const a=doc.createElement('button');a.id='agent-tab';a.addEventListener('click',()=>agent++);doc.body.append(a);
 const m=doc.createElement('button');m.setAttribute('aria-label','配置模型连接与 Router');m.addEventListener('click',()=>model++);doc.body.append(m);
 doc.querySelector('[data-topic="qwen"]').click();doc.querySelector('[data-guide-action="model-config"]').click();
 assert.equal(ui.jumps,1);assert.equal(agent,1);assert.equal(model,1);assert.equal(doc.querySelector('.guide-flow').children.length,5);
 assert.ok(doc.querySelector('.manual-index details.manual-outline'));
});

test('guided directory is an accessible disclosure that closes on selection and Escape without losing chapters',()=>{
 const ui=setup(),doc=ui.document,view=doc.querySelector('#manual-view');doc.querySelector('[data-topic="qwen"]').click();
 const toggle=doc.querySelector('#manual-directory-toggle'),panel=doc.querySelector('#manual-directory-panel'),search=doc.querySelector('#manual-search');
 const topics=[...panel.querySelectorAll('[data-topic]')];let inputFocus=0,toggleFocus=0,articleFocus=0;
 search.focus=()=>inputFocus++;toggle.focus=()=>toggleFocus++;doc.querySelector('#manual-article').focus=()=>articleFocus++;
 assert.equal(toggle.tagName,'BUTTON');assert.equal(toggle.type,'button');assert.equal(toggle.textContent,'目录与搜索');
 assert.equal(toggle.getAttribute('aria-controls'),panel.id);assert.equal(toggle.hidden,false);assert.equal(panel.hidden,true);
 assert.equal(view.classList.contains('manual-guided'),true);assert.equal(toggle.getAttribute('aria-expanded'),'false');
 toggle.click();assert.equal(panel.hidden,false);assert.equal(toggle.getAttribute('aria-expanded'),'true');assert.equal(inputFocus,1);
 const escape=new ui.window.Event('keydown',{bubbles:true,cancelable:true});escape.key='Escape';search.dispatchEvent(escape);
 assert.equal(escape.defaultPrevented,true);assert.equal(panel.hidden,true);assert.equal(toggleFocus,1);
 toggle.click();doc.querySelector('[data-topic="qwen"]').click();assert.equal(panel.hidden,true);assert.equal(toggle.getAttribute('aria-expanded'),'false');assert.equal(articleFocus,1);
 assert.deepEqual([...panel.querySelectorAll('[data-topic]')],topics,'directory nodes and all chapters are retained');
 toggle.click();doc.querySelector('[data-topic="apis"]').click();assert.equal(toggle.hidden,true);assert.equal(panel.hidden,false);assert.equal(view.classList.contains('manual-guided'),false);
 assert.equal(ui.jumps,0);
});

test('search-driven chapter changes keep the search reachable; explicit guide selection closes the panel',()=>{
 const ui=setup(),doc=ui.document,input=doc.querySelector('#manual-search'),panel=doc.querySelector('#manual-directory-panel');
 const search=text=>{input.value=text;input.dispatchEvent(new ui.window.Event('input'));};
 search('guide-config-reference'); // Existing text search selects the Qwen chapter from a reference page.
 assert.equal(doc.querySelector('#manual-view').classList.contains('manual-guided'),true);
 assert.equal(panel.hidden,false);assert.equal(doc.querySelector('#manual-directory-toggle').getAttribute('aria-expanded'),'true');
 search('nonexistentzzzz');assert.match(doc.querySelector('#manual-search-status').textContent,/没有匹配/);assert.equal(panel.hidden,false);
 search('');doc.querySelector('[data-topic="qwen"]').click();assert.equal(panel.hidden,true);
 doc.querySelector('#manual-directory-toggle').click();assert.equal(input.value,'');
 assert.equal(doc.querySelectorAll('#manual-search').length,1);assert.equal(ui.jumps,0);
});

test('five guide steps align headings, navigation and pager while keeping routes independent',()=>{
 const ui=setup(),doc=ui.document;doc.querySelector('[data-topic="qwen"]').click();
 const stages=[...doc.querySelectorAll('.guide-stage')],steps=[...doc.querySelectorAll('.guide-step')];
 const titles=['获取接口','配置连接','单轮验证','连续任务','检查结果'];
 assert.equal(stages.length,5);assert.equal(steps.length,5);
 assert.deepEqual(stages.map(stage=>stage.querySelector('h2').textContent),titles);
 for(const [i,stage] of stages.entries()){
  assert.equal(stage.parentElement,doc.querySelector('.manual-article-body'));
  assert.equal(steps[i].textContent,String(i+1)+titles[i]);
  assert.equal(stage.getAttribute('aria-labelledby'),stage.querySelector('h2').id);
 }
 const pager=doc.querySelector('.guide-pager'),current=()=>stages.filter(stage=>!stage.hidden);
 assert.equal(pager.firstElementChild.disabled,true);assert.deepEqual(current(),[stages[0]]);
 for(let i=1;i<titles.length;i++){
  assert.equal(pager.lastElementChild.textContent,'下一步：'+titles[i]);pager.lastElementChild.click();
  assert.deepEqual(current(),[stages[i]]);assert.equal(steps[i].getAttribute('aria-current'),'step');
 }
 assert.equal(pager.lastElementChild.hidden,true);pager.firstElementChild.click();assert.deepEqual(current(),[stages[3]]);
 steps[1].click();assert.deepEqual(current(),[stages[1]]);
 doc.querySelector('[data-guide-route="next"]').click();
 for(const x of doc.querySelectorAll('[data-route-panel="cloud"]'))assert.equal(x.hidden,true);
 for(const x of doc.querySelectorAll('[data-route-panel="next"]'))assert.equal(x.hidden,false);
 assert.deepEqual(current(),[stages[1]],'switching provider does not reset the reading step');
 doc.querySelector('[data-guide-route="cloud"]').click();
 for(const x of doc.querySelectorAll('[data-route-panel="next"]'))assert.equal(x.hidden,true);
 steps[0].click();assert.equal(pager.firstElementChild.disabled,true);assert.equal(ui.jumps,0);
});

test('all embedded guide images resolve to published public assets',()=>{
 for(const name of fs.readdirSync('docs/manual'))if(name.endsWith('.md')){
  const content=fs.readFileSync('docs/manual/'+name,'utf8');
  for(const match of content.matchAll(/<img[^>]+src="(\/assets\/[^"?]+)"/g))assert.ok(fs.existsSync('public'+match[1]),name+': '+match[1]);
 }
});

test('guide copies exact public connection values and reports clipboard failure without changing configuration',async()=>{
 const copied=[];const ui=setup({clipboard:{writeText:async text=>{copied.push(text);}}}),doc=ui.document;
 doc.querySelector('[data-topic="qwen"]').click();
 for(const button of doc.querySelectorAll('[data-copy-text]'))button.click();
 await new Promise(resolve=>setImmediate(resolve));
 assert.deepEqual(copied,['qwen3.8-flash','https://dashscope.aliyuncs.com/compatible-mode/v1']);
 assert.equal(ui.jumps,0);assert.match(doc.querySelector('.guide-copy-status').textContent,/已复制/);
 const failed=setup({clipboard:{writeText:async()=>{throw Error('denied');}}});
 failed.document.querySelector('[data-topic="qwen"]').click();failed.document.querySelector('[data-copy-text]').click();
 await new Promise(resolve=>setImmediate(resolve));
 assert.match(failed.document.querySelector('.guide-copy-status').textContent,/手动复制/);assert.equal(failed.jumps,0);
});

test('route copy feedback clears when changing provider without changing clipboard or configuration',async()=>{
 const copied=[];const ui=setup({clipboard:{writeText:async text=>copied.push(text)}}),doc=ui.document;
 doc.querySelector('[data-topic="qwen"]').click();
 const status=doc.querySelector('.guide-copy-status'),copy=doc.querySelector('[aria-label="复制 API 地址"]');
 copy.click();await new Promise(resolve=>setImmediate(resolve));assert.equal(status.textContent,'API 地址已复制');
 doc.querySelector('[data-guide-route="next"]').click();assert.equal(status.textContent,'');
 doc.querySelector('[data-guide-route="cloud"]').click();assert.equal(status.textContent,'','returning to the prior route cannot imply a new copy');
 assert.deepEqual(copied,['https://dashscope.aliyuncs.com/compatible-mode/v1']);assert.equal(ui.jumps,0);
 copy.click();await new Promise(resolve=>setImmediate(resolve));assert.equal(status.textContent,'API 地址已复制');
 assert.deepEqual(copied,['https://dashscope.aliyuncs.com/compatible-mode/v1','https://dashscope.aliyuncs.com/compatible-mode/v1']);
});

test('route copy feedback cannot reappear from a pending copy after switching away and back',async()=>{
 for(const reject of [false,true]){
  let settle;const copied=[];const ui=setup({clipboard:{writeText:text=>{copied.push(text);return new Promise((resolve,fail)=>{settle=()=>reject?fail(Error('denied')):resolve();});}}}),doc=ui.document;
  doc.querySelector('[data-topic="qwen"]').click();
  doc.querySelector('[aria-label="复制 API 地址"]').click();
  doc.querySelector('[data-guide-route="next"]').click();
  doc.querySelector('[data-guide-route="cloud"]').click();
  settle();await new Promise(resolve=>setImmediate(resolve));
  assert.equal(doc.querySelector('.guide-copy-status').textContent,'','a stale success or failure belongs to the old route visit');
  assert.deepEqual(copied,['https://dashscope.aliyuncs.com/compatible-mode/v1']);assert.equal(ui.jumps,0);
 }
});

test('failed guide image has explicit manual retry without automatic requests or experiment changes',()=>{
 const ui=setup(),doc=ui.document;doc.querySelector('[data-topic="qwen"]').click();
 const img=doc.querySelector('.guide-config-image'),status=doc.querySelector('.manual-image-status'),retry=status.querySelector('button'),original=img.getAttribute('src');
 assert.equal(status.hidden,true);img.dispatchEvent(new ui.window.Event('error'));
 assert.equal(status.hidden,false);assert.match(status.textContent,/图示加载失败/);
 retry.click();assert.equal(img.getAttribute('src'),original);assert.equal(retry.disabled,true);
 img.dispatchEvent(new ui.window.Event('error'));assert.equal(retry.disabled,false);
 img.dispatchEvent(new ui.window.Event('load'));assert.equal(status.hidden,true);assert.equal(ui.jumps,0);
});


test('guided footer follows the body in the same article and is removed when leaving the tutorial',()=>{
 const ui=setup(),doc=ui.document;doc.querySelector('[data-topic="qwen"]').click();
 const article=doc.querySelector('#manual-article'),pager=doc.querySelector('.guide-pager');
 assert.equal(pager.parentElement,article);assert.equal(article.classList.contains('has-guide'),true);
 const visible=[...article.children].filter(node=>!node.hidden);
 assert.ok(visible.indexOf(pager)===visible.indexOf(doc.querySelector('.manual-article-body'))+1,
  'only the existing hidden API reference may separate reading content and the pager');
 doc.querySelector('[data-topic="apis"]').click();assert.equal(doc.querySelector('.guide-pager'),null);assert.equal(article.classList.contains('has-guide'),false);
 doc.querySelector('[data-topic="qwen"]').click();assert.equal(doc.querySelectorAll('.guide-pager').length,1);
});

test('one configuration page keeps the real unsaved image and the complete provider-specific checklist',()=>{
 const ui=setup(),doc=ui.document;doc.querySelector('[data-topic="qwen"]').click();
 const steps=[...doc.querySelectorAll('.guide-step')];steps[1].click();
 const stage=[...doc.querySelectorAll('.guide-stage')][1],figure=stage.querySelector('figure.guide-config-reference');
 assert.equal(stage.hidden,false);assert.ok(figure);assert.equal(figure.closest('details'),null);
 assert.match(figure.querySelector('figcaption').textContent,/百炼配置示例（未保存，Key 空白）/);
 const image=figure.querySelector('.guide-config-image');
 assert.equal(image.getAttribute('src'),'/assets/guide-model-fields-6b2b587c2f16.jpg');
 assert.equal(image.getAttribute('width'),'670');assert.equal(image.getAttribute('height'),'390');
 assert.match(image.getAttribute('alt'),/未保存.*Key 留空.*未提交配置/);
 const harness=figure.querySelector('.guide-harness-crop img');assert.ok(harness);
 assert.equal(harness.getAttribute('src'),'/assets/guide-qwen-config-detail-808860b4f2b0.jpg');
 assert.equal(harness.getAttribute('width'),'680');assert.equal(harness.getAttribute('height'),'506');
 assert.match(harness.getAttribute('alt'),/工作台视觉闭环.*受限动作决策.*10.*未保存/);
 assert.equal(figure.querySelector('a').getAttribute('href'),harness.getAttribute('src'));
 assert.equal(figure.querySelector('button,input,select,textarea,[role="textbox"],[role="combobox"]'),null);
 const notes=stage.querySelector('.guide-config-notes'),items=[...notes.querySelectorAll('.guide-config-checklist>li')];
 assert.equal(items.length,3);
 assert.match(items[0].textContent,/工作台视觉闭环.*受限动作决策.*10 轮/);
 assert.match(items[1].textContent,/Chat Completions \/ 兼容 \/ 路由服务/);
 const settings=Object.fromEntries([...notes.querySelectorAll('.guide-setting-list>div')].map(row=>[row.querySelector('dt').textContent,row.querySelector('dd').textContent]));
 assert.deepEqual(settings,{'Harness':'工作台视觉闭环','运行模式':'受限动作决策','轮数上限':'10 轮','协议':'Chat Completions / 兼容 / 路由服务','连接值':'按下方填写模型、API 地址与 Key。','推理强度':'服务默认','Router':'保持关闭'});
 assert.match(items[2].textContent,/应用 Harness 与模型.*重开核对以上设置及连接值/s);
 assert.match(stage.textContent,/保存成功只代表配置被接受.*真实调用验证/s);
 assert.match(stage.textContent,/北京通用地址仍可用.*实际优先复制控制台同地域业务空间 Base URL/s);
 assert.equal(stage.querySelector('[data-guide-action="model-config"]').textContent,'打开配置');
 assert.equal(stage.querySelector('input,select,textarea'),null);
 assert.equal(doc.querySelector('.guide-field-map,.guide-schema-figure,.guide-reference-card'),null);
 const copies=[...stage.querySelectorAll('[data-copy-text]')];assert.equal(copies.length,2);
 for(const button of copies){
  assert.equal(button.closest('.guide-config-notes'),null,'URLs and copying belong to the full-width connection area');
  assert.equal(button.closest('.guide-connection-values').parentElement,stage);
 }
 const fields=[...stage.querySelectorAll('.guide-connection-values>div')];assert.equal(fields.length,3);
 const visibleValue=row=>[...row.querySelectorAll('[data-route-panel]')].filter(panel=>!panel.hidden).map(panel=>panel.querySelector('code')?.textContent||panel.textContent).join('');
 doc.querySelector('[data-guide-route="next"]').click();
 assert.equal(visibleValue(fields[0]),'部署方提供的模型 ID');assert.equal(visibleValue(fields[1]),'部署方提供的 Base URL');assert.equal(visibleValue(fields[2]),'部署方提供的鉴权 Key');
 for(const action of stage.querySelectorAll('.guide-copy-actions'))assert.equal(action.hidden,true);
 const warning=figure.querySelector('figcaption [data-route-panel="next"]');assert.equal(warning.hidden,false);
 assert.match(warning.textContent,/截图仅供字段位置参考.*部署方提供的值/);
 assert.match(stage.querySelector('.guide-config-footnote [data-route-panel="next"]').textContent,/不使用图中百炼值/);
 assert.equal(figure.querySelector('.guide-config-image'),image,'the actual unsaved source image is not rewritten for the other provider');
 doc.querySelector('[data-guide-route="cloud"]').click();
 assert.equal(visibleValue(fields[0]),'qwen3.8-flash');assert.equal(visibleValue(fields[1]),'https://dashscope.aliyuncs.com/compatible-mode/v1');
 for(const action of stage.querySelectorAll('.guide-copy-actions'))assert.equal(action.hidden,false);
 assert.equal(warning.hidden,true);assert.equal(ui.jumps,0);
});

test('execution guide uses consistent budgets and separates examples from success criteria',()=>{
 const ui=setup(),doc=ui.document;doc.querySelector('[data-topic="qwen"]').click();
 const stages=[...doc.querySelectorAll('.guide-stage')];
 for(const stage of stages.slice(2,4)){
  assert.ok(stage.querySelector('.guide-execution-layout figure img'));
  assert.equal(stage.querySelector('form,input,select,textarea'),null);
  assert.match(stage.querySelector('figcaption').textContent,/空闲实拍.*未调用模型/);
  assert.equal(stage.querySelector('[data-guide-action]').dataset.guideAction,'workbench');
 }
 assert.ok(stages[2].querySelector('.guide-single-target'),'annotation keeps the single-round control in context');
 const budget=stages[3].querySelector('.guide-control-reference img');
 assert.equal(budget.getAttribute('src'),'/assets/guide-budget-ten-52b2c6286e2f.jpg');
 assert.equal(budget.getAttribute('width'),'391');assert.equal(budget.getAttribute('height'),'294');
 assert.match(budget.getAttribute('alt'),/120 秒.*最多 10 轮.*未调用模型/);
 assert.doesNotMatch(stages[3].textContent,/轮数不限|截图时的设置/);
 assert.match(stages[2].textContent,/MuJoCo.*Franka Panda.*lift_red.*Seed 42.*三路相机/s);
 assert.match(stages[2].textContent,/单轮.*不代表任务成功/);
 assert.match(stages[3].textContent,/暂停不是停止模型调用/);
 assert.match(stages[3].textContent,/开始前开启录制.*API 调用按服务商计费/);
 const result=stages[4],criteria=result.querySelector('.guide-result-criteria');
 assert.equal(criteria.closest('details'),null);
 assert.match(criteria.textContent,/红块中心高于桌面.*> 80 mm.*连续保持仿真时间.*≥ 0.3 s/s);
 assert.match(criteria.textContent,/原生物理评价器确认.*模型声明完成不能替代物理验收/s);
 assert.match(criteria.querySelector('.guide-criteria-label').textContent,/判据示意，非实测结果/);
 assert.equal(criteria.querySelector('[role="status"],[role="progressbar"],button,input'),null,'criterion illustration is neither live status nor an interactive control');
 assert.match(criteria.querySelector('.guide-criteria-endpoint').textContent,/两项同时满足.*连续满足至少 0.3 秒仿真时间.*原生物理评价器确认/s);
 assert.deepEqual([...result.querySelectorAll('.guide-result-route strong')].map(e=>e.textContent),['物理验收','执行时间线','用量与回放']);
 const physical=result.querySelector('.guide-physical-example');
 assert.ok(physical.closest('details.guide-idle-example'),'idle snapshot is separate inspectable evidence, not the claimed endpoint');
 assert.equal(physical.closest('details').hasAttribute('open'),false);assert.match(physical.textContent,/空闲物理快照，非 Qwen 运行/);
 assert.match(physical.querySelector('img').getAttribute('alt'),/23.9 mm.*80 mm.*0 s.*0.3 s/);
 assert.equal(result.querySelector('.guide-failure-example').hasAttribute('open'),false);
 assert.match(result.querySelector('.guide-reading-help').textContent,/缺失的用量或价格不计为零.*网络与排队.*不能称为模型纯推理耗时/s);
 assert.equal(result.querySelector('.guide-history-reading'),null,'an unrelated request must not look like this guide’s outcome');
 let started=0;for(const id of ['send','agent-one-round']){const b=doc.createElement('button');b.id=id;b.addEventListener('click',()=>started++);doc.body.append(b);}
 for(const stage of stages.slice(2,4))stage.querySelector('[data-guide-action]').click();
 assert.equal(ui.jumps,2);assert.equal(started,0);
});

test('red-task result preserves stopped non-LLM evidence, physical thresholds and unknown costs',()=>{
 const ui=setup(),doc=ui.document;doc.querySelector('[data-topic="qwen"]').click();
 const steps=[...doc.querySelectorAll('.guide-step')];steps[4].click();
 const stage=[...doc.querySelectorAll('.guide-stage')][4],figure=stage.querySelector('.guide-result-example');
 assert.equal(stage.hidden,false);
 assert.equal(figure.querySelector('figcaption').textContent,'红块任务停止验收示例（非 Qwen 实测）');
 assert.equal(figure.querySelector('.guide-outcome-heading b').textContent,'物理验收未通过');
 assert.equal(figure.querySelector('.guide-outcome-heading span').textContent,'已停止（用户停止）');
 assert.match(figure.textContent,/UI验收测试端点-非LLM.*等待停止.*未执行机械臂动作.*不是机器人成功证据/s);
 const rows=[...figure.querySelectorAll('tbody tr')].map(row=>[...row.querySelectorAll('td')].map(cell=>cell.textContent));
 assert.deepEqual(rows,[['红块中心高于桌面','23.928 mm','> 80 mm'],['条件连续满足','0 s','≥ 0.3 s']]);
 const metrics=Object.fromEntries([...figure.querySelectorAll('.guide-sample-metrics>div')].map(row=>[row.querySelector('dt').textContent,row.querySelector('dd').textContent]));
 assert.deepEqual(metrics,{'测试请求':'1 次','墙钟时间':'79.32 s','累计等待':'79.05 s','总 Token':'未记录','输出 Token':'未记录','费用':'不可估算'});
 assert.match(figure.textContent,/不是模型推理耗时/);
 assert.match(figure.textContent,/缺失的用量或价格不计为零/);
 assert.doesNotMatch(figure.textContent,/reach_up|末端距抬高目标|27\.59|2\.36|0\.06|达到决策步数上限/);
 const example=figure.closest('details.guide-failure-example');assert.ok(example);
 assert.equal(example.hasAttribute('open'),false);assert.equal(example.querySelector('summary').textContent,'查看未通过示例');
 const evidence=figure.querySelector('.guide-interface-source');assert.equal(evidence.tagName,'DIV','one disclosure reveals both the actual example and full image');
 assert.match(evidence.textContent,/20261107T190727-7e38ceeb5b/);assert.match(evidence.textContent,/lift_red/);
 const image=evidence.querySelector('img');assert.equal(image.getAttribute('src'),'/assets/guide-red-result-edda809fbf4e.jpg');
 assert.equal(image.getAttribute('width'),'1030');assert.equal(image.getAttribute('height'),'730');
 assert.equal(evidence.querySelector('a').getAttribute('href'),image.getAttribute('src'));
 assert.match(image.getAttribute('alt'),/非 LLM.*用户停止.*非 Qwen 实测/);
 assert.equal(figure.querySelector('button,input,select,textarea'),null);assert.equal(ui.jumps,0);
});

test('manual keeps one reading scroll, a natural footer, hidden contract and existing visual tokens',()=>{
 const css=postcss.parse(fs.readFileSync('src/manual.css','utf8'));
 const rules=new Map();const seen=new Set();
 css.walkRules(rule=>{
  const context=[];for(let parent=rule.parent;parent?.type==='atrule';parent=parent.parent)context.unshift(parent.name+':'+parent.params);
  const key=context.join('/')+'|'+rule.selector;
  assert.equal(seen.has(key),false,'no duplicate selector in the same cascade context: '+key);seen.add(key);
  if(!context.length)rules.set(rule.selector,Object.fromEntries(rule.nodes.filter(n=>n.type==='decl').map(n=>[n.prop,n.value])));
 });
 assert.equal(rules.get('#manual-view .manual-article.has-guide').height,'auto');
 assert.equal(rules.get('#manual-view .manual-article.has-guide').overflow,'auto');
 assert.equal(rules.get('#manual-view .is-guided').overflow,'visible');
 assert.equal(rules.get('#manual-view .is-guided')['max-width'],'1040px');
 assert.equal(rules.get('#manual-view .guide-stage')['min-height'],'0');
 assert.equal(rules.get('#manual-view .guide-pager')['max-width'],'1040px');
 assert.equal(rules.get('#manual-view .guide-interface-source img').height,'auto');
 assert.equal(rules.get('#manual-view .guide-interface-source img').width,'100%');
 assert.equal(rules.get('#manual-view .guide-config-image')['max-width'],'670px');
 assert.equal(rules.get('#manual-view .guide-config-image').height,'auto');
 assert.equal(rules.get('#manual-view .guide-config-layout')['grid-template-columns'],'minmax(0,680px) minmax(280px,1fr)');
 assert.equal(rules.get('#manual-view .guide-config-layout').gap,'20px');
 assert.equal(rules.has('body.studio-ui[data-studio-page=manual]'),false,'manual uses the shared shell rail');
 assert.equal(rules.has('body.studio-ui[data-studio-page=manual] .page-heading'),false,'manual keeps the shared header title');
 assert.equal(rules.has('body.studio-ui[data-studio-page=manual] .workspace-nav :is(button,a)>span'),false,'manual navigation keeps shared label breakpoints');
 assert.equal(rules.get('#manual-view[aria-busy=true] .manual-article')['min-height'],'min(540px,calc(100dvh - 128px))');
 assert.equal(rules.get('#manual-load-status')['min-height'],'72px');
 assert.equal(rules.get('#manual-view')['grid-template-columns'],'164px minmax(0,1fr)');
 assert.equal(rules.get('#manual-view.manual-guided').display,'grid');
 assert.equal(rules.get('#manual-view.manual-guided')['grid-template-columns'],'minmax(0,1fr)','closed directory leaves no empty reserved column');
 assert.equal(rules.get('#manual-view.manual-guided').margin,'0','content aligns to the workspace instead of floating in a central empty band');
 const openDirectory=rules.get('#manual-view.manual-guided:has(.manual-index:not([hidden]))');
 assert.equal(openDirectory['grid-template-columns'],'164px minmax(0,1fr)');
 assert.equal(rules.get('#manual-view.manual-guided .manual-index')['grid-column'],'1');
 assert.equal(rules.get('#manual-view.manual-guided:has(.manual-index:not([hidden])) .manual-article')['grid-column'],'2');
 assert.equal(rules.get('#manual-view .manual-index').position,'sticky');
 assert.equal(rules.get('#manual-view.manual-guided .manual-index').position,undefined,'directory remains an in-flow grid item, never an absolute overlay');
 assert.equal(rules.has('#manual-view .guide-single-image::after'),false,'the original control screenshot is not washed out by an overlay');
 for(const viewport of [1440,1600]){
  // Shell, main padding, chapter column/gap, article padding, scrollbar allowance.
  // This is a CSS width budget, not a browser layout/height acceptance claim.
  for(const open of [false,true]){
   const shell=Math.min(open?1260:1080,viewport-170-32);
   const article=Math.min(1040,shell-(open?164+12:0)-40-20);
   assert.ok(680+20+280<=article,`${viewport} directory=${open}: real image and readable field list fit`);
   assert.ok(76+8+45*8.4+8+50<=article,`${viewport}: exact API URL and copy fit outside the checklist`);
  }
 }
 for(const selector of ['.guide-harness-crop','.guide-model-crop']){
  assert.equal(rules.get('#manual-view '+selector)['box-sizing'],'content-box','borders do not shift source-pixel crop coordinates');
  assert.equal(rules.get('#manual-view '+selector).overflow,'hidden');
 }
 const close=(a,b)=>assert.ok(Math.abs(a-b)<.001);
 close(670*parseFloat(rules.get('#manual-view .guide-config-image')['margin-top'])/100,-104);
 for(const [selector,max] of [['.guide-control-reference img','391px'],['.guide-physics-reference img','650px']]){
  assert.equal(rules.get('#manual-view '+selector)['max-width'],max);
  assert.equal(rules.get('#manual-view '+selector).height,'auto');
 }
 assert.equal(rules.get('#manual-view .guide-flow-five')['grid-template-columns'],'repeat(5,minmax(0,1fr))');
 assert.equal(rules.get('#manual-view .guide-pager').position,'static');
 assert.equal(rules.get('#manual-view .guide-pager').margin,'0');
 assert.equal(rules.get('#manual-view .guide-pager button:first-child')['grid-column'],'1');
 assert.equal(rules.get('#manual-view .guide-pager button:last-child')['grid-column'],'2');
 assert.equal(rules.get('#manual-view[hidden], #manual-view [hidden]').display,'none');
 assert.ok(rules.has('#manual-view .guide-map'),'other chapter map remains styled');
 css.walkDecls(decl=>{
  if(decl.parent.selector?.includes('[data-studio-page=lab]'))return;
  if(decl.prop==='font-size'){
   let size=decl.value;
   if(size==='var(--font-title)'){
    const tokens=new Map();postcss.parse(fs.readFileSync('src/radix.css','utf8')).walkDecls(d=>tokens.set(d.prop,d.value));
    assert.equal(tokens.get('--font-title'),'28px');size=tokens.get('--font-title');
   }
   assert.ok(['14px','16px','28px'].includes(size),decl.toString());
  }
  if(/^border(?:-(?:top|right|bottom|left|block|inline)(?:-(?:start|end))?)?(?:-width)?$/.test(decl.prop))
   assert.match(decl.value,/^(?:0|none|0\.5px(?:\s|$))/,decl.toString());
  if(/(?:^color$|color$|^background$)/.test(decl.prop))assert.match(decl.value,/^(?:var\(--(?:slate|indigo|amber|red|white)[\w-]*\)|transparent)$/,decl.toString());
  if(decl.prop==='box-shadow')assert.equal(decl.value,'none');
  assert.notEqual(decl.prop,'animation');
 });
});
