"""Explicit synthetic fixtures only; never import/write live user records."""
import unittest
from copy import deepcopy
from server.lab_training import Dataset, TrainSpec, train, predict, from_runs


def dataset():
    return {'selection_kind':'router_target','provenance':'synthetic unit fixture', 'samples':[
        {'episode_id':f'fixture-{i}','decision_id':f'decision-{i}', 'context':{'backend':'mujoco','task_id':'lift_red','robot':'panda'},
         'action':'a' if i%2 else 'b','available_actions':['a','b'],'propensity':.5,'reward':i%2,
         'reward_source':'native-success-transition-v1','cost_usd':.1,'elapsed_s':1.,'status':'complete',
         'action_executed':True,'evaluation_valid':True,'evidence_ref':f'fixture/{i}'} for i in range(12)]}


class TrainingTests(unittest.TestCase):
    def test_reproducible_episode_split_predict_and_metrics(self):
        data=dataset(); spec={'dataset_id':'dataset-'+'1'*32}
        a=train(data,spec); b=train(data,spec)
        self.assertEqual(a,b)
        self.assertFalse(set(a['split']['train_episodes'])&set(a['split']['holdout_episodes']))
        self.assertEqual(predict(a,data['samples'][0]['context'],['a','b'])['action'],'a')
        self.assertEqual(a['metrics']['holdout_mse'],0)
        self.assertEqual(a['algorithm'],'tabular-contextual-mean-v1')
    def test_unknown_cost_not_zero(self):
        data=dataset()
        for r in data['samples']:r['cost_usd']=None
        with self.assertRaisesRegex(ValueError,'有效数据'):train(data,{'dataset_id':'x','cost_weight':1})
        self.assertIsNotNone(train(data,{'dataset_id':'x'})['version'])
    def test_missing_propensity_not_ips(self):
        data=dataset()
        for r in data['samples']:r['propensity']=None
        self.assertIsNone(train(data,{'dataset_id':'x'})['metrics']['ips_utility'])
    def test_future_leakage_rejected(self):
        data=dataset();data['samples'][0]['context']['success']=True
        with self.assertRaises(ValueError):Dataset.model_validate(data)
    def test_duplicates_cannot_cross_split(self):
        data=dataset();data['samples'].append(deepcopy(data['samples'][0]))
        with self.assertRaises(ValueError):Dataset.model_validate(data)
        data=dataset();data['samples'][1]['evidence_ref']=data['samples'][0]['evidence_ref']
        with self.assertRaises(ValueError):Dataset.model_validate(data)
    def test_cancel_errors_invalid_and_unexecuted_excluded(self):
        for field,value in [('status','cancelled'),('status','error'),('evaluation_valid',False),('action_executed',False)]:
            data=dataset();data['samples'][0][field]=value
            self.assertEqual(train(data,{'dataset_id':'x'})['excluded'],{'invalid_or_unexecuted':1})
    def test_empty_single_episode_and_cancellation(self):
        data=dataset();data['samples']=[]
        with self.assertRaises(ValueError):train(data,{'dataset_id':'x'})
        data=dataset()
        for r in data['samples']:r['episode_id']='same'
        with self.assertRaises(ValueError):train(data,{'dataset_id':'x'})
        with self.assertRaises(InterruptedError):train(dataset(),{'dataset_id':'x'},lambda:True)
    def test_unknown_action_and_imported_reward_contract(self):
        p=train(dataset(),{'dataset_id':'x'})
        with self.assertRaises(ValueError):predict(p,dataset()['samples'][0]['context'],['unknown'])
        data=dataset();data['samples'][0]['reward']=2
        with self.assertRaises(ValueError):train(data,{'dataset_id':'x'})
    def test_logs_ambiguous_no_credit(self):
        with self.assertRaisesRegex(ValueError,'没有满足'):
            from_runs(['fixture'],lambda _: {'transitions':[{'training_eligible':True,'action':[{},{}],'calls':[]}]})
    def test_real_internal_route_export_contract(self):
        def exporter(run):
            return {'run_id':run,'backend':{'engine_id':'mujoco'},'robot':'panda','transitions':[{
                'reward_version':'native-success-transition-v1','training_eligible':True,'action':[{'pose':[1,2,3]}],'round':1,'reward':1,'elapsed_s':.5,
                'privileged_evaluation':{'after':{'evaluation_valid':True}},'observation':{'task_id':'lift_red'},
                'events':[{'event':'execution','data':{'result':{'status':'complete'}}}],
                'call_cost':{'status':'complete','amount_usd':.02},'calls':[{'status':'complete','probability_router':{
                    'target_id':'a','probability':.4,'probabilities':{'a':.4,'b':.6}}}]}]}
        data,rejected=from_runs(['fixture'],exporter)
        self.assertEqual(data['samples'][0]['cost_usd'],.02); self.assertEqual(rejected,{})
        self.assertEqual(data['samples'][0]['propensity'],.4)
        from server.model_router import RouterConfig
        router=RouterConfig(targets=[{'id':name,'model':name,'base_url':'https://example.invalid','weight':1} for name in ['a','b']]).model_dump()
        bound,excluded=from_runs(['fixture','old-missing'],exporter,lambda r:{'settings':{'router':router}} if r=='fixture' else {})
        self.assertEqual(set(bound['action_contracts']),{'a','b'});self.assertEqual(excluded['missing_router_configuration'],1)

    def test_model_claim_without_execution_not_a_training_action(self):
        with self.assertRaisesRegex(ValueError,'missing_or_ambiguous_execution'):
            from_runs(['fixture'],lambda _: {'transitions':[{'reward_version':'native-success-transition-v1','training_eligible':True,'action':[{'status':'done'}],
                'calls':[{'status':'complete'}],'events':[]}]})
    def test_router_semantics_cannot_mix_under_same_id(self):
        from server.model_router import RouterConfig
        original=RouterConfig(targets=[{'id':'a','model':'model-a','provider':'compatible','base_url':'https://example.invalid','weight':1}]).model_dump()
        changed=deepcopy(original);changed['targets'][0]['model']='different-model'
        with self.assertRaisesRegex(ValueError,'契约不同'):
            from_runs(['a','b'],lambda _: {'transitions':[]},lambda run:{'settings':{'router':original if run=='a' else changed}})
