"""Approved anomaly samples can only produce an offline, reviewable retest."""

import unittest
from unittest.mock import patch

from tests import test_monitor as fixtures
from tests.test_serving import READY


@unittest.skipUnless(READY, 'trainer')
class Cases(unittest.TestCase):
    setUp = fixtures.Feedback.setUp
    write = fixtures.Feedback.write
    edit = fixtures.Feedback.edit
    view = fixtures.Feedback.view
    finish = fixtures.Feedback.finish
    action = fixtures.Feedback.action
    keep = fixtures.Feedback.keep
    call = fixtures.Feedback.call
    prepare = fixtures.Feedback.prepare
    wait = staticmethod(fixtures.Feedback.wait)

    def sample(self, i=20):
        data = dict(columns=self.payload['columns'], rows=[[i, 7]])
        res = self.call('track', generation=1, confirmed=True, **data)
        return dict(id=self.old, receipt=res['receipt'], label=5000, confirmed=True, **data)

    def test_no_consent_no_label_and_duplicates_cannot_queue_jobs(self):
        self.prepare()
        data = self.sample()
        for change in [dict(confirmed=False), dict(label=None), dict(rows=[[3, 7]]), dict(id=self.new)]:
            with self.assertRaises(ValueError):
                self.call('collect', **(data | change))
        self.assertEqual(self.call('cases', id=self.old)['cases'], [])
        case = self.call('collect', **data)
        self.assertEqual(case['revision'], 1)
        with self.assertRaises(ValueError):
            self.call('activate', id=self.new, generation=1, confirmed=True)
        with self.assertRaises(ValueError):
            self.call('shadow', generation=1, id=self.new, **self.payload)
        for args in (data, self.sample()):
            with self.assertRaises(ValueError):
                self.call('collect', **args)
        self.assertEqual(len(self.call('cases', id=self.old)['cases']), 1)
        self.assertEqual(self.call('monitor', id=self.old)['labels'], 1)
        self.assertEqual(self.call('status')['active'], self.old)
        with self.queue.open() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM jobs').fetchone()[0], 2)

    def test_review_key_preserves_textual_identifiers_and_column_order(self):
        from dataforge.assets.incidents import _review_row

        self.assertEqual(_review_row([20, 7]), _review_row([' 20 ', '7']))
        self.assertNotEqual(_review_row([20, 7]), _review_row(['020', '7']))
        self.assertNotEqual(_review_row([20, 7]), _review_row([7, 20]))

    def test_same_input_as_text_cannot_reweight_review_or_invalidate_retest(self):
        self.prepare()
        self.call('collect', **self.sample())
        draft = self.call('cases', id=self.old)
        self.call(
            'retest',
            id=self.old,
            candidate=self.new,
            confirmed=True,
            generation=1,
            snapshot=draft['snapshot'],
        )
        before = self.call('cases', id=self.old)
        duplicate = self.sample(' 20 ')
        with self.assertRaisesRegex(ValueError, '原始预测行'):
            self.call('collect', **(duplicate | dict(rows=[[20, 7]])))
        with self.assertRaisesRegex(ValueError, '已入集'):
            self.call('collect', **duplicate)
        self.assertEqual(self.call('cases', id=self.old), before)
        self.assertEqual(self.call('monitor', id=self.old)['labels'], 1)
        self.assertEqual(self.call('status')['active'], self.old)

    def test_revisions_invalidate_retest_and_release(self):
        self.prepare()
        case = self.call('collect', **self.sample())
        args = dict(id=self.old, case=case['id'], expected=1, label=1000, confirmed=True)
        revised = self.call('correct', **args)
        self.assertEqual([h['label'] for h in revised['history']], [5000, 1000])
        with self.assertRaises(ValueError):
            self.call('correct', **args)
        draft = self.call('cases', id=self.old)
        proposal = dict(
            id=self.old, candidate=self.new, confirmed=True, generation=1, snapshot=draft['snapshot']
        )
        plan = self.call('retest', **proposal)
        self.assertEqual(plan['count'], 1)
        self.assertEqual(len(plan['reports']), 2)
        self.assertEqual(self.call('cases', id=self.old)['plan'], plan)
        self.assertEqual(self.call('status')['active'], self.old)
        with self.assertRaises(ValueError):
            self.call('activate', id=self.new, generation=1, confirmed=True)
        review = self.call('shadow', generation=1, id=self.new, **self.payload)
        self.assertEqual(review['release']['binding']['retest'], plan['id'])
        self.call('correct', **(args | dict(expected=2, label=1500)))
        with self.assertRaises(ValueError):
            self.call('approve', generation=review['generation'], confirmed=True)
        self.assertEqual(self.call('status')['active'], self.old)
        self.assertTrue(self.call('cases', id=self.old)['stale'])

    def test_retest_replay_and_withdrawn_report_are_visible(self):
        from dataforge.training import assessments

        self.prepare()
        self.call('collect', **self.sample())
        draft = self.call('cases', id=self.old)
        proposal = dict(
            id=self.old, candidate=self.new, confirmed=True, generation=1, snapshot=draft['snapshot']
        )
        plan = self.call('retest', **proposal)
        with patch('dataforge.assets.serving.request', side_effect=AssertionError):
            from dataforge.assets import incidents

            replay = incidents.handle(
                self.alice, self.queue, dict(action='retest', project_id=self.mine, revision=1, **proposal)
            )
        self.assertEqual(replay, plan)
        self.assertFalse(self.call('cases', id=self.old)['stale'])
        assessments.remove(self.queue, self.report, 'alice')
        result = self.call('cases', id=self.old)
        self.assertTrue(result['stale'])
        self.assertEqual(result['plan'], plan)
        with self.assertRaises(ValueError):
            self.call('retest', **proposal)
        self.assertEqual(self.call('status')['active'], self.old)

    def test_no_independent_report_no_plan(self):
        from dataforge.training import assessments

        self.prepare()
        self.call('collect', **self.sample())
        draft = self.call('cases', id=self.old)
        assessments.remove(self.queue, self.report, 'alice')
        with self.assertRaises(ValueError):
            self.call(
                'retest',
                id=self.old,
                candidate=self.new,
                generation=1,
                snapshot=draft['snapshot'],
                confirmed=True,
            )
        self.assertIsNone(self.call('cases', id=self.old)['plan'])
        self.assertEqual(self.call('status')['active'], self.old)
