"""Fixed shape task inputs are always parsed in the trainer, including independent tests."""

import importlib.util
import unittest

from dataforge.training import recipes
from dataforge.training.queue import validate
from tests.test_model_lab import request, upload


@unittest.skipUnless(all(importlib.util.find_spec(x) for x in ('torch', 'sklearn', 'skops')), 'trainer')
class Structured(unittest.TestCase):
    def test_all_tasks_import_train_restore_and_test(self):
        from dataforge.training import inference, structured
        from dataforge.training.run import train

        for algorithm, task, width, metric in [
            ('box_net', 'detection', 5, 'box_f1'),
            ('mask_net', 'segmentation', 64, 'dice'),
            ('dual_net', 'multitask', 2, 'joint_accuracy'),
        ]:
            with self.subTest(algorithm=algorithm):
                data = structured.fixture(task, seed=50, count=40)
                config, _ = validate(request(algorithm, **upload(data)))
                progress = []
                raw, report = train(config, data, lambda h: progress.append(h[-1]))
                self.assertIn(metric, progress[-1])
                self.assertEqual(report['task'], task)
                external = structured.fixture(task, seed=71, count=20)
                scored = inference.run(raw, external, evaluate=True)
                self.assertLessEqual(0, scored['metrics'][metric])
                self.assertLessEqual(scored['metrics'][metric], 1)
                cols, rows = recipes.read_csv(external)
                features = structured.features(task)
                new = recipes.csv_bytes(features, [r[: len(features)] for r in rows[:3]])
                pred = inference.run(raw, new, evaluate=False)
                self.assertEqual([len(r) for r in pred], [width] * 3)
                self.assertTrue(all(0 <= v <= 1 for r in pred for v in r))
                if task == 'detection':
                    self.assertTrue(all(r[1] < r[3] and r[2] < r[4] for r in pred))
                with self.assertRaises(ValueError):
                    inference.run(raw, data, evaluate=True)

    def test_invalid_shapes_and_labels(self):
        from dataforge.training import structured

        for task, bad in [
            ('detection', ['1', '0', '0', '9', '2']),
            ('detection', ['0', '0', '0', '1', '1']),
            ('segmentation', ['1' * 63]),
            ('multitask', ['0', '2']),
        ]:
            header, rows = recipes.read_csv(structured.fixture(task))
            rows[0][-len(bad) :] = bad
            with self.assertRaises(ValueError):
                structured.read(task, recipes.csv_bytes(header, rows), True)
            with self.assertRaises(ValueError):
                structured.read(task, recipes.csv_bytes(header, rows), False)

    def test_metrics_and_empty_masks(self):
        import numpy as np

        from dataforge.training import structured

        for task, truth, key in [
            ('detection', [[1, 0, 0, 1, 1], [0, 0, 0, 0, 0]], 'box_f1'),
            ('segmentation', [[1] * 64, [0] * 64], 'dice'),
            ('multitask', [[0, 1], [1, 0]], 'joint_accuracy'),
        ]:
            values = np.asarray(truth, dtype=np.float32)
            self.assertEqual(structured.measure(task, values, values)[key], 1)
            self.assertLess(structured.measure(task, values, 1 - values)[key], 1)
