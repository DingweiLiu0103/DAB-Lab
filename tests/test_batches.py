"""End-to-end batch tests with isolated credentials, real SQL, and simulated LLM replies."""

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from dataforge import storage as s
from dataforge.datasets import official_dab
from dataforge.evaluation import engine, experiments, grading, python_runtime
from dataforge.models import client
from dataforge.reports import offline_report, verify_report
from dataforge.web import server as app


def tool_call(name, **kwargs):
    return {
        'role': 'assistant',
        'content': None,
        'tool_calls': [
            {'id': s.uid(), 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(kwargs)}}
        ],
    }


def mock_model(model, messages, tools=None, *args, **kwargs):
    select = "SELECT SUM(amount) FROM orders WHERE status='paid'"
    usage = {'prompt_tokens': 10, 'completion_tokens': 10}
    if tools is None:
        if messages[-1]['content'] == engine.PLAN_PROMPT:
            return {'role': 'assistant', 'content': 'Sum paid orders'}, usage
        return {'role': 'assistant', 'content': json.dumps({'database': 'retail', 'query': select})}, usage
    n = sum(m['role'] == 'tool' for m in messages)
    if n == 0:
        return tool_call('query_db', database='retail', query=select), usage
    if n == 1 and any(t['function']['name'] == 'execute_python' for t in tools):
        return tool_call('execute_python', code="print(results[0]['rows'][0][0])"), usage
    return tool_call('return_answer', answer=470 if model['id'] == 'default' else 471), usage


class BatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.object(s, 'DATA', Path(temp.name)))
        s.seed()
        base = s.patch('models', 'default', {'secret': s.protect('testing-only'), 'version': 'v1'})
        s.put('models', {**base, 'id': 'b', 'name': 'Model B', 'model': 'Model-B', 'version': 'v2'})
        self.spec = {
            'name': 'batch',
            'model_ids': ['default', 'b'],
            'dataset_ids': ['demo-retail'],
            'task_ids': {'demo-retail': ['revenue']},
            'architectures': ['single', 'react', 'plan'],
            'repeats': 2,
            'python_tool': True,
        }

    def test_default_and_explicit_loop_limits(self):
        spec = {**self.spec, 'architectures': ['react'], 'python_tool': False}
        for extra, expected in [
            ({}, None),
            ({'max_steps': None}, None),
            ({'max_steps': ''}, None),
            ({'max_steps': 75}, 75),
        ]:
            row = experiments.create_batch({**spec, **extra})['experiments'][0]
            self.assertEqual(row['config']['max_steps'], expected)
            self.assertEqual(row['config']['trial_timeout'], 600)
            self.assertEqual(s.get('experiments', row['id'])['manifest']['max_steps'], expected)
        for invalid in [0, -1, True, 1.5, '2.2']:
            with self.assertRaises(ValueError):
                experiments.create_batch({**spec, 'max_steps': invalid})

    def test_128_concurrent_trials_grade_the_same_calls(self):
        dataset = s.get('datasets', 'demo-retail')
        dataset['tasks'] = [dict(dataset['tasks'][0], id=str(i)) for i in range(8)]
        s.put('datasets', dataset)
        item = experiments.create_experiment(
            {
                **self.spec,
                'architecture': 'single',
                'model_ids': ['default'],
                'task_ids': {},
                'repeats': 16,
                'concurrency': 128,
                'python_tool': False,
            }
        )
        exp = s.get('experiments', item['id'])
        active, _ = engine.verified_block(exp, set())
        gate = threading.Barrier(128, timeout=30)

        def reply(*args, **kwargs):
            gate.wait()
            return mock_model(*args, **kwargs)

        with patch.object(client, 'api_call', side_effect=reply) as calls:
            engine.run_block(exp, active, set(), [])
        detail = experiments.public_experiment(s.get('experiments', item['id']), True)
        metrics = detail['performance']['default']
        self.assertEqual(calls.call_count, 128)
        self.assertEqual(metrics['peak'], 128)
        self.assertEqual(metrics['success'], 128)
        self.assertEqual(metrics['output_tokens'], 1280)
        self.assertGreater(metrics['output_tps'], 0)
        self.assertEqual(detail['stats']['passed'], 128)
        self.assertEqual(detail['stats']['pass1'], 1)

    def test_request_metrics_across_blocks(self):
        row = dict(model_id='m', status='completed', timing_block='a', block_elapsed=3)
        rows = [
            dict(row, request_intervals=[(0, 1, True), (1, 2, False)]),
            dict(row, request_intervals=[(0.5, 2.5, True)]),
            dict(row, timing_block='b', block_elapsed=1, request_intervals=[(0, 0.75, True)]),
        ]
        self.assertEqual(
            grading.performance(rows)['m'],
            {
                'elapsed': 4,
                'success': 3,
                'failed': 1,
                'rps': 0.75,
                'peak': 2,
                'input_tokens': None,
                'output_tokens': None,
                'output_tps': None,
                'trials_per_second': 0.75,
                'mean_ms': 1250,
                'p95_ms': 2000,
            },
        )
        self.assertEqual(grading.performance([{}]), {})

    def test_parallel_limit_and_cancel(self):
        spec = {**self.spec, 'architectures': ['single'], 'repeats': 3, 'python_tool': False}
        for value in [0, -2, 1.5, True, '3', 129]:
            with self.assertRaises(ValueError):
                experiments.create_batch({**spec, 'concurrency': value})
        for cancel in (False, True):
            item = experiments.create_batch({**spec, 'concurrency': 2})['experiments'][0]
            ident = item['id']
            calls = []
            peak = []

            def at_limit():
                peak.append(len(engine.live_trials(ident, True)))
                if cancel:
                    experiments.cancel(ident)

            gate = threading.Barrier(2, action=at_limit, timeout=5)

            def reply(*args, **kwargs):
                calls.append(1)
                gate.wait()
                return mock_model(*args, **kwargs)

            class QueueEmpty(Exception):
                pass

            with (
                patch.object(engine.WAKE, 'wait', side_effect=QueueEmpty),
                patch.object(client, 'api_call', side_effect=reply),
            ):
                with self.assertRaises(QueueEmpty):
                    engine.work_loop()
            exp = s.get('experiments', ident)
            self.assertEqual(exp['status'], 'cancelled' if cancel else 'completed', exp.get('error'))
            self.assertEqual(exp['manifest']['concurrency'], 2)
            self.assertEqual(peak, [2] if cancel else [2, 2, 2])
            self.assertEqual(len(calls), 2 if cancel else 6)
            self.assertEqual(len({(r['model_id'], r['repeat']) for r in exp['results']}), len(calls))
            self.assertEqual(exp['stats']['completed'], len(calls))
            self.assertEqual(engine.live_trials(ident), 0)

    def drain(self):
        class QueueEmpty(Exception):
            pass

        with (
            patch.object(engine.WAKE, 'wait', side_effect=QueueEmpty),
            patch.object(client, 'api_call', side_effect=mock_model),
        ):
            with self.assertRaises(QueueEmpty):
                engine.work_loop()

    def open_server(self):
        server = app.Server(('127.0.0.1', 0), app.Handler)
        self.cookie = server.accounts.authenticate(
            'setup',
            dict(username='lab', password='test batch password', code=server.accounts.code.read_text()),
            None,
        ).split(';')[0]
        self.base = 'http://127.0.0.1:' + str(server.server_port)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def http(self, path, payload=None):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={'Content-Type': 'application/json', 'X-DAB-Client': 'web', 'Cookie': self.cookie},
        )
        with urllib.request.urlopen(req, timeout=15) as response:
            data = response.read().decode()
            self.assertNotIn('testing-only', data)
            self.assertNotIn('"secret"', data)
            return json.loads(data)

    def test_staged_batch_freezes_scope_and_releases_queue(self):
        # A managed run waits for installation, without blocking unrelated experiments.
        import copy

        def fixture(key):
            ds = copy.deepcopy(s.get('datasets', 'demo-retail'))
            ds.update(id=key, source='dab-official', revision=official_dab.PINNED_COMMIT)
            ds['tasks'] = ds['tasks'][:1]
            return ds

        datasets = [fixture('a'), fixture('b')]
        body = {
            **self.spec,
            'model_ids': ['default'],
            'repeats': 1,
            'architectures': ['react'],
            'dataset_ids': ['a', 'b'],
            'task_ids': {},
            'python_tool': False,
        }
        with patch.object(
            official_dab, 'planned_catalog', return_value=(datasets, engine.db_fingerprints(datasets))
        ):
            with self.assertRaises(ValueError):
                experiments.create_batch({**body, 'provision_all': True})
            with self.assertRaises(ValueError):
                experiments.create_batch({**body, 'dataset_ids': ['a']}, provision_all=True)
            ident = experiments.create_batch(body, provision_all=True)['experiments'][0]['id']
        grade = grading.grade_result(
            s.get('datasets', 'demo-retail'), datasets[0]['tasks'][0], 470, 'completed'
        )
        with (
            patch.object(engine, 'grade_result', return_value=grade),
            patch.object(official_dab, 'verify_dataset') as verify,
        ):
            with patch.object(engine, 'ready_ids', return_value={'a'}):
                self.drain()
                item = s.get('experiments', ident)
                self.assertEqual(item['waiting_for'], ['b'])
                self.assertEqual(item['total'], 2)
                self.assertEqual(item['status'], 'queued')
                self.assertEqual(len(item['results']), 1)
                normal = experiments.create_batch({**self.spec, 'architectures': ['single']})['experiments'][
                    0
                ]['id']
                self.drain()
                self.assertEqual(s.get('experiments', normal)['status'], 'completed')
            with patch.object(engine, 'ready_ids', return_value={'a', 'b'}):
                self.drain()
            self.assertEqual(verify.call_count, 2)
            final = s.get('experiments', ident)
            self.assertEqual(final['status'], 'completed')
            self.assertEqual([r['dataset_id'] for r in final['results']], ['a', 'b'])
            self.assertEqual(item['protocol_hash'], final['protocol_hash'])

    def test_form_must_match_the_reviewed_records(self):
        def snapshots():
            state = app.state()
            return {
                kind: {r['id']: r.get('snapshot_id') for r in state[kind]} for kind in ('models', 'datasets')
            }

        before = snapshots()
        s.patch('models', 'default', {'version': 'v2'})
        with self.assertRaisesRegex(ValueError, '模型'):
            experiments.create_batch(dict(self.spec, snapshots=before))
        with self.assertRaisesRegex(ValueError, '模型'):
            experiments.create_benchmark(
                dict(
                    id='default',
                    snapshots={'models': {'default': before['models']['default']}, 'datasets': {}},
                )
            )
        before = snapshots()
        ds = s.get('datasets', 'demo-retail')
        ds['tasks'][0]['expected'] = 471
        s.put('datasets', ds)
        with self.assertRaisesRegex(ValueError, '题集'):
            experiments.create_batch(dict(self.spec, snapshots=before))
        self.assertFalse(s.history())
        current = snapshots()
        batch = experiments.create_batch(dict(self.spec, snapshots=current))
        self.assertEqual(len(batch['experiments']), 3)
        self.assertNotIn('snapshots', batch['experiments'][0]['config'])

    def test_same_submission_is_atomic_and_recoverable(self):
        self.open_server()
        for path, spec in (
            ('/api/batches', self.spec),
            ('/api/models/benchmark', {'action': 'start', 'id': 'default'}),
        ):
            with self.subTest(path=path):
                token = s.uid()
                request = dict(spec, submission_id=token)
                with ThreadPoolExecutor(2) as pool:
                    a, b = list(pool.map(lambda _: self.http(path, request), range(2)))
                self.assertEqual(a['id'], b['id'])
                ids = [e['id'] for e in a.get('experiments', [a])]
                s.init()
                self.assertEqual(self.http('/api/submissions/' + token)['experiment_ids'], ids)
                with self.assertRaises(urllib.error.HTTPError) as conflict:
                    self.http(path, dict(request, name='different'))
                self.assertEqual(conflict.exception.code, 400)
                for ident in ids:
                    experiments.cancel(ident)
                experiments.delete_experiments(ids)
                with self.assertRaises(urllib.error.HTTPError):
                    self.http(path, request)
                self.assertFalse(s.history())
                self.assertNotEqual(self.http(path, dict(request, submission_id=s.uid()))['id'], a['id'])
                for row in s.history():
                    experiments.cancel(row['id'])
                experiments.delete_experiments([row['id'] for row in s.history()])

    def test_round_trip_three_architectures_two_models(self):
        self.open_server()
        batch = self.http('/api/batches', self.spec)
        self.assertEqual(len(batch['experiments']), 3)
        ids = [e['id'] for e in batch['experiments']]
        self.assertEqual([e['config']['python_tool'] for e in batch['experiments']], [False, True, True])
        self.drain()
        history = self.http('/api/state')['experiments']
        self.assertTrue(all(e['status'] == 'completed' and e['stats']['completed'] == 4 for e in history))
        self.assertTrue(all('results' not in e for e in history))
        details = self.http('/api/experiments/' + ids[1])
        self.assertEqual(details['performance']['default']['success'], 6)
        self.assertEqual([r['model_id'] for r in details['results']], ['default', 'b', 'b', 'default'])
        for row in details['results']:
            calc = next(e for e in row['trace'] if e.get('name') == 'execute_python')
            self.assertEqual(float(calc['result']['stdout'].strip()), 470)
        report = self.http('/api/reports', {'experiment_ids': ids, 'baseline_id': 'default'})
        self.assertEqual(len(report['groups']), 3)
        self.assertEqual(len(report['architecture_pairs']), 6)
        for group in report['groups']:
            self.assertTrue(group['complete'])
            self.assertEqual(group['models'][0]['performance']['peak'], 1)
            self.assertEqual(group['pairs'][0]['delta'], 0 if group['architecture'] == 'single' else -1)
            self.assertEqual(group['pairs'][0]['decision'], 'insufficient')

    def test_validation_and_cancellation_are_batch_wide(self):
        for changes in [
            {'architectures': ['react', 'other']},
            {'architectures': ['plan', 'plan']},
            {'task_ids': {'demo-retail': ['revenue', 'bogus']}},
            {'model_ids': ['default', 'default']},
            {'repeats': 0},
            {'task_ids': {'unselected': ['revenue']}},
        ]:
            with self.assertRaises(ValueError):
                experiments.create_batch({**self.spec, **changes})
        self.assertFalse(s.history())
        batch = experiments.create_batch(self.spec)
        self.assertEqual(experiments.cancel(batch['id'], True)['count'], 3)
        self.assertTrue(all(e['status'] == 'cancelled' for e in s.history()))
        with self.assertRaises(ValueError):
            experiments.resume(batch['experiments'][0]['id'])

    def test_offline_report_escapes_answers_and_omits_private_data(self):
        batch = experiments.create_batch(
            {**self.spec, 'architectures': ['single'], 'name': '<script>title</script>'}
        )
        path = s.DATA / 'summary'
        with self.assertRaises(ValueError):
            offline_report.export(batch['id'], path)
        self.drain()
        offline_report.export(batch['id'], path)
        text = path.with_suffix('.html').read_text(encoding='utf-8')
        raw = path.with_suffix('.json').read_text(encoding='utf-8')
        self.assertNotIn('<script>', text)
        self.assertIn('&lt;script&gt;title', text)
        self.assertNotIn('testing-only', text + raw)
        self.assertNotIn('base_url', text + raw)
        self.assertEqual(len(json.loads(raw)['groups'][0]['models']), 2)

    def test_interrupted_resumes_without_duplicate_paid_calls(self):
        exp = experiments.create_batch({**self.spec, 'architectures': ['single'], 'model_ids': ['default']})[
            'experiments'
        ][0]
        ident = exp['id']
        original = {
            'id': 'prior',
            'model_id': 'default',
            'dataset_id': 'demo-retail',
            'task_id': 'revenue',
            'repeat': 0,
            'passed': True,
            'status': 'completed',
        }
        s.save_trial(ident, original, grading.stats([original]))
        s.patch('experiments', ident, {'status': 'interrupted'})
        experiments.resume(ident)
        self.drain()
        result = s.get('experiments', ident)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(len(result['results']), 2)
        self.assertEqual(result['results'][0]['id'], 'prior')
        self.assertEqual(result['results'][1]['repeat'], 1)

    def test_same_protocol_after_registration_but_not_changed_question(self):
        original = experiments.create_batch(self.spec)
        ds = s.patch('datasets', 'demo-retail', {'created_at': s.now()})
        copy = experiments.create_batch(self.spec)
        ds['tasks'][0]['question'] += ' Changed'
        s.put('datasets', ds)
        edited = experiments.create_batch(self.spec)
        for a, b, c in zip(original['experiments'], copy['experiments'], edited['experiments']):
            self.assertEqual(a['protocol_hash'], b['protocol_hash'])
            self.assertNotEqual(a['protocol_hash'], c['protocol_hash'])

    def test_restricted_calculation_and_no_shared_session(self):
        res = python_runtime.calculate('import statistics\nx = statistics.mean([3,5])\nx', [])
        self.assertEqual(res['value'], 4)
        for code in ['x', 'open("test.txt")', 'import os\nos.environ', 'import socket']:
            with self.assertRaises(Exception):
                python_runtime.calculate(code, [])

    def test_strict_grade_is_secondary(self):
        t = {
            'id': 'query1',
            'official_ref': {'commit': official_dab.PINNED_COMMIT, 'dataset': 'stockindex', 'task': 'query1'},
        }
        score = grading.grade_result(
            {'source': 'dab-official'}, t, [{'Index': '399001.SZ', 'value': 0.02}], 'completed'
        )
        self.assertTrue(score['official_passed'])
        self.assertTrue(score['passed'])
        self.assertFalse(score['strict_passed'])
        t['official_ref']['task'] = 'query3'
        self.assertIsNone(grading.strict_official(t, 'anything', 'completed'))

    def test_model_versions_and_key_scope(self):
        self.open_server()
        previous = s.public_model(s.get('models', 'default'))
        updated = self.http('/api/models', {**previous, 'version': '2026-12'})
        self.assertTrue(updated['has_key'])
        self.assertEqual(updated['version'], '2026-12')
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.http('/api/models', {**updated, 'base_url': 'https://example.com/v1'})
        self.assertEqual(err.exception.code, 400)

    def test_offline_audit_detects_score_and_scope_changes(self):
        dataset = 'dab-stockindex-' + official_dab.PINNED_COMMIT[:12]
        ref = {'commit': official_dab.PINNED_COMMIT, 'dataset': 'stockindex', 'task': 'query1'}
        trial = {'official_ref': ref, 'id': 'query1'}
        digest = official_dab.evaluate(trial, '399001.SZ')['validator_sha256']
        row = {
            'experiment_id': 'a',
            'model_id': 'default',
            'dataset_id': dataset,
            'task_id': 'query1',
            'repeat': 0,
            'status': 'completed',
            'answer': '399001.SZ',
            'official_passed': True,
            'strict_passed': True,
            'official_ref': ref,
            'validator_sha256': digest,
        }
        m = {
            'experiment_id': 'a',
            'model_id': 'default',
            'scored': 1,
            'passed': 1,
            'official_scored': 1,
            'strict_passed': 1,
            'strict_scored': 1,
            'pass1': 1,
        }
        doc = {
            'groups': [
                {
                    'complete': True,
                    'models': [m],
                    'repeats': 1,
                    'scope': [{'id': dataset, 'task_ids': ['query1']}],
                }
            ],
            'official_trials': [row],
        }
        self.assertEqual(verify_report.verify(doc), 1)
        item = {'dataset_id': dataset, 'task_id': 'query1', 'scores': [1]}
        m['questions'] = [item]
        self.assertEqual(verify_report.verify(doc), 1)
        for invalid in ([0], [True], [1, 0], [], [None]):
            m['questions'] = [{**item, 'scores': invalid}]
            with self.assertRaises(ValueError):
                verify_report.verify(doc)
        m['questions'] = [item]
        for change in (
            {'answer': 'wrong'},
            {'repeat': 1},
            {'validator_sha256': 'changed'},
            {'strict_passed': False},
        ):
            with self.assertRaises(ValueError):
                verify_report.verify({**doc, 'official_trials': [{**row, **change}]})


if __name__ == '__main__':
    unittest.main()
