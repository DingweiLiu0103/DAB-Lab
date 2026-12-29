"""Order acceptance with independent CPU models and simulated scheduler and model responses."""

import importlib.util
import json
import os
import secrets
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch

from dataforge import storage
from dataforge.assets import catalog, files, quality, transforms
from dataforge.evaluation import engine, experiments
from dataforge.ingestion import selection, sources
from dataforge.models import client
from dataforge.platform import commands, projects
from dataforge.scenarios import workshop
from dataforge.training import assessments, checks, recipes
from dataforge.training.queue import Queue
from dataforge.web.auth import Denied
from tests import test_automl, test_etl_projects, test_project_files, test_selection


@unittest.skipUnless(all(importlib.util.find_spec(dep) for dep in ('skops', 'torch')), 'trainer')
class OrderPaths(unittest.TestCase):
    base = test_etl_projects.ScopedETL
    reload_bridge = base.reload_bridge
    file = base.file
    grant = base.grant
    write = base.write
    release = base.release
    request = test_project_files.ProjectFiles.request
    reviewed = test_project_files.ProjectFiles.reviewed

    def setUp(self):
        self.base.setUp(self)
        self.ctx = self.admin
        self.first = self.pid = projects.index(self.ctx)['projects'][0]['id']
        self.args = dict(project_id=self.pid, revision=1)
        self.raw = recipes.csv_bytes(test_selection.COLUMNS, test_selection.ROWS)

    def upload(self, name, data):
        return files.save(self.ctx, self.reviewed(name=name, data=data))['version_id']

    def derived(self, source, name, features):
        draft = transforms.review(
            self.ctx,
            dict(
                self.args,
                name=name,
                source=source,
                plan=dict(
                    task='unsupervised',
                    features=features,
                    derived=[dict(name='amount', op='multiply', left='units', right='price')],
                ),
            ),
        )
        return transforms.publish(
            self.ctx,
            dict(self.args, draft_id=draft['id'], source=source, review=draft['review'], reviewed=True),
        )['version_id']

    def dataset(self, source, purpose):
        processed = self.derived(source, purpose, ['buyer', 'days', 'units', 'refund_7d'])
        spec = dict(
            self.args,
            source=processed,
            name=purpose,
            purpose=purpose,
            task='classification',
            target='refund_7d',
            features=['days', 'units', 'amount'],
            group='buyer',
            submission_id=secrets.token_hex(16),
        )
        return commands.submit(self.ctx, self.training, 'dataset', spec)['id']

    def train(self, source):
        from dataforge.training import run

        q = self.training
        q.heartbeat('cpu', dict(test_automl.WORKER, evaluation=True))
        train = self.dataset(source, 'train')
        external = recipes.csv_bytes(
            test_selection.COLUMNS,
            [
                [f'T{i % 10:02d}', 'E' if i % 3 == 0 else 'W', i + 1, i % 4 + 1, 10, int(i % 7 < 2)]
                for i in range(120, 160)
            ],
        )
        test = self.dataset(self.upload('External', external), 'test')
        reports = []
        for algorithm in ('ridge_classifier', 'random_forest'):
            q.heartbeat('cpu', dict(test_automl.WORKER, evaluation=True, assessment=True))
            q.submit(
                dict(name=algorithm, algorithm=algorithm, device='cpu', source='dataset', dataset_id=train)
            )
            ident = q.claim('cpu')
            artifact, validation = run.train(*q.inputs(ident), lambda metrics: None)
            self.assertEqual(validation['train'] + validation['validation'], 120)
            self.assertTrue(validation['groups'])
            q.finish(ident, 'done', artifact, validation)
            assessments.lock(q, dict(id=ident, index=0), '')
            check = q.evaluate(dict(id=ident, dataset_id=test))['id']
            with q.open(True) as db:
                db.execute("UPDATE previews SET status='running' WHERE id=?", (check,))
            checks.inspect(q, check)
            result = checks.get(q, check, '')
            self.assertEqual(result['status'], 'done', result.get('error'))
            self.assertEqual(result['evaluation']['samples'], 40)
            assessments.save(q, check, '')
            reports.append(check)
        pair = assessments.compare(q, *reports, '')
        self.assertIn('accuracy', pair['delta'])
        # Ridge margins and forest probabilities use different operating points.
        self.assertEqual(pair['locked']['delta'], {})
        self.assertIn('阈值', pair['locked']['reason'])
        return reports

    def evaluate(self, source):
        projected = self.derived(source, 'Revenue', ['region'])
        spec = dict(
            self.args,
            source=projected,
            title='Revenue',
            brief='Orders',
            quantity=1,
            columns=['region', 'amount'],
            submission_id=secrets.token_hex(16),
        )
        doc = commands.submit(self.ctx, self.training, 'questions', spec)
        self.assertEqual([c['name'] for c in doc['table']['columns']], spec['columns'])
        sql = "SELECT SUM(amount) FROM records WHERE region='E'"
        edit = workshop.edit(dict(id=doc['id'], version=1, tasks=[dict(question='东区总金额？', sql=sql)]))
        self.assertEqual(edit['tasks'][0]['expected'], 1000)
        ds = workshop.publish(dict(id=doc['id'], version=edit['version'], reviewed=True))['dataset']
        storage.seed()
        model = storage.patch(
            'models',
            'default',
            dict(secret=storage.protect('synthetic'), base_url='http://127.0.0.1:1/v1', version='v1'),
        )
        second = dict(model, id='second', name='Second', model='other')
        storage.put('models', second)
        spec = dict(
            name='Orders',
            dataset_ids=[ds['id']],
            model_ids=['default', 'second'],
            architectures=['single'],
            project_egress=True,
            repeats=1,
            max_batch_calls=2,
            snapshots=dict(
                models={'default': storage.digest(model), 'second': storage.digest(second)},
                datasets={ds['id']: ds['snapshot_id']},
            ),
        )
        batch = experiments.create_batch(spec)
        exp = storage.get('experiments', batch['experiments'][0]['id'])
        answer = dict(role='assistant', content=json.dumps(dict(database='main', query=sql)))
        results = []
        with patch.object(
            client, 'api_call', return_value=(answer, dict(prompt_tokens=5, completion_tokens=3))
        ) as call:
            engine.run_block(exp, exp['manifest']['datasets'], set(), results)
            self.assertEqual(call.call_count, 2)
            self.assertCountEqual([c.args[0]['id'] for c in call.call_args_list], spec['model_ids'])
            columns = ', '.join(f'"{c["name"]}" {c["type"]}' for c in doc['table']['columns'])
            for invocation in call.call_args_list:
                messages, tools = invocation.args[1:3]
                self.assertIsNone(tools)
                self.assertEqual([m['role'] for m in messages], ['system', 'user'])
                self.assertEqual(messages[0]['content'], engine.SINGLE_SYSTEM)
                prompt, schema = messages[1]['content'].split('\nSchema:\n')
                self.assertEqual(
                    prompt,
                    f'Database description:\nrecords ({columns}) · 120 行\nDatabase names: main\nQuestion: 东区总金额？',
                )
                self.assertEqual(
                    json.loads(schema),
                    {
                        'main': dict(
                            columns=['name', 'sql'],
                            rows=[['records', f'CREATE TABLE records ({columns})']],
                            truncated=False,
                        )
                    },
                )
        self.assertEqual(len(results), 2)
        self.assertTrue(all(r['passed'] for r in results))
        storage.patch('experiments', exp['id'], dict(status='completed'))
        return exp['id']

    def verify_both(self, source):
        self.assertEqual(files.read(self.ctx, self.pid, source), self.raw)
        reports = self.train(source)
        reports.append(self.evaluate(source))
        assets = catalog.build(self.ctx, self.training, self.pid)['assets']
        reachable = {a['version_id'] for a in quality.descendants(assets, source)}
        for ident in reports:
            report = next(a for a in assets if a['native_id'] == ident)
            self.assertIn(report['version_id'], reachable)
        # Restore only the two synthetic databases to new paths and rebuild the view.
        restore = self.root / 'restore'
        restore.mkdir()
        for manager, filename in ((storage.connect(), 'state.sqlite'), (self.training.open(), 'jobs.sqlite')):
            with manager as db, closing(sqlite3.connect(restore / filename)) as destination:
                db.backup(destination)
        with patch.object(storage, 'DATA', restore):
            restored = Queue(restore)
            self.assertEqual(catalog.build(self.ctx, restored, self.pid)['assets'], assets)
            self.assertEqual(files.read(self.ctx, self.pid, source), self.raw)
            self.assertIn('accuracy', assessments.compare(restored, *reports[:2], '')['delta'])
            self.assertEqual(len(storage.get('experiments', reports[-1])['results']), 2)

    def test_uploaded_orders(self):
        self.verify_both(self.upload('Orders', self.raw))

    @unittest.skipUnless(os.environ.get('DATAFORGE_TEST_PG_BIN'), 'temporary PostgreSQL binaries')
    def test_two_clusters_via_mock_scheduler(self):
        self.transfer('pair')

    @unittest.skipUnless(os.environ.get('DATAFORGE_TEST_PG_BIN'), 'temporary PostgreSQL binaries')
    def test_one_database_via_mock_scheduler(self):
        self.transfer('single')

    @unittest.skipUnless(os.environ.get('DATAFORGE_TEST_PG_BIN'), 'temporary PostgreSQL binaries')
    def test_file_lookup_and_lost_scheduler_response(self):
        self.transfer('hybrid')

    @unittest.skipUnless(os.environ.get('DATAFORGE_TEST_PG_BIN'), 'temporary PostgreSQL binaries')
    def test_pipeline_from_registered_hybrid_version(self):
        from tests.test_pipelines import Pipeline

        def exercise(source):
            stage = Pipeline()
            stage.ctx, stage.q, stage.pid = self.ctx, self.training, self.pid
            stage.prepare(source)
            stage.exercise()

        self.transfer('hybrid', exercise)

    @unittest.skipUnless(os.environ.get('DATAFORGE_TEST_PG_BIN'), 'temporary PostgreSQL binaries')
    def test_lookup_repointed_before_pipeline_commit_cannot_create_experiment(self):
        from tests.test_pipelines import Pipeline

        def exercise(source):
            stage = Pipeline()
            stage.ctx, stage.q, stage.pid = self.ctx, self.training, self.pid
            stage.prepare(source)
            stage.to_evaluation()
            previous = stage.current
            config = self.root / 'inputs.json'
            original = config.read_bytes()
            changed = json.loads(original)
            changed['endpoints']['buyers'] = changed['endpoints']['sales']
            save = storage.save_trials_batch

            def repoint(*args, **kwargs):
                config.write_text(json.dumps(changed))
                try:
                    return save(*args, **kwargs)
                finally:
                    config.write_bytes(original)

            with patch.object(storage, 'save_trials_batch', side_effect=repoint), self.assertRaises(Denied):
                stage.step(egress=True, billing=True)
            stage.assert_rejected(previous)
            with self.assertRaises(ValueError):
                stage.step(billing=True)
            self.assertEqual(stage.step(egress=True, billing=True)['state'], 'pending')
            self.assertEqual(len(storage.all_of('experiments')), 1)
            self.assertEqual(sum(m == 'POST' for m, *_ in self.mock.calls), 1)

        self.transfer('pair', exercise)

    @unittest.skipUnless(os.environ.get('DATAFORGE_TEST_PG_BIN'), 'temporary PostgreSQL binaries')
    def test_repointed_lookup_during_copy_leaves_no_dataset_or_draft(self):
        from dataforge.platform import audit

        def exercise(source):
            config = self.root / 'inputs.json'
            original = config.read_bytes()
            changed = json.loads(original)
            changed['endpoints']['buyers'] = changed['endpoints']['sales']
            derived = self.derived(source, 'Revenue', ['region'])
            record = audit.record

            def repoint(ctx, action, **kwargs):
                record(ctx, action, **kwargs)
                if action == 'data.import':
                    config.write_text(json.dumps(changed))

            cases = {
                'questions': dict(
                    source=derived, columns=['region', 'amount'], title='Revenue', brief='Orders', quantity=1
                ),
                'dataset': dict(
                    source=source,
                    name='Training',
                    task='classification',
                    purpose='train',
                    features=['days', 'units'],
                    group='buyer',
                    target='refund_7d',
                ),
            }
            for action, spec in cases.items():
                body = dict(self.args, **spec, submission_id=secrets.token_hex(16))
                try:
                    with patch.object(audit, 'record', side_effect=repoint), self.assertRaises(Denied):
                        commands.submit(self.ctx, self.training, action, body)
                finally:
                    config.write_bytes(original)
                outcome = commands.reconcile(self.ctx, self.training, self.pid, action, body['submission_id'])
                self.assertEqual(outcome['state'], 'unknown')
            self.assertFalse(workshop.summaries())
            self.assertFalse(list((storage.DATA / 'scenario-data').glob('*.sqlite')))
            with self.training.open() as db:
                self.assertFalse(db.execute('SELECT 1 FROM datasets').fetchone())
            for action, spec in cases.items():
                body = dict(self.args, **spec, submission_id=secrets.token_hex(16))
                saved = commands.submit(self.ctx, self.training, action, body)
                self.assertEqual(commands.submit(self.ctx, self.training, action, body), saved)
            self.assertEqual(len(workshop.summaries()), 1)
            self.assertEqual(sum(m == 'POST' for m, *_ in self.mock.calls), 1)

        self.transfer('pair', exercise)

    @unittest.skipUnless(os.environ.get('DATAFORGE_TEST_PG_BIN'), 'temporary PostgreSQL binaries')
    def test_repointed_database_hides_delivered_orders_and_derivatives(self):
        def exercise(source):
            config = self.root / 'inputs.json'
            original = json.loads(config.read_text())
            derived = self.derived(source, 'Daily totals', ['buyer', 'days', 'units'])
            independent = self.upload('Unrelated', self.raw)

            def verify_visible():
                self.assertEqual(files.read(self.ctx, self.pid, source), self.raw)
                self.assertTrue(files.read(self.ctx, self.pid, derived))
                assets = catalog.build(self.ctx, self.training, self.pid)['assets']
                for endpoint in original['endpoints'].values():
                    self.assertNotIn(storage.digest(endpoint), str(assets))
                self.assertNotIn('endpoint_hashes', str(assets))

            def legacy_visible():
                # Simulate a pre-upgrade receipt in a transaction private to this fixture.
                with storage.connect() as db:
                    db.execute('BEGIN')
                    try:
                        db.execute(
                            "UPDATE asset_receipts SET evidence=json_remove(evidence,'$.endpoint_hashes') WHERE version=?",
                            (source,),
                        )
                        scope = projects.require(self.ctx, self.pid, 'data', db=db)
                        return source in {a['version_id'] for a in files.listing(db, scope)}
                    finally:
                        db.rollback()

            def repoint(key, replacement):
                changed = dict(original['endpoints'])
                changed[key] = changed[replacement]
                config.write_text(json.dumps(dict(original, endpoints=changed)))
                try:
                    for version in (source, derived):
                        with self.assertRaises(Denied):
                            files.read(self.ctx, self.pid, version, download=True)
                        self.assertNotIn(version, str(transforms.options(self.ctx, self.pid)))
                    self.assertEqual(files.read(self.ctx, self.pid, independent), self.raw)
                    self.assertFalse(legacy_visible())
                finally:
                    config.write_text(json.dumps(original))

            verify_visible()
            self.assertTrue(legacy_visible())
            repoint('buyers', 'sales')
            verify_visible()
            repoint('sales', 'buyers')
            # A normal credential rotation at an unchanged endpoint preserves the receipt.
            first = sources.listing(self.ctx, self.pid)['sources'][0]
            sources.write(self.ctx, 'rotate', dict(self.args, source=first['id'], version=first['version']))
            self.assertTrue(legacy_visible())
            self.vault.write_bytes(self.vault.read_bytes() + b'\n')
            self.assertFalse(legacy_visible())
            verify_visible()
            repoint('buyers', 'sales')
            verify_visible()

        self.transfer('pair', exercise)

    def transfer(self, mode, verify=None):
        self.vault = self.root / 'vault.json'
        self.source = dict(kind='database', connector='postgres', name='temporary')
        self.enterContext(
            patch.dict(
                os.environ,
                DATAFORGE_SOURCE_SECRETS=str(self.vault),
                DATAFORGE_SOURCES_FILE=str(self.root / 'inputs.json'),
            )
        )
        specs, endpoints, db = test_selection.Selections.clusters(self)
        local = ''
        if mode == 'single':
            db.execute(
                'CREATE TABLE public.all_orders(buyer text,region text,days integer,units integer,price integer,refund_7d integer)'
            )
            db.execute('GRANT SELECT ON public.all_orders TO first_reader')
            with db.cursor() as cursor:
                cursor.executemany(
                    'INSERT INTO public.all_orders VALUES(%s,%s,%s,%s,%s,%s)', test_selection.ROWS
                )
            specs = [dict(specs[1], tables={'public.all_orders': test_selection.COLUMNS})]
        elif mode == 'hybrid':
            stage = self.root / 'staging'
            stage.mkdir()
            self.mapping['staging'] = str(stage)
            data = recipes.csv_bytes(['buyer', 'region'], test_selection.BUYERS)
            specs[1] = dict(
                id='lookup',
                project=self.pid,
                version=self.upload('Buyers', data),
                name='buyers',
                connector='project_csv',
                kind='file',
                tables={'records': ['buyer', 'region']},
            )
            local = ' LocalFile { path = "/inputs/${dab_run_id}/1.csv" } '
            self.mock.drop = True
        with patch.object(self, 'config', self.root / 'inputs.json'):
            body = test_selection.Selections.plan(self, *specs, endpoints=endpoints)
        review = selection.preview(self.ctx, body)
        self.bindings.write_text(json.dumps({self.pid: self.mapping}))
        self.flow.update(
            columns=test_selection.COLUMNS,
            selection=review['template'],
            key='days',
            min_rows=120,
            max_rows=120,
            header=True,
        )
        self.path.write_text(json.dumps(self.config))
        script = (
            '# DAB-SELECT '
            + review['template']
            + '\nsource { Jdbc { driver = "org.postgresql.Driver" } '
            + local
            + '}\nsink { LocalFile { path = "/exchange/${dab_run_id}" } }'
        )
        self.mock.definition['taskDefinitionList'][0]['taskParams'] = json.dumps(
            dict(rawScript=script, startupScript='seatunnel.sh')
        )
        release = self.release()
        selected = dict(inputs=body['inputs'], output=body['output'], order='days', proof=review['proof'])
        batch = self.write(self.admin, **self.start, proof=release['proof'], selection=selected)
        if mode == 'hybrid':
            self.assertEqual(batch['state'], 'unknown')
            self.assertEqual((stage / batch['id'] / '1.csv').read_bytes(), data)
        self.mock.instance.update(state='SUCCESS')
        self.file(batch, self.raw)
        self.assertEqual(self.write(self.admin, 'refresh', id=batch['id'])['state'], 'ready')
        result = self.write(self.admin, 'register', id=batch['id'])
        self.assertEqual(result, self.write(self.admin, 'register', id=batch['id']))
        self.assertEqual(sum(m == 'POST' for m, *_ in self.mock.calls), 1)
        (verify or self.verify_both)(result['version_id'])
