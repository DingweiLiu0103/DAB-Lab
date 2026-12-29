import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from dataforge.evaluation import engine, experiments
from dataforge.models import benchmark


def sample(tokens=256):
    return dict(seconds=0.5, input=tokens, output=99, ttft=0.1, tpot=0.004)


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.model = {'model': 'local', 'base_url': 'http://127.0.0.1:1/v1'}
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(benchmark.s, 'DATA', Path(root)))
        benchmark.s.init()
        benchmark.s.put('models', dict(self.model, id='local'))
        self.enterContext(patch.object(benchmark.s, 'model_key', return_value='fake-key'))

    def test_distribution_nearest_rank_and_incomplete_samples(self):
        samples = [dict(seconds=i, ttft=i / 1000) for i in range(100, 0, -1)]
        self.assertEqual(
            benchmark.distribution(samples, 100, 25),
            {
                'success_rate': 0.8,
                'p50_ms': 50000,
                'p95_ms': 95000,
                'p99_ms': 99000,
                'p50_ttft_ms': 50,
                'p95_ttft_ms': 95,
                'p99_ttft_ms': 99,
            },
        )
        self.assertIsNone(benchmark.distribution([], 0, 0)['success_rate'])
        self.assertEqual(benchmark.distribution([], 0, 1)['success_rate'], 0)
        self.assertIsNone(benchmark.distribution(samples, 101, 0)['p95_ms'])
        samples[-1].pop('ttft')
        self.assertIsNone(benchmark.distribution(samples, 100, 0)['p95_ttft_ms'])
        samples[-1]['seconds'] = float('nan')
        self.assertIsNone(benchmark.distribution(samples, 100, 0)['p95_ms'])

    def request(self, **options):
        self.job = experiments.create_benchmark(dict(id='local', **options))
        return self.job

    def drain(self):
        class QueueEmpty(Exception):
            pass

        with patch.object(engine.WAKE, 'wait', side_effect=QueueEmpty):
            with self.assertRaises(QueueEmpty):
                engine.work_loop()

    def read(self):
        return experiments.public_experiment(benchmark.s.get('experiments', self.job['id']), True)

    def finish(self):
        self.drain()
        item = self.read()
        self.assertEqual(item['status'], 'completed', item.get('error'))
        return item['results'][-1]

    def test_parallel_http(self):
        barrier = threading.Barrier(2, timeout=3)

        class Endpoint(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                assert body['stream'] and body['stream_options']['include_usage']
                inputs = len(body['messages'][0]['content'].split()) + 7
                if body['max_tokens'] != 1 and barrier.wait():
                    self.send_response(429)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.end_headers()
                self.wfile.write(b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n')
                self.wfile.write(b'data: {"choices":[{"delta":{"content":"a"}}]}\n\n')
                self.wfile.flush()
                time.sleep(0.01)
                self.wfile.write(b'data: {"choices":[{"delta":{"content":"b"}}]}\n\n')
                usage = json.dumps({'usage': {'prompt_tokens': inputs, 'completion_tokens': 2}})
                self.wfile.write(b'data: ' + usage.encode() + b'\n\ndata: [DONE]\n\n')

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(('127.0.0.1', 0), Endpoint) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                self.model['base_url'] = f'http://127.0.0.1:{server.server_port}'
                benchmark.s.put('models', dict(self.model, id='local'))
                self.request(concurrency=2, total=4)
                result = self.finish()
            finally:
                server.shutdown()
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['success'], 2)
        self.assertEqual(result['errors'], {'HTTP 429': 2})
        self.assertEqual(result['output_tokens'], 4)
        self.assertEqual(result['input_tokens'], 512)
        self.assertGreater(result['mean_request_tps'], 0)
        self.assertGreater(result['samples'][0]['tpot'], 0)
        self.assertGreater(result['mean_ttft_ms'], 0)
        self.assertGreater(result['rps'], 0)
        self.assertGreater(result['mean_ms'], 0)

    def test_stop_and_exclusion(self):
        entered, release = threading.Event(), threading.Event()

        def wait(*args, **kwargs):
            entered.set()
            release.wait(3)
            return '连接失败或超时'

        with (
            patch.object(benchmark.Stage, 'calibrate', return_value=8),
            patch.object(benchmark, '_request', wait),
        ):
            job = self.request(concurrency=1, total=10, mode='both')
            thread = threading.Thread(target=self.drain)
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.read()['status'], 'running')
                experiments.cancel(job['id'])
            finally:
                release.set()
                thread.join(5)
        result = self.read()
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(len(result['results']), 1)
        self.assertEqual(result['stats']['failed'], 1)
        self.assertNotIn('fake-key', str(result))

    def test_128_workers(self):
        barrier = threading.Barrier(128, timeout=20)

        def respond(http, model, prompt, max_tokens):
            barrier.wait()
            return sample()

        with (
            patch.object(benchmark.Stage, 'calibrate', return_value=8),
            patch.object(benchmark, '_request', respond),
        ):
            self.request(concurrency=128, total=128)
            result = self.finish()
        self.assertEqual(result['success'], 128)
        self.assertEqual(result['peak'], 128)

    def test_sweep_is_one_experiment(self):
        with (
            patch.object(benchmark.Stage, 'calibrate', return_value=8) as probes,
            patch.object(benchmark, '_request', return_value=sample()) as calls,
        ):
            job = self.request()
            self.assertEqual(job['status'], 'queued')
            self.assertEqual(job['total'], 254)
            self.assertEqual(benchmark.s.history()[0]['id'], job['id'])
            self.drain()
        result = self.read()
        self.assertEqual(result['status'], 'completed', result.get('error'))
        self.assertEqual(probes.call_count, 1)
        self.assertEqual(calls.call_count, 254)
        self.assertEqual(result['stats']['completed'], 254)
        self.assertEqual([r['total'] for r in result['results']], [2, 4, 8, 16, 32, 64, 128])
        self.assertEqual([r['concurrency'] for r in result['results']], [2, 4, 8, 16, 32, 64, 128])
        self.assertEqual(len(benchmark.s.history()), 1)
        self.assertNotIn('results', benchmark.s.history()[0])
        self.assertNotIn('secret', str(result))
        experiments.delete_experiments([job['id']])
        self.assertEqual(benchmark.s.history(), [])

    def test_one_batch_advances_after_one_baseline_request(self):
        entered, release = threading.Event(), threading.Event()
        calls = []

        def reply(http, model, prompt, limit):
            calls.append(limit)
            if len(calls) == 2:
                entered.set()
                release.wait(5)
            return sample()

        with (
            patch.object(benchmark.Stage, 'calibrate', return_value=8),
            patch.object(benchmark, '_request', reply),
        ):
            job = self.request(levels=[1, 2, 4], total=None, max_tokens=4000)
            self.assertEqual(job['total'], 7)
            thread = threading.Thread(target=self.drain)
            thread.start()
            try:
                self.assertTrue(entered.wait(3))
                item = self.read()
                self.assertEqual(item['current']['stage'], 2)
                self.assertEqual(item['current']['total'], 2)
                self.assertEqual([r['success'] for r in item['results']], [1])
            finally:
                release.set()
                thread.join(5)
        self.assertEqual(calls, [4000] * 7)
        self.assertEqual([r['success'] for r in self.read()['results']], [1, 2, 4])

    def test_fixed_workload_preserves_per_row_totals(self):
        with (
            patch.object(benchmark.Stage, 'calibrate', return_value=8),
            patch.object(benchmark, '_request', return_value=sample()),
        ):
            job = self.request(levels=[1, 2, 4], total=128)
            self.assertEqual(job['total'], 384)
            self.finish()
        self.assertEqual([r['success'] for r in self.read()['results']], [128, 128, 128])

    def test_import_once(self):
        old = dict(
            job='older',
            started_at=benchmark.s.now(),
            model='local',
            concurrency=2,
            target=128,
            total=2,
            status='completed',
            success=1,
            failed=1,
            seconds=5,
        )
        benchmark.s.put('benchmarks', dict(id='local', rows=[dict(old, target=8192, previous=old)]))
        benchmark.import_history()
        benchmark.import_history()
        self.assertEqual(len(benchmark.s.history()), 1)
        item = benchmark.s.get('experiments', 'older')
        self.assertEqual(item['stats']['completed'], 4)
        self.assertEqual([r['target'] for r in item['results']], [128, 8192])
        experiments.delete_experiments(['older'])
        benchmark.import_history()
        self.assertEqual(benchmark.s.history(), [])

    def test_resume_skips_saved_levels(self):
        job = self.request(levels=[2, 4, 8], total=8)
        ident = job['id']
        row = dict(
            dataset_id='benchmark',
            task_id='1',
            repeat=0,
            model_id='local',
            concurrency=2,
            success=8,
            failed=0,
            status='completed',
            seconds=2,
        )
        benchmark.s.save_trial(ident, row, benchmark.progress([row]))
        benchmark.s.patch('experiments', ident, {'status': 'interrupted'})
        experiments.resume(ident)
        with (
            patch.object(benchmark.Stage, 'calibrate', return_value=8),
            patch.object(benchmark, '_request', return_value=sample()) as calls,
        ):
            self.finish()
        self.assertEqual(calls.call_count, 16)
        self.assertEqual(self.read()['stats']['completed'], 24)
        self.assertEqual([r['concurrency'] for r in self.read()['results']], [2, 4, 8])

    def test_context_comparison(self):
        calls = []

        def reply(http, model, prompt, limit):
            tokens = len(prompt.split()) + 11
            if limit != 1:
                calls.append((tokens, limit))
            return sample(tokens)

        with patch.object(benchmark, '_request', reply):
            self.request(
                concurrency=2, total=3, mode='both', short_tokens=128, long_tokens=4096, max_tokens=512
            )
            result = self.finish()
        self.assertEqual(calls, [(128, 512)] * 3 + [(4096, 512)] * 3)
        self.assertEqual(self.read()['results'][0]['input_tokens'], 384)
        self.assertEqual(result['input_tokens'], 12288)
        self.assertEqual(result['mean_request_tps'], 250)
        self.assertEqual(result['output_tokens'], 297)
        self.assertEqual(result['samples'][0]['output'], 99)
        self.assertGreater(result['output_tps'], 0)
        self.assertNotIn('门店', str(result))
        usage = self.read()['request_usage']
        self.assertEqual([r['requests'] for r in usage], [3, 3])
        self.assertEqual([r['request_input'] for r in usage], [384, 12288])
        self.assertTrue(all(r['probes'] >= 1 for r in usage))
        self.assertEqual([r['probe_output'] for r in usage], [r['probes'] * 99 for r in usage])

    def test_stream_timing(self):
        lines = [
            'data: {"choices":[{"delta":{"role":"assistant","content":""}}]}',
            'data: {"choices":[{"delta":{"content":"a"}}]}',
            'data: {"choices":[{"delta":{"content":"bc"}}]}',
            'data: {"usage":{"prompt_tokens":32,"completion_tokens":3}}',
            'data: [DONE]',
        ]
        with patch.object(benchmark.time, 'perf_counter', side_effect=[1, 2, 3, 4, 5, 6]):
            result = benchmark._stream(lines, 0)
        self.assertEqual(result['ttft'], 2)
        self.assertEqual(result['tpot'], 0.5)
        self.assertEqual(result['seconds'], 6)
        self.assertIsNone(benchmark._stream(lines[2:], 0)['tpot'])
        self.assertIn('prompt_tokens', benchmark._stream(['data: [DONE]'], 0))
        lines[3] = 'data: {"usage":{"prompt_tokens":32,"completion_tokens":10,"reasoning_tokens":7}}'
        self.assertIsNone(benchmark._stream(lines, 0)['tpot'])

    def test_calibration_failure_stops_before_load(self):
        with patch.object(benchmark, '_request', return_value='不支持流式用量') as call:
            self.request(concurrency=128, total=128)
            self.drain()
            result = self.read()
        self.assertEqual(call.call_count, 1)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('不支持流式用量', result['error'])
        self.assertEqual(result['stats']['completed'], 0)
        self.assertEqual(result['results'], [])
        info = result['request_usage'][0]
        self.assertEqual((info['probes'], info['requests']), (1, 0))
        self.assertIsNone(info['probe_input'])
        self.assertIsNone(info['probe_output'])

    def test_retry_after_interruption_and_unknown_usage(self):
        ident = self.request(concurrency=1, total=1)['id']
        exp = benchmark.s.get('experiments', ident)
        stage = benchmark.Stage(exp, 256, 1, 1, threading.Event())
        with patch.object(benchmark, '_request', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                stage.calibrate(None)
        benchmark.s.patch('experiments', ident, {'status': 'interrupted', 'current': None})
        self.assertEqual(self.read()['request_usage'][0]['probes'], 1)
        experiments.resume(ident)
        with patch.object(benchmark, '_request', side_effect=[dict(sample(), output=1), sample()]):
            row = self.finish()
        info = self.read()['request_usage'][0]
        self.assertEqual(info['probes'], 2)
        self.assertIsNone(info['probe_input'])
        self.assertEqual(info['requests'], 1)
        self.assertEqual(info['request_output'], 99)
        self.assertEqual((row['p95_ms'], row['success'], len(row['samples'])), (500, 1, 1))

    def test_resume_does_not_invent_incomplete_load_counts(self):
        ident = self.request(concurrency=1, total=1)['id']
        entry = dict(probes=1, probe_input=256, probe_output=1, loads=1, target=256, concurrency=1)
        benchmark.s.patch('experiments', ident, {'status': 'interrupted', 'calibration': {'1': entry}})
        experiments.resume(ident)
        with patch.object(benchmark, '_request', side_effect=[dict(sample(), output=1), sample()]):
            self.finish()
        info = self.read()['request_usage'][0]
        self.assertEqual(info['probes'], 2)
        self.assertEqual(info['probe_input'], 512)
        self.assertTrue(info['incomplete'])
        self.assertIsNone(info['requests'])
        self.assertIsNone(info['request_output'])

    def test_wrong_input_excluded(self):
        with patch.object(benchmark, '_request', side_effect=[sample(), sample(255), sample()]):
            self.request(concurrency=1, total=2)
            result = self.finish()
        self.assertEqual(result['success'], 1)
        self.assertEqual(result['failed'], 1)
        self.assertEqual(result['input_tokens'], 256)
        self.assertEqual(result['samples'][0]['index'], 2)
        info = self.read()['request_usage'][0]
        self.assertEqual((info['requests'], info['request_input'], info['request_output']), (2, 511, 198))
        self.assertEqual(result['output_tokens'], 99)

    def test_bounds(self):
        for levels in [[], [True], [2, 3, 4], [8, 8], [128, 2], [256]]:
            with self.assertRaises(ValueError):
                self.request(levels=levels)
        for options in [
            dict(mode='bad'),
            dict(long_tokens=131073),
            dict(short_tokens=0),
            dict(mode='both', short_tokens=8192),
            dict(max_tokens=0),
        ]:
            with self.assertRaises(ValueError):
                self.request(concurrency=1, total=1, **options)
        for width, total in [(0, 1), (129, 130), (2, 1), (1, 1025), (True, 1), (1, 1.2)]:
            with self.assertRaises(ValueError):
                self.request(concurrency=width, total=total)
