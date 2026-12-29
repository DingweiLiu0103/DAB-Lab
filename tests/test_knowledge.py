"""Local retrieval uses only immutable, scoped document rows."""

import secrets
import unittest
from unittest.mock import patch

from dataforge import storage
from dataforge.assets import controls, files, knowledge
from dataforge.platform import projects
from dataforge.web.auth import Denied
from tests import test_project_files


class Knowledge(unittest.TestCase):
    request = test_project_files.ProjectFiles.request
    reviewed = test_project_files.ProjectFiles.reviewed

    def setUp(self):
        test_project_files.ProjectFiles.setUp(self)
        self.base = dict(project_id=self.pid, revision=1)
        self.data = ('code,document\nA,' + '甲' * 32 + '退款期限七天\nB,发货时间三天\n').encode()
        self.source = files.save(self.ctx, self.reviewed())['version_id']
        self.plan = dict(
            self.base,
            source=self.source,
            column='document',
            chunk=32,
            limit=2,
            rerank=True,
            embedding='char-grams-v1',
        )

    def search(self, index, query='退款期限', **changes):
        return knowledge.search(self.ctx, dict(dict(self.base, index=index, query=query), **changes))

    def test_locate_and_rebuild_after_document_addition_and_removal(self):
        one = knowledge.build(self.ctx, self.plan)
        self.assertEqual(knowledge.build(self.ctx, self.plan), one)
        self.assertEqual(one['chunks'], 3)
        self.assertNotIn('退款', str(knowledge.options(self.ctx, self.pid)))
        result = self.search(one['id'])
        hit = result['hits'][0]
        self.assertEqual((hit['row'], hit['start'], hit['end'], hit['text']), (1, 32, 38, '退款期限七天'))
        self.assertEqual(hit['ref'], '1:32-38')
        self.assertEqual(result['index'], one['id'])
        self.assertIn('score', hit)
        second = files.save(
            self.ctx, self.reviewed(data='code,document\nB,发货时间三天\nC,会员折扣\n'.encode())
        )
        two = knowledge.build(self.ctx, dict(self.plan, source=second['version_id']))
        self.assertNotEqual(one['id'], two['id'])
        self.assertEqual(self.search(two['id'])['hits'], [])
        self.assertEqual(self.search(two['id'], '会员')['hits'][0]['row'], 2)
        self.assertEqual(self.search(one['id'])['hits'], result['hits'])
        alt = knowledge.build(self.ctx, dict(self.plan, rerank=False))
        self.assertNotEqual(alt['id'], one['id'])
        self.assertEqual(len(knowledge.options(self.ctx, self.pid)['indexes']), 3)

    def test_denied_scope_no_external_embeddings_or_policy_bypass(self):
        one = knowledge.build(self.ctx, self.plan)
        other = projects.index(self.member)['projects'][0]['id']
        for pid in (self.pid, other):
            with self.assertRaises(Denied):
                knowledge.search(self.member, dict(self.base, project_id=pid, index=one['id'], query='七天'))
            with self.assertRaises(Denied):
                knowledge.build(self.member, dict(self.plan, project_id=pid))
        with self.assertRaises(Denied):
            self.search(one['id'], revision=2)
        for overrides in (
            dict(embedding='remote'),
            dict(url='https://example.invalid'),
            dict(limit=True),
            dict(chunk=0),
            dict(column='unknown'),
            dict(rerank='yes'),
        ):
            with self.assertRaises(ValueError):
                knowledge.build(self.ctx, dict(self.plan, **overrides))
        for rule in (dict(mask=True), dict(derive=False), dict(download=False)):
            body = dict(self.request(name=secrets.token_hex(4)), policies={'document': rule})
            preview = files.preview(self.ctx, body)
            saved = files.save(
                self.ctx,
                dict(
                    body,
                    base_version=preview['base_version'],
                    review=preview['review'],
                    submission_id=secrets.token_hex(16),
                ),
            )
            with self.assertRaises(Denied):
                knowledge.build(self.ctx, dict(self.plan, source=saved['version_id']))

    def test_integrity_expiry_and_source_purge(self):
        one = knowledge.build(self.ctx, self.plan)
        with storage.connect() as db:
            db.execute("UPDATE knowledge_indexes SET vectors='[]' WHERE id=?", (one['id'],))
        with self.assertRaises(ValueError):
            self.search(one['id'])
        with storage.connect() as db:
            db.execute('UPDATE asset_controls SET expires=1234 WHERE version=?', (self.source,))
        with patch.object(controls, 'now', return_value=1235):
            self.assertFalse(knowledge.options(self.ctx, self.pid)['indexes'])
            with self.assertRaises(Denied):
                self.search(one['id'])
            controls.cleanup(self.ctx, None, dict(self.base, confirmed=True))
        with storage.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM knowledge_indexes').fetchone()[0], 0)
