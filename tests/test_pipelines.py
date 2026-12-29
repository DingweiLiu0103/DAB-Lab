"""An approved step has one attempt. Refresh reads the original domain receipt only."""

import importlib.util
import json
import unittest
from unittest.mock import patch

from dataforge import storage
from dataforge.assets import files
from dataforge.platform import commands, pipelines
from dataforge.scenarios import workshop
from dataforge.training import checks, recipes
from dataforge.web.auth import Denied
from tests import test_automl, test_project_files, test_selection


class Pipeline(unittest.TestCase):
    request = test_project_files.ProjectFiles.request
    reviewed = test_project_files.ProjectFiles.reviewed

    def setUp(self):
        test_project_files.ProjectFiles.setUp(self, training=True)
        source = files.save(
            self.ctx, self.reviewed(data=recipes.csv_bytes(test_selection.COLUMNS, test_selection.ROWS))
        )['version_id']
        self.prepare(source)

    def prepare(self, source):
        self.base = dict(project_id=self.pid, revision=1)
        self.train = source
        rows = [[f'T{i % 10:02d}', 'E', i + 1, i % 4 + 1, 10, int(i % 7 < 2)] for i in range(120, 160)]
        self.test = files.save(
            self.ctx, self.reviewed(name='External', data=recipes.csv_bytes(test_selection.COLUMNS, rows))
        )['version_id']
        spec = dict(
            self.base,
            source=self.train,
            title='Orders',
            brief='Summary',
            quantity=1,
            columns=['region', 'price'],
            submission_id='8' * 32,
        )
        doc = commands.submit(self.ctx, self.q, 'questions', spec)
        edited = workshop.edit(
            dict(
                id=doc['id'], version=1, tasks=[dict(question='总价？', sql='SELECT SUM(price) FROM records')]
            )
        )
        ds = workshop.publish(dict(id=doc['id'], version=edited['version'], reviewed=True))['dataset']
        storage.seed()
        storage.patch(
            'models',
            'default',
            dict(secret=storage.protect('synthetic'), base_url='http://127.0.0.1:1/v1', version='v1'),
        )
        self.plan = dict(
            train=self.train,
            test=self.test,
            features=['days', 'units'],
            target='refund_7d',
            group='buyer',
            algorithm='ridge_classifier',
            dataset=ds['id'],
            model='default',
            calls=1,
        )
        self.q.heartbeat('cpu', dict(test_automl.WORKER, evaluation=True, assessment=True))

    def call(self, action, **kw):
        return pipelines.request(self.ctx, self.q, dict(self.base, action=action, **kw))

    def create(self):
        self.current = self.call('create', plan=self.plan)
        return self.current

    def step(self, action='advance', **kw):
        row = self.current
        self.current = self.call(action, id=row['id'], epoch=row['epoch'], **kw)
        return self.current

    def test_permission_budget_and_quality(self):
        with self.assertRaises(Denied):
            pipelines.request(self.member, self.q, dict(self.base, action='create', plan=self.plan))
        for invalid in [
            dict(calls=0),
            dict(calls=True),
            dict(test=self.train),
            dict(algorithm='shell'),
            dict(dataset='missing'),
            dict(command='run'),
        ]:
            with self.assertRaises(ValueError):
                self.call('create', plan=dict(self.plan, **invalid))
        self.create()
        with patch('dataforge.assets.quality.report', return_value={'blocked': True}):
            with self.assertRaises(ValueError):
                self.step()
        with self.q.open() as db:
            self.assertFalse(db.execute('SELECT id FROM datasets').fetchone())

    def external_buyers(self, buyer):
        # Reorder the columns and change every numeric input. Only the entity can overlap.
        rows = [[900 + i, 1, i % 2, buyer if i == 8 else 'T00'] for i in range(10)]
        data = recipes.csv_bytes(['days', 'units', 'refund_7d', 'buyer'], rows)
        return files.save(self.ctx, self.reviewed(name='Other orders', data=data))['version_id']

    def test_group_split_rejects_shared_and_missing_entities_before_admission(self):
        for buyer, expected in ((' C07 ', '实体重叠'), (' ', '实体列为空')):
            with self.subTest(buyer=buyer):
                version = self.external_buyers(buyer)
                with self.assertRaisesRegex(ValueError, expected) as error:
                    self.call('create', plan=dict(self.plan, test=version))
                self.assertNotIn('C07', str(error.exception))
        self.assertEqual(self.call('list')['runs'], [])
        with self.q.open() as db:
            for table in ('datasets', 'jobs', 'previews'):
                self.assertEqual(db.execute(f'SELECT count(*) FROM {table}').fetchone()[0], 0)
        self.assertFalse(storage.all_of('experiments'))

    def test_group_check_preserves_text_ids_and_optional_grouping(self):
        version = self.external_buyers('C007')
        result = self.call('create', plan=dict(self.plan, test=version))
        self.assertEqual(result['step'], 'check')
        self.assertNotIn('C007', json.dumps(result))
        ungrouped = self.call('create', plan=dict(self.plan, test=self.external_buyers('C07'), group=''))
        self.assertEqual(ungrouped['step'], 'check')

    def test_snapshot_change_blocks_submission(self):
        self.create()
        storage.patch('models', 'default', dict(version='changed'))
        with self.assertRaisesRegex(ValueError, '模型已变化'):
            self.step()
        self.assertFalse(storage.all_of('experiments'))

    def test_reconcile_cancel_and_stale(self):
        first = self.create()
        self.step()
        deliver = commands.submit

        def lost(*args, **kw):
            deliver(*args, **kw)
            raise ConnectionError

        with patch.object(commands, 'submit', side_effect=lost), self.assertRaises(ConnectionError):
            self.step()
        self.current = self.call('list')['runs'][0]
        self.assertEqual(self.current['state'], 'pending')
        with self.assertRaises(Denied):
            self.call('advance', id=first['id'], epoch=first['epoch'])
        self.assertEqual(self.step('refresh')['step'], 'test_set')
        self.assertEqual(self.step('cancel')['state'], 'cancelled')
        with self.assertRaises(ValueError):
            self.step()
        with self.q.open() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM datasets').fetchone()[0], 1)
            self.assertFalse(db.execute('SELECT id FROM jobs').fetchone())

    def test_expired_session_during_dataset_copy_requires_explicit_retry(self):
        self.create()
        self.assertEqual(self.step()['step'], 'train_set')
        self.expired_at_commit()
        with self.q.open() as db:
            self.assertFalse(db.execute('SELECT 1 FROM datasets').fetchone())
        self.assertEqual(self.step('retry')['step'], 'test_set')
        with self.q.open() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM datasets').fetchone()[0], 1)

    def ready_to_train(self):
        self.create()
        for step in ('train_set', 'test_set', 'train'):
            self.assertEqual(self.step()['step'], step)

    def expired_at_commit(self):
        previous = self.current
        checks = iter((True, False))
        with self.assertRaises(Denied):
            pipelines.request(
                self.ctx,
                self.q,
                dict(self.base, action='advance', id=previous['id'], epoch=previous['epoch']),
                current=lambda: next(checks),
            )
        self.current = self.call('list')['runs'][0]
        self.assertEqual(self.current['step'], previous['step'])
        self.assertEqual(self.current['results'], previous['results'])
        self.assertEqual(self.current['state'], 'failed')
        self.assertNotIn('id', self.current['attempts'][-1])

    def test_session_expiry_before_training_commit_discards_job_and_receipt(self):
        self.ready_to_train()
        self.expired_at_commit()
        with self.q.open() as db:
            self.assertFalse(db.execute('SELECT 1 FROM jobs').fetchone())
            self.assertFalse(db.execute('SELECT 1 FROM submissions').fetchone())
        self.assertEqual(self.step('retry')['state'], 'pending')
        with self.q.open() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM jobs').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT count(*) FROM submissions').fetchone()[0], 1)

    def test_cancelled_while_preparing_dataset_creates_no_copy(self):
        from dataforge.assets import training

        self.create()
        self.step()
        create = training.create

        def cancel(*args, **kwargs):
            pending = self.call('list')['runs'][0]
            self.call('cancel', id=pending['id'], epoch=pending['epoch'])
            return create(*args, **kwargs)

        with patch.object(training, 'create', side_effect=cancel), self.assertRaises(Denied):
            self.step()
        self.assertEqual(self.call('list')['runs'][0]['state'], 'cancelled')
        with self.q.open() as db:
            self.assertFalse(db.execute('SELECT 1 FROM datasets').fetchone())
            self.assertFalse(db.execute('SELECT 1 FROM dataset_receipts').fetchone())

    def test_lost_training_response_reconciles_only_the_original_job(self):
        self.ready_to_train()
        submit = self.q.submit

        def lost(*args, **kwargs):
            submit(*args, **kwargs)
            raise ConnectionError('lost response after commit')

        with patch.object(self.q, 'submit', side_effect=lost), self.assertRaises(ConnectionError):
            self.step()
        self.current = self.call('list')['runs'][0]
        self.assertEqual(self.current['state'], 'pending')
        with patch.object(self.q, 'submit', side_effect=AssertionError):
            ident = self.step('refresh')['attempts'][-1]['id']
            self.assertEqual(self.step('refresh')['attempts'][-1]['id'], ident)
            with self.assertRaises(ValueError):
                self.step('retry')
        with self.q.open() as db:
            self.assertEqual([r[0] for r in db.execute('SELECT id FROM jobs')], [ident])
            self.assertEqual(db.execute('SELECT count(*) FROM submissions').fetchone()[0], 1)

    def test_cancelled_during_training_admission_does_not_dispatch(self):
        self.ready_to_train()
        resolve = self.q._resolve

        def cancel(*args, **kwargs):
            result = resolve(*args, **kwargs)
            pending = self.call('list')['runs'][0]
            self.assertEqual(pending['state'], 'pending')
            self.call('cancel', id=pending['id'], epoch=pending['epoch'])
            return result

        with patch.object(self.q, '_resolve', side_effect=cancel), self.assertRaises(Denied):
            self.step()
        self.assertEqual(self.call('list')['runs'][0]['state'], 'cancelled')
        with self.q.open() as db:
            self.assertFalse(db.execute('SELECT 1 FROM jobs').fetchone())
            self.assertFalse(db.execute('SELECT 1 FROM submissions').fetchone())

    @unittest.skipUnless(all(importlib.util.find_spec(x) for x in ('torch', 'skops')), 'trainer')
    def test_session_expiry_while_starting_test_preserves_completed_training(self):
        from dataforge.training import run

        self.ready_to_train()
        self.step()
        ident = self.q.claim('cpu')
        artifact, validation = run.train(*self.q.inputs(ident), lambda metrics: None)
        self.q.finish(ident, 'done', artifact, validation)
        self.assertEqual(self.step('refresh')['step'], 'test')
        self.expired_at_commit()
        with self.q.open() as db:
            self.assertFalse(db.execute('SELECT 1 FROM previews').fetchone())
            self.assertFalse(db.execute('SELECT 1 FROM assessments').fetchone())
        self.assertEqual(self.step('retry')['state'], 'pending')
        self.assertEqual(self.current['results']['train'], ident)
        with self.q.open() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM jobs').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT count(*) FROM previews').fetchone()[0], 1)
        self.assertFalse(storage.all_of('experiments'))

    def test_training_cancelled_in_queue_stops_remaining_steps(self):
        self.create()
        for _ in range(4):
            self.step()
        self.assertEqual(self.current['state'], 'pending')
        ident = self.current['attempts'][-1]['id']
        self.q.change(ident, 'cancel', self.ctx.training_scope)
        self.assertEqual(self.step('refresh')['state'], 'cancelled')
        for action in ('advance', 'retry', 'refresh'):
            with self.assertRaises(ValueError):
                self.step(action)
        with self.q.open() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM jobs').fetchone()[0], 1)
        self.assertFalse(storage.all_of('experiments'))

    @unittest.skipUnless(all(importlib.util.find_spec(x) for x in ('torch', 'skops')), 'trainer')
    def test_logout_during_batch_preparation_rolls_back_admission(self):
        self.to_evaluation()
        previous = self.current
        active = True
        save = storage.save_trials_batch

        def logout(*args, **kwargs):
            nonlocal active
            active = False
            return save(*args, **kwargs)

        with patch.object(storage, 'save_trials_batch', side_effect=logout), self.assertRaises(Denied):
            pipelines.request(
                self.ctx,
                self.q,
                dict(
                    self.base,
                    action='advance',
                    id=previous['id'],
                    epoch=previous['epoch'],
                    egress=True,
                    billing=True,
                ),
                current=lambda: active,
            )
        self.assert_rejected(previous)
        with self.assertRaises(ValueError):
            self.step()
        self.assertEqual(self.step(egress=True, billing=True)['state'], 'pending')
        self.assertEqual(len(storage.all_of('experiments')), 1)

    def assert_rejected(self, previous):
        self.current = self.call('list')['runs'][0]
        self.assertEqual(self.current['state'], 'ready')
        self.assertEqual(self.current['results'], previous['results'])
        self.assertTrue(self.current['attempts'][-1]['rejected'])
        self.assertFalse(storage.all_of('experiments'))
        self.assertFalse(storage.all_of('submissions'))
        with storage.connect() as db:
            self.assertFalse(db.execute('SELECT 1 FROM call_budgets').fetchone())

    @unittest.skipUnless(all(importlib.util.find_spec(x) for x in ('torch', 'skops')), 'trainer')
    def test_withdrawn_evidence_during_batch_preparation_prevents_admission(self):
        from dataforge.training import assessments

        self.to_evaluation()
        save = storage.save_trials_batch
        for reason in ('模型', '独立测试'):
            previous = self.current

            def withdraw(*args, **kwargs):
                if reason == '模型':
                    storage.patch('models', 'default', dict(version='rotated'))
                else:
                    assessments.remove(self.q, previous['results']['test'], self.ctx.training_scope)
                return save(*args, **kwargs)

            with (
                patch.object(storage, 'save_trials_batch', side_effect=withdraw),
                self.assertRaisesRegex(ValueError, reason),
            ):
                self.step(egress=True, billing=True)
            self.assert_rejected(previous)
            storage.patch('models', 'default', dict(version='v1'))

    @unittest.skipUnless(all(importlib.util.find_spec(x) for x in ('torch', 'skops')), 'trainer')
    def test_deleted_independent_report_blocks_paid_step(self):
        from dataforge.training import assessments

        self.to_evaluation()
        assessments.remove(self.q, self.current['results']['test'], self.ctx.training_scope)
        with self.assertRaisesRegex(ValueError, '独立测试'):
            self.step(egress=True, billing=True)
        self.assertFalse(storage.all_of('experiments'))
        self.assertEqual(self.call('list')['runs'][0]['state'], 'ready')

    @unittest.skipUnless(all(importlib.util.find_spec(x) for x in ('torch', 'skops')), 'trainer')
    def test_cpu_retry_assess_and_lost_paid_receipt(self):
        self.exercise()

    @unittest.skipUnless(all(importlib.util.find_spec(x) for x in ('torch', 'skops')), 'trainer')
    def test_local_batch_rejection_requires_new_consent_and_preserves_completed_steps(self):
        self.to_evaluation()
        previous = self.current

        def missing_key(model):
            # Another tab may check for a receipt while admission is still validating.
            intent = self.call('list')['runs'][0]
            polled = self.call('refresh', id=intent['id'], epoch=intent['epoch'])
            self.assertEqual(polled['state'], 'pending')
            return None

        with (
            patch.object(storage, 'model_key', side_effect=missing_key),
            self.assertRaisesRegex(ValueError, 'API Key'),
        ):
            self.step(egress=True, billing=True)
        self.current = self.call('list')['runs'][0]
        self.assertEqual(self.current['state'], 'ready')
        self.assertEqual(self.current['step'], 'evaluate')
        self.assertEqual(self.current['results'], previous['results'])
        self.assertTrue(self.current['attempts'][-1]['rejected'])
        self.assertNotIn('token', self.current['attempts'][-1])
        self.assertFalse(storage.all_of('experiments'))
        with self.assertRaises(Denied):
            self.call('advance', id=previous['id'], epoch=previous['epoch'], egress=True, billing=True)
        for invalid in ({}, dict(egress=True), dict(billing=True)):
            with self.assertRaises(ValueError):
                self.step(**invalid)
        with self.assertRaises(ValueError):
            self.step('retry', egress=True, billing=True)
        self.assertFalse(storage.all_of('experiments'))
        self.assertEqual(self.step(egress=True, billing=True)['state'], 'pending')
        self.assertEqual(len(storage.all_of('experiments')), 1)
        self.assertEqual(self.current['results'], previous['results'])
        self.assertEqual(len(self.current['attempts']), len(previous['attempts']) + 2)

    @unittest.skipUnless(all(importlib.util.find_spec(x) for x in ('torch', 'skops')), 'trainer')
    def test_value_error_after_batch_commit_or_unknown_outcome_never_unlocks_resubmit(self):
        self.to_evaluation()
        save = storage.save_trials_batch

        def lost(*args, **kwargs):
            save(*args, **kwargs)
            raise ValueError('response lost')

        with (
            patch.object(storage, 'save_trials_batch', side_effect=lost),
            self.assertRaisesRegex(ValueError, 'response lost'),
        ):
            self.step(egress=True, billing=True)
        self.current = self.call('list')['runs'][0]
        self.assertEqual(self.current['state'], 'pending')
        self.assertNotIn('rejected', self.current['attempts'][-1])
        with patch.object(commands, 'submit', side_effect=AssertionError):
            with patch.object(commands, 'reconcile', return_value=dict(state='unknown', ids=[])):
                self.assertEqual(self.step('refresh')['state'], 'pending')
            with self.assertRaises(ValueError):
                self.step(egress=True, billing=True)
            self.step('refresh')
        (experiment,) = storage.all_of('experiments')
        self.assertEqual(self.current['attempts'][-1]['id'], experiment['id'])

    def completed_preview(self):
        from dataforge.training import run

        self.create()
        for next_step in ('train_set', 'test_set', 'train'):
            self.assertEqual(self.step()['step'], next_step)
        self.step()
        ident = self.q.claim('cpu')
        self.q.finish(ident, 'stopped')
        self.assertEqual(self.step('refresh')['state'], 'failed')
        self.step('retry')
        ident = self.q.claim('cpu')
        artifact, validation = run.train(*self.q.inputs(ident), lambda metrics: None)
        self.q.finish(ident, 'done', artifact, validation)
        self.assertEqual(self.step('refresh')['step'], 'test')
        with (
            patch.object(self.q, 'evaluate', side_effect=ValueError('offline')),
            self.assertRaises(ValueError),
        ):
            self.step()
        self.current = self.call('list')['runs'][0]
        self.assertEqual(self.current['state'], 'failed')
        self.step('retry')
        with self.q.open(True) as db:
            token = db.execute('SELECT id FROM previews').fetchone()[0]
            db.execute("UPDATE previews SET status='running' WHERE id=?", (token,))
        checks.inspect(self.q, token)
        return token

    def to_evaluation(self):
        self.completed_preview()
        self.assertEqual(self.step('refresh')['step'], 'evaluate')
        with self.assertRaises(ValueError):
            self.step()
        self.assertFalse(storage.all_of('experiments'))

    @unittest.skipUnless(all(importlib.util.find_spec(x) for x in ('torch', 'skops')), 'trainer')
    def test_expired_preview_can_retry_only_the_test_before_worker_cleanup(self):
        token = self.completed_preview()
        previous = self.current['results'].copy()
        with self.q.open(True) as db:
            db.execute('UPDATE previews SET created=created-? WHERE id=?', (checks.RETENTION + 1, token))
        with patch.object(self.q, 'evaluate', side_effect=AssertionError):
            result = self.step('refresh')
        self.assertEqual(result['state'], 'failed')
        self.assertEqual(result['step'], 'test')
        self.assertEqual(result['attempts'][-1]['reason'], 'expired')
        self.assertEqual(result['results'], previous)
        self.assertEqual(self.step('retry')['state'], 'pending')
        retry = self.current['attempts'][-1]['id']
        self.assertNotEqual(retry, token)
        with self.q.open() as db:
            self.assertFalse(db.execute('SELECT 1 FROM assessments').fetchone())
            self.assertEqual([r[0] for r in db.execute('SELECT id FROM previews')], [retry])
            self.assertEqual(db.execute('SELECT count(*) FROM jobs WHERE status="done"').fetchone()[0], 1)
        self.assertFalse(storage.all_of('experiments'))

    @unittest.skipUnless(all(importlib.util.find_spec(x) for x in ('torch', 'skops')), 'trainer')
    def test_mismatched_dataset_result_is_not_saved(self):
        token = self.completed_preview()
        with self.q.open(True) as db:
            db.execute(
                "UPDATE previews SET result=json_set(result,'$.evaluation.dataset_id',?) WHERE id=?",
                (self.current['results']['train_set'], token),
            )
        result = self.step('refresh')
        self.assertEqual(result['state'], 'failed')
        self.assertEqual(result['step'], 'test')
        self.assertEqual(result['attempts'][-1]['reason'], 'mismatch')
        self.assertNotIn('test', result['results'])
        with self.q.open() as db:
            self.assertFalse(db.execute('SELECT 1 FROM assessments').fetchone())
        self.assertFalse(storage.all_of('experiments'))

    @unittest.skipUnless(all(importlib.util.find_spec(x) for x in ('torch', 'skops')), 'trainer')
    def test_expired_session_cannot_persist_preview_on_refresh(self):
        token = self.completed_preview()
        row = self.current
        with self.assertRaises(Denied):
            pipelines.request(
                self.ctx,
                self.q,
                dict(self.base, action='refresh', id=row['id'], epoch=row['epoch']),
                current=lambda: False,
            )
        self.assertEqual(self.call('list')['runs'][0], row)
        with self.q.open() as db:
            self.assertFalse(db.execute('SELECT 1 FROM assessments').fetchone())
        self.assertEqual(self.step('refresh')['results']['test'], token)
        self.assertFalse(storage.all_of('experiments'))

    @unittest.skipUnless(all(importlib.util.find_spec(x) for x in ('torch', 'skops')), 'trainer')
    def test_saved_report_survives_lost_refresh_and_expired_preview(self):
        token = self.completed_preview()
        with (
            patch.object(pipelines, '_save', side_effect=ConnectionError),
            self.assertRaises(ConnectionError),
        ):
            self.step('refresh')
        with self.q.open(True) as db:
            db.execute('DELETE FROM previews WHERE id=?', (token,))
            self.assertEqual([r[0] for r in db.execute('SELECT id FROM assessments')], [token])
        with patch.object(self.q, 'evaluate', side_effect=AssertionError):
            result = self.step('refresh')
        self.assertEqual(result['step'], 'evaluate')
        self.assertEqual(result['results']['test'], token)
        self.assertFalse(storage.all_of('experiments'))

    def exercise(self):
        from dataforge.evaluation import engine, experiments
        from dataforge.models import client

        self.to_evaluation()
        original = commands.submit

        def lost(*args, **kw):
            original(*args, **kw)
            raise ConnectionError

        with patch.object(commands, 'submit', side_effect=lost), self.assertRaises(ConnectionError):
            self.step(egress=True, billing=True)
        self.current = self.call('list')['runs'][0]
        with self.assertRaises(ValueError):
            self.step(egress=True, billing=True)
        self.step('refresh')
        (exp,) = storage.all_of('experiments')
        storage.patch('experiments', exp['id'], dict(status='interrupted'))
        self.assertEqual(self.step('refresh')['state'], 'interrupted')
        with patch.object(commands, 'submit', side_effect=AssertionError):
            with self.assertRaises(ValueError):
                self.step('retry', egress=True, billing=True)
            with self.assertRaises(ValueError):
                self.step('cancel')
            self.assertEqual(self.step('refresh')['state'], 'interrupted')
            self.assertEqual(storage.get('experiments', exp['id'])['status'], 'interrupted')
            experiments.resume(exp['id'])
            self.assertEqual(self.step('refresh')['state'], 'pending')
            self.assertEqual(self.current['attempts'][-1]['id'], exp['id'])
        answer = dict(
            role='assistant',
            content=json.dumps(dict(database='main', query='SELECT SUM(price) FROM records')),
        )
        results = []
        with patch.object(
            client, 'api_call', return_value=(answer, dict(prompt_tokens=5, completion_tokens=3))
        ) as call:
            engine.run_block(exp, exp['manifest']['datasets'], set(), results)
            self.assertEqual(call.call_count, 1)
        self.assertEqual([r['passed'] for r in results], [True])
        storage.patch('experiments', exp['id'], dict(status='completed'))
        self.assertEqual(self.step('refresh')['state'], 'done')
        with self.assertRaises(ValueError):
            self.step(egress=True, billing=True)
        self.assertEqual(len(storage.all_of('experiments')), 1)
