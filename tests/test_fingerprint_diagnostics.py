import unittest, tempfile, copy
from pathlib import Path
from unittest.mock import patch
from server import artifacts
from tests.test_lab_refinement import CaptureApiTests

class DiagnosticTests(unittest.TestCase):
 def test_backend_drift_allowed_but_runtime_drift_rejected(self):
  old={'files':{'server/provider_gateway.py':{'sha256':'old'}}}; new=copy.deepcopy(old);new['files']['server/provider_gateway.py']['sha256']='new'
  with patch.object(artifacts,'get_method',return_value={'footprint':old}),patch.object(artifacts,'version_materials',return_value=(new,{})):
   self.assertEqual(artifacts.verify_method('fixture')['footprint'],old)
   new['files']['environment/runtime.json']={'sha256':'different'}
   with self.assertRaisesRegex(ValueError,'environment/runtime.json'): artifacts.verify_method('fixture')
 def test_safe_environment_prompt_and_metadata(self):
  old={'files':{}};new={'files':{'environment/runtime.json':{'secret':'NEVER_SHOW'},'prompts/agent-system.txt':{'content':'NEVER_SHOW'},'server/../../secret\nTOKEN':{'value':'NEVER_SHOW'}},'schema_version':'NEVER_SHOW'}
  result=artifacts.footprint_changes(old,new)
  self.assertIn('environment: environment/runtime.json',result);self.assertIn('prompt: prompts/agent-system.txt',result)
  for text in ['NEVER_SHOW','TOKEN','../']:self.assertNotIn(text,result)
 def test_frontend_ignored_backend_included(self):
  with tempfile.TemporaryDirectory() as d,patch.object(artifacts,'ROOT',Path(d)):
   root=Path(d);(root/'server').mkdir();(root/'server/a.py').write_text('a=1');before,_=artifacts.version_materials()
   (root/'frontend.ts').write_text('changed');self.assertEqual(before,artifacts.version_materials()[0])
   (root/'server/a.py').write_text('a=2');self.assertNotEqual(before,artifacts.version_materials()[0])

class DeriveDiagnosticTests(CaptureApiTests):
 async def test_derive_from_frozen_recipe_preserves_original(self):
  self.agent.config.router.targets[0].weight=80;self.agent.config.router.targets[1].weight=20
  mid=await self.capture();before=artifacts.get_method(mid);folder=artifacts.METHODS/mid;raw=(folder/'manifest.json').read_bytes()
  result=await self.client.post('/api/lab/methods/'+mid+'/derive',json={'name':'Current environment','change_summary':'Refresh fingerprint','recipe':before['recipe']})
  self.assertEqual(result.status_code,200,result.text)
  child=result.json()['recipe'];old=before['recipe']
  for k,v in old.items():
   if k not in {'name','change_summary','parent_id','evolution_generation'}: self.assertEqual(child[k],v,k)
  self.assertEqual(raw,(folder/'manifest.json').read_bytes());self.assertEqual(child['parent_id'],mid)

 async def test_derived_endpoint_change_drops_old_credential(self):
  # Combined regression: fingerprint refresh must not transfer keys to a different endpoint.
  from server.lab_methods import credentials_for, public_state
  recipe={'agent':public_state(self.agent)['agent']}
  inherited=credentials_for(recipe,self.agent,self.policy)
  source=copy.deepcopy(recipe)
  recipe['agent']['router']['targets'][0]['base_url']='https://changed.invalid/v1'
  result=credentials_for(recipe,self.agent,self.policy,inherited,source_recipe=source)
  self.assertNotIn('a',result['router_api_keys'])
  self.assertEqual(result['router_api_keys']['b'],'fixture-secret')
