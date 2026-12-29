"""Exercise declarative transformations in the web environment and fitted recipes in the trainer."""

import base64
import hashlib
import importlib.util
import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

from dataforge.training import automl, checks, recipes
from dataforge.training.catalog import CATALOG
from dataforge.training.queue import Queue

READY = all(importlib.util.find_spec(dep) for dep in ('numpy', 'PIL', 'torch', 'sklearn', 'skops'))
CSV = (
    'id,city,label,x,z,date\n'
    + ''.join(
        f'{i},city{i % 3},{"yes" if i % 4 else "no"},{i % 11 if i % 8 else ""},{i + 1},2025-03-0{i % 8 + 1}\n'
        for i in range(80)
    )
).encode()
BASE = dict(task='classification', features=['city', 'x', 'z'], target='label')
PLAN = dict(
    **BASE,
    derived=[
        dict(name='ratio', op='divide', left='x', right='z'),
        dict(name='day', op='weekday', left='date'),
    ],
    indicators=True,
    impute='mean',
    balance='random',
    select_k=5,
    outliers='iqr',
)
SOURCE = dict(source='upload', format='csv', data=base64.b64encode(CSV).decode())
WORKER = dict(
    previews=True,
    algorithms=list(CATALOG),
    mixed_tables=True,
    workbench=True,
    batches=True,
    custom_split=True,
    cross_validation=True,
    evaluation=True,
    automl_version=automl.VERSION,
)


def upload(data):
    return dict(source='upload', format='csv', data=base64.b64encode(data).decode())


def run_check(q, key, owner='member'):
    with q.open(True) as db:
        db.execute("UPDATE previews SET status='running' WHERE id=?", (key,))
    checks.inspect(q, key)
    return checks.get(q, key, owner)


