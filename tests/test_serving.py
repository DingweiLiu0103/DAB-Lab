"""Numerical parity on a CPU-generated, retained version. No uploaded weights."""

import base64
import importlib.util
import json
import unittest

from dataforge.assets import models
from tests import test_model_versions as versions

READY = all(importlib.util.find_spec(x) for x in ('torch', 'sklearn', 'skops', 'numpy'))


@unittest.skipUnless(READY, 'trainer')
class Served(unittest.TestCase):
    setUp = versions.ModelVersions.setUp
    write = versions.ModelVersions.write
    edit = versions.ModelVersions.edit
    view = versions.ModelVersions.view
    finish = versions.ModelVersions.finish
    action = versions.ModelVersions.action

    def keep(self, algorithm='ridge', seed=42, *, data=None):
        from dataforge.training.provenance import source_hash

        self.queue.heartbeat(
            'training',
            dict(
                algorithms=['ridge', 'tree_reg', 'ridge_classifier'],
                custom_split=True,
                serving=1,
                training_code=source_hash(),
            ),
        )
        job = self.queue.submit(
            dict(
                name='fixed',
                **(
                    dict(source='upload', data=base64.b64encode(data).decode())
                    if data
                    else dict(source='sample')
                ),
                device='cpu',
                algorithm=algorithm,
                split=dict(method='random', percent=20, seed=seed),
            ),
            'alice',
        )['id']
        self.finish(job)
        key = next(
            r['id']
            for g in models.index(self.alice, self.queue, self.mine)['groups']
            for r in g['rows']
            if r['job'] == job
        )
        self.action(self.mine, key)
        raw, _ = models.download(self.alice, self.queue, self.mine, key)
        return key, raw

    def call(self, action, **args):
        from dataforge.assets import serving

        return serving.request(
            self.alice, self.queue, dict(project_id=self.mine, revision=1, action=action, **args)
        )

    def test_bound_version_and_revocation(self):
        from dataforge.assets import serving
        from dataforge.training import inference
        from dataforge.web.auth import Denied

        key, raw = self.keep()
        columns = inference.restore(raw)[0]['meta']['columns']
        body = dict(
            project_id=self.mine,
            revision=1,
            action='batch',
            id=key,
            columns=columns,
            rows=[[1] * len(columns)],
        )
        with self.assertRaises(Denied):
            serving.request(self.bob, self.queue, body)
        with self.assertRaises(ValueError):
            serving.request(self.alice, self.queue, dict(body, artifact='untrusted'))
        from unittest.mock import patch

        def removed(*args):
            self.action(self.mine, key, 'forget')
            return dict(rows=[])

        with patch.object(serving, '_wait', removed), self.assertRaises(ValueError):
            serving.request(self.alice, self.queue, body)

    def test_process_switch_stale_rollback_and_stop(self):
        import os
        import threading
        from unittest.mock import patch

        from dataforge.training import checks, inference
        from dataforge.web.auth import Denied

        key, raw = self.keep()
        other, _ = self.keep(seed=19)
        columns = inference.restore(raw)[0]['meta']['columns']
        body = dict(columns=columns, rows=[[1] * len(columns)])
        with self.assertRaises(ValueError):
            self.call('activate', id=key, generation=0, confirmed=False)
        with patch.dict(os.environ, DATAFORGE_TRAINING_DIR=str(self.queue.path.parent)):
            runner = checks.PreviewRunner(self.queue)
            done = threading.Event()

            def loop():
                while not done.wait(0.05):
                    runner.tick()

            thread = threading.Thread(target=loop)
            thread.start()
            try:
                batch = self.call('batch', id=key, **body)
                self.assertEqual(self.call('activate', id=key, generation=0, confirmed=True)['generation'], 1)
                live = self.call('predict', generation=1, **body)
                self.assertEqual(batch['rows'], live['rows'])
                self.call('activate', id=other, generation=1, confirmed=True)
                with self.assertRaises(Denied):
                    self.call('predict', generation=1, **body)
                self.assertEqual(self.call('rollback', generation=2, confirmed=True)['active'], key)
                self.assertIsNone(self.call('stop', generation=3, confirmed=True)['active'])
                with self.assertRaises(ValueError):
                    self.call('predict', generation=4, **body)
            finally:
                done.set()
                thread.join()
                if runner.child:
                    runner.child.wait(timeout=10)
        with self.queue.open() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM previews').fetchone()[0], 0)

    def test_forgetting_version_cannot_silently_reactivate_it(self):
        key, _ = self.keep()
        self.call('activate', id=key, confirmed=True, generation=0)
        self.action(self.mine, key, 'forget')
        self.action(self.mine, key)
        state = self.call('status')
        self.assertIsNone(state['active'])
        self.assertEqual(state['generation'], 2)

    def test_batch_parity_and_row_errors(self):
        from dataforge.training import inference, recipes, serving

        for name in ('ridge', 'ridge_classifier'):
            _, raw = self.keep(name)
            columns = inference.restore(raw)[0]['meta']['columns']
            x = ['1.5'] * len(columns)
            data = recipes.csv_bytes(columns, [x])
            expected = inference.run(raw, data, evaluate=False)
            result = serving.batch(raw, dict(columns=columns, rows=[x, [], ['bad'] * len(x), x]))
            self.assertEqual(
                [r.get('prediction') for r in result['rows']], [expected[0], None, None, expected[0]]
            )
            self.assertNotIn('bad', json.dumps(result))
            self.assertEqual(result['rows'][2]['row'], 3)
            with self.assertRaises(ValueError):
                serving.batch(raw, dict(columns=['other'], rows=[x]))

    @unittest.skipUnless(importlib.util.find_spec('onnxruntime') and importlib.util.find_spec('onnx'), 'ONNX')
    def test_onnx_contains_preprocessing_and_unsupported_method_is_rejected(self):
        import numpy as np
        import onnxruntime as ort

        from dataforge.training import inference, recipes, serving

        _, raw = self.keep()
        columns = inference.restore(raw)[0]['meta']['columns']
        matrix = np.random.default_rng(3).normal(size=(10, len(columns))).astype('float32')
        expected = inference.run(raw, recipes.csv_bytes(columns, matrix.tolist()), evaluate=False)
        result = serving.export(raw)
        session = ort.InferenceSession(base64.b64decode(result['onnx']), providers=['CPUExecutionProvider'])
        actual = session.run(None, {'features': matrix})[0]
        np.testing.assert_allclose(actual.ravel(), expected, rtol=1e-5, atol=1e-4)
        with self.assertRaises(ValueError):
            serving.export(self.keep('tree_reg')[1])
