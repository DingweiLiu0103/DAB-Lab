"""Synthetic version metrics, drift, receipt privacy and delayed business labels."""

import json
import sqlite3
import unittest
from unittest.mock import patch

from tests import test_releases as fixtures


class Windows(unittest.TestCase):
    def setUp(self):
        from dataforge.assets import monitor

        self.m = monitor
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.scope = (self.db, 'project', 'v1')

    def send(self, value, count=20, good=True):
        for _ in range(count):
            self.m.observe(*self.scope, [[value]], good, 10, 0.01)
        return self.m.summary(*self.scope)

    def test_drift_dedup_recovery_and_isolation(self):
        self.assertEqual(self.send(1)['events'], [])
        self.assertEqual(self.send(12765)['alerts'], ['drift'])
        state = self.send(12765)
        self.assertEqual(len(state['events']), 1)
        self.assertNotIn('12765', json.dumps(state))
        state = self.send(1)
        self.assertEqual(state['alerts'], [])
        self.assertEqual(state['events'][-1]['state'], 'recovered')
        self.assertEqual(state['total']['requests'], 80)
        self.assertAlmostEqual(state['total']['cpu_seconds'], 0.8)
        self.assertIsNone(state['accuracy'])
        self.assertIsNone(state['cost'])
        self.assertEqual(self.m.summary(self.db, 'project', 'other')['total']['requests'], 0)
        self.assertEqual(self.m.summary(self.db, 'other', 'v1')['events'], [])
        state = self.send(None, good=False)
        self.assertEqual(state['last']['missing_rate'], 1)
        self.assertIn('errors', state['alerts'])
        self.assertIn('missing', state['alerts'])

    def test_category_shift_is_visible_without_storing_customer_values(self):
        self.send('east-warehouse')
        self.send('east-warehouse', 14)
        result = self.send('west-warehouse', 6)
        self.assertIn('drift', result['alerts'])
        self.assertAlmostEqual(result['last']['distance'], 0.3)
        self.assertEqual(result['last']['drift_columns'], [1])
        self.assertIsNone(result['accuracy'])
        self.assertEqual(len(self.send('west-warehouse')['events']), 1)
        self.assertEqual(self.send('east-warehouse')['events'][-1]['state'], 'recovered')
        payload = self.db.execute('SELECT payload FROM serving_metrics').fetchone()[0]
        self.assertNotIn('warehouse', payload)
        self.assertNotIn('category', json.dumps(result))
        self.assertNotIn(json.loads(payload)['category_key'], json.dumps(result))

    def test_categories_are_bounded_and_preserve_numeric_drift(self):
        for period in (1, 2):
            for i in range(20):
                rows = [[f'order-{period}-{i}-{j}', 10 ** (period * 2)] for j in range(10)]
                self.m.observe(*self.scope, rows, True, 1, 0.1)
        last = self.m.summary(*self.scope)['last']
        self.assertEqual(last['drift_columns'], [2])
        self.assertEqual(last['coarse_columns'], [1])
        self.assertNotIn('order-', self.db.execute('SELECT payload FROM serving_metrics').fetchone()[0])

    def test_old_text_window_is_not_mistaken_for_new_categories(self):
        self.send('east-warehouse')
        self.send('east-warehouse', 8)
        state = self.m._read(*self.scope)
        state.pop('category_key', None)
        state.pop('category_reference', None)
        state['current'].pop('categories', None)
        self.m._save(*self.scope, state)
        self.assertEqual(self.send('east-warehouse', 12)['alerts'], [])
        self.assertEqual(self.send('east-warehouse')['alerts'], [])
        self.assertEqual(self.send('west-warehouse')['alerts'], ['drift'])

    def test_class_quality_dedup_and_recovery(self):
        for label in ['b'] * 20 + ['a'] * 10:
            self.m.score(*self.scope, 'classification', 'a', label)
        state = self.m.summary(*self.scope)
        self.assertEqual(len(state['events']), 2)
        self.assertEqual(state['alerts'], [])
        self.assertAlmostEqual(state['accuracy'], 1 / 3)
        self.assertIsNone(state['mae'])


@unittest.skipUnless(fixtures.fixtures.READY, 'trainer')
class Feedback(unittest.TestCase):
    setUp = fixtures.Rollout.setUp
    write = fixtures.Rollout.write
    edit = fixtures.Rollout.edit
    view = fixtures.Rollout.view
    finish = fixtures.Rollout.finish
    action = fixtures.Rollout.action
    keep = fixtures.Rollout.keep
    call = fixtures.Rollout.call
    prepare = fixtures.Rollout.prepare
    wait = staticmethod(fixtures.Rollout.wait)

    def test_one_use_label_and_expiry(self):
        self.prepare()
        data = dict(columns=self.payload['columns'], rows=[[12765, 3]], generation=1)
        plain = self.call('predict', **data)
        self.assertNotIn('receipt', plain)
        with self.assertRaises(ValueError):
            self.call('track', confirmed=False, **data)
        # Host CPU timers may report zero for short batches.
        with patch('dataforge.training.checks.time.process_time', side_effect=[1.0, 1.25]):
            tracked = self.call('track', confirmed=True, **data)
        token = tracked['receipt']
        args = dict(receipt=token, label=2, confirmed=True)
        with self.assertRaises(ValueError):
            self.call('feedback', id=self.new, **args)
        state = self.call('feedback', id=self.old, **args)
        self.assertAlmostEqual(state['mae'], abs(tracked['rows'][0]['prediction'] - 2))
        self.assertEqual(state['labels'], 1)
        self.assertGreaterEqual(state['total']['cpu_seconds'], 0.25)
        self.assertEqual(state['total']['unmetered'], 0)
        with self.assertRaises(ValueError):
            self.call('feedback', id=self.old, **args)
        args['receipt'] = self.call('track', confirmed=True, **data)['receipt']
        with patch('dataforge.assets.monitor.now', return_value=9e9), self.assertRaises(ValueError):
            self.call('feedback', id=self.old, **args)
        state = self.call('monitor', id=self.old)
        self.assertEqual(state['total']['requests'], 3)
        self.assertNotIn('12765', json.dumps(state))
        self.assertNotIn(token, json.dumps(state))
        self.assertEqual(self.call('monitor', id=self.new)['labels'], 0)
