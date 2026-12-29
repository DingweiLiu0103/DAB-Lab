"""Retained weights survive task deletion without turning a shared model into an owned copy."""

import base64
import importlib.util
import json
import unittest
from unittest.mock import patch

from dataforge.web.auth import Denied
from tests import test_projects as fixtures


@unittest.skipUnless(
    importlib.util.find_spec('sklearn')
    and importlib.util.find_spec('skops')
    and importlib.util.find_spec('torch'),
    'trainer',
)
class ModelVersions(unittest.TestCase):
    setUp = fixtures.ProjectTests.setUp
    write = fixtures.ProjectTests.write
    edit = fixtures.ProjectTests.edit
    view = fixtures.ProjectTests.view

    def finish(self, ident):
        from dataforge.training import run

        self.assertEqual(ident, self.queue.claim('training'))
        with patch.object(run, 'configured', return_value=self.queue):
            run.main(ident)

    def train(self, algorithm='ridge_classifier', seed=42):
        from dataforge.training.provenance import source_hash

        self.queue.heartbeat(
            'training',
            dict(
                algorithms=['ridge_classifier', 'random_forest'],
                project_jobs=True,
                custom_split=True,
                training_code=source_hash(),
            ),
        )
        request = dict(
            name='sample',
            algorithm=algorithm,
            device='cpu',
            source='sample',
            split=dict(method='random', percent=20, seed=seed),
        )
        ident = self.queue.submit(request, 'alice')['id']
        self.finish(ident)
        return ident

    def action(self, pid, key, action='keep'):
        from dataforge.assets import models

        return models.write(
            self.alice,
            self.queue,
            dict(
                project_id=pid,
                revision=self.view(self.alice, pid)['project']['revision'],
                id=key,
                action=action,
            ),
        )

    def test_cpu_readback_ranking_and_reproduce_after_task_delete(self):
        from dataforge.assets import models
        from dataforge.training import inference

        ids = [self.train(), self.train('random_forest'), self.train(seed=16)]
        listing = models.index(self.alice, self.queue, self.mine)
        self.assertEqual(len(listing['groups']), 2)
        group = next(g for g in listing['groups'] if len(g['rows']) == 2)
        self.assertGreaterEqual(group['rows'][0]['score'], group['rows'][1]['score'])
        row = next(r for r in group['rows'] if r['job'] == ids[0])
        proof = row['proof']
        self.assertTrue(proof['cpu_rows'])
        self.assertEqual(len(proof['code']), 64)
        self.assertIn('sklearn', proof['runtime'])
        self.assertEqual(proof['seed'], 42)
        version = self.action(self.mine, row['id'])['id']
        self.assertEqual(version, self.action(self.mine, row['id'])['id'])
        self.assertTrue(next(j for j in self.queue.state('alice')['jobs'] if j['id'] == ids[0])['retained'])
        self.queue.change(ids[0], 'delete', 'alice')
        raw, _ = models.download(self.alice, self.queue, self.mine, version)
        self.assertEqual(inference.restore(raw)[0]['config']['algorithm'], 'ridge_classifier')
        with self.assertRaises(Denied):
            models.download(self.bob, self.queue, self.mine, version)
        with self.assertRaises(ValueError):
            self.queue.submit(dict(reproduce=version), 'bob')
        body = dict(reproduce=version, submission_id='d' * 32)
        rerun = self.queue.submit(body, 'alice')['id']
        self.assertEqual(self.queue.submit(body, 'alice')['id'], rerun)
        self.finish(rerun)
        result = self.queue.state('alice', rerun)['jobs'][0]
        self.assertEqual(result['metrics'][-1]['accuracy'], row['score'])
        self.assertEqual(result['validation']['split_sha256'], proof['split'])
        self.action(self.mine, version, 'forget')
        with self.assertRaises(ValueError):
            models.download(self.alice, self.queue, self.mine, version)

    def test_cannot_register_tampered_or_unverified_weights(self):
        from dataforge.assets import models

        ident = self.train()
        row = models.index(self.alice, self.queue, self.mine)['groups'][0]['rows'][0]
        with self.queue.open(True) as db:
            db.execute("UPDATE jobs SET artifact=x'ff' WHERE id=?", (ident,))
        with self.assertRaises(ValueError):
            self.action(self.mine, row['id'])
        with self.queue.open(True) as db:
            db.execute("UPDATE jobs SET validation='{}' WHERE id=?", (ident,))
        self.assertFalse(models.index(self.alice, self.queue, self.mine)['groups'])

    def test_project_rechecks_grants_and_hides_internal_keys(self):
        from dataforge.assets import models

        self.queue.heartbeat('training', dict(algorithms=['ridge_classifier'], project_jobs=True))
        data = 'x,target\n' + ''.join(f'{i},{i % 2}\n' for i in range(100))
        key = self.queue.save_dataset(
            dict(kind='csv', name='orders', data=base64.b64encode(data.encode()).decode()), 'alice'
        )['id']
        self.edit('grant', username='alice', permissions=['train', 'data', 'model', 'export'])
        alias = next(i['id'] for i in self.view(self.alice, self.mine)['items'] if i['name'] == 'orders')
        self.edit('share', self.alice, item_id=alias)
        shared = next(i['id'] for i in self.view(self.alice)['items'] if i['name'] == 'orders')
        self.edit('train', self.alice, item_id=shared, algorithm='ridge_classifier', submission_id='c' * 32)
        with self.queue.open() as db:
            ident = db.execute('SELECT id FROM project_jobs').fetchone()[0]
        self.finish(ident)
        listing = models.index(self.alice, self.queue, self.project)
        self.assertNotIn(key, json.dumps(listing))
        self.assertNotIn(ident, json.dumps(listing))
        version = self.action(self.project, listing['groups'][0]['rows'][0]['id'])['id']
        self.assertTrue(models.download(self.alice, self.queue, self.project, version)[0])
        self.edit('grant', username='alice', permissions=['model', 'data', 'train'])
        with self.assertRaises(Denied):
            models.download(self.alice, self.queue, self.project, version)
        self.edit('revoke', username='alice')
        with self.assertRaises(Denied):
            models.index(self.alice, self.queue, self.project)