class Recipes(unittest.TestCase):
    def test_headers_limits_and_safe_download(self):
        header, rows = recipes.read_csv(b'\xef\xbb\xbf x ,y,z\n 01 ,"a,b",\n\n')
        self.assertEqual((header, rows), (['x', 'y', 'z'], [['01', 'a,b', '']]))
        self.assertEqual(recipes.read_csv(recipes.csv_bytes(header, rows)), (header, rows))
        for value in (
            b'',
            b'x\n',
            b'x, x\n1,1',
            b'x,y\n1',
            b'a,b\n1,"',
            b'x\n\xff',
            b'x\n\x00',
            b'x\n' + b'y' * 513,
            b'x\n' + b'1\n' * 20001,
        ):
            with self.subTest(size=len(value)), self.assertRaises(ValueError):
                recipes.read_csv(value)
        for unsafe in ['=x', '+abc', '-a', '@foo', '＝1+2']:
            self.assertFalse(recipes.safe_csv([unsafe], []))
            self.assertFalse(recipes.safe_csv(['x'], [[unsafe]]))
        self.assertTrue(recipes.safe_csv(['x'], [['-2.0'], ['+1.2e-3'], ['-0.001']]))
        self.assertEqual(
            recipes.source_rows_hash(rows * 2), recipes.source_rows_hash(list(reversed(rows * 2)))
        )
        self.assertNotEqual(recipes.source_rows_hash(rows * 2), recipes.source_rows_hash(rows))

    @unittest.skipUnless(importlib.util.find_spec('openpyxl'), 'Web Excel reader')
    def test_excel_first_sheet_dates_zero_padding_and_formula(self):
        from datetime import date

        from openpyxl import Workbook

        book = Workbook()
        sheet = book.active
        sheet.append(['id', 'day', 'amount'])
        sheet.append([1, date(2025, 3, 1), None])
        sheet['A2'].number_format = '0000'
        book.create_sheet('ignored').append(['private'])

        def read():
            data = io.BytesIO()
            book.save(data)
            return recipes.spreadsheet_csv(base64.b64encode(data.getvalue()).decode())

        header, rows = recipes.read_csv(read())
        self.assertEqual(header, ['id', 'day', 'amount'])
        self.assertEqual(rows, [['0001', '2025-03-01', '']])
        sheet['C2'] = '=A2+1'
        with self.assertRaisesRegex(ValueError, '公式'):
            read()
        sheet['C2'] = 0
        sheet['AO2'] = 'outside'
        with self.assertRaisesRegex(ValueError, '40 列'):
            read()
        with self.assertRaises(ValueError):
            recipes.spreadsheet_csv('AA==')

    def test_only_supported_recipes(self):
        square = dict(name='xx', op='square', left='x')
        for changes in [
            dict(task=[]),
            dict(task='binary'),
            dict(path='file'),
            dict(target=None),
            dict(target=' x '),
            dict(features=[]),
            dict(features=[' x', 'x']),
            dict(features=['x', 'label']),
            dict(features='x'),
            dict(features=['\n']),
            dict(categorical=['bad']),
            dict(derived=[dict(square, op='eval')]),
            dict(derived=[dict(square, left='label')]),
            dict(derived=[dict(square, name='x')]),
            dict(derived=[dict(square, name='label')]),
            dict(derived=[square, square]),
            dict(derived=[dict(square, source='abc')]),
            dict(categorical=['x'], derived=[square]),
            dict(derived=[dict(square, op='add')]),
            dict(derived=[square] * 13),
            dict(impute='fit_all'),
            dict(outliers=True),
            dict(select_k=True),
            dict(select_k=129),
            dict(indicators='false'),
            dict(drop_missing=1),
            dict(task='regression', balance='random'),
            dict(task='unsupervised'),
            dict(task='unsupervised', target=None, select_k=1),
            dict(indicators=True, balance='smote'),
            dict(balance='smote', categorical=['city']),
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                recipes.recipe({**BASE, **changes})
        saved = recipes.recipe(PLAN)
        self.assertEqual(saved, recipes.recipe(saved))
        self.assertEqual(
            recipes.version_hash(saved, 'a'), recipes.version_hash(dict(reversed(list(saved.items()))), 'a')
        )
        self.assertNotEqual(
            recipes.version_hash(saved, 'a'), recipes.version_hash({**saved, 'impute': 'zero'}, 'a')
        )

    def test_cleaning_order_preserves_rows_for_external_data(self):
        h = ['target', 'unused', 'x', 'z']
        rows = [
            ['yes', '1', '3', '1'],
            ['yes', '2', '3', '1'],
            ['no', '3', '2', '0'],
            ['', '4', 'bad', '1'],
            ['no', '5', '2', '2'],
        ]
        p = recipes.recipe(
            dict(
                task='classification',
                features=['x'],
                target='target',
                deduplicate=True,
                drop_target=True,
                drop_missing=True,
                derived=[dict(name='r', op='divide', left='x', right='z')],
            )
        )
        header, projected, removed = recipes.project(h, rows, p)
        self.assertEqual(header, ['x', 'r', 'target'])
        self.assertEqual(projected, [['3', '3', 'yes'], ['2', '1', 'no']])
        self.assertEqual(removed, dict(duplicates=1, missing_features=1, missing_target=1))
        with self.assertRaisesRegex(ValueError, '目标为空'):
            recipes.project(h, rows, p, external=True)
        self.assertEqual(
            recipes.project(h, rows[:3], p, external=True)[1],
            [['3', '3', 'yes'], ['3', '3', 'yes'], ['2', '', 'no']],
        )
        self.assertEqual(
            recipes.project(h[1:], [r[1:] for r in rows[:3]], p, prediction=True, external=True)[0],
            ['x', 'r'],
        )
        with self.assertRaisesRegex(ValueError, '不能与原表'):
            recipes.project(h + ['r'], rows, p)
        with self.assertRaisesRegex(ValueError, '缺少'):
            recipes.project(h[:-1], rows, p)
        with self.assertRaisesRegex(ValueError, '无法生成'):
            recipes.project(h, [['yes', '1', 'bad', '2']], p)
        with self.assertRaisesRegex(ValueError, '剩余'):
            recipes.project(h, [rows[2]], p)

    def test_group_role_and_anonymous_codes(self):
        plan = recipes.recipe(dict(BASE, group='id', deduplicate=True))
        header = ['id', 'city', 'x', 'z', 'label']
        data = [['secret', 'a', '1', '5', 'Y'], ['secret', 'a', '1', '5', 'Y'], ['other', 'a', '1', '5', 'Y']]
        fields, rows, removed = recipes.project(header, data, plan)
        self.assertEqual(fields, header)
        self.assertEqual(rows, [['G00001', 'a', '1', '5', 'Y'], ['G00002', 'a', '1', '5', 'Y']])
        self.assertEqual(removed['duplicates'], 1)
        self.assertEqual(recipes.project(header, data, plan, external=True)[0], header[1:])
        with self.assertRaisesRegex(ValueError, '分组列为空'):
            recipes.project(header, [['', 'a', '1', '5', 'Y']], plan)
        for options in [
            dict(group=[]),
            dict(group='label'),
            dict(group='city'),
            dict(group='id', task='unsupervised', target=None),
            dict(group='id', derived=[dict(op='square', left='id', name='new')]),
        ]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                recipes.recipe(dict(BASE, **options))

    def test_row_filters_and_missing_markers(self):
        header = ['city', 'visits', 'x', 'label']
        data = [
            ['north', '2', 'NA', 'yes'],
            ['north', '1', '3', 'no'],
            ['south', '3', '4', 'no'],
            ['north', '?', '1', 'no'],
            ['north', '4', '2', 'NA'],
        ]
        rules = [dict(column='visits', op='ge', value='2'), dict(column='city', op='contains', value='nor')]
        plan = recipes.recipe(
            dict(BASE, features=['x'], filters=rules, missing_tokens=['NA', '?'], drop_target=True)
        )
        columns, values, removed = recipes.project(header, data, plan)
        self.assertEqual(columns, ['x', 'label'])
        self.assertEqual(values, [['', 'yes']])
        self.assertEqual((removed['filtered'], removed['missing_target']), (3, 1))
        test = recipes.project(header, data[:-1], plan, external=True)[1]
        self.assertEqual(test, [['', 'yes'], ['3', 'no'], ['4', 'no'], ['1', 'no']])
        self.assertEqual(
            recipes.project(header[:-1], [r[:-1] for r in data], plan, prediction=True)[1],
            [[''], ['3'], ['4'], ['1'], ['2']],
        )
        with self.assertRaisesRegex(ValueError, '数值筛选'):
            recipes.project(header, [['north', 'word', '3', 'yes']], plan)
        for invalid in [
            dict(missing_tokens=['?'] * 13),
            dict(missing_tokens=['a,b']),
            dict(missing_tokens=[{}]),
            dict(missing_tokens='NA'),
            dict(scaling='arbitrary'),
            dict(filters=True),
            dict(filters=rules * 4),
        ] + [
            dict(filters=[dict(rules[0], **bad)])
            for bad in [
                dict(column='label'),
                dict(op=[]),
                dict(value='Inf'),
                dict(op='code'),
                dict(sql='abc'),
            ]
        ]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                recipes.recipe(dict(BASE, **invalid))

    def test_comparability_of_unsupervised_recipes(self):
        from dataforge.training.comparison import compare

        for algorithm in ['kmeans', 'pca']:
            a = dict(
                id='1',
                started=0,
                finished=1,
                config=dict(
                    name='a', algorithm=algorithm, workbench={'version': 'a'}, params=dict(n_components=2)
                ),
                metrics=[{}],
                validation=dict(data_sha256='same', split_sha256='split', train=20, validation=10),
            )
            b = dict(a, id='2', config=dict(a['config'], workbench={'version': 'b'}))
            report = compare(a, b)
            self.assertIn('特征处理方案', report['reason'])
            self.assertEqual(report['delta'], {})

    def test_safe_numeric_and_calendar_derivations(self):
        for key, expected in [('add', '9'), ('divide', '2'), ('multiply', '18'), ('subtract', '3')]:
            self.assertEqual(recipes.calculate(key, ['6', '3']), expected)
        self.assertEqual(recipes.calculate('square', ['-4']), '16')
        self.assertEqual(recipes.calculate('log1p', ['-1']), '')
        self.assertEqual(recipes.calculate('month', ['']), '')
        self.assertEqual(
            [recipes.calculate(key, ['2024-02-29']) for key in ('year', 'month', 'weekday')],
            ['2024', '2', '4'],
        )
        for bad in ['nan', '-inf', '1e9', 'not numeric']:
            with self.assertRaises(ValueError):
                recipes.calculate('square', [bad])
        for invalid in ['2025-02-29', '20240229', '2024-W09-4']:
            with self.assertRaises(ValueError):
                recipes.calculate('month', [invalid])


class WorkbenchQueue(unittest.TestCase):
    def setUp(self):
        self.q = Queue(self.enterContext(tempfile.TemporaryDirectory()))
        self.q.heartbeat('one', WORKER)

    def test_api_gate_and_source_contract(self):
        q = self.q
        for cfg in [
            {},
            dict(source='sample', sample='text'),
            dict(source='dataset', dataset_id='unknown'),
            dict(SOURCE, path='other'),
            dict(SOURCE, sha256='f' * 64),
            dict(SOURCE, plan=BASE),
            dict(SOURCE, plan=BASE, sha256='invalid'),
            dict(SOURCE, format='zip'),
            dict(SOURCE, data=42),
            dict(SOURCE, format='csv', sample='classification'),
        ]:
            with self.subTest(fields=list(cfg)), self.assertRaises(ValueError):
                q.workbench(cfg, 'member')
        q.heartbeat('one', dict(WORKER, workbench=False))
        with self.assertRaisesRegex(ValueError, '工作台'):
            q.workbench(SOURCE)
        q.heartbeat('one', WORKER)
        key = q.workbench(SOURCE, 'member')['id']
        self.assertEqual(checks.get(q, key, 'member'), {'status': 'queued'})
        with self.assertRaises(ValueError):
            checks.get(q, key, '')
        with self.assertRaises(ValueError):
            q.workbench(SOURCE, 'member')
        with self.assertRaises(ValueError):
            q.save_prepared(dict(check_id=key, name='old', version='x'), 'member')

    def stage(self, name='clean', export=True, owner='member'):
        digest = hashlib.sha256(CSV).hexdigest()
        req = dict(SOURCE, plan=PLAN, sha256=digest)
        key = self.q.workbench(req, owner)['id']
        p = recipes.recipe(PLAN)
        h, rows = recipes.read_csv(CSV)
        new, clean, removed = recipes.project(h, rows, p)
        blob = recipes.csv_bytes(new, clean)
        version = recipes.version_hash(p, digest)
        lineage = dict(
            sha256=hashlib.sha256(blob).hexdigest(),
            source_id=None,
            source_sha256=digest,
            version=version,
            csv_export=export,
            source_columns=h,
            plan=p,
            removed=removed,
        )
        with self.q.open(True) as db:
            db.execute("UPDATE previews SET status='running' WHERE id=?", (key,))
        checks.finish(self.q, key, dict(lineage=lineage), blob)
        return dict(check_id=key, version=version, name=name)

    def test_atomic_save_retries_permissions_and_attachment(self):
        q = self.q
        req = self.stage()
        for args, owner in [
            (req, ''),
            (req, 'stranger'),
            (dict(req, version='new'), 'member'),
            (dict(req, input=CSV), 'member'),
        ]:
            with self.assertRaises(ValueError):
                q.save_prepared(args, owner)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: q.save_prepared(req, 'member')['id'], range(4)))
        self.assertEqual(len(set(results)), 1)
        key = results[0]
        with q.open() as db:
            self.assertIsNone(
                db.execute('SELECT input FROM previews WHERE id=?', (req['check_id'],)).fetchone()[0]
            )
        self.assertEqual(len(q.state('member')['datasets']), 1)
        self.assertEqual(q.state('stranger')['datasets'], [])
        self.assertNotIn('data', q.state()['datasets'][0])
        self.assertEqual(q.prepared_csv(key), q.prepared_csv(key, 'member'))
        self.assertTrue(q.prepared_csv(key).startswith(b'\xef\xbb\xbfcity,x,z,ratio,day,label'))
        with self.assertRaises(ValueError):
            q.prepared_csv(key, 'stranger')
        with self.assertRaises(ValueError):
            q.save_prepared(dict(req, name='changed'), 'member')
        with self.assertRaisesRegex(ValueError, '同名'):
            q.save_prepared(self.stage(), 'member')
        q.schedule(dict(action='limits', limits=dict(active=1, jobs=2, datasets=1)))
        with self.assertRaisesRegex(ValueError, '上限'):
            q.save_prepared(self.stage('over'), 'member')
        q.change(key, 'remove-dataset', 'member')
        with self.assertRaises(ValueError):
            q.save_prepared(req, 'member')
        with q.open() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM dataset_plans').fetchone()[0], 0)

    def test_ttl_corrupt_result_and_blocked_download(self):
        q = self.q
        for column in ['created', 'input']:
            req = self.stage()
            with q.open(True) as db:
                db.execute(
                    'UPDATE previews SET ' + column + '=? WHERE id=?',
                    (0 if column == 'created' else b'wrong', req['check_id']),
                )
            with self.assertRaises(ValueError):
                q.save_prepared(req, 'member')
        key = q.save_prepared(self.stage(export=False), 'member')['id']
        with self.assertRaisesRegex(ValueError, '公式'):
            q.prepared_csv(key)
        self.assertEqual(len(q.state('member')['datasets']), 1)

    def test_version_propagates_to_manual_batch_and_automl(self):
        q = self.q
        key = q.save_prepared(self.stage(), 'member')['id']
        source = dict(source='dataset', dataset_id=key)
        body = dict(**source, name='ready', device='cpu', algorithm='ridge_classifier')
        for algorithm in ['ridge', 'kmeans', 'tfidf_svm', 'gru', 'cnn']:
            with self.subTest(algorithm=algorithm), self.assertRaises(ValueError):
                q.submit(dict(body, algorithm=algorithm), 'member')
        with self.assertRaises(ValueError):
            q.submit(body, 'stranger')
        with self.assertRaises(ValueError):
            q.submit(dict(**source, name='search', automl=dict(task='regression')), 'member')
        q.heartbeat('one', dict(WORKER, workbench=False))
        with self.assertRaisesRegex(ValueError, '工作台'):
            q.submit(body, 'member')
        q.heartbeat('one', WORKER)
        q.submit(dict(body, alternatives=['random_forest']), 'member')
        q.submit(dict(**source, name='search', automl=dict(task='classification')), 'member')
        jobs = q.state('member')['jobs']
        self.assertEqual(len(jobs), 3)
        for job in jobs:
            self.assertEqual(job['config']['preprocessing'], 'mixed')
            self.assertEqual(job['config']['workbench']['plan'], recipes.recipe(PLAN))
        q.change(key, 'remove-dataset', 'member')
        for job in jobs:
            with q.open() as db:
                blob = db.execute('SELECT input FROM jobs WHERE id=?', (job['id'],)).fetchone()[0]
            self.assertEqual(hashlib.sha256(blob).hexdigest(), job['config']['sha256'])


