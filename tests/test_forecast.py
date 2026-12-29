"""Rolling origin forecasts over immutable daily project tables."""

import unittest
from datetime import date, timedelta
from unittest.mock import patch

from dataforge.assets import files, forecast
from dataforge.ingestion import isolation
from dataforge.web.auth import Denied
from tests import test_project_files


def series(days=30):
    return [
        [entity, (date(2025, 12, 12) + timedelta(days=i)).isoformat(), str(i * factor)]
        for entity, factor in [('A', 2), ('B', 5)]
        for i in range(days)
    ]


class Forecast(unittest.TestCase):
    setUp = test_project_files.ProjectFiles.setUp
    request = test_project_files.ProjectFiles.request
    reviewed = test_project_files.ProjectFiles.reviewed

    def prepare(self, rows, **kw):
        data = ('store,day,total\n' + '\n'.join(','.join(r) for r in rows)).encode()
        spec = self.reviewed(data=data)
        spec.update(kw)
        spec['review'] = files.preview(self.ctx, spec)['review']
        source = files.save(self.ctx, spec)['version_id']
        return dict(
            project_id=self.pid,
            revision=1,
            source=source,
            entity='store',
            day='day',
            target='total',
            lookback=5,
            horizon=3,
            folds=3,
        )

    def test_reversed_order_shared_snapshot_windows_and_step_errors(self):
        body = self.prepare(reversed(series()))
        result = forecast.review(self.ctx, body)
        self.assertEqual(result, forecast.review(self.ctx, body))
        self.assertEqual([s['mae'] for s in result['scores']], [0, 0, 0])
        self.assertEqual(len(result['windows']), 8)
        for window in result['windows']:
            self.assertEqual(window['gap'], 2)
            self.assertLessEqual(window['train_end'], window['origin'])
            self.assertLess(window['origin'], window['steps'][0]['date'])
            self.assertEqual(len(window['steps']), 3)
            self.assertEqual(
                (date.fromisoformat(window['origin']) - date.fromisoformat(window['input_start'])).days, 4
            )
        a, b = [w for w in result['windows'] if w['future']]
        self.assertEqual([s['prediction'] for s in a['steps']], [60, 62, 64])
        self.assertEqual([s['prediction'] for s in b['steps']], [150, 155, 160])
        self.assertTrue(all(s['actual'] is None for s in a['steps']))

    def test_changed_future_labels_only_affect_error_until_next_origin(self):
        rows = series()
        before = forecast.review(self.ctx, self.prepare(rows))
        for row in rows[21:30]:
            row[2] = '7000'
        after = forecast.review(self.ctx, self.prepare(rows))
        left, right = before['windows'][0], after['windows'][0]
        self.assertEqual(left['origin'], right['origin'])
        self.assertEqual(left['fit'], right['fit'])
        self.assertEqual([s['prediction'] for s in left['steps']], [s['prediction'] for s in right['steps']])
        self.assertNotEqual(before['scores'], after['scores'])
        self.assertEqual(before['windows'][4:], after['windows'][4:])

    def test_invalid_inputs_and_policy(self):
        rows = series()
        for bad in [rows + [rows[2]], rows[:5] + rows[6:], series(13), rows + [['A', 'secret-date', '2']]]:
            with self.assertRaises(ValueError) as error:
                forecast.review(self.ctx, self.prepare(bad))
            self.assertNotIn('secret-date', str(error.exception))
        body = self.prepare(rows, policies={'total': dict(train=False)})
        with self.assertRaises(Denied):
            forecast.review(self.ctx, body)
        with self.assertRaises(Denied):
            forecast.review(self.member, body)

    def test_no_results_after_policy_change(self):
        body = self.prepare(series())
        execute = isolation._Job.run

        def change(job, *args):
            from dataforge import storage

            result = execute(job, *args)
            with storage.connect() as db:
                db.execute('UPDATE asset_controls SET removed=1 WHERE version=?', (body['source'],))
            return result

        with patch.object(isolation._Job, 'run', change), self.assertRaises(Denied):
            forecast.review(self.ctx, body)
