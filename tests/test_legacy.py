import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dataforge import storage
from dataforge.platform import legacy
from dataforge.training.queue import Queue
from dataforge.web.auth import Accounts


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / '副本 #1%'
        self.enterContext(patch.object(storage, 'DATA', self.root))
        storage.init()
        self.state = Accounts(self.root, 8771).path
        self.queue = Queue(self.root)
        self.jobs = self.queue.path
        with storage.connect() as db:
            db.execute("INSERT INTO local_admin VALUES(1,'admin_test',X'00',X'00')")
            db.executemany(
                "INSERT INTO training_members VALUES(?,X'00',X'00',?,1)",
                [('member_A', 1), ('member_B', 1), ('disabled_X', 0)],
            )
            db.execute("INSERT INTO objects VALUES('experiments','run_test','private_payload')")

    def files(self):
        return {f.name: f.read_bytes() for f in self.root.iterdir() if f.is_file()}

    def test_ownership(self):
        with storage.connect() as db:
            db.execute("INSERT INTO trials VALUES('run_test','d','t','m',1,'private_payload')")
            db.execute("INSERT INTO call_budgets VALUES('private_batch',1,10)")
        with self.queue.open(True) as db:
            names = ['', 'member_A', 'member_B', 'disabled_X', 'member_a']
            db.executemany('INSERT INTO jobs(id,owner) VALUES(?,?)', enumerate(names))
            db.execute("INSERT INTO assessments VALUES('a','member_B',0,'{}','{}','[]')")
            db.execute("INSERT INTO thresholds VALUES('1','','{}')")
            db.execute("INSERT INTO submissions VALUES('member_A','s','d','deleted_job_ref')")
            db.execute("INSERT INTO datasets VALUES('t','member_A','n','csv',0,'d',X'00')")
            db.executemany("INSERT INTO dataset_plans VALUES(?,'{}')", [('t',), ('orphan',)])
        before = self.files()
        result = legacy.preflight(self.state, self.jobs)
        self.assertEqual(result, legacy.preflight(self.state, self.jobs))
        self.assertTrue(before == self.files())
        self.assertEqual(result['blocked'], ['inactive', 'unknown'])
        self.assertEqual(result['workspace']['objects'], {'experiments': 1})
        self.assertEqual(result['workspace']['trials'], 1)
        self.assertEqual(result['workspace']['call_budgets'], 1)
        self.assertEqual(result['workspace']['members'], 3)
        self.assertEqual(result['workspace']['inactive'], 1)
        rows = result['training']
        self.assertEqual(rows['jobs'], dict(admin=1, member=2, inactive=1, unknown=1))
        self.assertEqual(rows['dataset_plans'], dict(member=1, unknown=1))
        for name in ('assessments', 'submissions', 'datasets'):
            self.assertEqual(rows[name], dict(member=1))
        self.assertEqual(rows['thresholds'], dict(admin=1))
        self.assertNotRegex(
            json.dumps(result), 'admin_test|member_A|member_B|disabled_X|run_test|private_|deleted_job_ref'
        )

    def test_no_training(self):
        self.jobs.unlink()
        result = legacy.preflight(self.state, None)
        self.assertIsNone(result['training'])
        self.assertEqual(result['blocked'], [])
        with self.assertRaises(FileNotFoundError):
            legacy.preflight(self.state, self.jobs)
        self.assertFalse(self.jobs.exists())

    def test_unresolved_admin(self):
        with storage.connect() as db:
            db.execute('DELETE FROM local_admin')
            db.execute("INSERT INTO objects VALUES('private_kind','x','{}')")
        result = legacy.preflight(self.state, None)
        self.assertEqual(result['blocked'], ['admin_unresolved', 'unknown_kind'])
        self.assertNotIn('private_kind', json.dumps(result))

    def test_invalid_members_cannot_claim_training_records(self):
        with storage.connect() as db:
            db.executemany(
                "INSERT INTO training_members VALUES(?,X'00',X'00',?,1)",
                [('', 1), ('bad_status', 3), ('   ', 1), (b'invalid', 1), ('bad name', 1)],
            )
        with self.queue.open(True) as db:
            names = ['bad_status', '   ', b'invalid', 'bad name']
            db.executemany('INSERT INTO jobs(id,owner) VALUES(?,?)', enumerate(names))
        result = legacy.preflight(self.state, self.jobs)
        self.assertEqual(result['blocked'], ['invalid_member', 'unknown'])
        self.assertEqual(result['training']['jobs'], dict(unknown=4))

    def test_admin_member_collision_blocks_both_scopes(self):
        with storage.connect() as db:
            db.execute("UPDATE local_admin SET username='member_A'")
        with self.queue.open(True) as db:
            db.executemany('INSERT INTO jobs(id,owner) VALUES(?,?)', enumerate(['', 'member_A', 'member_B']))
        result = legacy.preflight(self.state, self.jobs)
        self.assertEqual(result['blocked'], ['admin_unresolved', 'unknown'])
        self.assertEqual(result['training']['jobs'], dict(unknown=2, member=1))

    def test_reject_non_files_and_same_database(self):
        with self.assertRaises(ValueError):
            legacy.preflight(self.state, self.root)
        with self.assertRaises(ValueError):
            legacy.preflight(self.state, self.state)

    def test_reject_sidecars_on_either_database(self):
        for path in (self.state, self.jobs):
            for suffix in ('-wal', '-shm', '-journal'):
                with self.subTest(path=path.name, suffix=suffix):
                    marker = Path(str(path) + suffix)
                    marker.touch()
                    before = self.files()
                    with self.assertRaises(ValueError):
                        legacy.preflight(self.state, self.jobs)
                    self.assertTrue(before == self.files())
                    marker.unlink()

    def test_reject_swapped_or_incomplete_databases(self):
        with self.assertRaises(sqlite3.Error):
            legacy.preflight(self.jobs, self.state)
        with self.queue.open(True) as db:
            db.execute('ALTER TABLE jobs DROP COLUMN owner')
        with self.assertRaises(sqlite3.Error):
            legacy.preflight(self.state, self.jobs)
        with storage.connect() as db:
            db.execute('DROP TABLE trials')
        with self.assertRaises(sqlite3.Error):
            legacy.preflight(self.state, None)

    def test_reject_missing_dataset_metadata_even_without_etl(self):
        for column in ('kind', 'sha256'):
            with self.subTest(column=column):
                with self.queue.open(True) as db:
                    db.execute(f'ALTER TABLE datasets RENAME COLUMN {column} TO old_column')
                try:
                    with self.assertRaises(sqlite3.Error):
                        legacy.preflight(self.state, self.jobs)
                finally:
                    with self.queue.open(True) as db:
                        db.execute(f'ALTER TABLE datasets RENAME COLUMN old_column TO {column}')

    def test_reject_incomplete_count_only_table(self):
        with storage.connect() as db:
            db.execute('DROP TABLE call_budgets')
            db.execute('CREATE TABLE call_budgets(unrelated TEXT)')
        with self.assertRaises(sqlite3.Error):
            legacy.preflight(self.state, None)

    def test_reject_views_in_place_of_tables(self):
        with self.queue.open(True) as db:
            db.execute('DROP TABLE assessments')
            db.execute('CREATE VIEW assessments AS SELECT owner FROM jobs')
        with self.assertRaises(sqlite3.Error):
            legacy.preflight(self.state, self.jobs)

    def test_snapshot_rejects_writes(self):
        before = self.files()
        with legacy.snapshot(self.state) as db:
            with self.assertRaises(sqlite3.OperationalError):
                db.execute('DELETE FROM objects')
        self.assertTrue(before == self.files())
