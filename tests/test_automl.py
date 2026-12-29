"""Deterministic tabular search, held-out evaluation and queue integration."""

import base64
import importlib.util
import json
import math
import tempfile
import unittest
from copy import deepcopy
from unittest.mock import patch

from dataforge.training import automl, checks, recipes
from dataforge.training.catalog import CATALOG, public_catalog
from dataforge.training.queue import Queue, training_plan, validate

READY = all(
    importlib.util.find_spec(dep)
    for dep in ('torch', 'numpy', 'skops', 'sklearn', 'PIL', 'xgboost', 'catboost', 'lightgbm')
)
WORKER = dict(
    automl_version=automl.VERSION,
    previews=True,
    algorithms=list(CATALOG),
    custom_split=True,
    cross_validation=True,
    mixed_tables=True,
    workbench=True,
)


def request(task='classification', **options):
    return dict(name='search', source='sample', automl=dict(task=task, **options))


def plan(body):
    configs, data = training_plan(body)
    assert len(configs) == 1
    return configs[0], data


def table(body, data):
    return dict(body, source='upload', data=base64.b64encode(data).decode())


class SearchPlan(unittest.TestCase):
    def test_worker_rechecks_queued_search_version(self):
        config, _ = plan(request('classification'))
        config['automl']['version'] -= 1
        with self.assertRaisesRegex(ValueError, '版本已更新'):
            automl.candidates(config)

    def test_complete_public_catalog_and_bounded_valid_combinations(self):
        public = public_catalog()['automl']
        self.assertEqual((public['version'], public['max_trials']), (automl.VERSION, 32))
        self.assertEqual(set(public['minimize']), {'mae', 'rmse'})
        for task, methods in public['methods'].items():
            self.assertEqual(len(methods), 28)
            self.assertEqual(
                set(methods), {k for k, s in CATALOG.items() if s['sample'] == s['task'] == task}
            )
            self.assertEqual(len(set(methods)), len(methods))
            for algorithm in methods:
                spec = CATALOG[algorithm]
                self.assertEqual((spec['task'], spec['sample']), (task, task))
                self.assertIn(algorithm, public['spaces'])
                with self.subTest(algorithm=algorithm):
                    config, _ = plan(request(task, algorithms=[algorithm], budget=24))
                    options = automl.candidates(config)
                    total = math.prod(len(v) for v in public['spaces'][algorithm].values())
                    self.assertEqual(len(options), min(24, total))
                    self.assertEqual(
                        len({json.dumps(item, sort_keys=True) for item in options}), len(options)
                    )
                    for item in options:
                        cfg, data = validate(dict(name='trial', source='sample', **item))
                        self.assertIsNone(data)
                        self.assertEqual(cfg['algorithm'], algorithm)
        self.assertEqual(set(public['spaces']), {a for ids in public['methods'].values() for a in ids})

    def test_restricted_ranges_and_fixed_baselines(self):
        cfg, _ = plan(
            request(
                algorithms=['gaussian_nb', 'ridge_classifier'],
                ranges={'ridge_classifier': {'alpha': [10, 0.1]}},
            )
        )
        items = automl.candidates(cfg)
        self.assertEqual(
            [s['algorithm'] for s in items], ['gaussian_nb', 'ridge_classifier', 'ridge_classifier']
        )
        self.assertEqual([s['params']['alpha'] for s in items[1:]], [0.1, 10.0])
        fixed, _ = plan(
            request('regression', algorithms=['linear_regression', 'bayesian_ridge'], strategy='random')
        )
        self.assertEqual(len(automl.candidates(fixed)), 2)
        for ranges in [
            None,
            [],
            {'bad': {}},
            {'mlp': {'lr': [0.01]}},
            {'ridge_classifier': []},
            {'ridge_classifier': {'q': []}},
        ] + [
            {'ridge_classifier': {'alpha': values}}
            for values in (False, [], [1, 1], [True], [{}], [0.6], '1', [10, '1'])
        ]:
            with self.subTest(ranges=ranges), self.assertRaises(ValueError):
                plan(request(algorithms=['ridge_classifier'], ranges=ranges))

    def test_round_robin_reproducibility_and_finite_space(self):
        ids = ['ridge_classifier', 'knn', 'random_forest']
        config, _ = plan(request(algorithms=ids, budget=9))
        grid = automl.candidates(config)
        self.assertEqual([s['algorithm'] for s in grid], ids * 3)
        self.assertEqual(config['split'], dict(method='random', percent=20, folds=3, seed=42))
        self.assertEqual(config['automl']['metric'], 'macro_f1')
        random = deepcopy(config)
        random['automl']['strategy'] = 'random'
        shuffled = automl.candidates(random)
        self.assertEqual(automl.candidates(random), shuffled)
        self.assertEqual([s['algorithm'] for s in shuffled], ids * 3)
        self.assertNotEqual(grid, shuffled)
        random['split']['seed'] = 100
        self.assertNotEqual(automl.candidates(random), shuffled)
        limited, _ = plan(request('regression', algorithms=['ridge'], budget=24))
        self.assertEqual(len(automl.candidates(limited)), 6)
        self.assertEqual(limited['automl']['metric'], 'rmse')
        devices, _ = plan(
            request(algorithms=['ridge_classifier', 'mlp'], neural_device='cuda', budget=2, epochs=2)
        )
        cpu, gpu = automl.candidates(devices)
        self.assertEqual((cpu['device'], gpu['device'], gpu['epochs']), ('cpu', 'cuda', 2))

    def test_reject_malformed_or_cross_task_search(self):
        for invalid in [None, [], {}, 'auto', {'task': []}, {'task': 'regression', 'metric': 'accuracy'}]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                plan(dict(request(), automl=invalid))
        for bad in [
            dict(algorithms=x)
            for x in [
                None,
                [],
                ['ridge'],
                ['random_forest'] * 2,
                ['mlp', 'cnn'],
                ['tfidf_svm'],
                ['gru'],
                [{}],
                'knn',
            ]
        ] + [
            dict(strategy='other'),
            dict(budget=True),
            dict(budget=1),
            dict(budget=2),
            dict(budget=33),
            dict(seconds=29),
            dict(seconds=1201),
            dict(seconds=False),
            dict(epochs=31),
            dict(epochs=0),
            dict(neural_device='cuda'),
            dict(neural_device=[]),
            dict(metric='mae'),
            dict(metric=[]),
            dict(version=True),
            dict(version=0),
            dict(search_space={'abc': [4]}),
            dict(custom_code='x'),
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan(request(**bad))
        for bad in [
            dict(split=[]),
            dict(split=dict(folds=2)),
            dict(split=dict(folds=0)),
            dict(split=dict(method='tail')),
            dict(split=dict(seed=True)),
            dict(algorithm='cnn'),
            dict(alternatives=['cnn']),
            dict(device='cuda'),
            dict(workbench={}),
            dict(preprocessing='mixed'),
            dict(source='dataset'),
            dict(source='upload'),
            dict(params={}),
            dict(best_trial=1),
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan(dict(request(), **bad))

    def test_version_receipts_privacy_cancel_and_late_writes(self):
        q = Queue(self.enterContext(tempfile.TemporaryDirectory()))
        body = dict(request(), submission_id='a' * 32)
        for w in [
            dict(WORKER, automl_version=0),
            dict(WORKER, algorithms=['ridge_classifier']),
            dict(WORKER, cross_validation=False),
        ]:
            q.heartbeat('test', w)
            for op in [q.submit, q.preview]:
                with self.subTest(worker=list(w)), self.assertRaises(ValueError):
                    op(request(), 'owner')
        q.heartbeat('test', WORKER)
        with self.assertRaisesRegex(ValueError, 'CUDA'):
            q.submit(request(algorithms=['mlp'], neural_device='cuda'))
        first = q.submit(body, 'owner')
        self.assertEqual(q.submit(body, 'owner'), first)
        with self.assertRaisesRegex(ValueError, '参数或数据'):
            q.submit(dict(body, automl=dict(task='classification', budget=12)), 'owner')
        self.assertEqual(q.submission('a' * 32, 'stranger'), {})
        key = first['id']
        self.assertEqual(q.claim('test'), key)
        cfg, _ = q.inputs(key)
        board = dict(winner=None, trials=[dict(id=1, settings=automl.candidates(cfg)[0], status='done')])
        q.search_results(key, board)
        self.assertEqual(q.state('stranger', key)['jobs'], [])
        self.assertIsNone(q.state('owner')['jobs'][0]['validation'])
        self.assertEqual(q.state('owner', key)['jobs'][0]['validation']['automl'], board)
        q.change(key, 'cancel', 'owner')
        q.search_results(key, dict(board, winner=1))
        q.finish(key, 'too late', b'weights', {'automl': dict(board, winner=1)})
        job = q.state('owner', key)['jobs'][0]
        self.assertEqual(job['status'], 'cancelled')
        self.assertIsNone(job['validation']['automl']['winner'])
        self.assertNotIn('best_trial', job['config'])
        with self.assertRaises(ValueError):
            q.artifact(key, 'owner')


@unittest.skipUnless(READY, 'trainer deps')
class SearchRuns(unittest.TestCase):
    def test_directions_tie_break_and_unranked_failures(self):
        from dataforge.training.search import rank

        rows = [
            dict(id=i, status='done', mean=mean, std=std)
            for i, mean, std in [(4, 0.9, 0.1), (3, 0.8, 0.04), (1, 0.9, 0.2), (2, 0.9, 0.1)]
        ]
        rows.append(dict(id=5, status='failed'))
        self.assertEqual(rank(rows, False), 2)
        self.assertEqual([r.get('rank') for r in rows], [2, 4, 3, 1, None])
        self.assertEqual(rank(rows, True), 3)
        self.assertEqual([r.get('rank') for r in rows], [3, 1, 4, 2, None])
        self.assertIsNone(rank(rows[-1:], False))

    def test_preview_no_fit_and_skip_invalid_knn_only(self):
        from dataforge.training.run import train
        from dataforge.training.search import preview

        data = ('x,y\n' + ''.join(f'{i},{i % 2}\n' for i in range(10))).encode()
        cfg, _ = plan(table(request(algorithms=['knn', 'ridge_classifier'], budget=4), data))
        with (
            patch('dataforge.training.classic.fit_classic', side_effect=AssertionError),
            patch('dataforge.training.run.fit_torch', side_effect=AssertionError),
        ):
            result = preview(cfg, data)
        self.assertEqual(result['profile']['train'], 8)
        self.assertEqual([row['settings'] for row in result['planned']], automl.candidates(cfg))
        self.assertIn('近邻', result['planned'][0]['error'])
        self.assertNotIn('error', result['planned'][1])
        _, report = train(cfg, data, lambda _: None)
        trials = report['automl']['trials']
        self.assertEqual([t['status'] for t in trials], ['failed', 'done', 'done', 'done'])
        self.assertNotIn('rank', trials[0])
        self.assertIn('近邻', trials[0]['error'])
        self.assertNotEqual(report['automl']['winner'], 1)

    def test_fold_eligible_but_too_large_for_refit(self):
        from dataforge.training.run import train
        from dataforge.training.search import preview

        data = recipes.csv_bytes(['x', 'label'], [[i, i % 2] for i in range(850)])
        cfg, _ = plan(table(request(algorithms=['gaussian_process', 'ridge_classifier'], budget=2), data))
        self.assertIn('800', preview(cfg, data)['planned'][0]['error'])
        _, result = train(cfg, data, lambda _: None)
        self.assertEqual(result['automl']['winner'], 2)
        self.assertIn('800', result['automl']['trials'][0]['error'])

    def test_search_failure_isolation_and_unavailable_metric(self):
        from dataforge.training import classic
        from dataforge.training.run import train

        real = classic.fit_classic

        def broken(config, *args, **kwargs):
            if config['algorithm'] == 'ridge_classifier':
                raise RuntimeError('private user data or path')
            return real(config, *args, **kwargs)

        cfg, _ = plan(request(algorithms=['ridge_classifier', 'linear_svc'], budget=2))
        with patch.object(classic, 'fit_classic', broken):
            _, report = train(cfg, None, lambda _: None)
        b = report['automl']
        self.assertNotIn('private', json.dumps(b))
        self.assertEqual(b['trials'][0]['status'], 'failed')
        self.assertEqual((b['winner'], b['leader']), (2, 2))
        cfg, data = plan(
            table(
                request('regression', metric='r2', algorithms=['ridge'], budget=2),
                ('x,y\n' + ''.join(f'{i},7\n' for i in range(50))).encode(),
            )
        )
        boards = []
        with self.assertRaisesRegex(ValueError, '没有可用'):
            train(cfg, data, lambda _: None, leaderboard=lambda board: boards.append(deepcopy(board)))
        self.assertEqual(len(boards), 2)
        self.assertEqual(boards[-1]['winner'], None)
        self.assertTrue(
            all(row['status'] == 'failed' and '优化指标' in row['error'] for row in boards[-1]['trials'])
        )

    def test_budget_exhaustion_finishes_current_then_refits(self):
        from dataforge.training import search
        from dataforge.training.run import train

        cfg, _ = plan(request(algorithms=['ridge_classifier', 'decision_tree'], seconds=30))
        times = []

        class Clock:
            now = 0

            @classmethod
            def monotonic(cls):
                return cls.now

        def report(board):
            times.append(len(board['trials']))
            Clock.now += 31

        with patch.object(search, 'time', Clock):
            raw, result = train(cfg, None, lambda _: None, leaderboard=report)
        self.assertTrue(raw)
        b = result['automl']
        self.assertEqual((b['winner'], b['stop'], b['planned']), (1, 'time', 8))
        self.assertEqual(times, [1, 1])
        self.assertEqual(len(b['trials']), 1)

    def test_only_inner_folds_decide_and_preprocessing_refits(self):
        import numpy as np

        from dataforge.training import encoding
        from dataforge.training.data import raw_split
        from dataforge.training.inference import restore
        from dataforge.training.run import train

        methods = ['ridge', 'tree_reg', 'elastic_net']
        base = dict(
            request('regression', algorithms=methods, budget=6, metric='mae'), split=dict(seed=911, folds=5)
        )
        source = ['unused', 'x', 'z', 'target']
        rows = [
            [str(i + 1), str(i % 7) if i % 8 else '', str(i * 0.3), str(i * 2 + i % 6)] for i in range(90)
        ]
        p = recipes.recipe(
            dict(
                task='regression',
                target='target',
                features=['x', 'z'],
                select_k=1,
                outliers='iqr',
                impute='mean',
            )
        )

        def as_config(observations):
            header, kept, _ = recipes.project(source, observations, p)
            cfg, data = plan(table(base, recipes.csv_bytes(header, kept)))
            cfg['workbench'] = dict(plan=p, source_columns=source)
            return cfg, data

        c, d = as_config(rows)
        _, _, training, holdout, _ = raw_split('ridge', d, c['split'], mixed=True)
        modified = deepcopy(rows)
        for i in holdout:
            modified[i][1:] = ['5000', '9000', '-50000']

        def search(inputs):
            config, data = inputs
            encoders = []
            real = encoding.fit

            def track(array, indices, *args):
                encoders.append(set(array[indices, 1]))
                return real(array, indices, *args)

            with patch.object(encoding, 'fit', track):
                raw, result = train(config, data, lambda _: None)
            self.assertEqual(len(encoders), 6)
            self.assertEqual(encoders[-1], {rows[i][2] for i in training})
            self.assertTrue(all(features < encoders[-1] for features in encoders[:-1]))
            for z in encoders[-1]:
                self.assertEqual(sum(z in fold for fold in encoders[:-1]), 4)
            doc, _ = restore(raw)
            b = result['automl']
            self.assertEqual(b['winner'], doc['config']['best_trial'])
            record = b['trials'][b['winner'] - 1]
            self.assertEqual(record['summary'], result['cross_validation']['summary'])
            self.assertAlmostEqual(record['mean'], np.mean(record['fold_scores']))
            self.assertAlmostEqual(record['std'], np.std(record['fold_scores']))
            return b, doc

        a, first = search((c, d))
        b, other = search(as_config(modified))
        self.assertEqual(a['winner'], b['winner'])
        self.assertTrue(a['minimize'])
        self.assertEqual([r['fold_scores'] for r in a['trials']], [r['fold_scores'] for r in b['trials']])
        self.assertEqual(first['meta']['encoder'], other['meta']['encoder'])
        self.assertEqual(first['meta']['selected_indices'], other['meta']['selected_indices'])
        self.assertGreater(other['metrics'][-1]['mae'], first['metrics'][-1]['mae'] + 1000)

    def test_web_queue_preview_board_and_winner_checkpoint(self):
        from dataforge.training.inference import restore, run
        from dataforge.training.run import train

        q = Queue(self.enterContext(tempfile.TemporaryDirectory()))
        for task, methods in [
            ('classification', ['ridge_classifier', 'linear_svc']),
            ('regression', ['mlp_reg', 'wide_deep_reg']),
        ]:
            options = request(task, algorithms=methods, budget=2, epochs=2)
            q.heartbeat('test', WORKER)
            key = q.preview(options, 'member')['id']
            with q.open(True) as db:
                db.execute("UPDATE previews SET status='running' WHERE id=?", (key,))
            checks.inspect(q, key)
            preview = checks.get(q, key, 'member')
            self.assertEqual(preview['status'], 'done', preview)
            self.assertEqual(len(preview['planned']), 2)
            q.heartbeat('test', WORKER)
            job = q.submit(options, 'member')['id']
            self.assertEqual(q.claim('test'), job)
            cfg, data = q.inputs(job)

            def progress(board):
                q.search_results(job, board)
                self.assertFalse(q.state('member')['jobs'][0]['validation'])

            raw, report = train(
                cfg, data, lambda items: q.progress(job, items), lambda m: q.stage(job, m), progress
            )
            q.finish(job, 'done', raw, report)
            record = q.state('member', job)['jobs'][0]
            self.assertEqual(record['status'], 'done')
            board = report['automl']
            self.assertEqual(
                [row['settings'] for row in board['trials']], [p['settings'] for p in preview['planned']]
            )
            self.assertEqual(board['stop'], 'completed')
            self.assertEqual(record['config']['best_trial'], board['winner'])
            doc, _ = restore(raw)
            self.assertEqual(doc['config'], record['config'])
            self.assertEqual(doc['metrics'], record['metrics'])
            self.assertEqual(doc['validation']['automl'], board)
            self.assertIn(record['config']['algorithm'], methods)
            if task == 'regression':
                self.assertEqual(len(doc['metrics']), 2)
                self.assertEqual(set(doc['metrics'][0]), {'loss', 'epoch'})
                self.assertIn('rmse', doc['metrics'][1])
            else:
                self.assertEqual(len(doc['metrics']), 1)
            inputs = recipes.csv_bytes(doc['meta']['columns'], [['1', '2', '3', '4']])
            self.assertEqual(len(run(raw, inputs, evaluate=False)), 1)

    def test_every_supported_method_on_multiclass_or_numeric_target(self):
        from dataforge.training.run import train

        for task, methods in automl.METHODS.items():
            with self.subTest(task=task):
                target = ['甲', '乙', '丙'] if task == 'classification' else None
                rows = [
                    [i % 7, i % 13, i % 5, target[i % 3] if target else i * 0.5 + i % 7] for i in range(90)
                ]
                data = recipes.csv_bytes(['x', 'y', 'z', 'target'], rows)
                metric = 'macro_auc' if target else 'rmse'
                options = request(
                    task, algorithms=list(methods), metric=metric, budget=len(methods), epochs=1
                )
                config, _ = plan(table(options, data))
                _, result = train(config, data, lambda _: None)
                b = result['automl']
                self.assertEqual(len(b['trials']), len(methods))
                failed = [
                    (r['settings']['algorithm'], r.get('error')) for r in b['trials'] if r['status'] != 'done'
                ]
                self.assertEqual(failed, [])
                self.assertEqual(sorted(r['rank'] for r in b['trials']), list(range(1, len(methods) + 1)))
                self.assertEqual(b['trials'][b['winner'] - 1]['rank'], 1)
                if target:
                    self.assertEqual(len(result['classes']), 3)
                    self.assertTrue(all(0 <= r['summary']['macro_ap']['mean'] <= 1 for r in b['trials']))
