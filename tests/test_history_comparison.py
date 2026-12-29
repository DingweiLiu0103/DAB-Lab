"""History comparison uses only disposable snapshots and a temporary local database."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dataforge import storage
from dataforge.datasets import databases
from dataforge.evaluation import engine
from dataforge.reports import history_report
from tests import test_auth
from tests.fixtures import experiment


def select(eid, model):
    return {'experiment_id': eid, 'model_id': model}


class HistoryComparisonTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(storage, 'DATA', Path(root)))
        storage.init()
        self.current = experiment('today', ('a',), (4, 2))

    def compare(self, *selections, **options):
        return history_report.build([self.current], {'selections': list(selections), **options})

    def save(self, *experiments):
        for exp in experiments:
            storage.put('experiments', exp)

    def test_per_model_discovery_and_shared_questions(self):
        older = experiment('older', ('a', 'b', 'c'), (3, 5))
        # Version "a" is on the current report. "c" has an ungraded repeat.
        next(r for r in older['results'] if r['model_id'] == 'c')['validation_error'] = 'private-error'
        self.current['results'][6]['passed'] = True  # db0/3, absent from other model
        self.save(self.current, older)
        before = json.dumps(self.current)
        options = self.compare()
        self.assertEqual(
            [(m['model_id'], m['question_count']) for m in options['candidates']], [('b', 5), ('c', 4)]
        )
        self.assertIsNone(options['group'])
        comparison = self.compare(select('older', 'c'), select('older', 'b'))
        self.assertEqual(comparison['anchor_count'], 6)
        self.assertEqual(comparison['available_count'], 6)
        self.assertEqual(comparison['common_count'], 4)
        self.assertTrue(comparison['matched'])
        group = comparison['group']
        self.assertEqual([m['model_id'] for m in group['models']], ['a', 'c', 'b'])
        self.assertEqual([m['history'] for m in group['models']], [False, True, True])
        self.assertEqual([m['pass1'] for m in group['models']], [0, 0, 1])
        self.assertEqual(group['scope'][0]['task_ids'], ['1', '2'])
        self.assertEqual(group['models'][1]['tokens'], 120)
        self.assertEqual(group['models'][1]['tool_calls'], 8)
        self.assertEqual(group['models'][1]['scored'], 8)
        self.assertEqual(group['pairs'], [])
        self.assertNotIn('private-', json.dumps(comparison, allow_nan=False))
        self.assertEqual(json.dumps(self.current), before)
        self.assertEqual(storage.get('experiments', 'older'), older)

    def test_single_dataset_with_multiple_anchor_models(self):
        self.current = experiment('now', ('a', 'b'), (3, 4))
        self.current['results'][-1]['model_version'] = 'bad'
        old = experiment('old', ('c',), (1, 4))
        self.save(old)
        response = self.compare(select('old', 'c'), dataset_id='db1', baseline_id='b')
        self.assertEqual(response['anchor_count'], 4)
        self.assertEqual(response['available_count'], 3)
        self.assertEqual(response['common_count'], 3)
        self.assertEqual([m['model_id'] for m in response['group']['models']], ['b', 'a', 'c'])
        self.assertEqual(response['group']['scope'][0]['id'], 'db1')
        self.assertEqual(response['candidates'][0]['task_keys'], [['db1', '0'], ['db1', '1'], ['db1', '2']])

    def test_different_settings_are_only_references(self):
        ref = experiment('old', ('b',), (4, 2), repeats=3)
        ref['config'].update(temperature=0, architecture='single')
        ref['manifest'].update(architecture='single', source_fingerprints={'engine': 'different'})
        exact = experiment('exact', ('c',), (2,))
        self.save(ref, exact)
        response = self.compare(select('old', 'b'))
        self.assertEqual([m['model_id'] for m in response['candidates']], ['c', 'b'])
        self.assertFalse(response['matched'])
        self.assertIn('评测代码', response['candidates'][1]['differences'])
        self.assertIn('架构', response['candidates'][1]['differences'])
        self.assertIn('重复次数', response['candidates'][1]['differences'])
        self.assertEqual([m['scored'] for m in response['group']['models']], [12, 18])
        self.assertFalse(response['group']['pairs'])
        self.assertTrue(any('仅供参考' in w for w in response['warnings']))

    def test_no_id_only_matching_or_unfinished_trials(self):
        for case in (
            'status',
            'data',
            'revision',
            'question',
            'answer',
            'duplicate',
            'repeat',
            'missing',
            'error',
            'version',
            'mode',
            'commit',
            'grading',
        ):
            with self.subTest(case=case):
                old = experiment('old', ('b',), (1,))
                ds = old['manifest']['datasets'][0]
                row = old['results'][0]
                if case == 'status':
                    old['status'] = 'running'
                if case == 'data':
                    old['manifest']['database_fingerprints']['db0/sql'] = 'new'
                if case == 'revision':
                    ds['revision'] = 'r2'
                if case == 'question':
                    ds['tasks'][0]['question'] += '?'
                if case == 'answer':
                    ds['tasks'][0]['expected'] = 'other'
                if case == 'duplicate':
                    old['results'].append(dict(row))
                if case == 'repeat':
                    row['repeat'] = 42
                if case == 'missing':
                    old['results'].pop()
                if case == 'error':
                    row['validation_error'] = 'invalid'
                if case == 'version':
                    row['model_version'] = 'other'
                if case == 'mode':
                    row['thinking_mode'] = 'on'
                if case == 'commit':
                    old['benchmark_commit'] = 'other'
                if case == 'grading':
                    old['grading_kind'] = 'demo'
                self.save(old)
                self.assertEqual(self.compare()['candidates'], [])
                with self.assertRaises(ValueError):
                    self.compare(select('old', 'b'))

    def test_external_instance_evidence_is_separate_from_official_commit(self):
        self.current = experiment('now', ('a',), (2,), source='dab-official')
        old = experiment('old', ('b',), (2,), source='dab-official')
        for exp in (self.current, old):
            ds = exp['manifest']['datasets'][0]
            ds.update(revision='pinned-bank', databases={'sql': dict(type='postgres', dsn_env='PRIVATE_DSN')})
            exp['manifest']['database_fingerprints'] = {'db0/sql': 'external-snapshot:pinned-bank'}
        self.save(old)
        result = self.compare(select('old', 'b'))
        self.assertFalse(result['matched'])
        self.assertFalse(result['candidates'][0]['matched'])
        self.assertEqual(result['external_versions'][0]['revision'], 'pinned-bank')
        self.assertIsNone(result['external_versions'][0]['instance'])
        self.assertNotIn('PRIVATE_DSN', json.dumps(result))
        self.assertIn('复核', str(result['warnings']))
        for experiment_, version in ((self.current, 'restore-v2'), (old, 'restore-v1')):
            with patch.dict(os.environ, {'DATAFORGE_POSTGRES_SNAPSHOT': version}):
                experiment_['manifest']['database_fingerprints'] = engine.db_fingerprints(
                    experiment_['manifest']['datasets']
                )
        self.save(old)
        self.assertEqual(self.compare()['candidates'], [])
        with self.assertRaises(ValueError):
            self.compare(select('old', 'b'))
        old['manifest']['database_fingerprints'] = self.current['manifest']['database_fingerprints']
        self.save(old)
        result = self.compare(select('old', 'b'))
        self.assertTrue(result['matched'])
        self.assertEqual(result['external_versions'][0]['instance'], 'restore-v2')
        self.assertEqual(result['common_count'], 2)

    def test_only_include_compatible_datasets_and_validate_public_label(self):
        old = experiment('old', ('b',), (4, 2))
        for exp, version in ((self.current, '2026-12'), (old, '2026-11')):
            ds = exp['manifest']['datasets'][0]
            ds['databases'] = {'mongo': dict(type='mongodb', snapshot_version=version)}
            exp['manifest']['database_fingerprints'] = engine.db_fingerprints([ds])
        self.save(old)
        result = self.compare(select('old', 'b'))
        self.assertEqual(result['common_count'], 2)
        self.assertEqual(result['external_versions'], [])
        self.assertEqual(self.compare(dataset_id='db0')['candidates'], [])
        with self.assertRaises(ValueError):
            databases.external_fingerprint({}, dict(type='mongodb', snapshot_version='mongodb://private'))
        self.assertEqual(
            databases.external_fingerprint({}, dict(type='mongodb')), 'external-snapshot:unspecified'
        )

    def test_official_scoring_and_disjoint_selections(self):
        self.current = experiment('now', ('a',), (2,), source='dab-official')
        first = experiment('first', ('b',), (2,), source='dab-official')
        last = experiment('last', ('c',), (2,), source='dab-official')
        first['results'][-1]['official_passed'] = None
        last['results'][0]['grading'] = {'status': 'error'}
        self.save(first, last)
        response = self.compare(select('first', 'b'), select('last', 'c'))
        self.assertEqual(response['common_count'], 0)
        self.assertIsNone(response['group'])
        self.assertTrue(response['warnings'])
        partial = self.compare(select('first', 'b'))
        self.assertEqual(partial['group']['models'][1]['official_scored'], 2)
        self.assertEqual(partial['group']['models'][1]['pass1'], 1)

    def test_invoice_hashes_are_scoped_to_the_shared_image(self):
        self.current = experiment('now', ('a',), (2,), source='invoice')
        old = experiment('old', ('b',), (3,), source='invoice')
        for exp in (self.current, old):
            manifest = exp['manifest']
            manifest['database_fingerprints'] = {}
            for task in manifest['datasets'][0]['tasks']:
                task['image_id'] = 'image-' + task['id']
                manifest['database_fingerprints']['db0/' + task['image_id']] = 'same'
        old['manifest']['database_fingerprints']['db0/image-1'] = 'modified'
        self.save(old)
        response = self.compare(select('old', 'b'))
        self.assertEqual(response['common_count'], 1)
        self.assertEqual(response['group']['scope'][0]['task_ids'], ['0'])

    def test_groups_and_input_validation(self):
        other = experiment('next', ('d',), (1,))
        self.save(experiment('prev', ('b',), (3,)))
        response = history_report.build([self.current, other], {'group_index': 1})
        self.assertEqual(response['anchor_count'], 1)
        item = select('prev', 'b')
        for body in (
            {'dataset_id': 'invalid'},
            {'group_index': -1},
            {'group_index': True},
            {'selections': {}},
            {'selections': [item, item]},
            {'selections': [{}]},
            {'selections': [select('prev', str(k)) for k in range(7)]},
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                history_report.build([self.current], body)

    def test_protected_endpoint_with_separate_trial_storage(self):
        client = test_auth.LoginTests()
        self.addCleanup(client.doCleanups)
        client.setUp()
        endpoint = '/api/reports/history'
        body = {'experiment_ids': ['today']}
        client.request(endpoint, body, status=401)
        cookie = client.create()
        old = experiment('old', ('b',), (2,))
        rows = old.pop('results')
        self.save(self.current, old)
        for row in rows:
            storage.save_trial('old', row, {})
        content, _ = client.request(endpoint, body, cookie)
        self.assertEqual(json.loads(content)['candidates'][0]['question_count'], 2)
        body['selections'] = [select('old', 'b')]
        content, _ = client.request(endpoint, body, cookie)
        self.assertNotIn(b'private-', content)
        self.assertEqual(json.loads(content)['group']['models'][1]['tool_calls'], 4)
        body['selections'].append(select('old', 'b'))
        client.request(endpoint, body, cookie, status=400)