@unittest.skipUnless(READY, 'trainer deps')
class FittedWorkbench(unittest.TestCase):
    def setUp(self):
        self.q = Queue(self.enterContext(tempfile.TemporaryDirectory()))
        self.q.heartbeat('one', WORKER)

    def inspect(self, body):
        key = self.q.workbench(body, 'member')['id']
        result = run_check(self.q, key)
        self.assertEqual(result['status'], 'done', result.get('error'))
        return result, key

    def prepare(self, source=SOURCE, plan=PLAN):
        report, _ = self.inspect(source)
        result, token = self.inspect(dict(source, plan=plan, sha256=report['sha256']))
        return result, dict(check_id=token, version=result['lineage']['version'], name='clean')

    def test_profile_and_reject_changed_source_or_missing_dataset(self):
        from dataforge.training.workbench import describe_table

        t, token = self.inspect(dict(source='sample', sample='classification'))
        table = t['table']
        self.assertEqual((table['rows'], table['duplicates'], table['missing']), (303, 3, 19))
        self.assertTrue(table['columns'][0]['identifier'])
        self.assertEqual(table['columns'][6]['kind'], 'date')
        self.assertEqual(len(table['head']), 10)
        self.assertEqual(len(table['correlations']), 3)
        self.assertEqual(sum(table['columns'][5]['bins']), 284)
        tiny = describe_table(
            ['x', 'y', 'v'], [['1', '4', ''], ['', '1', ''], ['2', '3', ''], ['3', '2', '']]
        )
        self.assertAlmostEqual(tiny['correlations'][0]['r'], -1)
        self.assertEqual(tiny['columns'][2]['kind'], 'empty')
        labels = describe_table(['x'], [['-2'], ['NaN'], ['4'], ['']])['columns'][0]
        self.assertEqual((labels['kind'], labels['missing']), ('category', 1))
        q = self.q
        with q.open() as db:
            self.assertIsNone(db.execute('SELECT input FROM previews WHERE id=?', (token,)).fetchone()[0])
        bad = q.workbench(dict(SOURCE, sha256=t['sha256'], plan=BASE), 'member')['id']
        self.assertIn('源数据已变化', run_check(q, bad)['error'])
        d = q.save_dataset(dict(name='raw', kind='csv', data=SOURCE['data']), 'member')
        src = dict(source='dataset', dataset_id=d['id'])
        with self.assertRaises(ValueError):
            q.workbench(src, 'stranger')
        _, req = self.prepare(src)
        q.change(d['id'], 'remove-dataset', 'member')
        with self.assertRaisesRegex(ValueError, '已删除'):
            q.save_prepared(req, 'member')

    def test_grouped_holdout_and_inner_folds_for_each_task(self):
        import numpy as np

        from dataforge.training.catalog import CATALOG
        from dataforge.training.data import inner_splits, prepare_partition, source_split
        from dataforge.training.inference import inputs
        from dataforge.training.workbench import inspect_table

        for task, mixed in [('classification', False), ('classification', True), ('regression', False)]:
            with self.subTest(task=task, mixed=mixed):
                labels = task == 'classification'
                source = []
                for i in range(40):
                    for j in range(3):
                        y = ((i + j if mixed else i) % 3) if labels else i + j / 10
                        source.append([f'user-{i}', i * 2 + j, i % 7, y])
                blob = recipes.csv_bytes(['person', 'x', 'z', 'label'], source)
                plan = recipes.recipe(dict(task=task, target='label', group='person', features=['x', 'z']))
                result, data = inspect_table(dict(source='upload', plan=plan), blob)
                self.assertNotIn(b'user-', data)
                self.assertNotIn('user-', json.dumps(result))
                config = dict(
                    workbench=result['lineage'],
                    algorithm='ridge_classifier' if labels else 'ridge',
                    preprocessing='mixed',
                    split={'seed': 57, 'folds': 3},
                )
                outer = source_split(config, data)
                x, y, train, valid, meta = outer
                self.assertEqual(x.shape, (120, 2))

                external = recipes.csv_bytes(
                    ['person', 'x', 'z', 'label'],
                    [source[train[0]], source[valid[0]], ['user-0', 10000, 3, 0]],
                )
                summary = {}
                inputs(
                    external,
                    CATALOG[config['algorithm']],
                    prepare_partition(config, outer)[-1],
                    True,
                    summary,
                )
                check = summary['independence']
                self.assertEqual(check['train']['rows'], 1)
                self.assertEqual(check['validation']['rows'], 1)
                self.assertIn('分组', check['message'])
                self.assertNotIn('user-', json.dumps(summary))
                self.assertEqual((train, valid), source_split(config, data)[2:4])
                ids = np.arange(len(x)) // 3
                self.assertFalse(set(ids[train]) & set(ids[valid]))
                self.assertEqual(len(set(ids[train]) | set(ids[valid])), 40)
                seen = []
                for fold in inner_splits(outer, 3):
                    _, _, fit, held, _ = fold
                    self.assertFalse(set(ids[train][fit]) & set(ids[train][held]))
                    self.assertFalse(set(ids[train][fit]) & set(ids[valid]))
                    seen.extend(held)
                    if labels:
                        self.assertEqual(set(y[train][held]), {0, 1, 2})
                    info = prepare_partition(config, fold)[-1]
                    self.assertNotIn('_groups', info)
                    self.assertEqual(info['groups']['validation'], len(set(ids[train][held])))
                self.assertEqual(sorted(seen), list(range(len(train))))
                with self.assertRaisesRegex(ValueError, '按行顺序'):
                    source_split(dict(config, split={'method': 'tail'}), data)
                if not labels:
                    source[0][-1] = -1e5
                    other = recipes.csv_bytes(['person', 'x', 'z', 'label'], source)
                    _, new = inspect_table(dict(source='upload', plan=plan), other)
                    self.assertEqual(source_split(config, new)[2:4], (train, valid))

    def test_group_count_errors_and_auto_model_replay(self):
        import numpy as np

        from dataforge.training import grouping
        from dataforge.training.inference import restore, run
        from dataforge.training.run import train
        from dataforge.training.workbench import inspect_table

        with self.assertRaisesRegex(ValueError, '两个'):
            grouping.holdout(np.array([0] * 10), None, dict(method='random', percent=20, seed=42))
        with self.assertRaisesRegex(ValueError, '每类'):
            grouping.holdout(
                np.array([0, 0, 1, 1]), np.array([0, 0, 1, 1]), dict(method='random', percent=20, seed=42)
            )
        with self.assertRaisesRegex(ValueError, '至少'):
            grouping.folds(np.array([0, 0, 1, 2, 3]), np.array([0, 0, 1, 1, 1]), 3, 42)
        source = recipes.csv_bytes(
            ['owner', 'y', 'x', 'z'], [[f'private_{i // 3}', i % 2, i, i % 7] for i in range(120)]
        )
        p = recipes.recipe(
            dict(
                task='classification',
                target='y',
                group='owner',
                features=['x', 'z'],
                derived=[dict(name='twice', op='add', left='x', right='x')],
            )
        )
        result, prepared = inspect_table(dict(source='upload', plan=p), source)
        self.assertEqual(result['profile']['groups']['total'], 40)
        from dataforge.training.queue import training_plan

        configs, _ = training_plan(
            dict(
                name='groups',
                source='upload',
                data=base64.b64encode(prepared).decode(),
                automl=dict(task='classification', budget=2, algorithms=['ridge_classifier', 'linear_svc']),
            )
        )
        cfg = dict(configs[0], workbench=result['lineage'])
        raw, report = train(cfg, prepared, lambda _: None)
        doc, _ = restore(raw)
        self.assertNotIn('private_', json.dumps(doc['meta']))
        self.assertNotIn('G0000', json.dumps(doc['meta']))
        self.assertEqual(report['groups']['train'] + report['groups']['validation'], 40)
        self.assertTrue(all('groups' in f for f in report['cross_validation']['folds']))
        headers = ['owner', 'x', 'z']
        new = [['A', '21', '4'], ['B', '32', '6']]
        predicted = run(raw, recipes.csv_bytes(headers, new), evaluate=False)
        for other in [
            b'x,z\n21,4\n32,6\n',
            b'owner,x,z,twice\nG7,21,4,42\nG9,32,6,64\n',
            b'x,z,twice\n21,4,42\n32,6,64\n',
        ]:
            self.assertEqual(run(raw, other, evaluate=False), predicted)
        with self.assertRaisesRegex(ValueError, '重复|相同'):
            run(raw, source, evaluate=True)

    def test_scaling_refits_without_using_test_data(self):
        import numpy as np

        from dataforge.training.data import prepare
        from dataforge.training.inference import inputs, restore
        from dataforge.training.run import train

        data = recipes.csv_bytes(['x', 'target'], [[str(i) if i < 8 else '999', i] for i in range(10)])
        for scaling, center, scale in [
            ('minmax', 0, 7),
            ('robust', 3.5, 3.5),
            ('standard', 3.5, np.std(np.arange(8))),
            ('none', 0, 1),
        ]:
            with self.subTest(scaling=scaling):
                p = recipes.recipe(dict(task='regression', target='target', features=['x'], scaling=scaling))
                config = dict(
                    algorithm='ridge',
                    preprocessing='mixed',
                    workbench=dict(plan=p, source_columns=['x', 'target']),
                    split=dict(method='tail', percent=20),
                    params=dict(alpha=1.0),
                )
                x, _, _, valid, meta = prepare(config, data)
                self.assertAlmostEqual(meta['mean'][0], center)
                self.assertAlmostEqual(meta['scale'][0], scale)
                self.assertAlmostEqual(float(x[valid[0], 0]), (999 - center) / scale, places=4)
                raw, report = train(config, data, lambda _: None)
                self.assertEqual(report['scaling'], scaling)
                doc, _ = restore(raw)
                test, _ = inputs(b'x\n999\n', CATALOG['ridge'], doc['meta'], False)
                np.testing.assert_allclose(test, x[valid[:1]])

    def test_fold_local_encoders_and_selection(self):
        import numpy as np

        from dataforge.training import encoding

        values = np.array(
            [['1', '2', '007'], ['', '5', '018'], ['2', '3', '018'], ['3', '6', '007'], ['9000', '1', '032']],
            dtype=object,
        )
        train = [0, 1, 2, 3]
        p = dict(impute='mean', categorical=['code'], outliers='iqr', indicators=True, select_k=2)
        meta = dict(workbench={'plan': p}, columns=['x', 'y', 'code'], classes=[])
        labels = np.array([1.0, 2.0, 2.0, 3.0, 10000.0])
        encoded = encoding.prepare(values, train, meta, labels)
        self.assertEqual(meta['encoder'][0], dict(fill=2.0, limits=[0.0, 4.0], indicator=True))
        self.assertEqual(meta['encoder'][2]['levels'], ['007', '018'])
        self.assertEqual(
            (meta['missing_indicators'], meta['unknown_levels'], meta['clipped_values']), (1, 1, 1)
        )
        self.assertEqual(meta['encoded_features'], 5)
        self.assertEqual(len(meta['selected_indices']), 2)
        self.assertIn('x', meta['selected_sources'])
        values[4] = ['-900', '999', '123']
        labels[4] = -1e6
        other = dict(workbench={'plan': p}, columns=['x', 'y', 'code'], classes=[])
        repeated = encoding.prepare(values, train, other, labels)
        self.assertEqual(other['clipped_values'], 2)
        for key in ['encoder', 'selected_indices', 'selected_sources', 'encoded_features']:
            self.assertEqual(meta[key], other[key])
        np.testing.assert_array_equal(encoded[train], repeated[train])
        for impute, expected in [('median', 2), ('zero', 0), ('mean', 4)]:
            rule = encoding.fit(
                np.array([['1'], ['2'], ['9'], ['']], dtype=object), train, ['x'], dict(impute=impute)
            )
            self.assertEqual(rule[0]['fill'], expected)
        with self.assertRaisesRegex(ValueError, '全部为空'):
            encoding.fit(values[:, [0]], [1])
        with self.assertRaisesRegex(ValueError, '128'):
            encoding.fit(np.array([[f'a{i}'] for i in range(129)], dtype=object), list(range(129)))

    def test_resampling_never_includes_held_out_observations(self):
        import numpy as np

        from dataforge.training.balance import describe, resample

        train = list(range(8))
        valid = [8, 9]
        y = np.array([0] * 6 + [1, 1] + [1, 0])
        x = np.array([[i] for i in range(8)] + [[999], [888]], dtype=np.float32)
        for method in ('smote', 'random'):
            meta = {'workbench': {'plan': {'balance': method}}, 'seed': 71}
            describe(y, train, meta)
            part = (x, y, train, valid, meta)
            fitted, labels, indices, held, _ = resample(part)
            self.assertEqual(len(fitted), 14)
            self.assertEqual(held, valid)
            self.assertEqual(np.bincount(labels[indices]).tolist(), [6, 6])
            self.assertFalse(set(indices) & set(valid))
            self.assertTrue(np.all((fitted[10:] >= 6) & (fitted[10:] <= 7)))
            np.testing.assert_array_equal(x[valid], fitted[valid])
            np.testing.assert_array_equal(fitted, resample(part)[0])
            self.assertEqual(len(train), 8)
        for bad in [dict(categorical_features=1), dict(missing_indicators=1)]:
            with self.assertRaisesRegex(ValueError, '纯数值'):
                describe(y, train, dict(workbench=dict(plan=dict(balance='smote')), **bad))
        with self.assertRaisesRegex(ValueError, '4 倍'):
            describe(np.array([0] * 90 + list(range(1, 10))), list(range(99)), meta)

    def test_prepared_and_original_headers_give_same_predictions(self):
        from dataforge.training.inference import run
        from dataforge.training.run import train

        q = self.q
        result, req = self.prepare()
        key = q.save_prepared(req, 'member')['id']
        job = q.submit(
            dict(
                name='model',
                source='dataset',
                dataset_id=key,
                device='cpu',
                algorithm='ridge_classifier',
                split={'folds': 3},
            ),
            'member',
        )['id']
        self.assertEqual(q.claim('one'), job)
        c, blob = q.inputs(job)
        metrics = []
        raw, report = train(c, blob, metrics.append)
        self.assertEqual(report['train'], 64)
        self.assertEqual(report['validation'], 16)
        self.assertEqual(report['features'], 5)
        self.assertEqual(report['resampling']['added'], 32)
        self.assertEqual(report['missing_values'], 20)
        self.assertEqual(len(report['cross_validation']['folds']), 3)
        self.assertNotIn('city2', json.dumps(report))
        header, rows = recipes.read_csv(CSV)
        test = [
            [
                'x' + str(i),
                'new' if i % 2 else 'city1',
                'no' if i % 2 else 'yes',
                str(i % 3) if i else '',
                str(i + 4),
                '2026-03-01',
            ]
            for i in range(12)
        ]
        plan = result['lineage']['plan']
        hd, transformed, _ = recipes.project(header, test, plan, external=True)
        report_a = run(raw, recipes.csv_bytes(header, test), evaluate=True)
        report_b = run(raw, recipes.csv_bytes(hd, transformed), evaluate=True)
        self.assertEqual(report_a['metrics'], report_b['metrics'])
        self.assertEqual(report_a['unknown_levels'], 6)
        self.assertEqual(report_a['samples'], len(test))
        unlabeled = [[v for j, v in enumerate(row) if j != 2] for row in [header] + test]
        a = run(raw, recipes.csv_bytes(unlabeled[0], unlabeled[1:]), evaluate=False)
        b = run(raw, recipes.csv_bytes(hd[:-1], [r[:-1] for r in transformed]), evaluate=False)
        self.assertEqual(a, b)
        self.assertEqual(len(a), 12)
        cleaned, observations = recipes.read_csv(blob)
        for data in [
            CSV,
            blob,
            recipes.csv_bytes(header, rows[::-1]),
            recipes.csv_bytes(cleaned, observations[::-1]),
        ]:
            with self.subTest(input_length=len(data)), self.assertRaisesRegex(ValueError, '重复|相同'):
                run(raw, data, evaluate=True)
        with self.assertRaisesRegex(ValueError, '列名'):
            run(raw, recipes.csv_bytes(hd[:-2] + ['renamed', hd[-1]], transformed), evaluate=True)
        q.finish(job, 'ok', raw, report)
        with self.assertRaisesRegex(ValueError, '相同'):
            q.evaluate(dict(id=job, data=SOURCE['data']), 'member')

    def test_target_copy_formula_prefix_and_unsupervised(self):
        source = upload(('c,y,x,dup\n' + ''.join(f'@text,{i % 2},{i},{i % 2}\n' for i in range(40))).encode())
        result, req = self.prepare(
            source, dict(features=['c', 'x', 'dup'], target='y', task='classification')
        )
        self.assertEqual(result['target_copies'], ['dup'])
        self.assertFalse(result['lineage']['csv_export'])
        key = self.q.save_prepared(req, 'member')['id']
        with self.assertRaisesRegex(ValueError, '公式'):
            self.q.prepared_csv(key, 'member')
        result, req = self.prepare(plan=dict(task='unsupervised', features=['city', 'z']))
        self.assertEqual(result['target_copies'], [])
        key = self.q.save_prepared(dict(req, name='no label'), 'member')['id']
        body = dict(name='cluster', device='cpu', algorithm='kmeans', source='dataset', dataset_id=key)
        self.assertTrue(self.q.submit(body, 'member')['id'])
        with self.assertRaises(ValueError):
            self.q.submit(dict(body, algorithm='ridge_classifier'), 'member')
