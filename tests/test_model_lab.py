"""Synthetic workflows for the training catalog, checks, quotas and comparisons."""

import base64
import csv
import hashlib
import importlib.util
import io
import json
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from dataforge.training import assessments, checks
from dataforge.training.catalog import CATALOG, public_catalog
from dataforge.training.queue import Queue, validate

READY = all(
    importlib.util.find_spec(dep)
    for dep in ('torch', 'numpy', 'skops', 'sklearn', 'PIL', 'xgboost', 'catboost', 'lightgbm')
)
CSV = ('value,label\n' + ''.join(f'{i},{i % 2}\n' for i in range(40))).encode()


def request(algorithm, **kwargs):
    body = dict(name=algorithm, algorithm=algorithm, device='cpu', source='sample')
    if CATALOG[algorithm]['engine'] == 'torch':
        body.update(lr=CATALOG[algorithm]['lr'], epochs=2)
    return {**body, **kwargs}


def upload(data):
    return dict(source='upload', data=base64.b64encode(data).decode())


class LabTests(unittest.TestCase):
    def setUp(self):
        self.q = Queue(self.enterContext(tempfile.TemporaryDirectory()))
        self.q.heartbeat('one', dict(gpu='test', previews=True, algorithms=list(CATALOG)))

    def test_catalog(self):
        catalog = public_catalog()
        self.assertEqual(set(CATALOG), set(catalog['algorithms']))
        self.assertEqual(set(catalog['tasks']), {s['task'] for s in CATALOG.values()})
        for key, spec in CATALOG.items():
            with self.subTest(key=key):
                config, data = validate(request(key))
                self.assertIsNone(data)
                self.assertEqual(set(config.get('params', {})), set(spec['params']))
                self.assertEqual('layers' in config, catalog['algorithms'][key]['editable'])
                for param in spec['params']:
                    with self.assertRaises(ValueError):
                        validate(request(key, params={param: True}))
        for body in [
            request('random_forest', device='cuda'),
            request('random_forest', layers=[]),
            request('knn', params={'n_neighbors': -1}),
            request('knn', preprocessing='mixed'),
            request('gru', preprocessing='mixed', **upload(CSV)),
            request('tfidf_svm', preprocessing='mixed', **upload(CSV)),
            request('ridge', preprocessing='custom', **upload(CSV)),
            request('linear_regression', epochs=3),
            request('knn', params={'weights': 'file'}),
            request('gru', params={'width': 4096}),
            request('vit', params={'heads': 3}),
            request('svc', params={'C': float('nan')}),
            request('mlp', params={'n_jobs': -1}),
            request('random_forest', params={'file': '/etc'}),
            request('logistic', split=[]),
            request('logistic', split={'method': 'automatic'}),
            request('knn', split={'seed': True}),
            request('svc', split={'percent': 9}),
            request('svc', split={'percent': 41}),
            request('logistic', split={'train': [1, 3]}),
            request('ridge', split={'method': 'tail', 'seed': 123}),
            request('cnn', split={'method': 'tail'}),
            request('ridge', split={'method': 'tail', 'folds': 3}),
            request('pca', split={'folds': 5}),
            request('knn', split={'folds': True}),
            request('cnn', split={'folds': 10}),
            request('text_cnn', split={'method': 'tail'}),
            request('kmeans', split={'method': 'tail'}),
        ]:
            with self.subTest(body=body), self.assertRaises(ValueError):
                validate(body)
        self.q.heartbeat('one', dict(gpu=None))
        with self.assertRaisesRegex(ValueError, '升级'):
            self.q.submit(request('random_forest'))
        with self.assertRaisesRegex(ValueError, '升级'):
            self.q.submit(request('logistic', split={'seed': 1}))

    def test_quotas_and_concurrent_members(self):
        q = self.q

        def send(owner):
            try:
                return q.submit(request('decision_tree', name=owner + '-private'), owner)['id']
            except ValueError:
                return None

        for invalid in (
            dict(active=0, jobs=2, datasets=1),
            dict(active=2, jobs=1, datasets=1),
            dict(active=1, jobs=True, datasets=1),
            dict(active=3, jobs=51, datasets=20),
        ):
            with self.assertRaises(ValueError):
                q.schedule(dict(action='limits', limits=invalid))
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(send, ['alice'] * 5 + ['bob'] * 5))
        self.assertEqual(sum(bool(v) for v in results), 5)
        self.assertEqual(len(q.state()['jobs']), 5)
        for owner in ('alice', 'bob'):
            state = q.state(owner)
            self.assertLessEqual(len(state['jobs']), 3)
            self.assertNotIn(('bob' if owner == 'alice' else 'alice') + '-private', str(state))
            self.assertEqual(state['capacity']['used']['active'], len(state['jobs']))
        for job in q.state()['jobs']:
            q.change(job['id'], 'cancel')
            q.change(job['id'], 'delete')
        q.schedule(dict(action='limits', limits=dict(active=1, jobs=2, datasets=1)))
        first = send('alice')
        self.assertTrue(first)
        self.assertIsNone(send('alice'))
        q.change(first, 'cancel', 'alice')
        second = send('alice')
        self.assertTrue(second)
        q.change(second, 'cancel', 'alice')
        self.assertIsNone(send('alice'))
        q.change(first, 'delete', 'alice')
        self.assertTrue(send('alice'))
        dataset = dict(name='test', kind='csv', data=upload(CSV)['data'])
        ident = q.save_dataset(dataset, 'alice')['id']
        other = dict(dataset, name='other', data=upload(CSV + b'1,a\n')['data'])
        with self.assertRaisesRegex(ValueError, '成员'):
            q.save_dataset(other, 'alice')
        q.save_dataset(other, 'bob')
        q.change(ident, 'remove-dataset', 'alice')
        q.save_dataset(other, 'alice')
        self.assertEqual(Queue(q.path.parent).state('alice')['capacity']['limits']['datasets'], 1)

    def test_comparable_only_with_evidence(self):
        q = self.q

        def completed(owner='alice', **kwargs):
            job = q.submit(request('random_forest'), owner)['id']
            self.assertEqual(q.claim('one'), job)
            q.progress(job, [dict(accuracy=0.5)])
            baseline = dict(
                classes=['A', 'B'],
                matrix=[[1, 1], [1, 1]],
                data_sha256='a' * 64,
                split_sha256='b' * 64,
                train=16,
                validation=4,
            )
            q.finish(job, 'ok', b'model', {**baseline, **kwargs})
            return job

        a, b = completed(), completed(matrix=[[2, 0], [0, 2]])
        result = q.compare(a, b, 'alice')
        self.assertEqual(result['delta']['accuracy'], 0.5)
        self.assertEqual(result['per_class'][0]['delta'], 0.5)
        self.assertEqual(q.compare(b, a, 'alice')['delta']['macro_f1'], -0.5)
        self.assertTrue(q.artifact(a, 'alice', download=True)[1].endswith('.zip'))
        for changes in (
            dict(data_sha256='c' * 64),
            dict(split_sha256=None),
            dict(split_sha256='d' * 64),
            dict(classes=['B', 'A']),
            dict(validation=3),
        ):
            bad = q.compare(a, completed(**changes), 'alice')
            self.assertTrue(bad['reason'])
            self.assertFalse(bad['delta'])
            self.assertFalse(bad['per_class'])
        with self.assertRaises(ValueError):
            q.compare(a, completed('bob'), 'alice')
        with self.assertRaises(ValueError):
            q.compare(a, a)
        with self.assertRaises(ValueError):
            q.artifact(b, 'bob', download=True)

    def test_reduction_dimension_guard(self):
        q = self.q
        jobs = []
        for algo, params in [
            ('pca', {'n_components': 2}),
            ('autoencoder', {'latent': 2}),
            ('pca', {'n_components': 1}),
        ]:
            job = q.submit(request(algo, params=params), 'alice')['id']
            self.assertEqual(q.claim('one'), job)
            q.progress(job, [dict(reconstruction_mse=0.5)])
            q.finish(
                job, 'ok', b'model', dict(data_sha256='a' * 64, split_sha256='b' * 64, train=16, validation=4)
            )
            jobs.append(job)
        self.assertEqual(q.compare(jobs[0], jobs[1], 'alice')['delta'], {'reconstruction_mse': 0})
        bad = q.compare(jobs[1], jobs[2], 'alice')
        self.assertIn('维数', bad['reason'])
        self.assertFalse(bad['delta'])

    def test_atomic_training_batch_receipt_quota_and_permissions(self):
        q = self.q
        receipt = 'a' * 32
        batch = request(
            'random_forest', submission_id=receipt, alternatives=['mlp', 'stacking'], **upload(CSV)
        )
        with self.assertRaisesRegex(ValueError, '升级|新版'):
            q.submit(batch, 'alice')
        q.heartbeat('one', dict(previews=True, batches=True, algorithms=list(CATALOG)))
        for choices in (
            ['unknown'],
            ['random_forest'],
            ['decision_tree', 'decision_tree'],
            ['bayesian_ridge'],
            ['cnn'],
            ['text_cnn'],
            ['lstm'],
            ['mlp', 'sgd_classifier', 'knn'],
            'mlp',
            [{}],
        ):
            with self.subTest(choices=choices), self.assertRaises(ValueError):
                q.submit(dict(batch, alternatives=choices), 'alice')
        q.heartbeat('one', dict(batches=True, algorithms=['random_forest', 'mlp']))
        with self.assertRaisesRegex(ValueError, '升级'):
            q.submit(batch, 'alice')
        self.assertFalse(q.state()['jobs'])
        self.assertEqual(q.submission(receipt, 'alice'), {})
        q.heartbeat('one', dict(batches=True, algorithms=list(CATALOG)))
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda _: q.submit(batch, 'alice'), range(3)))
        self.assertEqual(len({r['id'] for r in results}), 1)
        first = results[0]
        self.assertEqual(q.submission(receipt, 'alice'), first)
        self.assertEqual(q.submission(receipt, 'bob'), {})
        self.assertFalse(q.state('bob')['jobs'])
        jobs = q.state('alice')['jobs'][::-1]
        self.assertEqual([r['config']['algorithm'] for r in jobs], ['random_forest', 'mlp', 'stacking'])
        self.assertTrue(all(r['config']['batch_id'] == first['id'] for r in jobs))
        self.assertEqual({r['config']['sha256'] for r in jobs}, {hashlib.sha256(CSV).hexdigest()})
        self.assertEqual(jobs[1]['config']['epochs'], 10)
        with self.assertRaisesRegex(ValueError, '不一致'):
            q.submit(dict(batch, alternatives=['stacking']), 'alice')
        with self.assertRaisesRegex(ValueError, '成员'):
            q.submit(dict(batch, submission_id='b' * 32), 'alice')
        with self.assertRaisesRegex(ValueError, '工作区'):
            q.submit(batch, 'bob')
        self.assertFalse(q.state('bob')['jobs'])
        for index, j in enumerate(jobs):
            self.assertEqual(q.submit(batch, 'alice'), {'id': j['id']})
            self.assertEqual(q.submission(receipt, 'alice'), {'id': j['id']})
            q.change(j['id'], 'cancel', 'alice')
            q.change(j['id'], 'delete', 'alice')
        self.assertEqual(q.submission(receipt, 'alice'), {'id': None})
        with self.assertRaisesRegex(ValueError, '已删除'):
            q.submit(batch, 'alice')
        self.assertFalse(q.state()['jobs'])

    def test_preview_access_and_limits(self):
        body = request('logistic', **upload(CSV))
        ident = self.q.preview(body, 'alice')['id']
        with self.assertRaises(ValueError):
            self.q.preview(body, 'alice')
        for other in ('bob', ''):
            with self.assertRaises(ValueError):
                checks.get(self.q, ident, other)
        self.assertEqual(checks.get(self.q, ident, 'alice'), {'status': 'queued'})
        self.assertEqual(self.q.state()['jobs'], [])
        with patch('dataforge.training.checks.time.time', return_value=10**10):
            with self.assertRaises(ValueError):
                checks.get(self.q, ident, 'alice')


