"""Rollout requires two compatible independent assessments and observed health."""

import base64
import json
import unittest
from unittest.mock import patch

from dataforge.training import assessments, checks, recipes
from dataforge.web.auth import Denied
from tests import test_serving as fixtures


@unittest.skipUnless(fixtures.READY, 'trainer')
class Rollout(unittest.TestCase):
    setUp = fixtures.Served.setUp
    write = fixtures.Served.write
    edit = fixtures.Served.edit
    view = fixtures.Served.view
    finish = fixtures.Served.finish
    action = fixtures.Served.action
    keep = fixtures.Served.keep
    call = fixtures.Served.call

    def prepare(self, *, external_worker=False):
        from dataforge.training import inference, provenance

        training = recipes.csv_bytes(['a', 'b', 'label'], [[i, i + 1, 3 * i + 2] for i in range(40)])
        self.old, raw = self.keep(data=training)
        self.new, _ = self.keep(data=training)
        self.queue.heartbeat(
            'training',
            dict(
                evaluation=True,
                serving=1,
                custom_split=True,
                algorithms=['ridge'],
                training_code=provenance.source_hash(),
            ),
        )
        cols = inference.restore(raw)[0]['meta']['columns']
        rows = [[i + 10] * len(cols) for i in range(20)]
        data = recipes.csv_bytes(cols + ['label'], [r + [i] for i, r in enumerate(rows)])
        self.payload = dict(columns=cols, rows=rows)
        for key in (self.old, self.new):
            with self.queue.open() as db:
                job = db.execute('SELECT job FROM retained_models WHERE id=?', (key,)).fetchone()[0]
            self.report = self.queue.evaluate(dict(id=job, data=base64.b64encode(data).decode()), 'alice')[
                'id'
            ]
            self.wait(self.queue, 'alice', self.report)
            assessments.save(self.queue, self.report, 'alice')
        self.call('activate', generation=0, confirmed=True, id=self.old)
        if external_worker:
            with self.queue.open(True) as db:
                db.execute('DELETE FROM worker')
        else:
            self.enterContext(patch('dataforge.assets.serving._wait', side_effect=self.wait))

    @staticmethod
    def wait(queue, owner, key):
        with queue.open(True) as db:
            db.execute("UPDATE previews SET status='running' WHERE id=?", (key,))
        checks.inspect(queue, key)
        result = checks.get(queue, key, owner)
        if result.pop('status') != 'done':
            raise ValueError(result.get('error'))
        return result

    def review(self):
        return self.call('shadow', generation=1, id=self.new, **self.payload)

    def approve(self):
        r = self.review()
        self.assertEqual(r['release']['stage'], 'review')
        with self.assertRaises(ValueError):
            self.call('approve', generation=r['generation'], confirmed=False)
        return self.call('approve', generation=r['generation'], confirmed=True)

    def test_gradual_cutover_and_reversal(self):
        self.prepare()
        status = self.approve()
        generation = status['generation']
        self.assertEqual(status['active'], self.old)
        with self.assertRaises(Denied):
            self.call('predict', generation=1, **self.payload)
        with self.assertRaises(ValueError):
            self.call('promote', generation=generation, confirmed=True)
        with self.assertRaises(ValueError):
            self.call('activate', id=self.new, generation=generation, confirmed=True)
        seen = [self.call('predict', generation=generation, **self.payload)['version'] for _ in range(20)]
        self.assertEqual(seen.count(self.new), 1)
        status = self.call('promote', generation=generation, confirmed=True)
        self.assertEqual(status['active'], self.new)
        stable = self.call('rollback', generation=status['generation'], confirmed=True)
        self.assertEqual(stable['active'], self.old)
        self.assertEqual(
            self.call('predict', generation=stable['generation'], **self.payload)['version'], self.old
        )
        self.assertNotIn('rows": [', json.dumps(self.call('status')))

    def test_removed_report_blocks_canary_and_abort_keeps_baseline(self):
        self.prepare()
        generation = self.approve()['generation']
        assessments.remove(self.queue, self.report, 'alice')
        for _ in range(20):
            self.assertEqual(self.call('predict', generation=generation, **self.payload)['version'], self.old)
        self.assertEqual(self.call('status')['release']['errors'], 1)
        with self.assertRaises(ValueError):
            self.call('promote', generation=generation, confirmed=True)
        status = self.call('abort', generation=generation, confirmed=True)
        self.assertEqual(status['active'], self.old)
        self.assertFalse(status.get('release'))
        with self.assertRaises(ValueError):
            self.review_again(status['generation'])

    def review_again(self, generation):
        return self.call('shadow', generation=generation, id=self.new, **self.payload)

    def test_stop_discards_pending_approval(self):
        self.prepare()
        generation = self.review()['generation']
        status = self.call('stop', generation=generation, confirmed=True)
        self.assertEqual(status, self.call('status'))
        self.assertNotIn('release', status)

    def test_shadow_errors_never_open_traffic(self):
        self.prepare()
        self.payload['rows'][0] = []
        with self.assertRaises(ValueError):
            self.review()
        self.assertFalse(self.call('status').get('release'))
