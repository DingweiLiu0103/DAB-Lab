"""Exercise the offline command with temporary databases and synthetic receipts."""

import base64
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dataforge import storage
from dataforge.etl import ledger
from dataforge.platform import legacy
from dataforge.training.queue import Queue
from dataforge.web.auth import Accounts


class LegacyCommandTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(storage, 'DATA', self.root))
        storage.init()
        self.state = Accounts(self.root, 8771).path
        with storage.connect() as db:
            db.execute("INSERT INTO local_admin VALUES(1,'private_admin',X'00',X'00')")

    def command(self, *args):
        runtime = self.root / 'unused_runtime'
        result = subprocess.run(
            [sys.executable, '-S', '-m', 'dataforge.platform.legacy', *args],
            cwd=Path(__file__).resolve().parents[1],
            env=dict(os.environ, PYTHONUTF8='1', DATAFORGE_DATA_DIR=str(runtime)),
            capture_output=True,
            encoding='utf-8',
            timeout=15,
        )
        self.assertFalse(runtime.exists())
        self.assertNotIn(self.root.name, result.stdout + result.stderr)
        self.assertNotIn('private_', result.stdout + result.stderr)
        return result

    def test_main_status_and_fixed_snapshot_errors(self):
        def check(code, *args):
            with redirect_stdout(io.StringIO()) as stream:
                result = legacy.main(['--workspace-db', str(self.state), *args])
            self.assertEqual(result, code)
            self.assertNotIn(self.root.name, stream.getvalue())
            self.assertNotIn('private_', stream.getvalue())
            return json.loads(stream.getvalue())

        report = check(0, '--without-training')
        self.assertEqual(report['blocked'], [])
        self.assertIsNone(report['training'])
        queue = Queue(self.root)
        with queue.open(True) as db:
            db.execute("INSERT INTO jobs(id,owner) VALUES('private_job','private_missing')")
        self.assertEqual(check(1, '--training-db', str(queue.path))['blocked'], ['unknown'])
        missing = self.root / 'private_missing.sqlite'
        malformed = self.root / 'private_malformed.sqlite'
        malformed.write_bytes(b'private_bad_database')
        for path in (missing, self.state, malformed):
            self.assertEqual(check(2, '--training-db', str(path)), {'blocked': ['invalid_snapshot']})
        self.assertFalse(missing.exists())

    def test_module_checks_both_etl_references(self):
        ledger.init()
        with storage.connect() as db:
            db.execute('DROP TABLE IF EXISTS etl_bindings')
        queue = Queue(self.root)
        data = b'item,amount\nprivate_product,10\n'
        digest = hashlib.sha256(data).hexdigest()
        dataset = queue.save_dataset(
            dict(name='private_dataset', kind='csv', data=base64.b64encode(data).decode())
        )
        receipt = dict(id='private_run', batch='private_batch', attempt=1, revision=1, state='running')
        ledger.reserve(receipt)
        receipt.update(state='ready', sha256=digest, dataset_id=dataset['id'], scenario_id='private_draft')
        ledger.update(receipt, snapshot=data, draft={'id': 'private_draft'})
        args = ['--workspace-db', self.state, '--training-db', queue.path]
        result = self.command(*args)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertNotIn(digest, result.stdout)
        self.assertNotIn(dataset['id'], result.stdout)
        report = json.loads(result.stdout)
        self.assertEqual(report['blocked'], [])
        self.assertEqual(report['workspace']['etl'], dict(runs=1, snapshots=1, bindings=None, issues={}))
        self.assertEqual(report['workspace']['objects'], {'scenarios': 1})
        self.assertEqual(report['training']['datasets'], {'admin': 1})

        with queue.open(True) as db:
            db.execute('DELETE FROM datasets')
        result = self.command(*args)
        self.assertEqual((result.returncode, result.stderr), (1, ''))
        report = json.loads(result.stdout)
        self.assertEqual(report['blocked'], ['etl_references'])
        self.assertEqual(report['workspace']['etl']['issues'], {'missing_dataset': 1})

    def test_argument_errors_never_echo_paths(self):
        args = ['--workspace-db', self.state]
        path = self.root / 'private_path'
        for invalid in (
            ['--training-db', path],
            args,
            [*args, '--training-db', path, '--without-training'],
            [*args, '--training', path],
            [*args, '--without-training', path],
            [*args, '--workspace-db', self.state, '--without-training'],
            [*args, '--training-db', path, '--training-db', self.state],
        ):
            with self.subTest(args=invalid):
                result = self.command(*invalid)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self.assertEqual(result.stderr, 'invalid_arguments\n')

    def test_missing_snapshot_is_not_an_argument_error(self):
        missing = self.root / 'private_missing.sqlite'
        result = self.command('--workspace-db', self.state, '--training-db', missing)
        self.assertEqual((result.returncode, result.stderr), (2, ''))
        self.assertEqual(json.loads(result.stdout), {'blocked': ['invalid_snapshot']})
        self.assertFalse(missing.exists())
