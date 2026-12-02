import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {callCostSummary,renderLabCostMetric} from '../src/lab_costs.js';

test('a service-published tariff is labeled as an estimate on the monitoring card',()=>{
  const {document}=dom('<main><strong></strong><p></p></main>');
  const summary=callCostSummary({session_calls:[{call_id:'a',status:'complete',
    pricing:{provider:'service_metadata',source_url:'https://custom.example/v1/models/demo'},
    cost:{status:'complete',known_amount_available:true,known_amount_usd:0.15,evidence_type:'service_published_estimate'}}]});
  renderLabCostMetric(document.querySelector('strong'),document.querySelector('p'),summary);
  assert.equal(summary.serviceEstimates,1);
  assert.equal(summary.publicEstimates,0);
  assert.match(document.querySelector('p').textContent,/1 次按接入服务公布的单价估算/);
  assert.doesNotMatch(document.querySelector('p').textContent,/官方表价|服务商返回费用/);
  assert.equal(document.querySelector('a'),null);
});
