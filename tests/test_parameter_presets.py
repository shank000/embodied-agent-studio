import unittest
from pydantic import ValidationError
from server.agent import AgentConfig
from server.model_router import RouterTarget,target_config
from server.provider_chat_codec import chat_target_options
from server.provider_gateway import ProviderGateway
from server.uni_recipe import uni_recipe_profile

class ExplicitPresetTests(unittest.TestCase):
 def test_request_boundary_and_legacy_defaults(self):
  self.assertEqual(AgentConfig().timeout_s,120)
  for cls,extra in [(AgentConfig,{}),(RouterTarget,{'id':'qwen','provider':'compatible','model':'qwen3.8-flash','weight':1})]:
   self.assertEqual(cls(**extra,timeout_s=600).timeout_s,600)
   with self.assertRaises(ValidationError):cls(**extra,timeout_s=601)
 def test_reasoning_and_output_are_sent_per_provider(self):
  for model,url,effort in [('qwen3.8-flash','https://dashscope.aliyuncs.com/compatible-mode/v1','xhigh'),('deepseek-flash','https://api.deepseek.com','max')]:
   target=RouterTarget(id='target',provider='compatible',model=model,base_url=url,weight=1,reasoning=effort,max_output_tokens=65536,timeout_s=600)
   payload=chat_target_options({},target)
   self.assertEqual(payload['reasoning_effort'],effort)
   self.assertEqual(payload.get('max_completion_tokens',payload.get('max_tokens')),65536)
   agent=target_config(AgentConfig(),target)
   self.assertEqual((agent.timeout_s,agent.max_output_tokens,agent.reasoning),(600,65536,effort))
 def test_direct_presets_disable_actor_and_router(self):
  c=AgentConfig(provider='compatible',model='qwen3.8-flash',harness='uni_robot_agent',harness_mode='autonomous',autonomy_actor_enabled=False,reasoning='xhigh',reasoning_native=True,timeout_s=600,max_output_tokens=65536)
  profile=uni_recipe_profile(c)
  self.assertEqual(profile['mode'],'Direct');self.assertTrue(profile['single_model_baseline'])
  self.assertEqual(AgentConfig.model_validate(c.model_dump()).timeout_s,600)
