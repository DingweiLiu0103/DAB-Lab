"""Exercise opt-in migrations against disposable, stopped workspaces."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from dataforge import storage
from dataforge.platform import migrate
from dataforge.training.queue import Queue
from dataforge.web.auth import Accounts


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / '副本 #1%'
        self.enterContext(patch.object(storage, 'DATA', self.root))
        storage.init()
        self.accounts = Accounts(self.root, 8771)
        self.workspace = self.accounts.path
        self.queue = Queue(self.root)
        self.training = self.queue.path
        with storage.connect() as db:
            db.execute("INSERT INTO local_admin VALUES(1,'private_admin',X'01',X'02')")
            db.executemany("INSERT INTO training_members VALUES(?,X'01',X'02',1,1)", [('alice',), ('Alice',)])
            db.execute("INSERT INTO objects VALUES('experiments','x','private_record')")
        with self.queue.open(True) as db:
            db.executemany(
                'INSERT INTO jobs(id,owner) VALUES(?,?)', [('1', ''), ('2', 'alice'), ('3', 'Alice')]
            )
            db.execute("INSERT INTO submissions VALUES('alice','s','d','deleted')")
            db.execute("INSERT INTO assessments VALUES('a','alice',0,'{}','{}','[]')")
            db.execute("INSERT INTO thresholds VALUES('2','alice','{}')")

    def rows(self, table, training=False):
        with closing(sqlite3.connect(self.training if training else self.workspace)) as db:
            return db.execute(f'SELECT * FROM {table} ORDER BY rowid').fetchall()

    def legacy_rows(self):
        return [self.rows(t) for t in ('objects', 'local_admin', 'training_members')] + [
            self.rows(t, True) for t in ('jobs', 'assessments', 'thresholds', 'submissions')
        ]

    def change(self, action='upgrade'):
        return migrate.change(action, self.workspace, self.training)

    def subjects(self):
        return dict(self.rows('platform_subjects'))

    def test_upgrade_reboot_rollback_and_reapply(self):
        before = self.legacy_rows()
        migrate.ensure_ready(self.workspace, self.training)
        done = self.change()
        self.assertEqual(done['phase'], 'complete')
        self.assertEqual(done['version'], 1)
        self.assertEqual(self.rows('platform_migration'), self.rows('platform_migration', True))
        ids = self.subjects()
        self.assertEqual(set(ids), {'', 'alice', 'Alice'})
        self.assertEqual(len(set(ids.values())), 3)
        for value in ids.values():
            self.assertRegex(value, '^[a-f0-9]{32}$')
        for _ in range(2):
            migrate.ensure_ready(self.workspace, self.training)
            self.assertEqual(self.change(), done)
            Accounts(self.root, 8771)
            Queue(self.root)
        self.assertEqual(self.subjects(), ids)
        self.assertEqual(self.legacy_rows(), before)
        undone = self.change('rollback')
        self.assertEqual(undone['phase'], 'inactive')
        self.assertEqual(self.change('rollback'), undone)
        migrate.ensure_ready(self.workspace, self.training)
        self.assertEqual(self.legacy_rows(), before)
        self.assertEqual(self.change()['phase'], 'complete')
        self.assertEqual(self.subjects(), ids)

    def test_crash_between_commits_then_retry(self):
        for boundary in ('_write_training', '_finish'):
            with self.subTest(boundary=boundary):
                before = self.legacy_rows()
                with patch.object(migrate, boundary, side_effect=InterruptedError):
                    with self.assertRaises(InterruptedError):
                        self.change()
                ids = self.subjects()
                with self.assertRaises(migrate.Refused):
                    migrate.ensure_ready(self.workspace, self.training)
                with self.assertRaises(migrate.Refused):
                    self.change('rollback')
                self.change()
                migrate.ensure_ready(self.workspace, self.training)
                self.assertEqual(ids, self.subjects())
                with patch.object(migrate, boundary, side_effect=InterruptedError):
                    with self.assertRaises(InterruptedError):
                        self.change('rollback')
                self.change('rollback')
                self.assertEqual(self.legacy_rows(), before)

    def test_wrong_or_modified_training_copy_cannot_finish_a_pending_batch(self):
        with patch.object(migrate, '_write_training', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.change()
        with self.queue.open(True) as db:
            db.execute("INSERT INTO jobs(id,owner) VALUES('4','alice')")
        with self.assertRaises(migrate.Refused):
            self.change()
        with self.assertRaises(migrate.Refused):
            migrate.change('upgrade', self.workspace, None)
        with self.assertRaises(sqlite3.Error):
            self.rows('platform_migration', True)

    def test_mixed_batches_and_future_versions_are_refused(self):
        other = self.root / 'other'
        other.mkdir()
        for path in (self.workspace, self.training):
            shutil.copyfile(path, other / path.name)
        migrate.change('upgrade', other / self.workspace.name, other / self.training.name)
        self.change()
        for check in (migrate.ensure_ready, lambda w, t: migrate.change('rollback', w, t)):
            with self.assertRaises(migrate.Refused):
                check(self.workspace, other / self.training.name)
            with self.assertRaises(migrate.Refused):
                check(self.workspace, None)
        with storage.connect() as db:
            db.execute('UPDATE platform_migration SET version=2')
        with self.assertRaises(migrate.Refused):
            self.change()

    def test_no_training_and_new_members(self):
        self.training.unlink()
        migrate.change('upgrade', self.workspace, None)
        ids = self.subjects()
        with patch('dataforge.web.auth.derive', return_value=b'fake'):
            self.accounts.reset('other_admin', 'synthetic-only')
            self.accounts.manage('create', dict(username='new_user', password='synthetic-only'))
            self.accounts.manage('active', dict(username='alice', active=False))
        migrate.ensure_ready(self.workspace, None)
        self.assertEqual(set(self.subjects()), set(ids) | {'new_user'})
        for name, value in ids.items():
            self.assertEqual(self.subjects()[name], value)
        migrate.change('rollback', self.workspace, None)
        with storage.connect() as db:
            db.execute("INSERT INTO training_members VALUES('after_rollback',X'01',X'02',1,1)")
        self.assertNotIn('after_rollback', self.subjects())
        migrate.change('upgrade', self.workspace, None)
        self.assertIn('after_rollback', self.subjects())
        self.assertFalse(self.training.exists())

    def test_blockers_leave_original_schema_and_rows_intact(self):
        with self.queue.open(True) as db:
            db.execute("INSERT INTO jobs(id,owner) VALUES('4','private_orphan')")
        before = self.legacy_rows()
        with self.assertRaises(migrate.Refused):
            self.change()
        for training in (True, False):
            with self.assertRaises(sqlite3.Error):
                self.rows('platform_migration', training)
        self.assertEqual(before, self.legacy_rows())

    def test_partial_startup_stops_before_seed_or_queue(self):
        from dataforge.web import server

        with patch.object(migrate, '_finish', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.change()
        with (
            patch.dict(os.environ, DATAFORGE_TRAINING_DIR=str(self.root)),
            patch.object(sys, 'argv', ['start.py']),
            patch.object(storage, 'seed', side_effect=AssertionError),
            patch.object(server.queue, 'configured', side_effect=AssertionError),
            self.assertRaisesRegex(SystemExit, '迁移批次'),
        ):
            server.main()
        self.change()
        migrate.ensure_ready(self.workspace, self.training)

    def test_incomplete_metadata_never_silently_falls_back_to_legacy(self):
        self.change()
        with storage.connect() as db:
            db.execute("DELETE FROM platform_subjects WHERE owner='alice'")
        for check in (migrate.ensure_ready, lambda w, t: migrate.change('upgrade', w, t)):
            with self.assertRaises(migrate.Refused):
                check(self.workspace, self.training)
        with storage.connect() as db:
            db.execute('DROP TABLE platform_migration')
        with self.queue.open(True) as db:
            db.execute('DROP TABLE platform_migration')
        with self.assertRaises(migrate.Refused):
            migrate.ensure_ready(self.workspace, self.training)

    def test_swapping_files_after_upgrade_cannot_create_a_second_workspace(self):
        self.change()
        with self.assertRaises((migrate.Refused, sqlite3.Error)):
            migrate.ensure_ready(self.training, self.workspace)
        with self.assertRaises(migrate.Refused):
            migrate.ensure_ready(self.workspace, self.workspace)
        self.change('rollback')
        with self.assertRaises(migrate.Refused):
            migrate.ensure_ready(self.training, self.workspace)

    def test_command_requires_explicit_paths_and_never_discloses_them(self):
        def run(code, *args):
            result = subprocess.run(
                [sys.executable, '-S', '-m', 'dataforge.platform.migrate', *args],
                capture_output=True,
                encoding='utf8',
                timeout=15,
                env=dict(os.environ, PYTHONUTF8='1'),
            )
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertNotIn(self.root.name, result.stdout + result.stderr)
            self.assertNotIn('private_', result.stdout + result.stderr)
            return result.stdout

        args = ['--workspace-db', self.workspace]
        run(2, 'upgrade', *args)
        run(2, 'upgrade', *args, '--training-db', self.workspace)
        absent = self.root / 'private_missing'
        run(2, 'upgrade', *args, '--training-db', absent)
        self.assertFalse(absent.exists())
        report = json.loads(run(0, 'upgrade', *args, '--training-db', self.training))
        self.assertEqual(report['phase'], 'complete')
        self.assertEqual(report['subjects'], 3)
