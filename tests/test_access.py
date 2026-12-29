"""Existing HTTP clients and legacy snapshots across the catalog split."""

import json
import secrets
import unittest
from unittest.mock import patch

from dataforge import storage
from dataforge.evaluation import engine
from dataforge.platform.access import ProjectContext
from dataforge.training.queue import Queue
from dataforge.web import catalog
from tests import test_auth
from tests.fixtures import experiment


class AccessTests(unittest.TestCase):
    setUp = test_auth.LoginTests.setUp
    request = test_auth.LoginTests.request
    create = test_auth.LoginTests.create

    def member(self, admin, username):
        login = dict(username=username, password=secrets.token_urlsafe(18))
        self.request('/api/users/create', login, admin)
        return self.request('/api/auth/login', login)[1].split(';')[0]

    def test_workspace_does_not_load_private_catalog_for_restricted_principals(self):
        admin = self.create()
        member = self.member(admin, 'member')
        self.assertEqual(
            json.loads(self.request('/api/state', cookie=admin)[0]),
            json.loads(self.request('/api/workspace', cookie=admin)[0]),
        )
        with patch.object(catalog, 'state', side_effect=AssertionError) as private:
            forged = '?owner=&project=admin&admin=true'
            response = json.loads(self.request('/api/workspace' + forged, cookie=member)[0])
            self.assertEqual(
                response,
                dict(
                    username='member',
                    admin=False,
                    can_evaluate=False,
                    ops_enabled=False,
                    training_enabled=False,
                    agent_pending=0,
                    agent_busy=False,
                    datasets=[],
                    models=[],
                    experiments=[],
                ),
            )
            for path in (
                '/api/state',
                '/api/datasets/demo-retail',
                '/api/reports/index',
                '/api/experiments/private/snapshot',
                '/api/experiments/private/export',
                '/api/experiments/private/csv',
                '/api/submissions/private',
                '/api/agents/events/private',
                '/api/scenarios/private',
            ):
                self.request(path + forged, cookie=member, status=403)
            self.request(
                '/api/workspace', cookie=admin, headers={'Origin': 'https://elsewhere.invalid'}, status=403
            )
            self.server.training_origin = 'https://train.example.org'
            fields = {'Host': 'train.example.org', 'Origin': self.server.training_origin}
            limited = json.loads(self.request('/api/workspace', cookie=admin, headers=fields)[0])
            self.assertEqual(limited, dict(response, username=self.login['username'], admin=True))
            self.request('/api/state', cookie=admin, headers=fields, status=403)
            self.request('/api/reports/index', cookie=admin, headers=fields, status=403)
            private.assert_not_called()

    def test_report_index_only_classifies_frozen_retests(self):
        admin = self.create()
        storage.put(
            'experiments',
            dict(
                id='r',
                models=[],
                manifest=dict(
                    datasets=[
                        dict(
                            source='scenario-table',
                            retest_source=dict(experiment_id='parent'),
                            tasks=['private'],
                        )
                    ]
                ),
            ),
        )
        storage.put('experiments', dict(id='s', models=[], name='补题复测', manifest=dict(datasets=[])))
        index = json.loads(self.request('/api/reports/index', cookie=admin)[0])
        self.assertEqual(
            index, dict(username=self.login['username'], enabled=False, retests=['r'], assessments=[])
        )

    def test_training_receipt_detail_download_and_revocation_use_session_owner(self):
        with self.assertRaises(ValueError):
            ProjectContext('', False, False)
        admin = self.create()
        first, second = self.member(admin, 'first'), self.member(admin, 'second')
        queue = self.server.training = Queue(storage.DATA / 'training')
        queue.heartbeat('test', {'gpu': None})
        body = dict(
            algorithm='cnn',
            device='cpu',
            name='test',
            epochs=1,
            lr=0.001,
            source='sample',
            submission_id='a' * 32,
        )
        result = json.loads(self.request('/api/training?owner=second', body, first, status=202)[0])
        ident = result['id']
        self.assertEqual(queue.claim('test'), ident)
        queue.finish(ident, 'ok', artifact=b'private-result')
        receipt = '/api/training/submissions/' + body['submission_id']
        detail = '/api/training/' + ident
        model = detail + '/model'
        self.assertEqual(json.loads(self.request(receipt, cookie=first)[0]), result)
        self.assertEqual(json.loads(self.request(receipt + '?owner=first', cookie=second)[0]), {})
        self.assertNotIn(ident.encode(), self.request(detail + '?owner=first', cookie=second)[0])
        self.request(model + '?owner=first', cookie=second, status=400)
        for cookie in (admin, first):
            self.assertIn(ident.encode(), self.request(detail, cookie=cookie)[0])
            self.assertEqual(self.request(model, cookie=cookie)[0], b'private-result')
        self.request('/api/users/active', dict(username='first', active=False), admin)
        for path in (receipt, detail, model):
            self.request(path, cookie=first, status=401)

    def test_read_old_protocol_without_rewriting_or_resuming_it(self):
        admin = self.create()
        # Reproduce the previous file set and both digests recorded before extraction.
        previous = engine.source_fingerprints()
        for path in (
            'dataforge/evaluation/prompts.py',
            'dataforge/evaluation/dialogues.py',
            'dataforge/evaluation/tool_tasks.py',
            'dataforge/datasets/visual_qa.py',
            'dataforge/agents/project_read.py',
            'dataforge/agents/flows.py',
            'dataforge/models/endpoints.py',
            'dataforge/platform/access.py',
            'dataforge/web/catalog.py',
            'dataforge/platform/projects.py',
            'dataforge/platform/commands.py',
            'dataforge/assets/questions.py',
            'dataforge/assets/files.py',
            'dataforge/assets/quality.py',
            'dataforge/assets/controls.py',
            'dataforge/assets/transforms.py',
            'dataforge/assets/catalog.py',
            'dataforge/assets/receipts.py',
            'dataforge/ingestion/sources.py',
            'dataforge/ingestion/operations.py',
            'dataforge/ingestion/forecast.py',
            'dataforge/assets/forecast.py',
            'dataforge/ingestion/graph_v1.py',
            'dataforge/ingestion/graph_v2.py',
            'dataforge/assets/graphs.py',
            'dataforge/ingestion/worker.py',
            'dataforge/ingestion/isolation.py',
            'dataforge/ingestion/postgres.py',
            'dataforge/ingestion/selection.py',
            'dataforge/ingestion/snapshots.py',
            'dataforge/ingestion/queries.py',
            'dataforge/platform/project_items.py',
            'dataforge/platform/audit.py',
            'dataforge/web/audit_events.py',
        ):
            self.assertIn(path, previous)
            del previous[path]
        previous['dataforge/web/server.py'] = '27124801c881b4a090fee96dfd45a0d86131925da2c23d1a868b8aab47fb7712'
        previous['dataforge/evaluation/engine.py'] = (
            '6f82a5066a225b005ecc9c191d1e2f6a0df01921f744a3015440b2ce14c3023d'
        )
        previous.pop('dataforge/env.py')
        previous = {key.replace('dataforge/', 'dab/', 1): value for key, value in previous.items()}
        saved = experiment('old', ('a',), (2,), repeats=1)
        saved['manifest']['source_fingerprints'] = previous
        saved['results'].pop()
        saved.update(status='interrupted', protocol_hash=storage.digest(saved['manifest']))
        storage.put('experiments', saved)
        storage.put('submissions', {'id': 'receipt', 'experiment_ids': ['old', 'deleted']})
        self.assertEqual(
            json.loads(self.request('/api/submissions/receipt', cookie=admin)[0]),
            dict(id='receipt', experiment_ids=['old']),
        )
        history = json.loads(self.request('/api/state', cookie=admin)[0])['experiments']
        self.assertEqual(history[0]['protocol_hash'], saved['protocol_hash'])
        self.assertNotIn('manifest', history[0])
        for suffix in ('', '/snapshot', '/export'):
            view = json.loads(self.request('/api/experiments/old' + suffix, cookie=admin)[0])
            self.assertEqual(view['manifest'], saved['manifest'])
            self.assertNotIn('secret', view['models'][0])
            if suffix == '/snapshot':
                self.assertNotIn('results', view)
            else:
                self.assertEqual(view['results'], saved['results'])
        with patch.object(engine.WAKE, 'set') as wake:
            denied = self.request('/api/experiments/resume', {'id': 'old'}, admin, status=400)[0]
            self.assertEqual(json.loads(denied), {'error': '运行代码已变更，请复制配置后创建新实验'})
            wake.assert_not_called()
        self.assertEqual(storage.get('experiments', 'old'), saved)

    def test_on_disk_changes_block_creation_before_queueing(self):
        admin = self.create()
        changed = {**engine.LOADED_SOURCE_FINGERPRINTS, 'dataforge/web/server.py': '0' * 64}
        with patch.object(engine, 'source_fingerprints', return_value=changed):
            denied = self.request('/api/experiments', {}, admin, status=400)[0]
            self.assertEqual(json.loads(denied), {'error': '服务端代码已更新，请重启服务后创建实验'})
        self.assertFalse(storage.history())
