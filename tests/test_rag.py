"""Exact-support diagnostics and immutable retrieval replay with synthetic documents."""

import unittest
from unittest.mock import patch

from dataforge import storage
from dataforge.assets import catalog, controls, knowledge
from dataforge.reports import rag
from dataforge.web.auth import Denied
from tests import test_knowledge


class Rag(unittest.TestCase):
    request = test_knowledge.Knowledge.request
    reviewed = test_knowledge.Knowledge.reviewed

    def setUp(self):
        test_knowledge.Knowledge.setUp(self)
        self.index = knowledge.build(self.ctx, self.plan)['id']
        self.cases = [
            dict(query='退款期限', references=['1:32-38']),
            dict(query='航班', references=['2:0-6']),
            dict(query='发货', references=['2:0-6']),
        ]
        self.run_body = dict(self.base, index=self.index, cases=self.cases)
        self.answers = [
            dict(claims=[dict(text='期限七天', citations=['2:0-6'])], generation_ms=15),
            dict(claims=[], generation_ms=3),
            dict(claims=[dict(text='次日到达', citations=['2:0-6'])], generation_ms=None),
        ]

    def test_frozen_rerun_grades_independent_stages_and_catalog(self):
        original = rag.run(self.ctx, self.run_body)
        self.assertEqual(original['rows'][0]['scores'], dict(recall=1, faithfulness=1, citation_accuracy=1))
        self.assertIn('retrieval', original['rows'][1]['errors'])
        self.assertEqual(original['rows'][1]['scores']['recall'], 0)
        body = dict(self.base, parent=original['id'], answers=self.answers)
        with patch('dataforge.ingestion.isolation._Job.run', side_effect=AssertionError('no re-query')):
            replay = rag.run(self.ctx, body)
        self.assertNotEqual(original['id'], replay['id'])
        self.assertEqual(replay['parent'], original['id'])
        self.assertEqual(replay['basis'], original['basis'])
        a, b, c = replay['rows']
        self.assertEqual(a['scores'], dict(recall=1, faithfulness=1, citation_accuracy=0))
        self.assertEqual(a['errors'], ['citation'])
        self.assertEqual(a['generation_ms'], 15)
        self.assertEqual(a['retrieval'], original['rows'][0]['retrieval'])
        self.assertIn('unsupported', c['errors'])
        self.assertIsNone(c['generation_ms'])
        self.assertAlmostEqual(replay['scores']['faithfulness'], 1 / 3)
        self.assertEqual(rag.read(self.ctx, self.pid, original['id']), original)
        assets = catalog.build(self.ctx, None, self.pid)['assets']
        reports = [r for r in assets if r['kind'] == 'rag']
        self.assertEqual(len(reports), 2)
        self.assertEqual(reports[0]['parents'], [self.source])
        self.assertNotIn('退款', str(reports))

    def test_rerank_loss_and_missing_citations(self):
        retrieved = dict(candidates=['1:0-1', '2:0-1'], hits=[dict(ref='2:0-1', text='七')])
        scores, errors = rag.grade(['1:0-1'], retrieved, [dict(text='七', citations=[])])
        self.assertEqual(errors, ['rerank', 'citation'])
        self.assertEqual(scores, dict(faithfulness=1, recall=0, citation_accuracy=0))

    def test_no_forged_evidence_cross_project_access_or_silent_purge(self):
        before = controls.inspect(self.ctx, None, self.pid, self.source)
        for refs in ([], ['1:0-33'], ['1:32-38'] * 2):
            with self.assertRaises(ValueError):
                rag.run(self.ctx, dict(self.run_body, cases=[dict(query='退款', references=refs)]))
        original = rag.run(self.ctx, self.run_body)
        with self.assertRaises(Denied):
            rag.read(self.member, self.pid, original['id'])
        with self.assertRaises(ValueError):
            rag.run(self.ctx, dict(self.base, parent=original['id'], answers=self.answers, index=self.index))
        with self.assertRaises(ValueError):
            rag.run(self.ctx, dict(self.base, parent=original['id'], answers=self.answers[:-1]))
        with self.assertRaises(ValueError):
            controls.remove(
                self.ctx, None, dict(self.base, version=self.source, proof=before['proof'], confirmed=True)
            )
        info = controls.inspect(self.ctx, None, self.pid, self.source)
        self.assertEqual(info['rag'], [original['id']])
        controls.remove(
            self.ctx, None, dict(self.base, version=self.source, proof=info['proof'], confirmed=True)
        )
        with self.assertRaises(Denied):
            rag.read(self.ctx, self.pid, original['id'])
        with storage.connect() as db:
            self.assertFalse(db.execute('SELECT id FROM rag_reports').fetchall())
