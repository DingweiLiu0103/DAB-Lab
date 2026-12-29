"""Frozen supervised validation only. Local linear contributions must add to the model output."""

import importlib.util
import json
import unittest


@unittest.skipUnless(importlib.util.find_spec('sklearn') and importlib.util.find_spec('numpy'), 'trainer')
class Explain(unittest.TestCase):
    def test_known_dominant_feature_and_exact_reproduction(self):
        import numpy as np
        from sklearn.linear_model import LinearRegression

        from dataforge.training import explain

        rng = np.random.default_rng(48)
        x = rng.normal(size=(300, 3))
        y = 8 * x[:, 0] + 0.2 * x[:, 1]
        model = LinearRegression().fit(x[:200], y[:200])
        meta = dict(
            columns=['price', 'noise', 'discard'],
            task='regression',
            split_sha256='a' * 64,
            workbench={
                'plan': {'derived': [dict(name='price', op='multiply', left='unit', right='quantity')]}
            },
        )

        def compute():
            return explain.validation(
                model, model.predict, x, y, list(range(200)), list(range(200, 300)), meta
            )

        result = compute()
        self.assertEqual(result, compute())
        self.assertEqual(result['permutation'][0]['name'], 'price')
        self.assertGreater(result['permutation'][0]['mean'], 5)
        self.assertEqual(result['permutation'][0]['formula']['left'], 'unit')
        local = result['shap']
        self.assertAlmostEqual(
            local['base'] + sum(r['value'] for r in local['terms']), model.predict(x[200:201])[0]
        )
        self.assertEqual(local['row'], 1)
        self.assertEqual(result['samples'], 100)
        self.assertEqual(result['split'], meta['split_sha256'])
        self.assertNotIn('expected', json.dumps(result))

    def test_group_categories_and_reject_unsupported(self):
        import numpy as np
        from sklearn.linear_model import RidgeClassifier

        from dataforge.training import explain

        x = np.eye(3)[np.arange(180) % 3]
        y = np.argmax(x, axis=1)
        model = RidgeClassifier().fit(x[:120], y[:120])
        meta = dict(
            task='classification',
            source_columns=['city'],
            columns=['a', 'b', 'c'],
            encoder=[dict(levels=['never-display', 'east', 'west'])],
            split_sha256='b' * 64,
        )
        args = (x, y, list(range(120)), list(range(120, 180)), meta)
        result = explain.validation(model, model.predict, *args)
        self.assertEqual(len(result['permutation']), 1)
        self.assertEqual(result['permutation'][0]['name'], 'city')
        self.assertNotIn('never-display', str(result))
        local = result['shap']
        self.assertAlmostEqual(
            local['base'] + local['terms'][0]['value'], model.decision_function(x[120:121])[0, 0]
        )
        self.assertIsNone(explain.validation(None, model.predict, *args)['shap'])
        self.assertIsNone(explain.validation(model, model.predict, *args[:-1], dict(meta, task='clustering')))

    def test_final_fit_saves_evidence_inner_fits_do_not(self):
        from unittest.mock import patch

        import numpy as np

        from dataforge.training import classic, data, explain

        config = dict(algorithm='ridge_classifier', source='sample', device='cpu')
        prepared = data.split('ridge_classifier', None)
        with patch.object(explain, 'validation', wraps=explain.validation) as checks:
            classic.fit_classic(config, prepared, None)
            self.assertEqual(checks.call_count, 0)
            _, validation = classic.fit_classic(config, prepared, lambda metrics: None)
            self.assertEqual(checks.call_count, 1)
        self.assertEqual(validation['explanation']['split'], validation['split_sha256'])
        self.assertTrue(np.isfinite(validation['explanation']['baseline']))
