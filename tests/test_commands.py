"""Interruptions between the domain transaction and receipt publication must not repeat a write."""

import base64
import json
import secrets
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from dataforge import storage
from dataforge.evaluation import engine, experiments
from dataforge.platform import commands, migrate, projects
from dataforge.platform.access import ProjectContext
from dataforge.training.queue import Queue
from dataforge.web.auth import Accounts, Denied


class CommandTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(storage, 'DATA', root))
        storage.seed()
        accounts = Accounts(root, 8771)
        with storage.connect() as db:
            db.execute("INSERT INTO local_admin VALUES(1,'admin',X'00',X'00')")
            db.execute("INSERT INTO training_members VALUES('alice',X'00',X'00',1,1)")
        self.q = Queue(root)
        migrate.change('upgrade', accounts.path, self.q.path)
        self.ctx = ProjectContext('admin', True, False)
        self.member = ProjectContext('alice', False, False)
        self.pid = projects.index(self.ctx)['projects'][0]['id']
        self.q.heartbeat('worker', dict(algorithms=['ridge_classifier'], project_jobs=True))
        self.file = dict(
            name='Private',
            kind='csv',
            data=base64.b64encode(b'order,target\n00078,1').decode(),
            submission_id=secrets.token_hex(16),
        )
        self.token = self.file['submission_id']

    def submit(self, action, body):
        return commands.submit(self.ctx, self.q, action, body)

    def receipt(self, action):
        return commands.reconcile(self.ctx, self.q, self.pid, action, self.token)

    def test_import_recovery_duplicates_conflict_and_deletion(self):
        with (
            patch.object(commands, '_publish', side_effect=ConnectionError),
            self.assertRaises(ConnectionError),
        ):
            self.submit('import', self.file)
        (dataset,) = self.q.state()['datasets']
        self.q = Queue(self.q.path.parent)
        self.assertEqual(self.receipt('import')['ids'], [dataset['id']])
        with self.q.open() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM dataset_receipts').fetchone()[0], 1)
        with storage.connect() as db:
            db.execute('DELETE FROM command_results')
            text = str([tuple(r) for r in db.execute('SELECT * FROM project_commands')])
            self.assertNotIn('Private', text)
            self.assertNotIn(self.file['data'], text)
        self.assertEqual(self.submit('import', self.file)['id'], dataset['id'])
        with storage.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM command_results').fetchone()[0], 1)
        with self.assertRaises(ValueError):
            self.submit('import', dict(self.file, name='other'))
        self.q.change(dataset['id'], 'remove-dataset')
        self.assertEqual(self.receipt('import')['state'], 'deleted')
        with self.assertRaises(ValueError):
            self.submit('import', self.file)
        self.assertFalse(self.q.state()['datasets'])

    def test_training_concurrent_duplicates_and_deleted_domain(self):
        body = dict(
            name='job', algorithm='ridge_classifier', source='sample', device='cpu', submission_id=self.token
        )
        with ThreadPoolExecutor(3) as pool:
            items = list(pool.map(lambda _: self.submit('train', body), range(3)))
        (job,) = self.q.state()['jobs']
        self.assertEqual({x['id'] for x in items}, {job['id']})
        self.assertEqual(self.receipt('train')['ids'], [job['id']])
        self.assertEqual(self.q.submission(self.token)['id'], job['id'])
        self.q.change(job['id'], 'cancel')
        self.q.change(job['id'], 'delete')
        self.assertEqual(self.receipt('train')['state'], 'deleted')
        with self.assertRaises(ValueError):
            self.submit('train', body)

    def test_draft_recovery_and_reauthorization(self):
        body = dict(title='private', brief='internal', kind='text', quantity=2, submission_id=self.token)
        with (
            patch.object(commands, '_publish', side_effect=ConnectionError),
            self.assertRaises(ConnectionError),
        ):
            self.submit('draft', body)
        (original,) = storage.all_of('scenarios')
        self.assertEqual(self.submit('draft', body)['id'], original['id'])
        self.assertEqual(len(storage.all_of('scenarios')), 1)
        with self.assertRaises(Denied):
            commands.reconcile(self.member, self.q, self.pid, 'draft', self.token)
        with self.assertRaises(Denied):
            commands.submit(self.member, self.q, 'draft', body)

    def test_batch_budget_is_reserved_once_even_after_lost_response(self):
        storage.patch('models', 'default', dict(secret=storage.protect('synthetic')))
        body = dict(
            name='batch',
            model_ids=['default'],
            dataset_ids=['demo-retail'],
            architectures=['single', 'react'],
            max_batch_calls=8,
            submission_id=self.token,
        )
        with patch.object(engine.WAKE, 'set') as wake:
            with (
                patch.object(commands, '_publish', side_effect=ConnectionError),
                self.assertRaises(ConnectionError),
            ):
                self.submit('batch', body)
            receipt = self.receipt('batch')
            self.assertEqual(len(receipt['ids']), 2)
            with storage.connect() as db:
                db.execute('UPDATE call_budgets SET calls=2')
            replay = self.submit('batch', body)
            self.assertEqual([e['id'] for e in replay['experiments']], receipt['ids'])
            self.assertEqual(wake.call_count, 1)
            with storage.connect() as db:
                self.assertEqual(
                    [tuple(r) for r in db.execute('SELECT calls,cap FROM call_budgets')], [(2, 8)]
                )
            for ident in receipt['ids']:
                experiments.cancel(ident)
            experiments.delete_experiments(receipt['ids'])
            with self.assertRaises(ValueError):
                self.submit('batch', body)

    def test_reading_existing_submission_repairs_mapping_without_replaying(self):
        body = dict(
            name='job', algorithm='ridge_classifier', source='sample', device='cpu', submission_id=self.token
        )
        with (
            patch.object(commands, '_publish', side_effect=ConnectionError),
            self.assertRaises(ConnectionError),
        ):
            self.submit('train', body)
        with patch.object(self.q, 'submit', side_effect=AssertionError):
            commands.repair_lookup(self.ctx, self.q, self.token, ('train',))
        with storage.connect() as db:
            self.assertEqual(db.execute('SELECT state FROM command_results').fetchone()[0], 'accepted')
        with self.assertRaises(ValueError):
            self.submit('train', dict(body, name='changed'))

    def test_wrong_training_receipt_does_not_repair_command(self):
        body = dict(
            name='job', algorithm='ridge_classifier', source='sample', device='cpu', submission_id=self.token
        )
        with (
            patch.object(commands, '_deliver', side_effect=ConnectionError),
            self.assertRaises(ConnectionError),
        ):
            self.submit('train', body)
        self.q.submit(dict(body, name='other'))
        self.assertEqual(self.receipt('train')['state'], 'unknown')

    def test_unknown_is_never_redelivered_on_recovery(self):
        with (
            patch.object(commands, '_deliver', side_effect=ConnectionError),
            self.assertRaises(ConnectionError),
        ):
            self.submit('import', self.file)
        self.assertEqual(self.receipt('import')['state'], 'unknown')
        with self.assertRaises((Denied, ValueError)):
            self.submit('import', self.file)
        self.assertFalse(self.q.state()['datasets'])

    def test_team_receipt_needs_current_grants_and_uses_scoped_id(self):
        self.submit('import', self.file)
        pid = projects.write(self.ctx, self.q, 'create', dict(name='Team'))['project_id']
        projects.write(
            self.ctx,
            self.q,
            'grant',
            dict(project_id=pid, revision=1, username='alice', permissions=['data', 'train']),
        )
        ref = projects.view(self.ctx, self.q, self.pid)['items'][0]['id']
        projects.write(self.ctx, self.q, 'share', dict(project_id=pid, revision=2, item_id=ref))
        item = projects.view(self.member, self.q, pid)['items'][0]['id']
        body = dict(
            project_id=pid, revision=3, item_id=item, algorithm='ridge_classifier', submission_id=self.token
        )
        for _ in range(2):
            commands.submit(self.member, self.q, 'team_train', body)
        result = commands.reconcile(self.member, self.q, pid, 'team_train', self.token)
        self.assertNotIn('team-', json.dumps(result))
        with self.q.open() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM project_jobs').fetchone()[0], 1)
        projects.write(self.ctx, self.q, 'revoke', dict(project_id=pid, revision=3, username='alice'))
        with self.assertRaises(Denied):
            commands.reconcile(self.member, self.q, pid, 'team_train', self.token)
