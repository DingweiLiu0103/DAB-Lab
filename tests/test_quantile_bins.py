"""Bin cuts belong to one fitted encoder, never its validation or independent rows."""

import importlib.util
import json
import unittest

from dataforge.training import recipes
from tests import test_asset_training


class QuantileBins(unittest.TestCase):
    def task(self, bins):
        return recipes.recipe(
            dict(
                task='classification',
                features=['amount', 'store'],
                categorical=['store'],
                target='label',
                bins=bins,
            )
        )

    def test_recipe_constraints(self):
        self.assertEqual(self.task({'amount': 4})['bins'], {'amount': 4})
        for bins in ({'amount': 1}, {'amount': True}, {'amount': 21}, {'store': 2}, {'label': 3}, ['amount']):
            with self.assertRaises(ValueError):
                self.task(bins)

    @unittest.skipUnless(importlib.util.find_spec('numpy'), 'training dependencies')
    def test_only_training_rows_define_buckets_and_external_transform(self):
        import numpy as np

        from dataforge.training import encoding

        x = np.array([[str(i), 'a'] for i in (0, 10, 20, 30, 40, 500, 700)])
        plan = self.task({'amount': 4})
        fitted = encoding.fit(x, np.arange(5), ['amount', 'store'], plan)
        self.assertEqual(fitted[0]['cuts'], [10, 20, 30])
        other = encoding.fit(x, np.array([0, 1, 2]), ['amount', 'store'], plan)
        self.assertEqual(other[0]['cuts'], [5, 10, 15])
        result, _ = encoding.apply(
            np.array([['-10', 'a'], ['10', 'a'], ['', 'a'], ['9999', 'a']]), json.loads(json.dumps(fitted))
        )
        self.assertEqual(result[:, 0].tolist(), [0, 1, 2, 3])
        x[0, 0] = 'bad'
        with self.assertRaises(ValueError):
            encoding.fit(x, np.arange(5), ['amount', 'store'], plan)


@unittest.skipUnless(importlib.util.find_spec('skops') and importlib.util.find_spec('torch'), 'trainer')
class BinnedOrders(unittest.TestCase):
    request = test_asset_training.AssetTraining.request
    reviewed = test_asset_training.AssetTraining.reviewed
    spec = test_asset_training.AssetTraining.spec
    make = test_asset_training.AssetTraining.make
    submit = test_asset_training.AssetTraining.submit

    def test_manual_auto_and_external(self):
        test_asset_training.AssetTraining.setUp(self)
        self.train['bins'] = self.test['bins'] = {'amount': 4}
        test_asset_training.AssetTraining.test_real_train_automl_and_independent_test(self)
