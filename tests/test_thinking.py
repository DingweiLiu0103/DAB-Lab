import json
import os
import tempfile
import threading
import unittest
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from dataforge import storage as s
from dataforge.datasets import invoice
from dataforge.evaluation import engine, experiments
from dataforge.reports import analysis_report, offline_report, summary_report
from tests.fixtures import make_invoices


class ThinkingTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(s, 'DATA', Path(root)))
        self.enterContext(patch.dict(os.environ, {'DATAFORGE_API_KEY': 'local-stub'}))
        s.seed()
        self.body = dict(
            model_ids=['default'],
            architectures=['single'],
            dataset_ids=['demo-retail'],
            task_ids={'demo-retail': ['revenue']},
            thinking_mode='compare',
            repeats=1,
        )
        self.requests = []
        self.reject = False
        self.unknown = False
        fixture = self

        class Stub(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                fixture.requests.append(req)
                if fixture.reject:
                    self.send_error(422)
                    return
                on = req.get('chat_template_kwargs', req).get('enable_thinking')
                usage = {'prompt_tokens': 10, 'completion_tokens': 20}
                if not fixture.unknown:
                    usage['completion_tokens_details'] = {'reasoning_tokens': 6 if on else 0}
                sql = 'SELECT 470' if on else 'SELECT 0'
                content = json.dumps({'database': 'retail', 'query': sql})
                msg = {'role': 'assistant', 'content': content}
                if on and not fixture.unknown:
                    msg.update(
                        content='<think>private trace</think>' + content, reasoning_content='private trace'
                    )
                if req.get('tools'):
                    msg['tool_calls'] = [
                        {
                            'id': 'call',
                            'type': 'function',
                            'function': {
                                'name': 'return_answer',
                                'arguments': json.dumps({'answer': 470 if on else 0}),
                            },
                        }
                    ]
                response = json.dumps(
                    {'choices': [{'message': msg, 'finish_reason': 'stop'}], 'usage': usage}
                ).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(response)

        server = self.enterContext(HTTPServer(('127.0.0.1', 0), Stub))
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        s.patch(
            'models',
            'default',
            {
                'base_url': f'http://127.0.0.1:{server.server_port}/v1',
                'price_configured': True,
                'input_price': 1,
                'output_price': 2,
            },
        )

    def execute(self, **overrides):
        batch = experiments.create_batch({**self.body, **overrides})
        with patch.object(engine.WAKE, 'wait', side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                engine.work_loop()
        return [s.get('experiments', e['id']) for e in batch['experiments']]

    def test_modes_by_architecture(self):
        runs = self.execute(architectures=['single', 'react', 'plan'])
        self.assertEqual(len(runs), 6)
        self.assertEqual(len({e['protocol_hash'] for e in runs}), 6)
        self.assertEqual(len(self.requests), 8)
        self.assertEqual(sum(r['chat_template_kwargs']['enable_thinking'] for r in self.requests), 4)
        self.assertTrue(all(e['status'] == 'completed' for e in runs))
        for e in runs:
            row = e['results'][0]
            calls = 2 if e['config']['architecture'] == 'plan' else 1
            on = e['config']['thinking_mode'] == 'on'
            self.assertIs(row['passed'], on)
            self.assertEqual(row['reasoning_tokens'], 6 * calls if on else 0)
            self.assertEqual(row['tokens'], 30 * calls)
            self.assertAlmostEqual(row['cost'], 50 * calls / 1e6)
            self.assertNotIn('private trace', json.dumps(e))
        report = analysis_report.build_report(runs)
        self.assertEqual(len(report['groups']), 6)
        self.assertEqual(len(report['architecture_pairs']), 6)
        self.assertEqual(len(report['thinking_pairs']), 3)
        for pair in report['thinking_pairs']:
            self.assertEqual(pair['delta'], 1)
            self.assertEqual(pair['avg_tokens_delta'], 0)
            self.assertEqual(pair['wins'], 1)
            self.assertTrue(pair['signals_consistent'])
        self.assertNotIn('private trace', json.dumps(self.requests))
        html = offline_report.render(runs, offline_report.build(runs))
        self.assertIn('开启思考', html)
        self.assertIn('关闭思考', html)

    def test_subsecond_timings_in_reports(self):
        runs = self.execute()
        for run in runs:
            on = run['config']['thinking_mode'] == 'on'
            run['results'][0]['seconds'] = 0.652 if on else 0.351
        report = offline_report.build(runs)
        self.assertAlmostEqual(report['thinking_pairs'][0]['avg_seconds_delta'], 0.301)
        full = offline_report.render(runs, report)
        summary = summary_report.render(summary_report.build(report))
        for seconds in ('0.351', '0.652'):
            self.assertGreaterEqual(full.count(seconds + ' 秒'), 2)
            self.assertIn(seconds, summary)
        self.assertEqual(offline_report.seconds_value(None), '—')
        self.assertEqual(offline_report.seconds_value(12.34), '12.3')

    def test_explicit_format_default_and_rejection(self):
        self.execute(thinking_mode='default')
        self.assertFalse({'chat_template_kwargs', 'enable_thinking'} & self.requests[0].keys())
        self.execute(thinking_mode='off', thinking_api='direct')
        self.assertIs(self.requests[-1]['enable_thinking'], False)
        self.assertNotIn('chat_template_kwargs', self.requests[-1])
        self.reject = True
        failed = self.execute(thinking_mode='on', repeats=3)[0]
        self.assertEqual(failed['status'], 'failed')
        self.assertEqual(len(failed['results']), 1)
        self.assertIsNone(failed['results'][0]['passed'])
        self.assertEqual(failed['stats']['scored'], 0)
        self.assertEqual(len(self.requests), 3)
        with self.assertRaises(ValueError):
            experiments.create_batch({**self.body, 'thinking_mode': 'random'})
        with self.assertRaises(ValueError):
            experiments.create_batch({**self.body, 'thinking_api': 'random'})

    def test_pairing_requires_matching_snapshots(self):
        runs = self.execute()
        for section, key, value in [
            ('config', 'max_tokens', 99),
            ('config', 'architecture', 'react'),
            ('manifest', 'thinking_options', {}),
            ('manifest', 'thinking_api', 'direct'),
        ]:
            changed = deepcopy(runs)
            changed[1][section][key] = value
            self.assertFalse(analysis_report.build_report(changed)['thinking_pairs'])
        changed = deepcopy(runs)
        changed[1]['models'][0]['version'] = 'other'
        self.assertFalse(analysis_report.build_report(changed)['thinking_pairs'])
        changed = deepcopy(runs)
        changed[1]['results'][0]['thinking_mode'] = 'off'
        self.assertFalse(analysis_report.build_report(changed)['thinking_pairs'])
        runs[0]['results'][0]['reasoning_tokens'] = 15
        self.assertFalse(analysis_report.build_report(runs)['thinking_pairs'])

    def test_missing_usage_is_unknown(self):
        self.unknown = True
        report = analysis_report.build_report(self.execute())
        self.assertIsNone(report['groups'][0]['models'][0]['avg_reasoning_tokens'])
        self.assertFalse(report['thinking_pairs'][0]['signals_consistent'])
        self.assertTrue(any('无法确认' in w for w in report['groups'][1]['warnings']))

    def test_per_model_levels_and_snapshot(self):
        s.put('models', {**s.get('models', 'default'), 'id': 'budget', 'model': 'budget-model'})
        params = {
            'default': {'path': 'reasoning_effort', 'value': 'high'},
            'budget': {'path': 'thinking.budget_tokens', 'value': 4096},
        }
        runs = self.execute(
            model_ids=list(params),
            architectures=['plan', 'single'],
            thinking_mode='level',
            thinking_level='high',
            thinking_params=params,
        )
        self.assertEqual(len(self.requests), 6)
        for req in self.requests:
            self.assertNotIn('enable_thinking', req)
            if req['model'] == 'budget-model':
                self.assertEqual(req['thinking'], {'budget_tokens': 4096})
                self.assertNotIn('reasoning_effort', req)
            else:
                self.assertEqual(req['reasoning_effort'], 'high')
                self.assertNotIn('thinking', req)
        report = analysis_report.build_report(runs)
        self.assertTrue(all(g['complete'] and g['thinking_level'] == 'high' for g in report['groups']))
        self.assertFalse(report['thinking_pairs'])
        self.assertIn('思考等级 high', offline_report.render(runs, offline_report.build(runs)))
        runs[0]['results'][0]['thinking_level'] = 'low'
        self.assertFalse(analysis_report.build_report(runs[:1])['groups'][0]['complete'])

    def test_level_validation_before_queue(self):
        for path, value in [
            ('messages', 'high'),
            ('model', 'fake'),
            ('api_key', 'key'),
            ('stream', 1),
            ('thinking..effort', 'low'),
            ('effort', {}),
            ('effort', True),
            ('effort', ''),
        ]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                experiments.create_batch(
                    {
                        **self.body,
                        'thinking_mode': 'level',
                        'thinking_level': 'custom',
                        'thinking_params': {'default': {'path': path, 'value': value}},
                    }
                )
        with self.assertRaises(ValueError):
            experiments.create_batch(
                {**self.body, 'thinking_mode': 'level', 'thinking_level': 'high', 'thinking_params': {}}
            )
        self.assertFalse(s.history())

    def test_vision_pair_preserves_identical_image(self):
        make_invoices(self)
        s.seed()
        runs = self.execute(
            architectures=['vision'], dataset_ids=[invoice.DATASET], task_ids={invoice.DATASET: ['bill-01']}
        )
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.requests[0]['messages'], self.requests[1]['messages'])
        self.assertNotIn('tools', self.requests[0])
        self.assertEqual(len(analysis_report.build_report(runs)['thinking_pairs']), 1)
