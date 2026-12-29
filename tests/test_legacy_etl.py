"""Offline ETL receipt checks on temporary workspace and trainer databases."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dataforge import storage
from dataforge.etl import ledger
from dataforge.platform.legacy_etl import inspect_etl
from dataforge.training.queue import Queue

DIGEST = 'a' * 64


class LegacyETLTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(storage, 'DATA', root))
        storage.init()
        queue = Queue(root)
        self.jobs = self.enterContext(queue.open(True))
        self.db = self.enterContext(storage.connect())
        self.blocked = set()

    def run_record(self, ident, state='ready', **refs):
        record = dict(state=state, actor='private_actor', project=123456, **refs)
        self.db.execute('INSERT INTO etl_runs VALUES(?,?,1,1,?)', (ident, ident, json.dumps(record)))

    def init_bindings(self):
        ledger.init()
        # This fixture also exercises three-table backups on checkouts with the older ledger.
        self.db.execute("""CREATE TABLE IF NOT EXISTS etl_bindings(
            origin TEXT, code INTEGER, ident TEXT UNIQUE, record TEXT NOT NULL, PRIMARY KEY(origin,code))""")

    def inspect(self, training=True):
        def guard(op, table, column, *_):
            if op == sqlite3.SQLITE_READ and column in ('payload', 'data', 'actor', 'origin'):
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        for db in (self.db, self.jobs):
            db.set_authorizer(guard)
        result = inspect_etl(self.db, self.jobs if training else None, self.blocked)
        self.assertNotRegex(json.dumps(result), 'private|123456|' + DIGEST)
        return result

    def test_optional_tables_and_legacy_receipts(self):
        self.assertIsNone(self.inspect())
        ledger.init()
        self.db.execute('DROP TABLE IF EXISTS etl_bindings')
        self.run_record('private_1', sha256=DIGEST, scenario_id='private_s', dataset_id='private_d')
        self.run_record('private_2', sha256=DIGEST)
        self.run_record('private_3', state='running')
        self.db.execute("INSERT INTO etl_snapshots VALUES(?,X'FF')", (DIGEST,))
        self.db.execute("INSERT INTO objects VALUES('scenarios','private_s','private_content')")
        self.jobs.execute("INSERT INTO datasets VALUES('private_d','','n','csv',0,?,X'FF')", (DIGEST,))
        self.assertEqual(self.inspect(), dict(runs=3, snapshots=1, bindings=None, issues={}))
        self.assertFalse(self.blocked)

    def test_missing_references_and_wrong_kind(self):
        self.init_bindings()
        self.db.execute("INSERT INTO etl_bindings VALUES('private_origin',1,'id','private_config')")
        self.db.execute("INSERT INTO objects VALUES('models','private_s','private_content')")
        self.run_record('private_1', sha256=DIGEST, scenario_id='private_s', dataset_id='private_d')
        self.run_record('private_2', sha256=DIGEST)
        result = self.inspect()
        self.assertEqual(result['bindings'], 1)
        self.assertEqual(result['issues'], dict(missing_snapshot=2, missing_dataset=1, missing_scenario=1))
        self.assertEqual(self.blocked, {'etl_references'})

    def test_no_training_volume_with_existing_reference(self):
        ledger.init()
        self.run_record('private_1', sha256=DIGEST, dataset_id='private_d')
        self.db.execute("INSERT INTO etl_snapshots VALUES(?,X'FF')", (DIGEST,))
        self.assertEqual(self.inspect(False)['issues'], {'unchecked_dataset': 1})
        self.assertEqual(self.blocked, {'etl_references'})

    def test_dataset_owner_and_digest_must_match_by_id(self):
        ledger.init()
        self.db.execute("INSERT INTO etl_snapshots VALUES(?,X'FF')", (DIGEST,))
        for ident, owner, digest in [('a', 'private_actor', DIGEST), ('b', '', 'b' * 64), ('c', '', DIGEST)]:
            self.run_record(ident, sha256=DIGEST, dataset_id=ident)
            self.jobs.execute("INSERT INTO datasets VALUES(?,?,'n','csv',0,?,X'FF')", (ident, owner, digest))
        self.assertEqual(self.inspect()['issues'], {'dataset_mismatch': 2})
        self.assertEqual(self.blocked, {'etl_references'})

    def test_ready_without_valid_digest(self):
        ledger.init()
        self.run_record('a')
        self.run_record('b', sha256='invalid')
        self.run_record('c', sha256=None)
        self.assertEqual(self.inspect()['issues'], {'invalid_digest': 3})
        self.assertEqual(self.blocked, {'etl_references'})

    def test_partial_tables_are_not_an_absent_ledger(self):
        ledger.init()
        self.db.execute('DROP TABLE etl_runs')
        with self.assertRaises(sqlite3.DatabaseError):
            self.inspect()

    def test_missing_binding_columns_are_rejected_even_without_rows(self):
        self.init_bindings()
        self.db.execute('ALTER TABLE etl_bindings RENAME COLUMN ident TO other')
        with self.assertRaises(sqlite3.DatabaseError):
            self.inspect()

    def test_orphan_snapshot_keys_are_checked_without_reading_data(self):
        self.init_bindings()
        self.db.execute("INSERT INTO etl_snapshots VALUES(NULL,X'FF')")
        self.assertEqual(
            self.inspect(), dict(runs=0, bindings=0, snapshots=1, issues={'invalid_snapshot_key': 1})
        )
        self.assertEqual(self.blocked, {'etl_references'})

    def test_malformed_receipt_is_not_a_running_batch(self):
        ledger.init()
        self.db.execute("INSERT INTO etl_runs VALUES('x','x',1,1,'{}')")
        with self.assertRaises(sqlite3.DatabaseError):
            self.inspect()
