import asyncio
from copy import deepcopy
import tempfile
import unittest
from server.lab_evaluation import BenchSpec, freeze_plan
from server.lab_jobs import LabJobs
from server.lab_resume import prepare_resume, validate_resume_environment
from server.lab_store import Store, digest
from tests.test_lab_jobs import CAT, METHOD, SPEC

MID2='method-'+'b'*24
METHOD2={'id':MID2,'recipe':{'mode':'agent','agent':{'model':'second-model'}}}

def plan(order='method_first'):
    return freeze_plan(SPEC|{'method_id':MID2,'method_ids':[MID2,METHOD['id']],
                            'execution_order':order},CAT,[METHOD2,METHOD])

class MatrixTests(unittest.TestCase):
    def test_method_first_complete_cartesian_product_in_selected_order(self):
        frozen=plan()
        expected=[(mid,f's/t{i}',seed) for mid in [MID2,METHOD['id']] for i in range(3) for seed in [1,2]]
        actual=[(a['method_id'],a['key'],a['seed']) for a in frozen['attempts']]
        self.assertEqual(actual,expected)
        self.assertEqual(len(set(actual)),12)
        self.assertEqual(frozen['methods'][MID2],METHOD2)

    def test_legacy_order_is_unchanged_when_field_absent(self):
        frozen=freeze_plan(SPEC|{'method_ids':[METHOD['id'],MID2]},CAT,[METHOD,METHOD2])
        expected=[(f's/t{i}',seed,mid) for i in range(3) for seed in [1,2] for mid in [METHOD['id'],MID2]]
        self.assertEqual([(a['key'],a['seed'],a['method_id']) for a in frozen['attempts']],expected)

    def test_seed_constraints_reject_coercion_duplicates_and_overflow(self):
        for values in ([True],[1.0],['42'],[1,1],[-1],[2**32],[],list(range(21))):
            with self.subTest(values=values),self.assertRaises(ValueError):
                BenchSpec.model_validate(SPEC|{'seeds':values})
        self.assertEqual(BenchSpec.model_validate(SPEC|{'seeds':[0,2**32-1]}).seeds,[0,2**32-1])

    def test_resume_keeps_order_and_completed_results_for_both_plan_generations(self):
        for order in ['method_first','task_first']:
            frozen=plan(order)
            if order=='task_first':frozen['spec'].pop('execution_order')
            job={'id':'job-'+'c'*32,'kind':'evaluation','status':'cancelled','plan_hash':digest(frozen),'spec':deepcopy(frozen['spec']),
                 'methods':deepcopy(frozen['methods']),'attempts':deepcopy(frozen['attempts'])}
            job['attempts'][0].update(status='completed',success=True,evaluation_valid=True)
            job['attempts'][1].update(status='cancelled',run_id='stopped-run')
            resumed=prepare_resume(job,frozen)
            self.assertEqual(resumed['attempts'][0],job['attempts'][0])
            self.assertEqual([(a['key'],a['seed'],a['method_id']) for a in resumed['attempts']],
                             [(a['key'],a['seed'],a['method_id']) for a in frozen['attempts']])
            validate_resume_environment(frozen,CAT)

class SerialTests(unittest.IsolatedAsyncioTestCase):
    async def test_each_method_uses_own_frozen_config_and_closes_before_next(self):
        events=[];live=set();frozen=plan()
        class Executor:
            async def run(self,p,item,update):
                if live:raise AssertionError('overlapping physical executors')
                live.add(self)
                mid=item['method_id']
                if p['method']!=frozen['methods'][mid] or p['spec']['method_id']!=mid:
                    raise AssertionError('wrong frozen method/configuration')
                events.append(('start',mid,item['key'],item['seed']))
                await asyncio.sleep(0)
                return {'status':'completed','success':True,'evaluation_valid':True}
            async def close(self):
                live.remove(self);events.append(('close',))
        with tempfile.TemporaryDirectory() as root:
            store=Store(root);jobs=LabJobs(store)
            try:
                row=jobs.benchmark(frozen,Executor,lambda mid:frozen['methods'][mid])
                await jobs.task
                result=store.get('jobs',row['id'])
                self.assertTrue(all(a['status']=='completed' for a in result['attempts']))
                self.assertEqual(events,[event for a in frozen['attempts'] for event in
                                        [('start',a['method_id'],a['key'],a['seed']),('close',)]])
                self.assertFalse(live)
            finally:
                if hasattr(jobs,'close'):
                    await jobs.close()
                elif jobs.task and not jobs.task.done():
                    jobs.task.cancel();await asyncio.gather(jobs.task,return_exceptions=True)