@unittest.skipUnless(READY, 'trainer deps')
class FittingTests(unittest.TestCase):
    def test_split_policies_and_overlap(self):
        from dataforge.training.data import prepare, profile

        def prepare_upload(algorithm='logistic', data=CSV, **kwargs):
            return prepare(*validate(request(algorithm, **upload(data), **kwargs)))

        base = prepare_upload()[-1]
        same = prepare_upload('mlp', split={'seed': 42, 'percent': 20})[-1]
        self.assertEqual(base['split_sha256'], same['split_sha256'])
        changed = prepare_upload('knn', split={'seed': 0, 'percent': 30})[-1]
        self.assertNotEqual(base['split_sha256'], changed['split_sha256'])
        self.assertEqual(changed['validation_counts'], [6, 6])
        self.assertEqual(changed['seed'], 0)
        tail = dict(method='tail', percent=25)
        _, _, train, valid, meta = prepare_upload(split=tail)
        self.assertEqual(train, list(range(30)))
        self.assertEqual(valid, list(range(30, 40)))
        self.assertEqual(profile(meta)['split'], tail)
        self.assertIsNone(meta['seed'])
        self.assertEqual(meta['mean'], [14.5])
        self.assertEqual(meta['overlap'], 0)
        self.assertEqual(prepare_upload('ridge', split=tail)[-1]['split_sha256'], meta['split_sha256'])
        duplicates = CSV.replace(b'39,1', b'-0.0,1').replace(b'38,0', b'1,0')
        self.assertEqual(prepare_upload(data=duplicates, split=tail)[-1]['overlap'], 2)
        two_groups = ('x,y\n' + ''.join(f'{i},{i // 20}\n' for i in range(40))).encode()
        with self.assertRaisesRegex(ValueError, '覆盖全部类别'):
            prepare_upload(data=two_groups, split=tail)
        tiny = ('x,y\n' + ''.join(f'{i},{i % 2}\n' for i in range(10))).encode()
        for algo in ('logistic', 'ridge'):
            self.assertEqual(prepare_upload(algo, tiny, split={'percent': 10})[-1]['validation'], 2)

    def test_cross_validation_is_nested_and_balanced(self):
        import numpy as np

        from dataforge.training.data import inner_splits, prepare, raw_split, training_sets

        config, data = validate(request('ridge', split={'folds': 5}, **upload(CSV)))
        raw = raw_split('ridge', data, config['split'])
        final, folds = training_sets(config, data)
        outer_train = set(raw[2])
        outer_valid = set(raw[3])
        seen = []
        for part, fitted in zip(inner_splits(raw, 5), folds, strict=True):
            x, y, train, valid, _ = part
            self.assertFalse(set(train) & set(valid))
            self.assertEqual(set(map(int, x[:, 0])), outer_train)
            self.assertFalse(set(map(int, x[:, 0])) & outer_valid)
            seen.extend(x[valid, 0].tolist())
            self.assertAlmostEqual(fitted[-1]['mean'][0], float(np.mean(x[train], dtype=float)))
            self.assertAlmostEqual(fitted[-1]['target_mean'], float(y[train].mean()))
        self.assertCountEqual(seen, outer_train)
        self.assertEqual(len(seen), final[-1]['train'])
        text = ('text,label\n' + ''.join(f'识别{chr(0x4F00 + i)},{i % 2}\n' for i in range(40))).encode()
        config, data = validate(request('text_cnn', split={'folds': 3}, **upload(text)))
        raw = raw_split('text_cnn', data, config['split'])
        final, folds = training_sets(config, data)
        for part, fitted in zip(inner_splits(raw, 3), folds, strict=True):
            x, y, train, valid, _ = part
            self.assertEqual(set(fitted[-1]['vocabulary']), set(''.join(x[train])))
            self.assertTrue(all(word[-1] not in fitted[-1]['vocabulary'] for word in x[valid]))
            self.assertLessEqual(abs(np.count_nonzero(y[valid]) * 2 - len(valid)), 1)
        tiny = ('x,y\n' + ''.join(f'{i},{i % 2}\n' for i in range(10))).encode()
        for name in ('logistic', 'ridge'):
            with self.assertRaisesRegex(ValueError, '5 折'):
                prepare(*validate(request(name, split={'folds': 5}, **upload(tiny))))
        with self.assertRaisesRegex(ValueError, '近邻数量'):
            prepare(*validate(request('knn', split={'folds': 3}, params={'n_neighbors': 6}, **upload(tiny))))

    def test_fold_metrics_and_final_model(self):
        import statistics

        from dataforge.training.comparison import compare
        from dataforge.training.inference import restore
        from dataforge.training.run import train

        def fit(algo, k):
            config, data = validate(request(algo, split={'folds': k}))
            stages, history = [], []
            raw, validation = train(config, data, lambda h: history.append(h[-1]), stages.append)
            self.assertEqual(len(history), config.get('epochs', 1))
            if k:
                cv = validation['cross_validation']
                self.assertEqual(restore(raw)[0]['validation'], validation)
                self.assertEqual(len(stages), k + 1)
                self.assertEqual(len(cv['folds']), k)
                self.assertEqual(sum(row['validation'] for row in cv['folds']), validation['train'])
                for key, stats in cv['summary'].items():
                    values = [row['metrics'][key] for row in cv['folds']]
                    self.assertAlmostEqual(stats['mean'], statistics.fmean(values))
                    self.assertAlmostEqual(stats['std'], statistics.pstdev(values))
            else:
                self.assertFalse(stages)
                self.assertNotIn('cross_validation', validation)
            return dict(
                config=config, metrics=history, validation=validation, id=algo, started=10, finished=20
            )

        for algo in ('mlp', 'ridge', 'tfidf_svm', 'xgboost', 'cnn', 'lstm_reg'):
            with self.subTest(algorithm=algo):
                self.assertEqual(fit(algo, 3)['metrics'], fit(algo, 0)['metrics'])
        a, b = fit('logistic', 3), fit('random_forest', 3)
        paired = compare(a, b)
        self.assertIn('accuracy', paired['cv_delta'])
        self.assertAlmostEqual(paired['cv_delta']['macro_f1'], -compare(b, a)['cv_delta']['macro_f1'])
        for k in (0, 5):
            mixed = compare(a, fit('random_forest', k))
            self.assertIn('accuracy', mixed['delta'])
            self.assertTrue(mixed['cv_note'])
            self.assertNotIn('cv_delta', mixed)

    def test_mixed_tabular_inference(self):
        import numpy as np

        from dataforge.training.data import prepare, profile, training_sets
        from dataforge.training.inference import inputs, restore, run
        from dataforge.training.run import train

        csv_data = (
            'amount,city,label\n'
            + ''.join(
                f'{i if i % 4 else ""},{["甲", "乙"][i % 2] if i < 32 else "丙"},{i % 2}\n' for i in range(40)
            )
        ).encode()
        with self.assertRaisesRegex(ValueError, '数值'):
            prepare(*validate(request('logistic', **upload(csv_data))))
        for algo in ('mlp', 'random_forest', 'catboost', 'ft_transformer', 'ridge'):
            with self.subTest(algorithm=algo):
                config, data = validate(
                    request(algo, preprocessing='mixed', split={'method': 'tail'}, **upload(csv_data))
                )
                x, _, train_ids, valid_ids, meta = prepare(config, data)
                self.assertEqual(meta['encoder'], [{'median': 16.0}, {'levels': ['乙', '甲']}])
                self.assertEqual(meta['categorical_features'], 1)
                self.assertEqual(meta['missing_values'], 10)
                self.assertEqual(meta['unknown_levels'], 8)
                self.assertNotIn('encoder', profile(meta))
                self.assertNotIn('甲', json.dumps(profile(meta), ensure_ascii=False))
                self.assertEqual(x.shape, (40, 3))
                self.assertTrue(np.isfinite(x).all())
                self.assertTrue(np.allclose(x[train_ids].mean(axis=0), 0, atol=1e-6))
                self.assertTrue(np.allclose(x[valid_ids, 1:], -1))
                raw, report = train(config, data, lambda _: None)
                self.assertEqual(report['features'], 3)
                doc, _ = restore(raw)
                self.assertEqual(doc['meta']['encoder'], meta['encoder'])
                columns = 'amount,city\n,甲\n60,新城\n'.encode()
                self.assertEqual(len(run(raw, columns, evaluate=False)), 2)
                independent = run(
                    raw, 'amount,city,label\n,甲,0\n60,新城,1\n'.encode(), evaluate=True, confirm_overlap=True
                )
                self.assertEqual((independent['missing_values'], independent['unknown_levels']), (1, 1))
                self.assertNotIn('新城', json.dumps(independent, ensure_ascii=False))
                with self.assertRaisesRegex(ValueError, '列名或顺序'):
                    inputs(b'city,amount\nx,1', CATALOG[algo], meta, False)
                with self.assertRaisesRegex(ValueError, '数值类型'):
                    inputs(b'amount,city\nx,y', CATALOG[algo], meta, False)
        config, data = validate(
            request('logistic', preprocessing='mixed', split={'folds': 3}, **upload(csv_data))
        )
        _, folds = training_sets(config, data)
        self.assertEqual(len(list(folds)), 3)
        for column in ('', 'nan', 'inf', '1e13', 'X' * 129):
            bad = ('x,label\n' + ''.join(f'{column},{i % 2}\n' for i in range(30))).encode()
            with self.assertRaises(ValueError):
                prepare(*validate(request('logistic', preprocessing='mixed', **upload(bad))))
        high = ('x,label\n' + ''.join(f'id{i},{i % 2}\n' for i in range(300))).encode()
        with self.assertRaisesRegex(ValueError, '128'):
            prepare(*validate(request('logistic', preprocessing='mixed', **upload(high))))

    def test_specialized_models(self):
        import numpy as np
        import torch

        from dataforge.training.classic import estimator, predict_classic
        from dataforge.training.metrics import scores
        from dataforge.training.networks import TemporalConv

        model = estimator('dbscan', {'eps': 0.2, 'min_samples': 2})
        model.fit([[0.0], [0.1], [4.0], [4.1]])
        x = np.array([[0.1], [0.0], [4.0], [4.1], [3.0]])
        labels = predict_classic(model, x)
        self.assertEqual(labels.tolist(), [0, 0, 1, 1, -1])
        metrics, details = scores('clustering', x, labels, [])
        self.assertEqual(details['noise'], 1)
        self.assertEqual(details['clusters'], {'0': 2, '1': 2})
        self.assertGreater(metrics['silhouette'], 0.9)
        model.fit([[0.0], [4.0]])
        self.assertTrue(np.all(predict_classic(model, x) == -1))
        model = TemporalConv(1, 8, 3, 0).eval()
        inputs = torch.randn(5, 24)
        altered = inputs.clone()
        altered[:, 10:] += 20
        with torch.no_grad():
            torch.testing.assert_close(model.features(inputs)[:, :, :10], model.features(altered)[:, :, :10])
        stats, _ = scores('regression', np.array([2.0, 4.0]), np.array([1.0, 7.0]), [], quantile=0.25)
        self.assertEqual(stats['pinball'], 1.25)

    def test_all_recipes_train_validate_and_reload(self):
        import skops.io as sio
        import torch

        from dataforge.training import boosting
        from dataforge.training.classic import predict_classic
        from dataforge.training.data import prepare
        from dataforge.training.inference import TRUSTED
        from dataforge.training.metrics import scores
        from dataforge.training.run import model, train

        for algorithm, spec in CATALOG.items():
            with self.subTest(algorithm=algorithm):
                config, data = validate(request(algorithm))
                progress = []
                raw, result = train(config, data, lambda history: progress.append(history[-1]))
                self.assertEqual(len(progress), config.get('epochs', 1))
                json.dumps([progress, result], allow_nan=False)
                x, y, _, valid, meta = prepare(config, data)
                sample = x[valid]
                task = spec['task']
                if spec['engine'] == 'torch':
                    saved = torch.load(io.BytesIO(raw), map_location='cpu', weights_only=True)
                    net = model(
                        algorithm,
                        len(meta['columns']),
                        len(meta['classes']) or 1,
                        config.get('layers'),
                        config.get('params'),
                    )
                    net.load_state_dict(saved['state_dict'])
                    net.eval()
                    with torch.no_grad():
                        pred = net(torch.from_numpy(sample)).numpy()
                    if task == 'classification':
                        pred = pred.argmax(axis=1)
                    if task == 'regression':
                        pred = pred[:, 0].astype(float) * meta['target_scale'] + meta['target_mean']
                elif spec['engine'] in boosting.FILES:
                    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
                        saved = json.loads(bundle.read('manifest.json'))
                        artifact = bundle.read(boosting.FILES[spec['engine']])
                    fitted = boosting.restore(spec['engine'], task, config['params'], artifact)
                    pred = boosting.predict(fitted, spec['engine'], task, sample)
                else:
                    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
                        saved = json.loads(bundle.read('manifest.json'))
                        artifact = bundle.read('model.skops')
                    # Only test-generated bytes, never a user-supplied artifact.
                    types = sio.get_untrusted_types(data=artifact)
                    allowed = TRUSTED.get(algorithm, [])
                    self.assertLessEqual(set(types), set(allowed))
                    fitted = sio.loads(artifact, trusted=allowed)
                    pred = predict_classic(fitted, sample, reconstruct=task == 'reduction')
                self.assertEqual(saved['config'], config)
                self.assertEqual(saved['validation'], result)
                self.assertEqual(saved['metrics'], progress)
                metrics, _ = scores(
                    task,
                    sample if y is None else y[valid],
                    pred,
                    meta['classes'],
                    quantile=config.get('params', {}).get('quantile'),
                )
                for key, value in metrics.items():
                    self.assertAlmostEqual(progress[-1][key], value, places=5)
                if task == 'classification':
                    self.assertIn('ranking', result)
                    self.assertTrue(0 <= progress[-1]['macro_auc'] <= 1.00000001)
                    self.assertTrue(0 <= progress[-1]['macro_ap'] <= 1.00000001)
                self.assertEqual(result['validation'], len(valid))
                self.assertEqual(result['data_sha256'], meta['data_sha256'])

    def test_batch_shared_split_check_and_saved_dataset(self):
        from dataforge.training.data import prepare
        from dataforge.training.run import train

        q = Queue(self.enterContext(tempfile.TemporaryDirectory()))
        q.heartbeat('one', dict(previews=True, batches=True, custom_split=True, algorithms=list(CATALOG)))
        dataset = q.save_dataset(dict(name='numbers', kind='csv', data=upload(CSV)['data']), 'alice')
        payload = request(
            'decision_tree',
            source='dataset',
            dataset_id=dataset['id'],
            split={'seed': 15},
            alternatives=['logistic', 'voting'],
        )
        with self.assertRaises(ValueError):
            q.preview(payload, 'bob')
        token = q.preview(payload, 'alice')['id']
        with q.open(True) as db:
            db.execute("UPDATE previews SET status='running' WHERE id=?", (token,))
        checks.inspect(q, token)
        report = checks.get(q, token, 'alice')
        self.assertEqual(report['status'], 'done', report)
        self.assertEqual(len(report['profile']['alternatives']), 2)
        first = q.submit(payload, 'alice')['id']
        q.change(dataset['id'], 'remove-dataset', 'alice')
        for i in range(3):
            job = q.claim('one')
            config, raw = q.inputs(job)
            self.assertEqual(config['batch_position'], i)
            self.assertEqual(raw, CSV)
            self.assertEqual(prepare(config, raw)[-1]['split_sha256'], report['profile']['split_sha256'])
            artifact, validation = train(config, raw, lambda rows: q.progress(job, rows))
            q.finish(job, 'ok', artifact, validation)
            if i:
                self.assertNotIn('reason', q.compare(first, job, 'alice'))

    def test_multiclass_reloaded_matches_validation(self):
        import numpy as np
        from sklearn.metrics import confusion_matrix

        from dataforge.training import inference
        from dataforge.training.data import prepare
        from dataforge.training.metrics import class_evidence, scores
        from dataforge.training.run import train

        data = ('x,x2,y\n' + ''.join(f'{i},{i % 3 + (i % 11) / 100},c{i % 3}\n' for i in range(120))).encode()
        for name, spec in CATALOG.items():
            if spec['task'] != 'classification' or spec['sample'] != CATALOG['logistic']['sample']:
                continue
            with self.subTest(name=name):
                config, raw = validate(request(name, **upload(data)))
                artifact, report = train(config, raw, lambda _: None)
                doc, fitted = inference.restore(artifact)
                x, y, _, valid, meta = prepare(config, raw)
                values, source = inference._outputs(fitted, spec, meta, x[valid], True)
                self.assertEqual(
                    report['matrix'], confusion_matrix(y[valid], values, labels=np.arange(3)).tolist()
                )
                evidence = class_evidence(fitted, spec['engine'], source)
                self.assertIsNotNone(evidence)
                metrics, details = scores(
                    'classification', y[valid], values, meta['classes'], evidence=evidence
                )
                self.assertEqual(len(details['ranking']['classes']), 3)
                self.assertNotIn('curve', details['ranking']['classes'][0])
                self.assertIn('macro_auc', metrics)
                for key, value in metrics.items():
                    self.assertAlmostEqual(value, doc['metrics'][-1][key], places=6)

    def test_ranking_ties_imbalance_missing_classes_and_bounded_curves(self):
        import numpy as np
        from sklearn.metrics import average_precision_score, balanced_accuracy_score, roc_auc_score

        from dataforge.training.metrics import scores

        y = np.array([0, 0, 0, 1, 1, 0, 0, 0, 1])
        values = np.array([0.2, 0.7, 0.3, 0.7, 0.6, 0.2, 0.1, 0.8, 0.8])
        for size in (2, 3):
            labels = y if size == 2 else y.copy()
            if size == 3:
                labels[2:4] = 2
            matrix = np.column_stack([values, 1 - values, values / 2])[:, :size]
            pred = matrix.argmax(1)
            metrics, details = scores(
                'classification',
                labels,
                pred,
                list(range(size)),
                evidence=('margin', matrix),
                validation=True,
            )
            if size == 2:
                point = next(p for p in details['thresholds'] if p['value'] == 0)
                self.assertEqual(point['recall'], 1)
                self.assertAlmostEqual(point['precision'], labels.mean())
                self.assertLessEqual(len(details['thresholds']), 52)
            else:
                self.assertNotIn('thresholds', details)
            self.assertAlmostEqual(metrics['balanced_accuracy'], balanced_accuracy_score(labels, pred))
            for key, ref in [('auc', roc_auc_score), ('ap', average_precision_score)]:
                expected = [ref(labels == i, matrix[:, i]) for i in range(size)]
                self.assertAlmostEqual(metrics['macro_' + key], np.mean(expected))
                for item, score in zip(details['ranking']['classes'], expected, strict=True):
                    self.assertAlmostEqual(item[key], score)
        for truth in (np.zeros(1000, dtype=int), np.arange(1000) % 2):
            ranks = np.column_stack([np.arange(1000), -np.arange(1000)])
            metrics, details = scores('classification', truth, truth, ['A', 'B'], evidence=('margin', ranks))
            info = details['ranking']['classes'][1]
            if truth.sum():
                self.assertEqual(len(info['curve']), 81)
                self.assertEqual(info['curve'][0], [0, 0, 1])
                self.assertEqual(info['curve'][-1], [1, 1, 0.5])
                self.assertTrue(info['sampled'])
            else:
                self.assertIsNone(metrics['macro_auc'])
                self.assertIsNone(metrics['macro_ap'])
                self.assertNotIn('curve', info)

    def test_independent_evaluation_and_predictions(self):
        from PIL import Image

        from dataforge.training import inference
        from dataforge.training.data import example
        from dataforge.training.run import train

        def material(spec, meta, testing):
            from dataforge.training import recipes, structured

            if spec['task'] in structured.TARGETS:
                task = spec['task']
                data = structured.fixture(task, seed=918, count=5)
                if testing:
                    return data
                _, rows = recipes.read_csv(data)
                cols = structured.features(task)
                return recipes.csv_bytes(cols, [row[: len(cols)] for row in rows])
            if spec['kind'] == 'zip':
                image = io.BytesIO()
                Image.new('RGB', (30, 22), (45, 12, 99)).save(image, 'PNG')
                if not testing:
                    return image.getvalue()
                archive = io.BytesIO()
                with zipfile.ZipFile(archive, 'w') as z:
                    for name in meta['classes']:
                        z.writestr(name + '/test.png', image.getvalue())
                return archive.getvalue()
            _, _, columns = example(spec['sample'])
            stream = io.StringIO()
            writer = csv.writer(stream)
            target = testing and spec['task'] in ('classification', 'regression')
            writer.writerow(columns + (['目标'] if target else []))
            for i in range(5):
                values = (
                    [f'如何更换送货地址{i}？']
                    if spec['sample'] == 'text'
                    else [i / 5 - j / 2 for j in range(len(columns))]
                )
                if spec['sample'] == 'graph':
                    values[8:] = [int((j + i) % 3 == 0) for j in range(28)]
                if target:
                    values.append(meta['classes'][0] if meta['classes'] else 5.25 * i)
                writer.writerow(values)
            return stream.getvalue().encode()

        for name, spec in CATALOG.items():
            with self.subTest(name=name):
                config, _ = validate(request(name))
                raw, report = train(config, None, lambda _: None)
                test = material(spec, report, True)
                results = inference.run(raw, test, evaluate=True, algorithm=name)
                self.assertEqual(results['model_sha256'], hashlib.sha256(raw).hexdigest())
                self.assertEqual(results['training_sha256'], report['data_sha256'])
                self.assertNotIn('送货', json.dumps(results, ensure_ascii=False, allow_nan=False))
                self.assertNotIn('predictions', results)
                values = inference.run(raw, material(spec, report, False), evaluate=False)
                json.dumps(values, allow_nan=False)
                self.assertEqual(len(values), 1 if spec['kind'] == 'zip' else 5)
                if spec['task'] == 'classification':
                    self.assertTrue(set(values) <= set(report['classes']))
                    self.assertEqual(sum(map(sum, results['matrix'])), results['samples'])
                elif spec['task'] == 'anomaly':
                    self.assertIsInstance(values[0], bool)
                elif spec['task'] == 'reduction':
                    self.assertEqual(len(values[0]), 2)

    def test_test_sets_reject_permutations_of_complete_partitions(self):
        from PIL import Image

        from dataforge.training.data import prepare
        from dataforge.training.inference import inputs, run
        from dataforge.training.run import train

        def verify_file(name, data, rearrange, **opts):
            config, data = validate(request(name, **opts, **upload(data)))
            _, _, train_ids, valid_ids, meta = prepare(config, data)
            self.assertEqual(len(meta['sample_sets']), 3)
            raw, report = train(config, data, lambda _: None)
            self.assertNotIn('sample_sets', report)
            for ids in [train_ids + valid_ids, train_ids, valid_ids]:
                duplicate = rearrange(list(reversed(ids)))
                self.assertNotEqual(data, duplicate)
                with self.assertRaisesRegex(ValueError, '整组重复'):
                    run(raw, duplicate, evaluate=True)
            # A legacy export without this evidence still has its original file hash guard.
            del meta['sample_sets']
            inputs(rearrange(valid_ids), CATALOG[name], meta, True)

        def csv_rows(items, header):
            return ('\ufeff' + header + '\r\n' + '\r\n'.join(items)).encode()

        for name, header, rows, opts in [
            ('ridge', 'value,label', [f'{i}.0,{i % 2}.0' for i in range(40)], {}),
            (
                'mlp',
                'city,value,label',
                [f'组{i % 3},{i},{i % 2}' for i in range(40)],
                {'preprocessing': 'mixed'},
            ),
            ('tfidf_svm', 'text,label', [f'收到工单 {i},{i % 2}' for i in range(40)], {}),
            ('kmeans', 'value', [str(i) for i in range(40)], {}),
        ]:
            with self.subTest(name=name):
                original = CSV if name == 'ridge' else (header + '\n' + '\n'.join(rows)).encode()
                verify_file(name, original, lambda ids: csv_rows([rows[i] for i in ids], header), **opts)

        def pictures(ids, prefix='renamed'):
            data = io.BytesIO()
            with zipfile.ZipFile(data, 'w') as archive:
                for i in ids:
                    image = io.BytesIO()
                    Image.new('RGB', (16, 18), (i, 20, 30)).save(image, 'PNG')
                    archive.writestr(f'{i % 2}/{prefix}{i}.png', image.getvalue())
            return data.getvalue()

        verify_file('cnn', pictures(range(12), 'old'), pictures)

    def test_time_window_overlap_and_legacy_evidence(self):
        from dataforge.training.data import prepare
        from dataforge.training.inference import inputs

        config, data = validate(request('ridge', split={'method': 'tail'}, **upload(CSV)))
        meta = prepare(config, data)[-1]
        summary = {}
        test = b'value,label\n31,1\n32,0\n40,1\n'
        inputs(test, CATALOG['ridge'], meta, True, summary)
        check = summary['independence']
        self.assertEqual(check['train']['rows'], 1)
        self.assertEqual(check['validation']['rows'], 1)
        self.assertIn('时间窗口', check['message'])
        del meta['row_keys'], meta['target_column']
        inputs(test, CATALOG['ridge'], meta, True, summary)
        self.assertIn('无法核验', summary['independence']['message'])

    def test_constant_decimal_targets_have_no_r2(self):
        import numpy as np

        from dataforge.training.data import prepare
        from dataforge.training.metrics import scores

        expected = np.full(3, 0.1)
        metrics, _ = scores('regression', expected, np.ones(3), [])
        self.assertIsNone(metrics['r2'])
        self.assertAlmostEqual(metrics['mae'], 0.9)
        data = ('x,target\n' + ''.join(f'{i},0.1\n' for i in range(12))).encode()
        meta = prepare(*validate(request('ridge', **upload(data))))[-1]
        self.assertEqual((meta['target_mean'], meta['target_scale']), (0.1, 1.0))

    def test_assessment_snapshots_and_validation_lock(self):
        from dataforge.training.run import train

        root = self.enterContext(tempfile.TemporaryDirectory())
        q = Queue(root)
        q.heartbeat('one', dict(gpu=None, algorithms=list(CATALOG), evaluation=True, assessment=True))
        test = b'value,label\n41,0\n42,1\n43,1'
        dataset = q.save_dataset(dict(name='test', kind='csv', data=upload(test)['data']), 'alice')['id']
        for algorithm in ('logistic', 'random_forest'):
            job = q.submit(request(algorithm, **upload(CSV)), 'alice')['id']
            self.assertEqual(q.claim('one'), job)
            raw, validation = train(*q.inputs(job), lambda metrics: q.progress(job, metrics))
            q.finish(job, 'ok', raw, validation)
            choice = dict(id=job, index=98)
            for owner, args in [
                ('bob', choice),
                ('alice', dict(choice, index=-1)),
                ('alice', dict(choice, value=1)),
            ]:
                with self.assertRaises(ValueError):
                    assessments.lock(q, args, owner)
            point = assessments.lock(q, choice, 'alice')
            self.assertEqual(point['value'], 0.99)
            self.assertEqual(Queue(root).state('alice', job)['threshold'], point)
            with self.assertRaises(ValueError):
                assessments.lock(q, dict(choice, index=0), 'alice')
            key = q.evaluate(dict(id=job, dataset_id=dataset), 'alice')['id']
            with q.open(True) as db:
                db.execute("UPDATE previews SET status='running' WHERE id=?", (key,))
            checks.inspect(q, key)
            temporary = checks.get(q, key, 'alice')
            self.assertNotIn('sample_rows', temporary)
            self.assertNotIn('thresholds', temporary['evaluation'])
            self.assertFalse(assessments.listing(q, 'bob')['reports'])
            with self.assertRaises(ValueError):
                assessments.save(q, key, 'bob')
            for _ in range(2):
                assessments.save(q, key, 'alice')
            saved = assessments.read(q, key, 'alice')
            self.assertEqual(saved['report'], temporary['evaluation'])
            self.assertEqual(saved['report']['dataset_id'], dataset)
            self.assertEqual(saved['rows']['actual'], [0, 1, 1])
            self.assertEqual(saved['rows']['adjusted'], [0, 0, 0])
            self.assertAlmostEqual(saved['report']['locked']['metrics']['accuracy'], 1 / 3)
            self.assertEqual(q.state('alice', job)['jobs'][0]['validation'], validation)
            for operation in (assessments.read, assessments.remove):
                with self.assertRaises(ValueError):
                    operation(q, key, 'bob')
            q.change(job, 'delete', 'alice')
        with q.open(True) as db:
            db.execute('DELETE FROM previews')
        q = Queue(root)
        reports = assessments.listing(q, '')['reports']
        self.assertEqual(len(reports), 2)
        self.assertEqual(len({r['model_sha256'] for r in reports}), 2)
        self.assertEqual({r['data_sha256'] for r in reports}, {hashlib.sha256(test).hexdigest()})
        self.assertEqual(assessments.read(q, key, ''), saved)
        assessments.remove(q, key, 'alice')
        with self.assertRaises(ValueError):
            assessments.save(q, key, 'alice')

    def test_external_data_uses_saved_transform_and_permissions(self):
        from dataforge.training.data import prepare
        from dataforge.training.inference import inputs, run
        from dataforge.training.run import train

        q = Queue(self.enterContext(tempfile.TemporaryDirectory()))
        q.heartbeat('one', dict(gpu=None, algorithms=list(CATALOG), evaluation=True))
        payload = request('ridge', **upload(CSV))
        job = q.submit(payload, 'alice')['id']
        self.assertEqual(q.claim('one'), job)
        config, data = q.inputs(job)
        raw, validation = train(config, data, lambda metrics: q.progress(job, metrics))
        q.finish(job, 'ok', raw, validation)
        meta = prepare(config, data)[-1]
        x, _ = inputs(b'value,label\n333,1', CATALOG['ridge'], meta, True)
        self.assertAlmostEqual(float(x[0, 0]), (333 - meta['mean'][0]) / meta['scale'][0], places=4)
        unseen = b'value,label\n41,0\n42,1'
        saved = q.save_dataset(dict(name='heldout', kind='csv', data=upload(unseen)['data']), 'bob')['id']
        body = dict(id=job, data=upload(unseen)['data'])
        for owner, args in [
            ('bob', body),
            ('alice', dict(id=job, dataset_id=saved)),
            ('alice', dict(body, model='fake')),
            ('alice', dict(id=job, data=upload(CSV)['data'])),
        ]:
            with self.assertRaises(ValueError):
                q.evaluate(args, owner)
        with self.assertRaises(ValueError):
            run(raw, b'other,label\n1,1', evaluate=True)
        with self.assertRaises(ValueError):
            run(raw, CSV, evaluate=True)
        from dataforge.training.inference import OverlapWarning

        _, _, train_ids, valid_ids, _ = prepare(config, data)
        partial = ('value,label\n' + ''.join(f'{i},99\n' for i in train_ids[:19]) + '123,0\n').encode()
        with self.assertRaisesRegex(ValueError, '目标列'):
            run(raw, partial.replace(b'label', b'price'), evaluate=True)
        with self.assertRaises(OverlapWarning) as exc:
            run(raw, partial, evaluate=True)
        self.assertEqual(exc.exception.summary['train'], dict(rows=19, ratio=0.95, changed_labels=19))
        mixed = partial + f'{valid_ids[0]},{valid_ids[0] % 2}\n'.encode()
        upload_body = dict(id=job, data=upload(mixed)['data'])

        def evaluate(args):
            key = q.evaluate(args, 'alice')['id']
            with q.open(True) as db:
                db.execute("UPDATE previews SET status='running' WHERE id=?", (key,))
            checks.inspect(q, key)
            return key, checks.get(q, key, 'alice')

        token, pending = evaluate(upload_body)
        self.assertNotIn('evaluation', pending)
        with self.assertRaises(ValueError):
            assessments.save(q, token, 'alice')
        self.assertEqual(pending['warning']['validation']['rows'], 1)
        with self.assertRaisesRegex(ValueError, '确认已失效'):
            q.evaluate(dict(body, confirm_overlap=token), 'alice')
        confirmed = dict(upload_body, confirm_overlap=token)
        expired, scored = evaluate(confirmed)
        self.assertEqual(scored['evaluation']['independence'], pending['warning'])
        with patch('dataforge.training.assessments.time.time', return_value=10**11), self.assertRaises(ValueError):
            assessments.save(q, expired, 'alice')
        with self.assertRaisesRegex(ValueError, '确认已失效'):
            q.evaluate(confirmed, 'alice')
        ident = q.evaluate(body, 'alice')['id']
        with q.open(True) as db:
            db.execute("UPDATE previews SET status='running' WHERE id=?", (ident,))
        checks.inspect(q, ident)
        with self.assertRaises(ValueError):
            checks.get(q, ident, 'bob')
        result = checks.get(q, ident, 'alice')
        self.assertEqual(result['evaluation']['samples'], 2)
        assessments.save(q, ident, 'alice')
        rows = assessments.read(q, ident, 'alice')['rows']
        self.assertEqual(rows['actual'], [0, 1])
        mae = sum(abs(a - b) for a, b in zip(rows['actual'], rows['predicted'], strict=True)) / 2
        self.assertAlmostEqual(mae, result['evaluation']['metrics']['mae'])
        self.assertEqual(q.state('alice', job)['jobs'][0]['validation'], validation)
        with q.open() as db:
            self.assertIsNone(db.execute('SELECT input FROM previews WHERE id=?', (ident,)).fetchone()[0])
        config, _ = validate(request('text_gru', params={'length': 8}))
        data = ('text,y\n' + ''.join(f'文本{i}很长很长很长,{i % 2}\n' for i in range(10))).encode()
        x, _, train_ids, valid_ids, meta = prepare(config, data)
        self.assertEqual(meta['truncated'], 10)
        self.assertEqual(meta['unknown_characters'], 2)
        self.assertTrue(all(str(i) not in meta['vocabulary'] for i in valid_ids))
        self.assertEqual(x.shape, (10, 8))
        self.assertEqual(len(train_ids), 8)
        with self.assertRaisesRegex(ValueError, '未出现'):
            inputs('text,y\n未知,unknown'.encode(), CATALOG['text_gru'], meta, True)

    def test_preview_distribution_and_failures(self):
        from dataforge.training.data import prepare
        from dataforge.training.run import train

        q = Queue(self.enterContext(tempfile.TemporaryDirectory()))
        q.heartbeat('test', dict(gpu=None, previews=True))

        def preview(algorithm, content):
            ident = q.preview(request(algorithm, **upload(content)), 'alice')['id']
            with q.open(True) as db:
                db.execute("UPDATE previews SET status='running' WHERE id=?", (ident,))
            checks.inspect(q, ident)
            with q.open() as db:
                self.assertIsNone(db.execute('SELECT input FROM previews WHERE id=?', (ident,)).fetchone()[0])
            return checks.get(q, ident, 'alice')

        result = preview('random_forest', CSV)['profile']
        self.assertEqual(result['counts'], [20, 20])
        self.assertEqual(result['validation_counts'], [4, 4])
        for alg in ('mlp', 'logistic', 'random_forest'):
            config, data = validate(request(alg, **upload(CSV)))
            meta = prepare(config, data)[-1]
            self.assertEqual(result['data_sha256'], meta['data_sha256'])
            self.assertEqual(result['split_sha256'], meta['split_sha256'])
        bad_zip = io.BytesIO()
        with zipfile.ZipFile(bad_zip, 'w') as z:
            z.writestr('class/private.jpg', b'private content')
        for alg, data in [
            ('cnn', bad_zip.getvalue()),
            ('logistic', b'a,b\nprivate'),
            ('svc', b'value,label\nprivate,a'),
            ('logistic', b'a,b\n1,x\n2,y'),
            ('ridge', b'a,b\n0,private'),
            ('gru', CSV),
            ('pca', b'a,b\n1,2\n' * 5),
        ]:
            with self.subTest(alg=alg):
                response = preview(alg, data)
                self.assertEqual(response['status'], 'failed')
                self.assertNotIn('private', response['error'])
        with patch('torch.cuda.is_available', side_effect=AssertionError('premature CUDA access')):
            with self.assertRaises(ValueError):
                train(request('cnn', device='cuda'), bad_zip.getvalue(), lambda _: None)
