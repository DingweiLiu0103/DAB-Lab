"""Private one-trial retrieval, aggregate question indexes and diagnostic subsets."""

import csv
import io
import json
import os
import unittest
from unittest.mock import Mock, patch

from dataforge import storage as s
from dataforge.evaluation import engine, experiments, grading
from dataforge.reports import analysis_report, demo
from tests import test_auth
from tests.fixtures import experiment


class ReviewTests(unittest.TestCase):
    setUp = test_auth.LoginTests.setUp
    request = test_auth.LoginTests.request
    create = test_auth.LoginTests.create

    def test_tab_disconnect_during_headers_or_body_is_not_a_server_error(self):
        from dataforge.web.server import Handler

        for point in ('headers', 'body'):
            handler = Mock()
            handler.close_connection = False
            operation = handler.end_headers if point == 'headers' else handler.wfile.write
            operation.side_effect = ConnectionAbortedError(10053, 'browser closed')
            Handler.send(handler, 200, {'state': 'ok'})
            self.assertTrue(handler.close_connection)
            handler.send_response.assert_called_once_with(200)
            if point == 'headers':
                handler.wfile.write.assert_not_called()

    def test_only_synthetic_demo_is_public(self):
        exp = experiment('private-real', ('private-model',), (1,))
        s.put('experiments', exp)
        self.assertIn(b'/demo', self.request('/')[0])
        self.assertIn(b'/app.js', self.request('/demo')[0])
        before = s.history()
        data = self.request('/demo/report.json?experiment_id=private-real')[0]
        self.assertNotIn(b'private-', data)
        self.assertNotIn(b'base_url', data)
        demo = json.loads(data)
        group = demo['report']['groups'][0]
        self.assertEqual([m['pass1'] for m in group['models']], [0.5, 0.5])
        self.assertEqual([m['passed'] for m in group['models']], [15, 45])
        self.assertEqual((group['pairs'][0]['wins'], group['pairs'][0]['losses']), (9, 3))
        self.assertEqual(group['pairs'][0]['decision'], 'insufficient')
        self.assertEqual(len(demo['trials']), 120)
        self.assertEqual(before, s.history())
        self.request('/demo/report.json', headers={'Origin': 'https://example.org'}, status=403)
        self.request('/api/experiments/private-real/snapshot', status=401)
        self.request('/api/reports/trial', {}, status=401)
        self.assertTrue(self.accounts.needs_setup())

    def test_offline_example_is_self_contained_and_uses_no_saved_records(self):
        with (
            patch.object(s, 'get', side_effect=AssertionError),
            patch.object(s, 'all_of', side_effect=AssertionError),
        ):
            page = demo.standalone()
        self.assertFalse('<script defer src=' in page)
        self.assertNotIn('<link rel="stylesheet"', page)
        self.assertIn("default-src 'none'", page)
        raw = page.split('<script id="demo-data" type="application/json">')[1].split('</script>')[0]
        self.assertEqual(len(json.loads(raw)['trials']), 120)

    def test_offline_page_handles_crlf_checkout(self):
        from dataforge.web import assets

        original = assets.read_asset

        def windows_copy(name):
            data, mime = original(name)
            if name != 'logo.png':
                data = data.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
            return data, mime

        with patch.object(assets, 'read_asset', side_effect=windows_copy):
            page = demo.standalone()
        self.assertFalse('<script defer src=' in page)
        self.assertFalse('<link rel="stylesheet"' in page)
        self.assertEqual(page.count('id="demo-data"'), 1)

    def test_legacy_benchmark_distribution_is_computed_on_read_and_export(self):
        cookie = self.create()
        row = dict(
            stage=1,
            target=256,
            concurrency=2,
            peak=2,
            total=4,
            success=3,
            failed=1,
            seconds=1,
            samples=[{'seconds': t, 'ttft': t / 2} for t in (0.3, 0.1, 0.2)],
            status='completed',
        )
        saved = dict(
            id='sweep',
            grading_kind='benchmark',
            status='completed',
            models=[],
            config={'architecture': 'benchmark', 'max_tokens': 256},
            results=[row],
        )
        s.put('experiments', saved)
        path = '/api/experiments/sweep'
        result = json.loads(self.request(path, cookie=cookie)[0])['results'][0]
        self.assertEqual(result['p50_ms'], 200)
        self.assertEqual(result['p95_ttft_ms'], 150)
        self.assertEqual(result['success_rate'], 0.75)
        data = self.request(path + '/csv', cookie=cookie)[0].decode('utf-8-sig')
        line = next(csv.DictReader(io.StringIO(data)))
        self.assertEqual(float(line['耗时 P99（秒）']), 0.3)
        self.assertEqual(float(line['首 Token P50（秒）']), 0.1)
        self.assertEqual(float(line['成功率（%）']), 75)
        self.assertEqual(saved, s.get('experiments', 'sweep'))
        self.assertEqual(line['校准请求数'], '未知')
        self.assertEqual(line['正式请求数'], '4')
        self.assertEqual(line['正式输出 Token'], '未知')
        probe = dict(probes=1, probe_input=79, probe_output=None, loads=0, target=128, concurrency=2)
        s.put('experiments', dict(saved, status='failed', results=[], calibration={'1': probe}))
        data = self.request(path + '/csv', cookie=cookie)[0].decode('utf-8-sig')
        line = next(csv.DictReader(io.StringIO(data)))
        self.assertEqual(line['校准请求数'], '1')
        self.assertEqual(line['校准输入 Token'], '79')
        self.assertEqual(line['校准输出 Token'], '未知')
        self.assertEqual(line['正式请求数'], '0')
        self.assertEqual(line['耗时 P99（秒）'], '')
        self.assertEqual(line['档位状态'], '未完成')

    def test_scores_preserve_repeats_gaps_and_duplicate_signals(self):
        exp = experiment(models=('a',), sizes=(1,), repeats=6)
        rows = exp['results']
        rows[0].update(passed=True)
        rows[1].update(status='failed', error='模型接口 HTTP 500 private-error')
        rows[2].update(validation_error='private-validator')
        rows[3].update(status='cancelled')
        rows.pop()
        rows.append(rows[-1])
        rows.reverse()
        report = analysis_report.build_report([exp])
        question = report['groups'][0]['models'][0]['questions'][0]
        self.assertEqual(question['scores'], [1, 0, None, None, None, None])
        self.assertEqual(question['errors'], {1: '模型接口', 2: '判分异常', 3: '已取消', 4: '重复记录'})
        self.assertNotIn('private-', json.dumps(report, allow_nan=False))

    def test_retrieve_only_one_trial_and_validate_snapshot(self):
        exp = experiment('saved', ('a',), (2,), repeats=2)
        one, two, three, _ = exp.pop('results')
        exp['results'] = [one, three]
        two.update(answer='only-second', secret='private-row-field')
        s.put('experiments', exp)
        s.save_trial(exp['id'], two, {})
        cookie = self.create()
        body = dict(experiment_id='saved', dataset_id='db0', task_id='0', model_id='a', repeat=1)

        def fetch(status=200, **override):
            return json.loads(
                self.request('/api/reports/trial', {**body, **override}, cookie, status=status)[0]
            )

        self.assertEqual(fetch()['answer'], 'only-second')
        self.assertNotIn('secret', fetch())
        self.assertIn('trace', fetch(repeat=0))
        self.assertTrue(fetch(task_id='1')['missing'])
        for change in [
            dict(repeat=True),
            dict(repeat=-1),
            dict(repeat=2),
            dict(model_id='bad'),
            dict(dataset_id='other'),
            dict(task_id='2'),
            dict(experiment_id='absent'),
        ]:
            fetch(400, **change)
        snap = json.loads(self.request('/api/experiments/saved/snapshot', cookie=cookie)[0])
        for key in ('results', 'live_trace', 'live_trials', 'current', 'performance'):
            self.assertNotIn(key, snap)
        self.assertNotIn('secret', snap['models'][0])
        s.put('experiments', {**exp, 'results': [one, two, three]})
        fetch(400)
        s.put('experiments', {**exp, 'results': [dict(one, question='changed')]})
        fetch(400, repeat=0)

    def test_progress_deltas_and_live_log_permissions(self):
        exp = experiment('reading', ('a', 'b'), (1,), repeats=2)
        rows = exp.pop('results')
        for i, row in enumerate(rows):
            row['id'] = str(i)
        exp.update(status='running', results=rows[:1], stats=grading.stats(rows[:1]))
        s.put('experiments', exp)
        path = '/api/experiments/reading/progress'
        self.request(path, status=401)
        cookie = self.create()
        for query in ('?seen=-1', '?seen=true', '?seen=99999999999'):
            self.request(path + query, cookie=cookie, status=400)

        def fetch(query=''):
            return json.loads(self.request(path + query, cookie=cookie)[0])

        initial = fetch()
        self.assertNotIn('private-message', json.dumps(initial))
        self.assertNotIn('private-key', json.dumps(initial))
        s.save_trial(exp['id'], rows[1], grading.stats(rows[:2]))
        update = fetch('?seen=1')
        self.assertEqual(update['offset'], 1)
        self.assertEqual([r['id'] for r in update['experiment']['results']], ['1'])
        self.assertNotIn('trace', update['experiment']['results'][0])
        self.assertEqual(update['comparison'], engine.compare(s.get('experiments', exp['id'])))
        self.assertEqual(len(fetch('?seen=8')['experiment']['results']), 2)
        live = {'a': {'id': 'live-id', 'request_active': True, 'trace': [{'content': 'live-message'}]}}
        with patch.dict(engine._live, {exp['id']: live}):
            unchanged = fetch('?seen=2')
            self.assertNotIn('comparison', unchanged)
            self.assertNotIn('results', unchanged['experiment'])
            self.assertNotIn('manifest', unchanged['experiment'])
            self.assertNotIn('live-message', json.dumps(unchanged))
            self.assertTrue(unchanged['experiment']['live_trials'][0]['request_active'])
            self.assertIn('live-message', json.dumps(fetch('?seen=2&logs=1')))
        body = dict(experiment_id='reading', dataset_id='db0', task_id='0', model_id='a', repeat=1)
        self.assertEqual(json.loads(self.request('/api/reports/trial', body, cookie)[0])['id'], '1')
        complete = json.loads(self.request('/api/experiments/reading/export', cookie=cookie)[0])
        self.assertTrue(all(row['trace'] for row in complete['results']))

    def test_diagnostic_cannot_change_source_or_expand_task_set(self):
        self.enterContext(patch.dict(os.environ, {'DATAFORGE_API_KEY': 'test-only'}))
        ds = s.get('datasets', 'demo-retail')
        first, second = [t['id'] for t in ds['tasks'][:2]]
        spec = dict(
            model_ids=['default'],
            architectures=['react'],
            dataset_ids=[ds['id']],
            task_ids={ds['id']: [first]},
        )
        source = experiments.create_batch(spec)['experiments'][0]['id']
        original = s.get('experiments', source)
        diagnostic = dict(kind='wrong', experiment_ids=[source])
        result = experiments.create_batch({**spec, 'diagnostic': diagnostic})['experiments'][0]
        self.assertNotEqual(result['id'], source)
        self.assertEqual(result['diagnostic'], diagnostic)
        self.assertFalse(s.get('experiments', result['id'])['results'])
        self.assertEqual(s.get('experiments', source), original)
        for changes in [
            dict(task_ids={ds['id']: [second]}),
            dict(task_ids={}),
            dict(diagnostic=dict(kind='other', experiment_ids=[source])),
            dict(diagnostic=dict(kind='errors', experiment_ids=[source, source])),
        ]:
            with self.assertRaises(ValueError):
                experiments.create_batch({**spec, 'diagnostic': diagnostic, **changes})
        ds['tasks'][0]['question'] += 'edited'
        s.put('datasets', ds)
        with self.assertRaises(ValueError):
            experiments.create_batch({**spec, 'diagnostic': diagnostic})
