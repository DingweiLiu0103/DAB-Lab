"""Dispatch guards must survive concurrency, cancellation and process restarts."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dataforge import storage as s
from dataforge.evaluation import engine, experiments
from dataforge.models import client
from dataforge.reports import analysis_report
from tests.test_batches import mock_model


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(s, 'DATA', Path(self.enterContext(tempfile.TemporaryDirectory()))))
        self.enterContext(patch.dict(os.environ, {'DATAFORGE_API_KEY': 'fixture-key'}))
        s.seed()
        self.spec = dict(
            model_ids=['default'],
            dataset_ids=['demo-retail'],
            task_ids={'demo-retail': ['revenue']},
            architectures=['react'],
            repeats=1,
        )

    def run_queue(self, response=mock_model):
        class Empty(Exception):
            pass

        with (
            patch.object(engine.WAKE, 'wait', side_effect=Empty),
            patch.object(client, 'api_call', side_effect=response) as calls,
        ):
            with self.assertRaises(Empty):
                engine.work_loop()
            return calls.call_count

    def get(self, item):
        return s.get('experiments', item['id'])

    def test_cancelled_queue_head_does_not_block_the_next_experiment(self):
        for delete in (False, True):
            with self.subTest(delete=delete):
                first, second = experiments.create_batch(
                    {**self.spec, 'architectures': ['react', 'single'], 'max_batch_calls': 1}
                )['experiments']
                # Freeze the worker between listing the queue and claiming its head.
                listed = engine.runnable_queue()
                self.assertEqual(listed[0]['id'], first['id'])
                experiments.cancel(first['id'])
                if delete:
                    experiments.delete_experiments([first['id']])
                with patch.object(
                    engine, 'runnable_queue', side_effect=[listed, engine.runnable_queue(), []]
                ):
                    self.assertEqual(self.run_queue(), 1)
                self.assertEqual(self.get(second)['status'], 'completed')
                self.assertEqual(s.batch_calls(second), 1)

    def test_failed_final_request_supersedes_previous_length_signal(self):
        item = experiments.create_batch(self.spec)['experiments'][0]
        partial = (
            {'role': 'assistant', 'content': 'partial'},
            {'prompt_tokens': 1, 'completion_tokens': 2, 'finish_reason': 'length'},
        )
        self.assertEqual(self.run_queue([partial, ValueError('模型接口 HTTP 503')]), 2)
        run = self.get(item)
        model = analysis_report.build_report([run])['groups'][0]['models'][0]
        self.assertEqual(model['failures'], {'模型接口': 1})
        self.assertEqual(model['model_calls'], 2)
        self.assertIsNone(model['cost'])
        question = analysis_report.question_scores(run, 'default')['demo-retail', 'revenue']
        self.assertEqual(question['errors'], {0: '模型接口'})

    def test_concurrent_reservations_and_remaining_architectures(self):
        with patch.object(s, 'now', return_value='2026-01-01T00:00:00+00:00'):
            batch = experiments.create_batch(
                {
                    **self.spec,
                    'architectures': ['single', 'react', 'plan'],
                    'thinking_mode': 'compare',
                    'concurrency': 8,
                    'repeats': 10,
                    'max_batch_calls': 13,
                }
            )
        self.assertEqual(self.run_queue(), 13)
        runs = [self.get(e) for e in batch['experiments']]
        self.assertEqual(sum(r['stats']['scored'] for r in runs), 13)
        self.assertTrue(all(s.batch_calls(r) == 13 for r in runs))
        self.assertTrue(all(r['manifest']['max_batch_calls'] == 13 for r in runs))
        self.assertTrue(all(r['status'] == 'failed' for r in runs[1:]))
        blocked = [r for exp in runs for r in exp['results'] if r.get('budget_stop')]
        self.assertTrue(blocked)
        self.assertTrue(all(r['passed'] is None and not r['request_intervals'] for r in blocked))
        experiments.delete_experiments([runs[0]['id']])
        self.assertEqual(s.batch_calls(runs[-1]), 13)
        experiments.delete_experiments([r['id'] for r in runs[1:]])
        self.assertIsNone(s.batch_calls(runs[-1]))

    def test_interruption_preserves_an_in_flight_reservation(self):
        item = experiments.create_experiment({**self.spec, 'architecture': 'react', 'max_batch_calls': 2})
        self.assertTrue(s.reserve_call(item))
        s.patch('experiments', item['id'], {'status': 'interrupted'})
        s.init()
        experiments.resume(item['id'])
        self.assertEqual(self.run_queue(), 1)
        result = self.get(item)
        self.assertEqual(s.batch_calls(result), 2)
        self.assertEqual(result['results'][0]['budget_stop'], 'batch_calls')
        self.assertIsNone(result['stats']['pass1'])

    def test_failure_does_not_release_a_call(self):
        item = experiments.create_experiment(
            {**self.spec, 'architecture': 'single', 'repeats': 2, 'max_batch_calls': 1}
        )
        self.assertEqual(self.run_queue(ValueError('HTTP 503')), 1)
        result = self.get(item)
        self.assertEqual(s.batch_calls(result), 1)
        self.assertEqual(result['stats']['scored'], 1)
        self.assertFalse(result['stats']['usage_known'])

    def test_token_cutoff_missing_usage_and_final_answer(self):
        for cutoff, known, expected in [
            (20, True, 'trial_tokens'),
            (21, True, None),
            (90, False, 'unknown_usage'),
        ]:

            def reply(*args, **kwargs):
                message, usage = mock_model(*args, **kwargs)
                return message, usage if known else {}

            item = experiments.create_batch({**self.spec, 'max_trial_tokens': cutoff})['experiments'][0]
            self.assertEqual(self.run_queue(reply), 1 if expected else 2)
            exp = self.get(item)
            result = exp['results'][0]
            self.assertEqual(result.get('budget_stop'), expected)
            self.assertEqual(result['passed'], None if expected else True)
            self.assertEqual(result['usage_known'], known)
            metrics = analysis_report.build_report([exp])['groups'][0]['models'][0]
            if expected:
                self.assertEqual(metrics['scored'], 0)
                self.assertIn(metrics['questions'][0]['errors'][0], ('预算停止', '用量未知'))
            else:
                self.assertEqual(exp['status'], 'completed')

    def test_counters_are_opt_in_and_reject_invalid_values(self):
        for key in ('max_trial_tokens', 'max_batch_calls'):
            for val in [True, -2, 0, 1.5, '2', 2**31]:
                with self.assertRaises(ValueError):
                    experiments.create_batch({**self.spec, key: val})
        item = experiments.create_batch(self.spec)['experiments'][0]
        self.assertEqual(self.run_queue(), 2)
        self.assertNotIn('max_batch_calls', self.get(item)['manifest'])
