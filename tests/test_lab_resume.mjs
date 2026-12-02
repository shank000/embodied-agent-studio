import test from 'node:test';
import assert from 'node:assert/strict';
import {resumeSummary,evaluationExecutions} from '../src/lab_resume.js';
test('resume counts unfinished slots, never completed failures or time limits',()=>{
 const job={kind:'evaluation',status:'cancelled',attempts:['completed','failed','timed_out','blocked','cancelled','interrupted','not_run'].map(status=>({status}))};
 assert.deepEqual(resumeSummary(job),{available:true,pending:1,interrupted:2,remaining:3,preserved:4});
 for(const status of ['running','queued','cancelling','completed'])assert.equal(resumeSummary({...job,status}).available,false);
 assert.equal(resumeSummary({...job,kind:'vla_remote'}).available,false);
 assert.equal(resumeSummary(null).available,false);
});
test('prior interrupted runs remain in chronological cost inputs without changing tasks',()=>{
 const job={attempts:[{run_id:'new',previous_attempts:[{run_id:'old-1'},{run_id:'old-2'}]},{run_id:'next'}]};
 assert.deepEqual(evaluationExecutions(job).map(x=>x.run_id),['old-1','old-2','new','next']);
 assert.equal(job.attempts.length,2);
});
