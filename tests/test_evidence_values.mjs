import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {dom} from './dom_fixture.mjs';
import {evidenceMarkup,evidenceMessage,toolEvidenceMarkup,renderEventJournal} from '../src/evidence_values.js';
import {createLabEvidenceView} from '../src/lab_evidence.js';
import {roundMarkup} from '../src/rounds.js';

test('evidence preserves actual zero, false, unknown and untrusted text as distinct readable values',()=>{
 const record={round:0,success:false,reward:null,feedback:'<img onerror=alert(1)>',request_id:'x'.repeat(32),source_sha256:'c'.repeat(64),action:{position:[0,-0.5,2]}};
 const {document}=dom(evidenceMarkup(record));const text=document.body.textContent;
 assert.match(text,/轮次0/);assert.match(text,/任务成功否/);assert.match(text,/奖励未记录/);
 assert.match(text,/<img onerror/);assert.equal(document.querySelector('img'),null);
 assert.doesNotMatch(text,/xxxxxxxxxx|cccccccc|request_id|sha256|[{}]/);
 assert.deepEqual([...document.querySelectorAll('.ev-vector li')].map(n=>n.textContent),['0','-0.5','2']);
 const fenced=dom(evidenceMarkup('```json\n{"reward":0}\n```',{prose:true})).document;assert.equal(fenced.querySelector('pre'),null);assert.match(fenced.body.textContent,/奖励0/);
 assert.equal(evidenceMessage('{"error":{"message":"缺少模型回复"}}'),'缺少模型回复');
 assert.match(evidenceMessage('crash librtx.scenedb.plugin.so 0x001234'),/仿真渲染进程/);
});

test('large arrays stay bounded and link to the exact record; normal model prose survives',()=>{
 const payload=Array.from({length:2000},(_,n)=>({name:'观测 '+n,actions:Array(300).fill(n)}));
 const {document}=dom(evidenceMarkup(payload,{download:'/api/runs/a/download'}));
 assert.ok(document.querySelectorAll('*').length<200);
 assert.match(document.body.textContent,/2,?000 项/);
 assert.equal(document.querySelector('a[download]').getAttribute('href'),'/api/runs/a/download');
 const prose='保持高度。\n等待夹爪闭合。';assert.equal(dom(evidenceMarkup(prose,{prose:true})).document.querySelector('pre').textContent,prose);
 const args=dom(toolEvidenceMarkup([{name:'move_tip',arguments:'{"position":[1,2,3],"status":"<ok>"}'}])).document;
 assert.match(args.body.textContent,/move_tip.*位置.*状态<ok>/);assert.doesNotMatch(args.body.textContent,/[{}]/);
});

test('event journal is lazy, paginated newest first and retains unrelated open rows across refreshes',()=>{
 const {document,Event}=dom('<details><summary>最近事件</summary><div id="journal"></div></details>');
 const host=document.getElementById('journal'),fold=host.parentElement;
 const events=Array.from({length:50},(_,n)=>({event:'tool_call',timestamp:'2026-11-18T00:00:'+String(n).padStart(2,'0')+'Z',data:{round:n+1,name:'move_'+n}}));
 renderEventJournal(host,events,'run-A');assert.equal(host.querySelector('.ev-page-item'),null);
 fold.setAttribute('open','');fold.dispatchEvent(new Event('toggle'));
 assert.equal(host.querySelectorAll('.ev-page-item').length,6);assert.match(host.querySelector('.ev-page-item summary').textContent,/工具调用.*第 50 轮/);
 const row=host.querySelector('.ev-event');row.setAttribute('open','');
 const changed=structuredClone(events);changed[48].data.name='updated';
 renderEventJournal(host,changed,'run-A');assert.equal(host.querySelector('.ev-event'),row);assert.ok(row.hasAttribute('open'));
 host.querySelector('[data-ev-step="1"]').click();
 assert.match(host.querySelector('.ev-page-item summary').textContent,/第 44 轮/);
 renderEventJournal(host,changed,'run-A');assert.match(host.querySelector('.ev-page-item summary').textContent,/第 44 轮/);
 renderEventJournal(host,[events[0]],'run-B');assert.equal(host.querySelectorAll('.ev-page-item').length,1);assert.equal(host.querySelector('.ev-event').hasAttribute('open'),false);
});

test('official native groups are drillable, paginated and exact on each page',()=>{
 const {document,Event}=dom('<div id="host"></div>'),host=document.getElementById('host');
 const batches=Array.from({length:14},(_,i)=>({method_id:'m',definition:'任务 '+(i+1),planned_episodes:25,valid_episodes:2,successes:0,mean_score:i===0?null:0,completed_episode_success_rate:0}));
 const view=createLabEvidenceView(host);
 view.update({id:'job-native',status:'completed',methods:{m:{recipe:{name:'方法甲'}}},tasks:[],attempts:[],aggregate:{official_episode_groups:batches,native_scores:[]}});
 const native=host.querySelector('.evidence-native');assert.equal(native.hidden,false);assert.equal(native.querySelector('.ev-page-item'),null);
 native.setAttribute('open','');native.dispatchEvent(new Event('toggle'));
 assert.equal(native.querySelectorAll('.ev-page-item').length,6);
 const text=native.querySelector('.ev-page-item').textContent;
 assert.match(text,/方法甲.*计划回合25.*有效回合2.*平均得分未记录.*有效回合成功率0%/);
 native.querySelector('[data-ev-step="1"]').click();assert.match(native.querySelector('.ev-page-item').textContent,/任务 7/);
});

test('rounds cap bulky stage histories, retain the latest feedback and keep the raw download optional',()=>{
 const events=Array.from({length:200},(_,n)=>({event:'execution',data:{name:'本轮反馈 '+n}}));
 const {document}=dom('<details>'+roundMarkup({round:9,status:'complete',events,reward:0},'run/A')+'</details>');
 assert.equal(document.querySelectorAll('.round-event').length,13);
 assert.match(document.body.textContent,/最近 12 \/ 200/);assert.match(document.body.textContent,/本轮反馈 199/);
 assert.equal(document.querySelector('a[download]').getAttribute('href'),'/api/runs/run%2FA/download');
});

test('lab state is passed in memory; evidence downloads and result event display are retained',async()=>{
 const [lab,html]=await Promise.all([readFile(new URL('../src/lab.js',import.meta.url),'utf8'),readFile(new URL('../index.html',import.meta.url),'utf8')]);
 assert.match(lab,/publishLabJob\(document,row\)/);
 assert.doesNotMatch(lab,/id="lab-evidence"/);
 assert.match(lab,/id="lab-export-evidence"[^>]+download/);
 const {document}=dom(html);assert.equal(document.querySelector('#log-detail').tagName,'DIV');
 assert.ok(document.querySelector('#log-download').hasAttribute('download'));
});
