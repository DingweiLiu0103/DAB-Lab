"""Only stopped synthetic directories. Never discover or mount an existing Docker volume."""

import hashlib
import json
import os
import sqlite3
import time
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cryptography.fernet import Fernet

from dataforge import storage
from dataforge.etl import ledger
from dataforge.platform import migrate, nodes
from dataforge.platform.access import ProjectContext
from dataforge.platform.projects import index
from dataforge.training.queue import Queue
from dataforge.web.auth import Accounts
from maintenance import recovery


class Restore(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.stopped = root / 'stopped'
        self.keys = root / 'keys'
        self.backup = root / 'backup'
        self.vault = root / 'vault'
        self.target = root / 'restored'
        self.newkeys = root / 'newkeys'
        self.keys.mkdir()
        (self.keys / 'models.key').write_bytes(Fernet.generate_key())
        self.enterContext(patch.object(storage, 'DATA', self.stopped / 'workspace'))
        self.enterContext(patch.dict(os.environ, DATAFORGE_KEY_DIR=str(self.keys)))
        storage.init()
        Accounts(storage.DATA, 8771)
        (storage.DATA / 'setup-code.txt').unlink(missing_ok=True)
        queue = Queue(self.stopped / 'training')
        queue.heartbeat('old-worker', {})
        with storage.connect() as db:
            db.execute("INSERT INTO local_admin VALUES(1,'admin',X'00',X'00')")
        migrate.change('upgrade', storage.DATA / 'state.sqlite', queue.path)
        admin = ProjectContext('admin', True, False)
        project = index(admin)['projects'][0]['id']
        nodes.issue(admin, project, 'old', root / 'ticket')
        ledger.init()
        data = b'order,amount\n1,200\n'
        self.sha = hashlib.sha256(data).hexdigest()
        self.object = 'a' * 64 + '/32'
        with storage.connect() as db:
            db.execute('INSERT INTO etl_snapshots VALUES(?,?)', (self.sha, data))
            db.execute('INSERT INTO etl_bindings VALUES(?,?,?,?)', ('local', 1, 'flow', '{"version":1}'))
            for i, state in enumerate(['ready', 'ready', 'running']):
                run = dict(id=str(i), workflow='flow', sha256=self.sha, state=state, dataset_id='deleted')
                db.execute('INSERT INTO etl_runs VALUES(?,?,1,1,?)', (str(i), str(i), json.dumps(run)))
            db.execute('CREATE TABLE asset_receipts(project,run,version,evidence)')
            db.execute("""INSERT INTO asset_receipts VALUES('pid','1','v2','{"run_id":"1"}')""")
            secret = (
                'fernet:v1:' + Fernet((self.keys / 'models.key').read_bytes()).encrypt(b'synthetic').decode()
            )
            db.execute("INSERT INTO objects VALUES('models','test',?)", (json.dumps(dict(secret=secret)),))
            evidence = dict(
                kind='gcs',
                database=dict(
                    objects=[dict(generation='32', name_hash='a' * 64, size=len(data), sha256=self.sha)]
                ),
            )
            db.execute(
                'INSERT INTO asset_receipts VALUES(?,?,?,?)', (project, 'source', 'v1', json.dumps(evidence))
            )
        self.etl = self.stopped / 'etl'
        (self.etl / 'landing').mkdir(parents=True)
        (self.etl / 'landing' / 'orders.csv').write_bytes(data)
        (self.etl / 'metadata.dump').write_bytes(b'synthetic frozen scheduler')
        (self.etl / 'workflows.json').write_text('[{"code":1,"version":1}]')
        (self.etl / 'schedules.json').write_text('[{"code":1,"state":"OFFLINE"}]')
        (self.stopped / 'services.json').write_text('{"release":"test","etl":true,"objects":true}')
        obj = self.stopped / 'objects' / self.object
        obj.parent.mkdir(parents=True)
        obj.write_bytes(data)
        (self.stopped / 'objects' / 'expires.json').write_text(
            json.dumps({self.object: int(time.time()) + 60})
        )

    def capture(self):
        return recovery.capture(self.stopped, self.keys, self.backup, self.vault)

    def restore(self):
        return recovery.restore(self.backup, self.vault, self.target, self.newkeys, max_age=3600)

    def test_restore_clears_sft_approvals_and_running_claims(self):
        from dataforge.models import sft

        states = ['queued', 'running', 'cancelling', 'completed']
        with storage.connect() as db:
            db.execute(sft.SCHEMA)
            for state in states:
                db.execute(
                    'INSERT INTO sft_runs VALUES(?,?,?,?,?,?)',
                    (state, state, 'original', 'worker' if state != 'completed' else None, '{}', None),
                )
            db.execute("""UPDATE sft_runs SET details='{"service":{"mode":"adapted"},"adapter":"saved"}',
                       token='active' WHERE status='completed'""")
        self.capture()
        self.restore()
        with closing(sqlite3.connect(self.target / 'workspace' / 'state.sqlite')) as db:
            details, revision = db.execute(
                "SELECT details,revision FROM sft_runs WHERE status='completed'"
            ).fetchone()
            self.assertEqual(json.loads(details), {'adapter': 'saved'})
            self.assertNotEqual(revision, 'original')
            rows = db.execute('SELECT id,status,revision,token FROM sft_runs').fetchall()
            self.assertEqual(len(rows), 4)
            for previous, status, revision, token in rows:
                self.assertIsNone(token)
                if previous == 'completed':
                    self.assertEqual(status, previous)
                else:
                    self.assertEqual(status, 'cancelled')
                    self.assertNotEqual(revision, 'original')

    def test_restore_never_reactivates_private_rollout(self):
        with storage.connect() as db:
            db.execute('CREATE TABLE private_rollout(id INTEGER PRIMARY KEY, payload TEXT)')
            db.execute("INSERT INTO private_rollout VALUES(1,'{}')")
        self.capture()
        self.restore()
        with closing(sqlite3.connect(self.target / 'workspace' / 'state.sqlite')) as db:
            self.assertFalse(db.execute('SELECT 1 FROM private_rollout').fetchone())

    def test_restore_cannot_reuse_delayed_prediction_receipts(self):
        with closing(sqlite3.connect(self.stopped / 'training' / 'jobs.sqlite')) as db, db:
            db.execute('CREATE TABLE serving_receipts(id TEXT PRIMARY KEY)')
            db.execute("INSERT INTO serving_receipts VALUES('used-after-backup')")
        self.capture()
        self.restore()
        with closing(sqlite3.connect(self.target / 'training' / 'jobs.sqlite')) as db:
            self.assertFalse(db.execute('SELECT 1 FROM serving_receipts').fetchone())

    def test_stopped_restore_no_old_node_worker_or_online_schedules(self):
        receipt = self.capture()
        self.assertFalse(list(self.backup.rglob('models.key')))
        result = self.restore()
        self.assertEqual(receipt['id'], result['id'])
        self.assertGreater(result['seconds'], 0)
        self.assertEqual((self.newkeys / 'models.key').read_bytes(), (self.keys / 'models.key').read_bytes())
        self.assertEqual(result['shared'], 1)
        self.assertEqual(result['missing_links'], 2)
        self.assertEqual(result['suspended'], 1)
        self.assertTrue((self.target / 'etl' / 'metadata.dump').is_file())
        self.assertTrue((self.target / 'bindings.json').is_file())
        self.assertEqual(len((self.target / 'batches.jsonl').read_text().splitlines()), 3)
        with closing(sqlite3.connect(self.target / 'workspace' / 'state.sqlite')) as db:
            self.assertIsNone(db.execute('SELECT secret FROM compute_nodes').fetchone()[0])
            rows = [json.loads(r[0]) for r in db.execute('SELECT record FROM etl_runs')]
            self.assertTrue(rows[-1]['suspended'])
            self.assertEqual(rows[0]['dataset_id'], 'deleted')
        with closing(sqlite3.connect(self.target / 'training' / 'jobs.sqlite')) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM worker').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT paused FROM scheduler').fetchone()[0], 1)
        with storage.connect() as db:
            self.assertIsNotNone(db.execute('SELECT secret FROM compute_nodes').fetchone()[0])
        with self.assertRaises(ValueError):
            self.restore()

    def test_reject_missing_key_wrong_volume_and_online_schedule(self):
        (self.keys / 'models.key').rename(self.keys / 'missing')
        with self.assertRaises(ValueError):
            self.capture()
        (self.keys / 'missing').rename(self.keys / 'models.key')
        with closing(sqlite3.connect(self.stopped / 'training' / 'jobs.sqlite')) as db:
            db.execute("UPDATE platform_migration SET batch='foreign'")
            db.commit()
        with self.assertRaises(ValueError):
            self.capture()
        self.assertFalse(self.backup.exists())

    def test_reject_live_schedule_then_corrupt_snapshot(self):
        path = self.etl / 'schedules.json'
        path.write_text('[{"code":1,"state":"ONLINE"}]')
        with self.assertRaises(ValueError):
            self.capture()
        path.write_text('[]')
        with storage.connect() as db:
            db.execute("UPDATE etl_snapshots SET data=X'00'")
        with self.assertRaises(ValueError):
            self.capture()

    def test_expired_generation_bad_manifest_and_missing_training(self):
        self.capture()
        with patch('time.time', return_value=time.time() + 70):
            with self.assertRaises(ValueError):
                self.restore()
        with patch('time.time', return_value=time.time() + 3700):
            with self.assertRaises(ValueError):
                self.restore()
        path = self.backup / 'training' / 'jobs.sqlite'
        path.unlink()
        with self.assertRaises(ValueError):
            self.restore()
        self.assertFalse(self.target.exists())
        self.assertFalse(self.newkeys.exists())

    def test_wrong_key_before_capture_and_untracked_external_snapshot(self):
        key = self.keys / 'models.key'
        original = key.read_bytes()
        key.write_bytes(Fernet.generate_key())
        with self.assertRaises(ValueError):
            self.capture()
        key.write_bytes(original)
        path = self.stopped / 'snapshots'
        path.mkdir()
        (path / 'version').write_text('tampered')
        with self.assertRaises(ValueError):
            self.capture()
        (path / 'version').rename(path / hashlib.sha256(b'tampered').hexdigest())
        self.capture()
        self.assertEqual(self.restore()['snapshots'], 1)

    def test_swapped_key_and_extra_file(self):
        self.capture()
        key = self.vault / 'models.key'
        key.write_bytes(Fernet.generate_key())
        with self.assertRaises(ValueError):
            self.restore()
        key.write_bytes((self.keys / 'models.key').read_bytes())
        (self.backup / 'unlisted').write_text('unexpected')
        with self.assertRaises(ValueError):
            self.restore()
        self.assertFalse(self.target.exists())
