"""Training and external test roles are distinct even for identical schemas."""

import importlib.util
import secrets
import unittest

from dataforge.assets import catalog, files
from dataforge.platform import commands
from dataforge.training import checks
from tests import test_automl, test_project_files


class AssetTraining(unittest.TestCase):
    request = test_project_files.ProjectFiles.request
    reviewed = test_project_files.ProjectFiles.reviewed

    def setUp(self):
        test_project_files.ProjectFiles.setUp(self, training=True)
        self.q.heartbeat('cpu', dict(test_automl.WORKER, evaluation=True))
        self.train = self.spec('train', 0, 120)
        self.test = self.spec('test', 120, 40)

    def spec(self, purpose, start, count):
        name = purpose + str(start)
        csv = 'buyer,amount,region,label\n' + ''.join(
            f'B{i // 2},{i},{"A" if i % 3 else "B"},{i % 2}\n' for i in range(start, start + count)
        )
        source = files.save(self.ctx, self.reviewed(data=csv.encode(), name=name))['version_id']
        return dict(
            project_id=self.pid,
            revision=1,
            source=source,
            name=name,
            purpose=purpose,
            task='classification',
            features=['amount', 'region'],
            target='label',
            group='buyer',
            submission_id=secrets.token_hex(16),
        )

    def make(self, spec):
        return commands.submit(self.ctx, self.q, 'dataset', spec)['id']

    def submit(self, key):
        return self.q.submit(
            dict(name='fit', algorithm='ridge_classifier', device='cpu', source='dataset', dataset_id=key)
        )

    def test_explicit_purpose_and_entity_boundary_in_both_directions(self):
        train = self.make(self.train)
        self.assertEqual(train, self.make(self.train))
        bad = self.spec('test', 119, 40)
        with self.assertRaisesRegex(ValueError, '实体'):
            self.make(bad)
        test = self.make(self.test)
        with self.assertRaisesRegex(ValueError, '实体'):
            self.make(self.spec('train', 159, 42))
        with self.assertRaises(ValueError):
            self.make({k: v for k, v in self.train.items() if k != 'purpose'})
        with self.assertRaises(ValueError):
            self.submit(test)
        with self.assertRaises(ValueError):
            self.q.submit(dict(test_automl.request(), source='dataset', dataset_id=test))
        with self.assertRaises(ValueError):
            self.q.workbench(dict(source='dataset', dataset_id=test))
        with self.assertRaises(ValueError):
            self.q.preview(dict(algorithm='ridge_classifier', source='dataset', dataset_id=test))
        self.assertFalse(self.q.state()['jobs'])
        self.submit(train)
        self.q.submit(dict(test_automl.request(), source='dataset', dataset_id=train))
        self.assertEqual(len(self.q.state()['jobs']), 2)
        for job in self.q.state()['jobs']:
            self.assertEqual(job['config']['workbench']['asset_version'], self.train['source'])
            self.assertEqual(job['config']['workbench']['plan']['group'], 'buyer')
        assets = {row['native_id']: row for row in catalog.build(self.ctx, self.q, self.pid)['assets']}
        self.assertEqual(assets[test]['kind'], 'test_data')
        self.assertEqual(assets[test]['parents'], [self.test['source']])
        self.assertEqual(assets[train]['parents'], [self.train['source']])

    def test_partition_and_task_are_bound_to_the_version(self):
        csv = 'buyer,amount,region,label,split\n' + ''.join(
            f'B{i // 2},{i},A,{i % 2},{int(i >= 120)}\n' for i in range(160)
        )
        source = files.save(self.ctx, self.reviewed(data=csv.encode(), name='combined'))['version_id']
        for purpose, partition in (('train', '0'), ('test', '1')):
            spec = dict(
                self.train,
                source=source,
                purpose=purpose,
                partition='split',
                value=partition,
                name=purpose,
                submission_id=secrets.token_hex(16),
            )
            self.make(spec)
            with self.assertRaises(ValueError):
                self.make(dict(spec, partition='amount', submission_id=secrets.token_hex(16)))
        data = self.q.state()['datasets']
        self.assertEqual(
            [(d['workbench']['rows'], d['workbench']['sampling']['value']) for d in data],
            [(40, '1'), (120, '0')],
        )
        self.assertTrue(all(d['workbench']['original_rows'] == 160 for d in data))
        self.assertEqual(
            commands.reconcile(self.ctx, self.q, self.pid, 'dataset', spec['submission_id'])['ids'],
            [data[0]['id']],
        )

    def test_other_project_and_missing_receipt_are_denied(self):
        from dataforge.web.auth import Denied

        with self.assertRaises(Denied):
            commands.submit(self.member, self.q, 'dataset', self.train)
        with self.assertRaises(Denied):
            self.make({k: v for k, v in self.train.items() if k != 'submission_id'})
        with self.assertRaises(ValueError):
            commands.submit(self.ctx, None, 'dataset', self.train)
        self.assertFalse(self.q.state()['datasets'])

    def test_renamed_source_does_not_mutate_job_or_enable_replay_after_delete(self):
        from dataforge import storage

        train = self.make(self.train)
        self.submit(train)
        before = self.q.state()['jobs'][0]['config']
        with storage.connect() as db:
            db.execute("UPDATE project_files SET name='new' WHERE version=?", (self.train['source'],))
        self.assertEqual(self.q.state()['jobs'][0]['config'], before)
        self.q.change(train, 'remove-dataset')
        with self.assertRaises(ValueError):
            self.make(self.train)

    @unittest.skipUnless(importlib.util.find_spec('skops') and importlib.util.find_spec('torch'), 'trainer')
    def test_real_train_automl_and_independent_test(self):
        from dataforge.training import run

        train, test = self.make(self.train), self.make(self.test)
        self.submit(train)
        self.q.submit(
            dict(
                test_automl.request(algorithms=['ridge_classifier', 'random_forest'], budget=2),
                source='dataset',
                dataset_id=train,
            )
        )
        for _ in range(2):
            self.q.heartbeat('cpu', dict(test_automl.WORKER, evaluation=True))
            ident = self.q.claim('cpu')
            artifact, validation = run.train(*self.q.inputs(ident), lambda metrics: None)
            self.assertEqual(validation['train'] + validation['validation'], 120)
            self.assertTrue(validation['groups'])
            self.q.finish(ident, 'done', artifact, validation)
            self.q.heartbeat('cpu', dict(test_automl.WORKER, evaluation=True))
            check = self.q.evaluate(dict(id=ident, dataset_id=test))['id']
            with self.q.open(True) as db:
                db.execute("UPDATE previews SET status='running' WHERE id=?", (check,))
            checks.inspect(self.q, check)
            result = checks.get(self.q, check, '')
            self.assertEqual(result['status'], 'done', result.get('error'))
            self.assertEqual(result['evaluation']['samples'], 40)
            from dataforge.training import assessments

            assessments.save(self.q, check, '')
            rows = {a['native_id']: a for a in catalog.build(self.ctx, self.q, self.pid)['assets']}
            self.assertEqual(rows[ident]['report']['input'], rows[train]['content'])
            self.assertIn(rows[train]['version_id'], rows[ident]['parents'])
            self.assertEqual(
                set(rows[check]['parents']), {rows[test]['version_id'], rows[ident]['version_id']}
            )
            self.assertEqual(rows[check]['report']['model'], rows[ident]['content'])
        self.q.change(train, 'remove-dataset')
        rows = {a['native_id']: a for a in catalog.build(self.ctx, self.q, self.pid)['assets']}
        self.assertNotIn(train, rows)
        self.assertIn(self.train['source'], rows[ident]['parents'])
