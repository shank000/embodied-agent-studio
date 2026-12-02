import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from server.agent import AgentConfig
from server.policy import PolicyConfig
from server.repair import RepairConfig
from server.workspace_settings import save, restore
from server.workspace_revision import source_revision
from server.workspace_network import workspace_proxy_enabled


class SettingsTests(unittest.TestCase):
    def test_private_settings_restore_nested_secrets_without_copying_to_another_root(self):
        def controllers():
            a=SimpleNamespace(config=AgentConfig())
            a.configure=lambda value:setattr(a,'config',value)
            p=SimpleNamespace(configs={'vla':PolicyConfig(kind='vla')})
            p.configure=lambda value:p.configs.update({value.kind:value})
            r=SimpleNamespace(config=RepairConfig())
            r.configure=lambda value:setattr(r,'config',value)
            c=SimpleNamespace(runtime_credentials={})
            return a,p,r,c
        with tempfile.TemporaryDirectory() as directory:
            a,p,r,c=controllers()
            a.config=AgentConfig(provider='openai',api_key='fixture-top-key',router={'enabled':True,'targets':[
                {'id':'one','weight':1,'model':'fixture-model','base_url':'https://example.invalid/v1','api_key':'fixture-nested-key'}]})
            c.runtime_credentials={'method-fixture':{'agent_api_key':'fixture-method-key'}}
            with patch.dict(os.environ,{'TIERACT_WORKSPACE':'1','EMBODI_DATA_ROOT':str(Path(directory)/'a')}):
                save(a,p,r,c);file=Path(directory)/'a/settings.json'
                self.assertEqual(file.stat().st_mode&0o777,0o600)
                fresh=controllers();restore(*fresh)
                self.assertEqual(fresh[0].config.api_key.get_secret_value(),'fixture-top-key')
                self.assertEqual(fresh[0].config.router.targets[0].api_key.get_secret_value(),'fixture-nested-key')
                self.assertEqual(fresh[3].runtime_credentials,c.runtime_credentials)
            with patch.dict(os.environ,{'TIERACT_WORKSPACE':'1','EMBODI_DATA_ROOT':str(Path(directory)/'b')}):
                fresh=controllers();restore(*fresh)
                self.assertEqual(fresh[0].config.api_key.get_secret_value(),'')
                self.assertFalse((Path(directory)/'b/settings.json').exists())
            with patch.dict(os.environ,{'TIERACT_WORKSPACE':'0','EMBODI_DATA_ROOT':str(Path(directory)/'legacy')}):
                save(a,p,r,c)
                self.assertFalse((Path(directory)/'legacy/settings.json').exists())

    def test_source_marker_is_explicit_and_proxy_setting_does_not_change_host_clients(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'.tieract-source.json';path.write_text(json.dumps({'revision':'a'*40,'dirty':True}))
            with patch.dict(os.environ,{'TIERACT_WORKSPACE':'0'}):
                self.assertIsNone(source_revision(directory));self.assertFalse(workspace_proxy_enabled())
            with patch.dict(os.environ,{'TIERACT_WORKSPACE':'1'}):
                self.assertEqual(source_revision(directory),'a'*40);self.assertTrue(workspace_proxy_enabled())
                path.write_text(json.dumps({'revision':'invented-version'}))
                self.assertIsNone(source_revision(directory))


if __name__=='__main__':unittest.main()
