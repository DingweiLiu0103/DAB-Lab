"""Private endpoint release evidence from synthetic records only."""

import json
import unittest
from unittest.mock import patch

from dataforge import storage
from tests import test_auth
from tests.fixtures import experiment


class EndpointGate(unittest.TestCase):
    request = test_auth.LoginTests.request
    create = test_auth.LoginTests.create
    path = '/api/reports/check'

    def setUp(self):
        test_auth.LoginTests.setUp(self)
        self.cookie = self.create()
        self.origin = {'Origin': f'http://127.0.0.1:{self.port}'}
        self.exp = experiment('a' * 16, repeats=5)
        self.body = dict(experiment_ids=[self.exp['id']], baseline_id='a', rules={}, endpoint_check=True)
        for m in self.exp['models']:
            m.update(
                provider='custom',
                secret=storage.protect('test-only'),
                base_url='http://127.0.0.1:1/v1',
                private_endpoint=dict(
                    scope='loopback', context=4096, vision=False, usage=False, stream=True, tools=True
                ),
            )
            storage.put('models', m)
        storage.put('experiments', self.exp)
        self.call = self.enterContext(patch('dataforge.models.client.api_call', side_effect=AssertionError))

    def check(self, **params):
        data = self.request(self.path, dict(self.body, **params), self.cookie, self.origin)[0]
        self.call.assert_not_called()
        for word in (b'test-only', b'127.0.0.1', b'private-', b'secret'):
            self.assertNotIn(word, data)
        return json.loads(data)

    def test_frozen_pair_is_matched_without_probing_or_releasing(self):
        before = storage.get('experiments', self.exp['id'])
        checked = self.check()
        self.assertEqual(checked['endpoint_check'], 'matched')
        self.assertEqual(checked['findings'][0]['endpoints'], dict(baseline='matched', candidate='matched'))
        ordinary = self.request(
            self.path,
            dict(experiment_ids=self.body['experiment_ids'], baseline_id='a', rules={}),
            self.cookie,
        )[0]
        self.assertNotIn(b'endpoint', ordinary)
        self.assertEqual(self.check(baseline_id='b')['endpoint_check'], 'blocked')
        self.assertEqual(
            self.check(rules=dict(critical_questions={'db0': ['absent']}))['endpoint_check'], 'blocked'
        )
        self.assertEqual(before, storage.get('experiments', self.exp['id']))

    def test_recheck_both_versions_and_credentials(self):
        self.assertEqual(self.check()['endpoint_check'], 'matched')
        storage.patch('models', 'a', {'version': 'replacement'})
        storage.patch('models', 'b', {'secret': storage.protect('rotated')})
        result = self.check()
        self.assertEqual(result['status'], 'passed')
        self.assertEqual(result['endpoint_check'], 'blocked')
        self.assertEqual(result['findings'][0]['endpoints'], dict(baseline='changed', candidate='changed'))

    def test_missing_private_profile_or_insufficient_capability(self):
        base, candidate = self.exp['models']
        base.pop('private_endpoint')
        candidate['private_endpoint']['tools'] = False
        for m in (base, candidate):
            storage.put('models', m)
        storage.put('experiments', self.exp)
        result = self.check()
        self.assertEqual(result['endpoint_check'], 'blocked')
        self.assertEqual(
            result['findings'][0]['endpoints'], dict(baseline='external', candidate='capability')
        )

    def test_same_model_id_in_separate_groups_uses_each_frozen_version(self):
        old = storage.get('experiments', self.exp['id'])
        old['id'] = 'b' * 16
        old['models'][1]['version'] = 'archived'
        storage.put('experiments', old)
        result = self.check(experiment_ids=[old['id'], self.exp['id']])
        self.assertEqual(result['endpoint_check'], 'blocked')
        self.assertCountEqual(
            [row['endpoints']['candidate'] for row in result['findings']], ['matched', 'changed']
        )

    def test_missing_protocol_and_insufficient_context(self):
        self.exp.pop('protocol_hash')
        storage.put('experiments', self.exp)
        self.assertEqual(self.check()['endpoint_check'], 'blocked')
        self.exp['protocol_hash'] = 'h1'
        candidate = self.exp['models'][1]
        candidate['private_endpoint']['context'] = self.exp['config']['max_tokens']
        storage.put('models', candidate)
        storage.put('experiments', self.exp)
        self.assertEqual(self.check()['findings'][0]['endpoints']['candidate'], 'capability')

    def test_only_explicit_admin_browser_request(self):
        self.request(self.path, self.body, self.cookie, status=403)
        self.request(self.path, self.body, self.cookie, {'Origin': 'https://wrong.invalid'}, status=403)
        with patch.object(self.accounts, 'principal', return_value=('member', False)):
            self.request(self.path, self.body, self.cookie, self.origin, status=403)
        for extra in [dict(endpoint_check=1), dict(report={}), dict(models=[])]:
            self.request(self.path, dict(self.body, **extra), self.cookie, self.origin, status=400)
        self.call.assert_not_called()
