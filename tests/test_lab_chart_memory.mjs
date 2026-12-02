import test from 'node:test';
import assert from 'node:assert/strict';
import './browser_modules.mjs';
import {callCostSummary} from '../src/lab_costs.js';
const {compactLabChartPage}=await import('../src/lab.js');

test('chart projection releases raw evidence and preserves timing, token and cost semantics',()=>{
 const raw='raw payload '.repeat(100000),at='2026-11-16T00:00:00Z';
 const calls=[
  {call_id:'paid',model:'Model A',status:'complete',started_at:at,ended_at:at,total_tokens:5,cost:{known_amount_available:true,known_amount_usd:.3,notes:[raw]}},
  {call_id:'included',billing_scope:'included',cost:{amount_usd:4}},
  {call_id:'zero',cost:{amount_usd:0}},
  {call_id:'subscription',cost:{has_reference:true,known_reference_amount_available:true,known_reference_amount_usd:.4}},
  {call_id:'missing',status:'complete'},
  {call_id:'pending',status:'running',requested_model:'fallback',routing:{resolved_model:'resolved',raw_response:raw},usage:{prompt_tokens:10,completion_tokens:2,raw},probability_router:{target_id:'route-a',debug:raw}}
 ].map(call=>({...call,public_text:raw,reasoning:{text:raw},raw_response:{body:raw}}));
 const original={run_id:'run',active:true,total:3,rounds:[{round:1,status:'complete',started_at:at,calls,before:{raw},after:{raw},events:[raw]}],preparation_calls:[calls[0]],session_calls:[{call_id:'aggregate',usage_scope:'harness_session',cost:{excluded_from_total:true},public_text:raw}],execution_trace:{spans:[{payload:raw}]}};
 const projected=compactLabChartPage(original);
 assert.deepEqual(callCostSummary(projected),callCostSummary(original));
 assert.equal(projected.rounds[0].calls[0].total_tokens,5);
 assert.deepEqual(projected.rounds[0].calls[5].usage,{prompt_tokens:10,completion_tokens:2});
 assert.deepEqual(projected.rounds[0].calls[5].routing,{resolved_model:'resolved'});
 assert.equal(projected.rounds[0].calls[0].started_at,at);
 assert.equal(projected.total,3);assert.equal(projected.active,true);
 assert.ok(JSON.stringify(projected).length<JSON.stringify(original).length/1000);
 assert.equal('events' in projected.rounds[0],false);assert.equal('execution_trace' in projected,false);
 assert.equal(original.rounds[0].calls[0].public_text,raw,'saved public evidence is not modified');
 projected.rounds[0].calls[0].cost.known_amount_usd=2;
 assert.equal(original.rounds[0].calls[0].cost.known_amount_usd,.3,'cache does not retain mutable nested source objects');
});

test('chart projection preserves missing usage and accepts empty historical records',()=>{
 assert.deepEqual(compactLabChartPage({}).rounds,[]);
 const data={preparation_calls:[{call_id:'a',status:'complete',input_tokens:null,output_tokens:0}],rounds:null,session_calls:null};
 assert.deepEqual(callCostSummary(compactLabChartPage(data)),callCostSummary(data));
 assert.equal(compactLabChartPage(data).preparation_calls[0].input_tokens,null);
});
