"""Fixed-size, permutation-invariant graph classification using generated data only."""

import importlib.util
import unittest

from dataforge.training import recipes
from dataforge.training.queue import validate
from tests.test_model_lab import request, upload


@unittest.skipUnless(all(importlib.util.find_spec(x) for x in ('torch', 'sklearn', 'skops')), 'trainer')
class GraphModel(unittest.TestCase):
    def test_sample_upload_predict_and_strict_input(self):
        import numpy as np

        from dataforge.training import graphs, inference, provenance
        from dataforge.training.data import example, prepare
        from dataforge.training.run import train

        x, labels, columns = example('graph')
        self.assertEqual(x.shape, (240, 36))
        data = recipes.csv_bytes(
            columns + ['target'],
            [[*r[:8], *map(int, r[8:]), label] for r, label in zip(x, labels, strict=True)],
        )
        config, _ = validate(request('graph_conv', **upload(data)))
        sample, _, idx, _, meta = prepare(config, data)
        np.testing.assert_array_equal(sample[:, 8:], x[:, 8:])
        self.assertAlmostEqual(meta['mean'][0], float(x[idx, :8].mean()), places=5)
        self.assertEqual(len(set(meta['mean'][:8])), 1)
        raw, result = train(config, data, lambda h: None)
        self.assertEqual(result['task'], 'classification')
        self.assertEqual(provenance.capture(raw, data)['metric'], 'accuracy')
        row = [*x[0, :8], *map(int, x[0, 8:])]
        pred = inference.run(raw, recipes.csv_bytes(columns, [row]), evaluate=False)
        self.assertIn(pred[0], labels)
        for value in ('2', '-1', '1.0000000001', '0.1', ''):
            bad = row.copy()
            bad[-1] = value
            with self.assertRaises(ValueError):
                inference.run(raw, recipes.csv_bytes(columns, [bad]), evaluate=False)
        with self.assertRaises(ValueError):
            prepare(config, data.replace(b'e1_2', b'e2_1'))
        with self.assertRaises(ValueError):
            prepare(config, data.replace(b'v1,', b'node,'))
        test, targets, _ = graphs.example(seed=643)
        external = recipes.csv_bytes(
            columns + ['target'], [[*r[:8], *map(int, r[8:]), s] for r, s in zip(test, targets, strict=True)]
        )
        scores = inference.run(raw, external, evaluate=True)
        self.assertEqual(scores['samples'], 240)
        self.assertIn('accuracy', scores['metrics'])

    def test_node_permutation_preserves_logits_and_edges_matter(self):
        import torch

        from dataforge.training.run import model

        torch.manual_seed(5)
        net = model('graph_conv', 36, 2).eval()
        values = torch.arange(8, dtype=torch.float32)
        graph = torch.zeros(8, 8)
        graph[0, 1:] = 1
        graph[1:, 0] = 1
        upper = torch.triu_indices(8, 8, 1)

        def run(ids, adj):
            a = adj[ids][:, ids]
            return net(torch.cat((values[ids], a[upper[0], upper[1]]))[None, :])

        with torch.no_grad():
            logits = run(torch.arange(8), graph)
            torch.testing.assert_close(logits, run(torch.randperm(8), graph))
            self.assertFalse(torch.allclose(logits, run(torch.arange(8), torch.zeros_like(graph))))
