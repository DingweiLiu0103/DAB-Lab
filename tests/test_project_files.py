"""In-memory review, immutable publish and recovery without a training service."""

import base64
import io
import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

from dataforge import storage
from dataforge.assets import catalog, files, quality
from dataforge.platform import audit, migrate, projects
from dataforge.platform.access import ProjectContext
from dataforge.web.auth import Accounts, Denied


class ProjectFiles(unittest.TestCase):
    def setUp(self, *, training=False):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(storage, 'DATA', root))
        storage.init()
        account = Accounts(root, 8771)
        with storage.connect() as db:
            db.execute("INSERT INTO local_admin VALUES(1,'admin',X'00',X'00')")
            db.execute("INSERT INTO training_members VALUES('alice',X'00',X'00',1,1)")
        if training:
            from dataforge.training.queue import Queue

            self.q = Queue(root / 'training')
        migrate.change('upgrade', account.path, self.q.path if training else None)
        self.ctx = ProjectContext('admin', True, False)
        self.member = ProjectContext('alice', False, False)
        self.pid = projects.index(self.ctx)['projects'][0]['id']
        self.data = b'order,customer,amount\r\n00071,secretperson,012.30\r\n'

    def request(self, data=None, fmt='csv', name='Orders'):
        return dict(
            project_id=self.pid,
            revision=1,
            name=name,
            format=fmt,
            content=base64.b64encode(self.data if data is None else data).decode(),
        )

    def reviewed(self, **kwargs):
        body = self.request(**kwargs)
        result = files.preview(self.ctx, body)
        return dict(
            body,
            review=result['review'],
            base_version=result['base_version'],
            submission_id=secrets.token_hex(16),
        )

    def versions(self):
        return catalog.build(self.ctx, None, self.pid)['assets']

    def test_logout_during_quality_check_prevents_upload_commit(self):
        body = self.reviewed()
        record = quality.record
        live = True

        def expire(*args):
            nonlocal live
            record(*args)
            live = False

        with patch.object(quality, 'record', side_effect=expire), self.assertRaises(Denied):
            files.save(self.ctx, body, current=lambda: live)
        self.assertEqual(self.versions(), [])
        result = files.save(self.ctx, body)
        with self.assertRaises(Denied):
            files.save(self.ctx, body, current=lambda: False)
        self.assertEqual(result, files.save(self.ctx, body))
        self.assertEqual(len(self.versions()), 1)

    def test_preview_private_no_storage_and_explicit_save(self):
        before = set(storage.DATA.iterdir())
        preview = files.preview(self.ctx, self.request())
        self.assertEqual(before, set(storage.DATA.iterdir()))
        self.assertNotIn('secretperson', json.dumps(preview))
        self.assertNotIn('00071', json.dumps(preview))
        self.assertEqual(self.versions(), [])
        body = self.reviewed()
        with self.assertRaises(ValueError):
            files.save(self.ctx, dict(body, content=self.request(b'a,b\n1,2')['content']))
        saved = files.save(self.ctx, body)
        self.assertEqual(files.save(self.ctx, body), saved)
        (row,) = self.versions()
        self.assertEqual(row['version_id'], saved['version_id'])
        self.assertNotEqual(row['original'], row['content'])
        self.assertEqual(files.read(self.ctx, self.pid, row['version_id']), self.data.replace(b'\r', b''))
        with self.assertRaises(Denied):
            files.read(self.member, self.pid, row['version_id'])
        events = audit.dashboard(self.ctx)['events']
        self.assertEqual(sum(e['action'] == 'data.import' for e in events), 1)
        for text in ('Orders', '00071', 'secretperson', body['content']):
            self.assertNotIn(text, json.dumps(events))

    def test_xlsx_first_sheet_only_preserves_codes_and_rejects_formulas(self):
        def workbook(value):
            book = Workbook()
            book.active.append(['order', 'amount'])
            book.active.append([17, value])
            book.active['A2'].number_format = '00000'
            book.create_sheet().append(['other sheet'])
            buf = io.BytesIO()
            book.save(buf)
            return buf.getvalue()

        body = self.reviewed(data=workbook(15), fmt='xlsx')
        saved = files.save(self.ctx, body)
        self.assertEqual(files.read(self.ctx, self.pid, saved['version_id']), b'order,amount\n00017,15\n')
        with self.assertRaises(ValueError):
            self.reviewed(data=workbook('=1+2'), fmt='xlsx')

    def test_invalid_tables_leave_no_rows(self):
        for data in (
            b'',
            b'a,b\n1,\n',
            b'a,\n1,2',
            b'a,a\n1,2',
            b'a,b\n=4,1',
            b'a,b\n1,\xff',
            b'a,b\n1',
            b'a,b\n1,2,3',
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.reviewed(data=data)
        self.assertFalse(self.versions())

    def test_new_version_requires_latest_base_no_silent_replacement(self):
        first = self.reviewed()
        old = files.save(self.ctx, first)
        other = self.reviewed(data=b'order,amount\n0001,-42', name='orders')
        self.assertEqual(other['base_version'], old['version_id'])
        with self.assertRaises((Denied, ValueError)):
            files.save(self.ctx, dict(other, base_version=None))
        new = files.save(self.ctx, other)
        self.assertNotEqual(old['version_id'], new['version_id'])
        self.assertEqual(len({a['asset_id'] for a in self.versions()}), 1)
        self.assertEqual(files.read(self.ctx, self.pid, old['version_id']), self.data.replace(b'\r', b''))
        with self.assertRaises((Denied, ValueError)):
            files.save(self.ctx, dict(other, submission_id=secrets.token_hex(16)))

    def test_count_and_byte_quota_rechecked_under_lock(self):
        a, b = self.reviewed(), self.reviewed(name='Other')
        with patch.object(files, 'BYTE_LIMIT', len(self.data)):
            with self.assertRaises(ValueError):
                files.save(self.ctx, a)

        def persist(body):
            try:
                files.save(self.ctx, body)
                return 1
            except ValueError:
                return 0

        with patch.object(files, 'COUNT_LIMIT', 1), ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(persist, (a, b))), 1)
        self.assertEqual(len(self.versions()), 1)

    def test_revoke_between_preview_and_save(self):
        pid = projects.write(self.ctx, None, 'create', dict(name='Team'))['project_id']
        projects.write(
            self.ctx, None, 'grant', dict(project_id=pid, revision=1, username='alice', permissions=['data'])
        )
        body = dict(self.request(), project_id=pid, revision=2)
        info = files.preview(self.member, body)
        projects.write(self.ctx, None, 'revoke', dict(project_id=pid, revision=2, username='alice'))
        with self.assertRaises(Denied):
            files.save(
                self.member,
                dict(body, review=info['review'], base_version=None, submission_id=secrets.token_hex(16)),
            )
        self.assertFalse(catalog.build(self.ctx, None, pid)['assets'])

    def test_abrupt_process_exit_before_commit_leaves_no_staging(self):
        body = self.reviewed()
        script = """import json,os,sys
from dataforge.assets import files
from dataforge.platform.access import ProjectContext
files.audit.record=lambda *args,**kwargs: os._exit(17)
files.save(ProjectContext('admin',True,False),json.load(sys.stdin))
"""
        proc = subprocess.run(
            [sys.executable, '-c', script],
            env=dict(os.environ, DATAFORGE_DATA_DIR=str(storage.DATA)),
            input=json.dumps(body),
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 17)
        self.assertFalse(self.versions())
        self.assertFalse(list(storage.DATA.glob('*.tmp')))
        files.save(self.ctx, body)
        self.assertEqual(len(self.versions()), 1)
