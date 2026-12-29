"""Evidence and monitoring stay inside a temporary workspace and a synthetic training queue."""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from dataforge import platform, storage
from dataforge.platform import alerts, audit, migrate
from dataforge.platform.access import ProjectContext
from dataforge.training.queue import Queue
from dataforge.web.auth import Accounts, Denied


class AuditTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())) / '临时工作区 #1%'
        self.enterContext(patch.object(storage, 'DATA', root))
        storage.init()
        Accounts(root, 8771)
        with storage.connect() as db:
            db.execute("INSERT INTO local_admin VALUES(1,'admin',X'01',X'02')")
            db.execute("INSERT INTO training_members VALUES('alice',X'01',X'02',1,1)")
        self.admin = ProjectContext('admin', True, False)
        self.member = ProjectContext('alice', False, False)
        self.training = Queue(root / 'training')
        self.disk = self.enterContext(patch.object(alerts.shutil, 'disk_usage'))
        self.disk.return_value = SimpleNamespace(free=alerts.MIN_FREE)

    def test_legacy_identity_upgrade_and_disable_revision(self):
        audit.record(self.admin, 'member.create', target='alice')
        migrate.change('upgrade', storage.DATA / 'state.sqlite', self.training.path)
        with storage.connect() as db:
            subjects = dict(db.execute('SELECT owner,subject_id FROM platform_subjects'))
            audit.record(self.member, 'data.export', target='c' * 32, db=db)
            db.execute("UPDATE training_members SET active=0,revision=2 WHERE username='alice'")
            audit.record(self.admin, 'member.disable', target='alice', db=db)
        disabled, export, legacy = audit.dashboard(self.admin)['events']
        self.assertEqual((legacy['actor'], legacy['target'], legacy['subject_id']), ('admin', 'alice', ''))
        self.assertEqual((export['actor'], export['subject_id']), ('alice', subjects['alice']))
        self.assertEqual(disabled['subject_id'], subjects[''])
        self.assertEqual((disabled['target'], disabled['version']), (subjects['alice'], '2'))

    def test_atomic_rollback_and_retention(self):
        with self.assertRaises(RuntimeError), storage.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("UPDATE training_members SET active=0 WHERE username='alice'")
            audit.record(self.admin, 'member.disable', target='alice', db=db)
            raise RuntimeError
        self.assertEqual(audit.dashboard(self.admin)['events'], [])
        old = audit.record(self.admin, 'project.grant', project='a' * 32, after=['train'])
        with storage.connect() as db:
            self.assertEqual(db.execute('SELECT active FROM training_members').fetchone()[0], 1)
            db.execute("UPDATE platform_audit SET at='2001-01-01' WHERE id=?", (old,))
        audit.record(self.admin, 'model.update', target='default')
        self.assertEqual(audit.dashboard(self.admin)['retention_days'], 90)
        with storage.connect() as db:
            self.assertFalse(db.execute('SELECT 1 FROM platform_audit WHERE id=?', (old,)).fetchone())

    def test_project_reader_rechecked_each_page_and_no_global_counts(self):
        member, first, other = self.member, 'a' * 32, 'b' * 32
        valid = True

        def authorize(ctx, project, permission, *, db):
            self.assertTrue(db.in_transaction)
            if not valid or (ctx, project, permission) != (member, first, 'audit'):
                raise Denied(403, '无权查看操作审计。')

        self.enterContext(patch.object(platform, 'projects', SimpleNamespace(require=authorize), create=True))
        self.enterContext(patch.object(audit, 'PAGE_SIZE', 1))
        audit.record(self.admin, 'project.grant', project=first, target='e' * 32, after=['train', 'data'])
        audit.record(self.admin, 'model.delete', project=other)
        audit.record(
            self.admin,
            'project.grant',
            project=first,
            target='e' * 32,
            before=['data', 'train'],
            after=['audit'],
            version=2,
        )
        audit.check(self.training)
        page = audit.dashboard(member, project=first)
        self.assertEqual(page['next_before'], 2)
        self.assertEqual(page['alerts'], [])
        (change,) = page['events']
        self.assertEqual(
            (change['before'], change['after'], change['version']), (['data', 'train'], ['audit'], '2')
        )
        previous = audit.dashboard(member, project=first, before=str(page['next_before']))
        self.assertIsNone(previous['next_before'])
        self.assertEqual(previous['events'][0]['id'], 1)
        self.assertEqual(previous['events'][0]['project'], first)
        for ctx, requested in ((member, ''), (member, other), (ProjectContext('admin', True, True), first)):
            with self.assertRaises(Denied):
                audit.dashboard(ctx, project=requested)
        valid = False
        with self.assertRaises(Denied):
            audit.dashboard(member, project=first, before=page['next_before'])
        for cursor in ('', -1, '2.0', True, 2**63):
            with self.assertRaises(ValueError):
                audit.dashboard(self.admin, before=cursor)

    def test_fixed_fields_no_body_or_text_in_evidence(self):
        sentinel = 'synthetic_private_content'
        secret = dict(prompt=sentinel, key=sentinel, terminal=sentinel)
        for overrides in (
            dict(action=sentinel),
            dict(project=sentinel),
            dict(target=secret),
            dict(before=secret),
            dict(after=[sentinel]),
            dict(result=sentinel),
            dict(version=secret),
            dict(body=secret),
        ):
            with self.assertRaises((ValueError, TypeError)):
                audit.record(self.admin, **{'action': 'model.egress', **overrides})
        audit.record(self.admin, 'model.egress', target=sentinel, version=sentinel, result='denied')
        self.training.heartbeat(sentinel, secret)
        with self.training.open(True) as db:
            db.execute("INSERT INTO jobs(id,status,finished,message) VALUES('j','failed',1,?)", (sentinel,))
        page = audit.dashboard(self.admin, training=self.training)
        self.assertNotIn(sentinel, json.dumps(page))
        self.assertEqual(page['events'][0]['result'], 'denied')
        with storage.connect() as db:
            self.assertNotIn(sentinel, '\n'.join(db.iterdump()))

    def test_deployment_change_and_restart(self):
        audit.deployment(['platform', 'training'])
        audit.deployment(['training', 'platform'])
        audit.deployment(['platform'])
        with self.assertRaises(ValueError):
            audit.deployment(['https://example.invalid'])
        change, baseline = audit.dashboard(self.admin)['events']
        self.assertEqual(change['before'], baseline['after'])
        self.assertEqual(change['after'], ['platform'])
        self.assertEqual(
            (change['actor'], change['action'], change['version']), ('system', 'deployment.change', '2')
        )

    def test_concurrent_polling_offline_and_disk_notifications(self):
        self.assertFalse(audit.dashboard(self.admin)['alerts'])
        self.disk.side_effect = lambda path: SimpleNamespace(
            free=alerts.MIN_FREE - int(path == self.training.path.parent)
        )
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(audit.check, [self.training] * 4))
        opened = audit.dashboard(self.admin, training=self.training)
        self.assertEqual([r['code'] for r in opened['alerts']], ['low_disk', 'training_offline'])
        self.assertEqual([e['action'] for e in opened['events']], ['alert.open'] * 2)
        self.disk.side_effect = OSError
        self.assertEqual(audit.dashboard(self.admin, training=self.training), opened)
        self.training.heartbeat('synthetic', {})
        self.disk.side_effect = None
        audit.check(self.training)
        recovered = audit.dashboard(self.admin, training=self.training)
        self.assertFalse(recovered['alerts'])
        self.assertEqual(
            [e['action'] for e in recovered['events']], ['alert.recover'] * 2 + ['alert.open'] * 2
        )
        with self.training.open(True) as db:
            db.execute('UPDATE worker SET seen=0')
        self.assertEqual(
            audit.dashboard(self.admin, training=self.training)['alerts'][0]['code'], 'training_offline'
        )

    def test_missing_training_database_not_recreated(self):
        unavailable = SimpleNamespace(path=storage.DATA / 'missing.sqlite')
        self.assertEqual(
            audit.dashboard(self.admin, training=unavailable)['alerts'][0]['code'], 'training_offline'
        )
        self.assertFalse(unavailable.path.exists())

    def test_consecutive_results_survive_restart_and_deletion(self):
        self.training.heartbeat('synthetic', {})

        def complete(*statuses):
            with self.training.open(True) as db:
                db.executemany(
                    'INSERT INTO jobs(id,finished,status) VALUES(?,?,?)',
                    [(storage.uid(), finish, status) for finish, status in statuses],
                )
            return audit.dashboard(self.admin, training=self.training)

        self.assertFalse(complete((1, 'failed'), (2, 'done'), (3, 'failed'), (4, 'failed'))['events'])
        self.assertFalse(complete((5, 'cancelled'))['events'])
        self.training = Queue(self.training.path.parent)
        page = complete((6, 'failed'), (6, 'failed'))
        self.assertEqual(len(page['events']), 1)
        self.assertEqual(page['alerts'][0]['code'], 'repeated_failures')
        with self.training.open(True) as db:
            db.execute('DELETE FROM jobs')
        self.assertEqual(complete(), page)
        recovered = complete((7, 'done'))
        self.assertFalse(recovered['alerts'])
        self.assertEqual([e['action'] for e in recovered['events']], ['alert.recover', 'alert.open'])
        self.assertEqual(complete(), recovered)
