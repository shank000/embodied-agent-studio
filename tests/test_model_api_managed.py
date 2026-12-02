import asyncio
from copy import deepcopy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from server.agent import AgentConfig, retain_agent_credentials
from server.lab_method_workflow import Keys, bound_keys
from server.model_api import ModelCatalog, ModelFields, ProviderCreate, ProviderPatch
from server.model_api_adoption import mount_model_api_adoption
from server.model_api_reference import ModelCatalogRef, connection_digest, settings_digest, verified_ref


class ManagedCatalogTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.catalog = ModelCatalog(Path(folder.name) / 'catalog.json', persistent_credentials=True)
        self.provider = self.catalog.create_provider(ProviderCreate(
            name='Provider', provider='compatible', base_url='https://models.example/v1', api_key=SecretStr('old-key')))
        self.model = self.catalog.create_model(ModelFields(
            name='Vision', model='sample', provider_id=self.provider['id']))
        self.identity = {'provider': 'compatible', 'base_url': 'https://models.example/v1', 'model': 'sample'}
        self.config = AgentConfig(harness='workbench', **self.identity, catalog_ref=self.model['connection_ref'])

    def test_catalog_snapshot_uses_key_rotation_without_changing_frozen_configuration(self):
        frozen = self.config.model_dump(mode='json')
        before = self.catalog.resolve_agent_config(self.config)
        self.catalog.set_credential(self.provider['id'], 1, SecretStr('rotated-key'))
        next_config = self.catalog.resolve_agent_config(self.config)
        self.assertEqual(before.api_key.get_secret_value(), 'old-key')
        self.assertEqual(next_config.api_key.get_secret_value(), 'rotated-key')
        self.assertEqual(self.config.api_key.get_secret_value(), '')
        self.assertEqual(frozen, self.config.model_dump(mode='json'))
        self.assertNotIn('rotated-key', str(next_config.model_dump()))
        next_config.timeout_s = 240
        self.assertEqual(verified_ref(next_config.model_dump())['model_id'], self.model['id'])

    def test_refuses_changed_identity_or_missing_directory_key(self):
        bad = self.config.model_copy(update={'model': 'unexpected'})
        with self.assertRaisesRegex(ValueError, '冻结配置'):
            self.catalog.resolve_agent_config(bad)
        self.catalog.set_credential(self.provider['id'], 1, None)
        with self.assertRaisesRegex(ValueError, '凭据'):
            self.catalog.resolve_agent_config(self.config)
        self.catalog.update_provider(self.provider['id'], ProviderPatch(expected_revision=2,base_url='https://alternate.example/v1'))
        with self.assertRaisesRegex(ValueError, '冻结配置'):
            self.catalog.resolve_agent_config(self.config)

    def test_route_pool_resolves_active_slots_only_and_preserves_weights(self):
        a = dict(self.identity, id='active', weight=70, catalog_ref=self.model['connection_ref'])
        b = dict(self.identity, id='inactive', weight=0, catalog_ref=self.model['connection_ref'])
        router = AgentConfig(harness='workbench',router={'enabled':True,'targets':[a,b]})
        resolved = self.catalog.resolve_agent_config(router)
        self.assertEqual([slot.weight for slot in resolved.router.targets], [70,0])
        self.assertEqual([slot.api_key.get_secret_value() for slot in resolved.router.targets], ['old-key',''])
        self.assertEqual([slot.api_key.get_secret_value() for slot in router.router.targets], ['',''])

    def test_lab_does_not_store_duplicate_keys_and_legacy_retention_remains(self):
        managed={'mode':'agent','agent':self.config.model_dump(mode='json')}
        old=AgentConfig(harness='workbench',**self.identity,api_key=SecretStr('legacy'))
        self.assertEqual(retain_agent_credentials(self.config,old).api_key.get_secret_value(),'')
        self.assertEqual(bound_keys(managed, Keys(), {'agent_api_key':'old-key'}).get('agent_api_key'), None)
        with self.assertRaisesRegex(ValueError, '模型 API'):
            bound_keys(managed, Keys(agent_api_key=SecretStr('duplicate')))
        legacy={'mode':'agent','agent':old.model_dump(mode='json')}
        self.assertEqual(bound_keys(legacy,Keys(agent_api_key=SecretStr('legacy')))['agent_api_key'],'legacy')

    def test_old_reference_serialization_is_unchanged(self):
        legacy={'model_id':self.model['id'],'revision':1,'provider_revision':1,
                'settings_sha256':settings_digest(self.identity)}
        self.assertEqual(ModelCatalogRef.model_validate(legacy).model_dump(),legacy)
        self.assertEqual(verified_ref({**self.identity,'catalog_ref':legacy})['model_id'],self.model['id'])

    def test_adoption_does_not_duplicate_credentials(self):
        app=FastAPI()
        agent=SimpleNamespace(config=AgentConfig(),lock=asyncio.Lock())
        body=[]
        lab=SimpleNamespace(lock=asyncio.Lock(), evaluation_method=lambda key: {
            'id':key, 'recipe':{'name':'Legacy','mode':'agent','agent':{'harness':'workbench'}}},
            save_method=lambda obj,source: body.append(obj) or {'id':'derived'})
        mount_model_api_adoption(app,self.catalog,lambda request:None,agent,lab,lambda config: setattr(agent,'config',config))
        client=TestClient(app)
        route='/api/model-api/models/'+self.model['id']+'/adopt'
        self.assertEqual(client.post(route,json={'destination':'workbench'}).status_code,200)
        self.assertTrue(agent.config.catalog_ref.managed)
        self.assertEqual(agent.config.api_key.get_secret_value(),'')
        self.assertEqual(client.post(route,json={'destination':'router','weight':70}).status_code,200)
        self.assertEqual(agent.config.router.targets[0].api_key.get_secret_value(),'')
        self.assertEqual(client.post(route,json={'destination':'method','method_id':'method-'+'1'*24}).status_code,200)
        self.assertTrue(body[0].recipe['agent']['catalog_ref']['managed'])
        self.assertIsNone(body[0].credentials.agent_api_key)
