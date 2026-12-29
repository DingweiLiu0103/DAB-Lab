"""Adaptive trials share the fold boundary, budget and trusted local model format."""

import unittest

from dataforge.training import automl, recipes
from tests.test_automl import READY, plan, request, table


class Options(unittest.TestCase):
    def test_budget_and_method_checks(self):
        methods = ['ridge', 'tree_reg']
        for extra in [
            dict(budget=2),
            dict(blend=1),
            dict(interactions='yes'),
            dict(algorithms=['ridge', 'mlp_reg']),
        ]:
            with self.assertRaises(ValueError):
                plan(request('regression', **dict(dict(algorithms=methods, blend=True), **extra)))
        config, _ = plan(
            request(
                'regression', algorithms=methods, strategy='bayes', budget=6, interactions=True, blend=True
            )
        )
        planned = automl.candidates(config)
        self.assertEqual(len(planned), 6)
        self.assertTrue(planned[-1]['blend'])
        self.assertTrue(any(s.get('interactions') for s in planned))


@unittest.skipUnless(READY, 'trainer')
class Adaptive(unittest.TestCase):
    def test_holdout_changes_never_select_or_move_a_trial(self):
        import numpy as np

        from dataforge.training import data, inference, run

        rows = [[str(i % 11), str(i // 11), str((i % 11) * (i // 11) + i % 3)] for i in range(132)]

        def build():
            body = request(
                'regression',
                algorithms=['ridge', 'tree_reg'],
                strategy='bayes',
                budget=7,
                interactions=True,
                blend=True,
            )
            return plan(table(body, recipes.csv_bytes(['a', 'b', 'out'], rows)))

        def search():
            cfg, raw = build()
            artifact, result = run.train(cfg, raw, lambda _: None)
            board = result['automl']
            self.assertEqual(len(board['trials']), 7)
            self.assertEqual(board['trials'][-1]['status'], 'done')
            self.assertEqual(len(board['trials'][-1]['settings']['members']), 2)
            self.assertTrue(all(r['status'] == 'done' for r in board['trials']))
            doc, model = inference.restore(artifact)
            outer = data.prepare_partition(cfg, data.source_split(cfg, raw))
            x, y, _, valid, _ = outer
            expected = np.mean((y[valid] - model.predict(x[valid])) ** 2) ** 0.5
            self.assertAlmostEqual(doc['metrics'][0]['rmse'], expected, places=4)
            return [(r['settings'], r['rank'], r['fold_scores']) for r in board['trials']]

        first = search()
        config, raw = build()
        for i in data.source_split(config, raw)[3]:
            rows[i] = ['999', '-333', '50000']
        self.assertEqual(first, search())

    def test_blended_and_interaction_models_round_trip(self):
        import numpy as np

        from dataforge.training import classic, data, inference, run

        for task, methods in [
            ('classification', ['decision_tree', 'random_forest']),
            ('regression', ['ridge', 'tree_reg']),
        ]:
            cfg, raw = plan(request(task, algorithms=methods, blend=True, budget=4, interactions=True))
            _, validation = run.train(cfg, raw, lambda _: None)
            rows = validation['automl']['trials']
            self.assertEqual(rows[-1]['status'], 'done')
            outer = data.prepare_partition(cfg, data.source_split(cfg, raw))
            for setting in [
                rows[-1]['settings'],
                next(r['settings'] for r in rows if r['settings'].get('interactions')),
            ]:
                trial = dict(cfg, **setting)
                artifact, _ = classic.fit_classic(trial, outer, lambda _: None)
                _, model = inference.restore(artifact)
                x, y, train, valid, _ = outer
                other = classic.configured(trial).fit(x[train], y[train])
                np.testing.assert_allclose(model.predict(x[valid]), other.predict(x[valid]))
