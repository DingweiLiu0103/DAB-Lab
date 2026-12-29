"""Team ACLs are re-read for each use, including work queued under a prior grant."""

import base64
import importlib.util
import json
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dataforge import storage
from dataforge.platform import migrate, projects
from dataforge.platform.access import ProjectContext
from dataforge.training.queue import Queue
from dataforge.web.auth import Accounts, Denied


class ProjectTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(storage, 'DATA', root))
        storage.init()
        self.accounts = Accounts(root, 8771)
        self.queue = Queue(root)
        with storage.connect() as db:
            db.execute("INSERT INTO local_admin VALUES(1,'admin_test',X'00',X'00')")
            for name in ('alice', 'bob'):
                db.execute("INSERT INTO training_members VALUES(?,X'00',X'00',1,1)", (name,))
        migrate.change('upgrade', self.accounts.path, self.queue.path)
        self.admin = ProjectContext('admin_test', True, False)
        self.alice = ProjectContext('alice', False, False)
        self.bob = ProjectContext('bob', False, False)
        self.data = b'feature,target\n1,0\n2,1\n'
        self.saved = self.queue.save_dataset(
            dict(name='private data', kind='csv', data=base64.b64encode(self.data).decode()), 'alice'
        )
        self.project = self.write(self.admin, 'create', name='team A')['project_id']
        self.edit('grant', username='alice', permissions=['data', 'train', 'export'])
        self.mine = projects.index(self.alice)['projects'][0]['id']
        self.item = self.view(self.alice, self.mine)['items'][0]['id']
        self.edit('share', self.alice, item_id=self.item)
        self.shared = self.view(self.alice)['items'][0]['id']

    def write(self, ctx, action, **body):
        return projects.write(ctx, self.queue, action, body)

    def edit(self, action, ctx=None, **body):
        revision = self.view(self.admin)['project']['revision']
        return self.write(ctx or self.admin, action, project_id=self.project, revision=revision, **body)

    def view(self, ctx, project=None):
        return projects.view(ctx, self.queue, project or self.project)

    def read(self, ctx, download=False):
        return projects.item(ctx, self.queue, self.project, self.shared, download=download)

    def test_private_and_team_do_not_leak_by_id(self):
        self.assertEqual(self.view(self.admin, projects.index(self.admin)['projects'][0]['id'])['items'], [])
        self.assertEqual(len(projects.index(self.bob)['projects']), 1)
        with self.assertRaises(Denied):
            self.view(self.bob, self.mine)
        with self.assertRaises(Denied):
            self.read(self.bob)
        with self.assertRaises(Denied):
            projects.index(ProjectContext('admin_test', True, True))
        other = self.write(self.admin, 'create', name='team B')['project_id']
        with self.assertRaises(Denied):
            projects.item(self.admin, self.queue, other, self.shared)
        with self.assertRaises(Denied):
            self.edit('grant', self.alice, username='bob', permissions=['data'])
        self.edit('grant', username='bob', permissions=['evaluate'])
        self.assertEqual(self.view(self.bob)['items'], [])
        with self.assertRaises(Denied):
            self.read(self.bob)
        self.edit('grant', username='bob', permissions=['data'])
        self.assertEqual(self.read(self.bob)['rows'], [['1', '0'], ['2', '1']])
        with self.assertRaises(Denied):
            self.read(self.bob, True)
        self.edit('grant', username='bob', permissions=['data', 'export'])
        self.assertEqual(self.read(self.bob, True)[0], self.data)
        self.edit('revoke', username='bob')
        with self.assertRaises(Denied):
            self.read(self.bob, True)

    def test_stale_grants_and_duplicate_sharing(self):
        rev = self.view(self.admin)['project']['revision']
        self.edit('grant', username='bob', permissions=['train'])
        with self.assertRaises(Denied):
            self.write(self.admin, 'revoke', project_id=self.project, revision=rev, username='bob')
        with self.assertRaises(ValueError):
            self.edit('grant', username='bob', permissions=['admin'])
        with self.assertRaises(Denied):
            self.edit('share', self.bob, item_id=self.item)
        self.edit('share', self.alice, item_id=self.item)
        self.assertEqual(len(self.view(self.admin)['items']), 1)
        self.edit('remove', item_id=self.shared)
        self.assertEqual(self.view(self.alice)['items'], [])
        self.assertEqual(len(self.view(self.alice, self.mine)['items']), 1)

    def submit(self, key=None):
        self.queue.heartbeat('worker', {'algorithms': ['ridge_classifier'], 'project_jobs': True})
        return self.edit(
            'train',
            self.alice,
            item_id=self.shared,
            algorithm='ridge_classifier',
            submission_id=key or secrets.token_hex(16),
        )

    def test_team_budget_is_bound_to_receipt_and_respects_free_memory(self):
        budget = dict(cpus=8, memory_mib=16384, vram_mib=0)
        info = dict(
            algorithms=['ridge_classifier'],
            project_jobs=True,
            resource_limits=budget,
            host=dict(memory=32768 * 1048576, memory_used=24000 * 1048576),
        )
        self.queue.heartbeat('worker', info)
        body = dict(item_id=self.shared, algorithm='ridge_classifier', submission_id=secrets.token_hex(16))
        self.edit('train', self.alice, resources=budget, **body)
        with self.assertRaises(ValueError):
            self.edit('train', self.alice, resources=dict(budget, cpus=1), **body)
        self.assertIsNone(self.queue.claim('worker'))
        info['host']['memory_used'] = 0
        self.queue.heartbeat('worker', info)
        ident = self.queue.claim('worker')
        self.assertEqual(self.queue.inputs(ident)[0]['resources'], budget)

    def test_pending_and_late_job_revocation(self):
        self.submit()
        self.edit('grant', username='alice', permissions=['data'])
        self.assertIsNone(self.queue.claim('worker'))
        self.edit('grant', username='alice', permissions=['data', 'train'])
        key = secrets.token_hex(16)
        self.submit(key)
        self.submit(key)
        ident = self.queue.claim('worker')
        self.assertTrue(ident)
        self.assertEqual(self.queue.inputs(ident)[1], self.data)
        self.assertEqual(self.queue.state()['jobs'], [])
        self.edit('revoke', username='alice')
        self.queue.finish(ident, 'late', b'late-model')
        self.assertFalse(self.queue.running(ident))
        self.assertFalse(any(i['kind'] == 'model' for i in self.view(self.admin)['items']))
        with self.queue.open() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM project_jobs').fetchone()[0], 2)

    def test_completed_project_model_requires_its_own_grant(self):
        self.submit()
        ident = self.queue.claim('worker')
        self.queue.finish(ident, 'done', b'private-weights')
        with self.assertRaises(ValueError):
            self.queue.artifact(ident)
        self.assertFalse(any(i['kind'] == 'model' for i in self.view(self.alice)['items']))
        self.edit('grant', username='bob', permissions=['model'])
        (model,) = self.view(self.bob)['items']
        self.assertEqual(model['kind'], 'model')
        with self.assertRaises(Denied):
            projects.item(self.bob, self.queue, self.project, model['id'], download=True)
        self.edit('grant', username='bob', permissions=['model', 'export'])
        self.assertEqual(
            projects.item(self.bob, self.queue, self.project, model['id'], download=True)[0],
            b'private-weights',
        )
        with self.assertRaises(migrate.Refused):
            migrate.change('rollback', self.accounts.path, self.queue.path)

    def test_deleted_source_stops_running_and_removed_job_cannot_be_replayed(self):
        key = secrets.token_hex(16)
        self.submit(key)
        ident = self.queue.claim('worker')
        self.queue.change(self.saved['id'], 'remove-dataset', 'alice')
        self.assertFalse(self.queue.running(ident))
        self.queue.finish(ident, 'late', b'late-model')
        (job,) = self.view(self.admin)['items']
        self.edit('remove', item_id=job['id'])
        self.assertEqual(self.view(self.admin)['items'], [])
        with self.queue.open() as db:
            self.assertEqual(
                tuple(db.execute('SELECT status,input,artifact FROM project_jobs').fetchone()),
                ('removed', None, None),
            )

    def test_training_tombstone_preserves_receipt(self):
        key = secrets.token_hex(16)
        self.submit(key)
        ident = self.queue.claim('worker')
        self.queue.finish(ident, 'done', b'weights')
        job = next(i for i in self.view(self.admin)['items'] if i['kind'] == 'train')
        self.edit('remove', item_id=job['id'])
        with self.assertRaises(ValueError):
            self.submit(key)
        self.assertIsNone(self.queue.claim('worker'))

    def test_project_failures_and_recovery(self):
        from dataforge.platform import audit

        for _ in range(3):
            self.submit()
            self.queue.finish(self.queue.claim('worker'), 'failed')

        def alerts():
            return [x['code'] for x in audit.dashboard(self.admin, training=self.queue)['alerts']]

        self.assertIn('repeated_failures', alerts())
        self.submit()
        self.queue.finish(self.queue.claim('worker'), 'ok', b'model')
        self.assertNotIn('repeated_failures', alerts())

    def test_member_disable_reenable_does_not_restore_shared_work(self):
        self.submit()

        def disable(name, db):
            projects.disable_member(self.admin, self.queue, name, db)

        self.accounts.manage('active', dict(username='alice', active=False), on_change=disable)
        self.accounts.manage('active', dict(username='alice', active=True))
        self.assertIsNone(self.queue.claim('worker'))
        self.assertEqual(len(projects.index(self.alice)['projects']), 1)
        self.assertEqual(len(self.view(self.alice, self.mine)['items']), 1)

    def test_pending_download_rechecks_grant(self):
        self.edit('grant', username='bob', permissions=['data', 'export'])
        read = projects.project_items.Entry.read

        def revoke(entry, *args):
            result = read(entry, *args)
            self.edit('revoke', username='bob')
            return result

        with patch.object(projects.project_items.Entry, 'read', revoke), self.assertRaises(Denied):
            self.read(self.bob, True)

    def test_formula_prefixed_cells_are_not_exported(self):
        data = base64.b64encode(b'key,label\n=123,0\n').decode()
        self.queue.save_dataset(dict(name='formula', kind='csv', data=data), 'alice')
        item = next(i for i in self.view(self.alice, self.mine)['items'] if i['name'] == 'formula')
        self.edit('share', self.alice, item_id=item['id'])
        team = next(i for i in self.view(self.alice)['items'] if i['name'] == 'formula')
        with self.assertRaises(ValueError):
            projects.item(self.alice, self.queue, self.project, team['id'], download=True)

    def test_separate_assessment_grant_never_returns_raw_test_rows(self):
        with self.queue.open(True) as db:
            summary = dict(name='Score', task='classification', metrics=dict(accuracy=0.8), samples=10)
            db.execute(
                "INSERT INTO assessments VALUES(?, 'alice',1,?,'raw-test','private-samples')",
                ('a' * 32, json.dumps(summary)),
            )
        entry = next(i for i in self.view(self.alice, self.mine)['items'] if i['kind'] == 'evaluate')
        self.edit('grant', username='alice', permissions=['data', 'evaluate'])
        self.edit('share', self.alice, item_id=entry['id'])
        self.edit('grant', username='bob', permissions=['evaluate', 'export'])
        (report,) = self.view(self.bob)['items']
        detail = projects.item(self.bob, self.queue, self.project, report['id'])
        self.assertIn(dict(label='accuracy', value=0.8), detail['fields'])
        self.assertNotIn('raw-test', str(detail))
        self.assertNotIn('private-samples', str(detail))
        with self.assertRaises(Denied):
            projects.item(self.bob, self.queue, self.project, report['id'], download=True)

    @unittest.skipUnless(importlib.util.find_spec('torch') and importlib.util.find_spec('skops'), 'trainer')
    def test_worker_fits_synthetic_csv_and_exports_only_to_authorized_members(self):
        from dataforge.training import run

        data = 'amount,label\n' + ''.join(f'{i},{int(i > 49)}\n' for i in range(100))
        self.queue.save_dataset(
            dict(name='synthetic', kind='csv', data=base64.b64encode(data.encode()).decode()), 'alice'
        )
        private = next(i for i in self.view(self.alice, self.mine)['items'] if i['name'] == 'synthetic')
        self.edit('share', self.alice, item_id=private['id'])
        self.shared = next(i for i in self.view(self.alice)['items'] if i['name'] == 'synthetic')['id']
        self.submit()
        ident = self.queue.claim('worker')
        with patch.dict(os.environ, DATAFORGE_TRAINING_DIR=str(self.queue.path.parent)):
            run.main(ident)
        with self.queue.open() as db:
            status, message = db.execute('SELECT status,message FROM project_jobs').fetchone()
            self.assertEqual(status, 'done', message)
        self.edit('grant', username='bob', permissions=['model', 'export'])
        (model,) = self.view(self.bob)['items']
        blob, filename = projects.item(self.bob, self.queue, self.project, model['id'], download=True)
        self.assertTrue(filename.endswith('.zip'))
        self.assertTrue(blob.startswith(b'PK'))
        self.assertEqual(self.queue.state()['jobs'], [])

    def test_inactive_account_cannot_use_an_old_context(self):
        self.accounts.manage('active', dict(username='alice', active=False))
        with self.assertRaises(Denied):
            self.read(self.alice)
        self.assertEqual(self.view(self.admin)['items'], [])
