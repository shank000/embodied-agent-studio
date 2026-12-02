from tests.test_lab_refinement import CaptureApiTests
from unittest.mock import patch
from pathlib import Path
from copy import deepcopy
import io,logging
from pydantic import SecretStr
from server.artifacts import get_method,verify_method
class CredentialApiTests(CaptureApiTests):
 async def test_old_environment_derive_and_memory_binding(self):
  for t,w in zip(self.agent.config.router.targets,(80,20)):t.weight=w
  mid=await self.capture();files={p:p.read_bytes() for p in Path(self.temp.name).rglob('*.json')};old=deepcopy(get_method(mid))
  self.agent.config.router.targets[0].api_key=SecretStr('FAKE_CURRENT_SENTINEL')
  stream=io.StringIO();handler=logging.StreamHandler(stream);logging.getLogger().addHandler(handler)
  try:
   with patch('server.artifacts.version_materials',return_value=({'fixture':'new-environment'},{})):
    with self.assertRaises(ValueError):verify_method(mid)
    res=await self.client.post(f'/api/lab/methods/{mid}/derive',json={'name':'same 80 20','recipe':old['recipe']})
    self.assertEqual(res.status_code,200,res.text);child=verify_method(res.json()['id'])
    self.assertEqual([t['weight'] for t in child['recipe']['agent']['router']['targets']],[80,20])
    self.assertEqual(self.service.preflight(child,'panda')['router_api_keys']['a'],'lab-secret-a')
    self.service.method_credentials.pop(child['method_id'],None) if 'method_id' in child else self.service.method_credentials.pop(child['id'],None)
    with self.assertRaisesRegex(ValueError, '密钥|凭据'):self.service.preflight(child,'panda')
    for field,val in [('base_url','https://changed.invalid/v1'),('model','changed'),('provider','openai'),('id','changed')]:
     recipe=deepcopy(old['recipe']);recipe['agent']['router']['targets'][0][field]=val
     response=await self.client.post(f'/api/lab/methods/{mid}/derive',json={'name':'changed '+field,'recipe':recipe})
     self.assertEqual(response.status_code,200,response.text)
     keys=self.service.method_credentials[response.json()['id']]['router_api_keys']
     self.assertNotIn('changed' if field=='id' else 'a',keys);self.assertEqual(keys['b'],'lab-secret-b')
     self.assertNotIn('fixture-secret',response.text);self.assertNotIn('FAKE_CURRENT_SENTINEL',response.text)
   for p,b in files.items():self.assertEqual(p.read_bytes(),b)
   self.assertEqual(get_method(mid),old)
   for p in Path(self.temp.name).rglob('*.json'):
    self.assertNotIn('fixture-secret',p.read_text());self.assertNotIn('FAKE_CURRENT_SENTINEL',p.read_text())
   self.assertNotIn('fixture-secret',res.text);self.assertNotIn('FAKE_CURRENT_SENTINEL',res.text)
   self.assertNotIn('fixture-secret',stream.getvalue());self.assertNotIn('FAKE_CURRENT_SENTINEL',stream.getvalue())
  finally:logging.getLogger().removeHandler(handler)
