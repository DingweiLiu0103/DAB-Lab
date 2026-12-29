"""An external temporary sink. Dropped replies must never cause automatic replay."""

import base64
import json
import os
import secrets
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dataforge import storage
from dataforge.assets import files, graphs
from dataforge.web.auth import Denied
from tests import test_projects as fixtures


class Writeback(unittest.TestCase):
    write = fixtures.ProjectTests.write
    edit = fixtures.ProjectTests.edit
    view = fixtures.ProjectTests.view

    def setUp(self):
        from dataforge.ingestion import writeback

        self.api = writeback
        fixtures.ProjectTests.setUp(self)
        self.edit('grant', username='bob', permissions=['data', 'export'])
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'sink.sqlite'
        self.target = writeback.create(self.path, ['id', 'amount'], 'id')
        registry = storage.DATA / 'approved.json'
        self.spec = dict(
            id=self.target, project=self.project, path=str(self.path), name='staging', writers=['alice']
        )
        registry.write_text(json.dumps([self.spec]))
        self.enterContext(patch.dict(os.environ, DATAFORGE_WRITEBACK_FILE=str(registry)))
        self.version = self.upload()
        self.plan = dict(version=self.version, target=self.target, policy='reject')

    def upload(self, policies=None):
        data = dict(
            project_id=self.project,
            revision=self.view(self.admin)['project']['revision'],
            name='Orders',
            format='csv',
            content=base64.b64encode(b'id,amount\n001,37\n002,44\n').decode(),
            policies=policies or {},
        )
        preview = files.preview(self.admin, data)
        return files.save(
            self.admin,
            dict(
                data,
                review=preview['review'],
                base_version=preview['base_version'],
                submission_id=secrets.token_hex(16),
            ),
        )['version_id']

    def call(self, ctx, action, **kwargs):
        return self.api.handle(
            ctx,
            dict(
                project_id=self.project,
                revision=self.view(self.admin)['project']['revision'],
                action=action,
                **kwargs,
            ),
        )

    def request(self):
        plan = self.call(self.alice, 'preview', **self.plan)
        self.assertNotIn(str(self.path), str(plan))
        self.assertNotIn('"001"', json.dumps(plan))
        item = self.call(self.alice, 'request', **self.plan, proof=plan['proof'])
        return dict(id=item['id'], proof=plan['proof'])

    def rows(self):
        conn = sqlite3.connect(self.path)
        try:
            return dict(conn.execute('SELECT key,payload FROM published'))
        finally:
            conn.close()

    def test_separate_grants_recheck_and_approval(self):
        with self.assertRaises(Denied):
            self.call(self.bob, 'preview', **self.plan)
        blocked = self.upload({'amount': {'egress': False}})
        with self.assertRaises(Denied):
            self.call(self.alice, 'preview', **dict(self.plan, version=blocked))
        intent = self.request()
        self.assertEqual(self.rows(), {})
        with self.assertRaises(Denied):
            self.call(self.alice, 'approve', **intent)
        self.edit('revoke', username='alice')
        with self.assertRaises(Denied):
            self.call(self.admin, 'approve', **intent)
        self.assertEqual(self.rows(), {})

    def test_lost_ack_and_read_only_reconciliation(self):
        intent = self.request()
        real = self.api.deliver

        def lost(*a, **kw):
            real(*a, **kw)
            raise ConnectionError

        with patch.object(self.api, 'deliver', lost):
            response = self.call(self.admin, 'approve', **intent)
            self.assertEqual(response['state'], 'unknown')
            with self.assertRaises(ValueError):
                self.call(self.admin, 'approve', **intent)
            response = self.call(self.admin, 'reconcile', **intent)
            self.assertEqual(response['state'], 'completed')
        self.assertEqual(set(self.rows()), {'001', '002'})

    def test_conflict_recheck_and_skip_does_not_replace(self):
        intent = self.request()
        conn = sqlite3.connect(self.path)
        conn.execute("INSERT INTO published VALUES('001','original','external')")
        conn.commit()
        conn.close()
        self.assertNotEqual(self.call(self.admin, 'approve', **intent)['state'], 'completed')
        self.assertEqual(self.rows(), {'001': 'original'})
        with self.assertRaises(ValueError):
            self.request()
        self.plan['policy'] = 'skip'
        second = self.request()
        self.assertEqual(self.call(self.admin, 'approve', **second)['state'], 'completed')
        self.assertEqual(self.rows()['001'], 'original')
        self.assertIn('002', self.rows())

    def test_published_output_only_and_altered_receipt(self):
        body = dict(
            project_id=self.project,
            revision=self.view(self.admin)['project']['revision'],
            processor=graphs.CURRENT,
            nodes=[
                dict(id='orders', op='input', version=self.version),
                dict(
                    id='selected',
                    op='filter',
                    edge=dict(node='orders', output='table', input='rows'),
                    column='id',
                    test='eq',
                    value='002',
                ),
                dict(
                    id='out',
                    op='output',
                    edge=dict(node='selected', output='table', input='rows'),
                    name='Selected',
                ),
            ],
        )
        review = graphs.review(self.alice, body)
        saved = graphs.publish(self.alice, dict(body, proof=review['proof'], confirmed=True))
        self.plan['version'] = saved['outputs']['out']
        self.assertFalse(self.rows())
        intent = self.request()
        real = self.api.deliver

        def lost(*args):
            real(*args)
            raise ConnectionError

        with patch.object(self.api, 'deliver', lost):
            self.assertEqual(self.call(self.admin, 'approve', **intent)['state'], 'unknown')
        self.assertEqual(set(self.rows()), {'002'})
        conn = sqlite3.connect(self.path)
        conn.execute("UPDATE published SET payload='tampered'")
        conn.commit()
        conn.close()
        self.assertEqual(self.call(self.admin, 'reconcile', **intent)['state'], 'changed')
        self.assertEqual(self.rows(), {'002': 'tampered'})

    def test_rejected_or_reconfigured_target(self):
        intent = self.request()
        with self.assertRaises(ValueError):
            self.call(self.admin, 'approve', id=intent['id'], proof='bad')
        registry = Path(os.environ['DATAFORGE_WRITEBACK_FILE'])
        registry.write_text(json.dumps([dict(self.spec, writers=[])]))
        with self.assertRaises(Denied):
            self.call(self.admin, 'approve', **intent)
        self.call(self.admin, 'reject', **intent)
        registry.write_text(json.dumps([self.spec]))
        with self.assertRaises(ValueError):
            self.call(self.admin, 'approve', **intent)
        self.assertFalse(self.rows())

    def test_absent_receipt_never_retries(self):
        intent = self.request()
        with patch.object(self.api, 'deliver', side_effect=ConnectionError):
            self.assertEqual(self.call(self.admin, 'approve', **intent)['state'], 'unknown')
        self.assertEqual(self.call(self.admin, 'reconcile', **intent)['state'], 'absent')
        self.assertFalse(self.rows())
