import test from 'node:test';
import assert from 'node:assert/strict';
import {parsePageRoute,pageRoutePath,parentPageRoute} from '../src/page_navigation.js';
test('addresses keep plan, method, job and result identities separate',()=>{
 for(const path of ['lab/plans','lab/records','lab/new/tasks','lab/method/method-123/edit','lab/plan/plan-123','lab/job/job-1/analysis','lab/job/job-1/attempt/0','logs/run/run-1/usage','logs/analysis','skills'])
  assert.equal(pageRoutePath(parsePageRoute('#/'+path)),path);
 assert.equal(pageRoutePath(parsePageRoute('#lab')),'lab/plans');
});
test('unknown and malformed URLs cannot create arbitrary view selectors',()=>{
 for(const hash of ['#/%E0%A4%A','#/not-a-page'])assert.equal(parsePageRoute(hash).page,'workspace');
 assert.equal(pageRoutePath(parsePageRoute('#/logs/run/<script>')),'logs');
 assert.equal(pageRoutePath(parsePageRoute('#/lab/job/job-1/attempt/-1')),'lab/job/job-1/progress');
});
test('direct links have a stable parent without browser history',()=>{
 assert.equal(parentPageRoute(parsePageRoute('#/lab/job/a/attempt/4')),'lab/job/a/progress');
 assert.equal(parentPageRoute(parsePageRoute('#/lab/job/a/evidence')),'lab/records');
 assert.equal(parentPageRoute(parsePageRoute('#/logs/run/r/usage')),'logs');
});
