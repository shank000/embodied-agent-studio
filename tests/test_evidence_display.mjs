import test from 'node:test';
import assert from 'node:assert/strict';
import './browser_modules.mjs';
const {sceneEvidenceSummaryMarkup,evaluationEvidenceMarkup}=await import('../src/research.js');
test('live metric uses readable millimetres while preserving original evidence and verdict',()=>{
 const sample={success:false,checks:[{key:'height',label:'物体高度',actual:0.023928,expected:'> 0.08',unit:'m',passed:false}]};
 const before=structuredClone(sample);const html=sceneEvidenceSummaryMarkup(sample);
 assert.match(html,/23.9 mm/);assert.match(html,/&gt; 80 mm/);assert.match(html,/class="pending"/);
 assert.match(evaluationEvidenceMarkup(sample),/0.023928 m/);assert.deepEqual(sample,before);
});
test('unknown and non-metric conditions retain their native meaning',()=>{
 const html=sceneEvidenceSummaryMarkup({checks:[{key:'a',actual:null,expected:'not numeric',unit:'m',passed:false},{key:'b',actual:.3,expected:'>= 0.3',unit:'s',passed:false}]});
 assert.match(html,/未记录/);assert.match(html,/not numeric m/);assert.match(html,/0.3 s/);assert.doesNotMatch(html,/NaN/);
});
