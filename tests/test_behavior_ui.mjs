import assert from 'node:assert/strict';
import test from 'node:test';
import {behaviorPlan,behaviorScore,behaviorPlanMarkup,behaviorResultMarkup} from '../src/behavior.js';
import {dom} from './dom_fixture.mjs';

const form={task:' turning_on_radio ',instances:'0, 1，2',mode:'public_test',host:'127.0.0.1',port:'8001',
  scheme:'ws',policy:'fixture',rollouts:'1',maxSteps:'',video:true,wall:'3600'};
test('benchmark form uses native evaluator fields and preserves official default step budget',()=>{
  const result=behaviorPlan(form);
  assert.deepEqual(result.instance_indices,[0,1,2]);assert.equal(result.task_name,'turning_on_radio');
  assert.equal(result.max_steps,null);assert.equal(result.record_video,true);assert.equal(result.policy_port,8001);
  assert.equal(result.max_wall_time_s,3600);
});
test('instance typos and duplicate episodes are rejected before submission',()=>{
  for(const instances of ['0,0','-1','foo','1.5'])assert.throws(()=>behaviorPlan({...form,instances}));
});
test('visible benchmark plan and rollout show real instance counts, Q and success without exposing raw command logs',()=>{
  const plan={release:'v1.0',settings:{task_name:'手动开灯',policy_name:'策略甲',mode:'public_test',instance_indices:[0,1],num_rollouts:3},expected_results:6,ready:false,commands:[{argv:['bash','file']}],revision:'7d'.repeat(20)};
  const preview=dom(behaviorPlanMarkup(plan)).document.body;
  assert.match(preview.textContent,/手动开灯.*策略甲.*公开测试.*每实例回合3.*预计总回合6/);assert.doesNotMatch(preview.textContent,/bash|argv|7d7d|[{}]/);
  const row=dom(behaviorResultMarkup({instance_index:0,result:{task:'<bad>',rollout_id:0,success:false,q_score:{final:.6},steps:0,time:{simulator_time:0}}})).document.body;
  assert.match(row.textContent,/实例0.*回合编号0.*原生验收否.*目标完成分数0.6.*执行步数0/);assert.equal(row.querySelector('bad'),null);
});

test('partial Q is distinct from full success and missing score is unknown',()=>{
  assert.match(behaviorScore({success:false,q_score:.8}),/完全成功：否.*0.800/);
  assert.match(behaviorScore({success:true,q_score:{final:1}}),/完全成功：是.*1.000/);
  assert.match(behaviorScore({}),/未判定.*未返回/);
});
