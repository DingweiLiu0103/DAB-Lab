import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from dataforge import storage as s
from dataforge.datasets import catalog, databases
from dataforge.evaluation import engine, experiments, grading
from dataforge.models import client
from dataforge.web import server as app


def response(name, args):
    return {
        'role': 'assistant',
        'content': None,
        'tool_calls': [
            {'id': s.uid(), 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}
        ],
    }, {'prompt_tokens': 10, 'completion_tokens': 5}


class SystemTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(s, "DATA", root))
        s.seed()
        self.ds = s.get('datasets', 'demo-retail')
        self.model = s.get('models', 'default')
        self.model['secret'] = s.protect('unit-test-not-a-real-key')
        self.cfg = {
            'architecture': 'react',
            'repeats': 1,
            'max_steps': 4,
            'temperature': 0,
            'max_tokens': 128,
            'trial_timeout': 30,
        }
        self.exp = {'id': s.uid(), 'config': self.cfg, 'cancel_requested': False}
        s.put('experiments', self.exp)

    def test_recent_dataset_ids_match_snapshots_and_batch_order(self):
        current = [{'id': 'a', 'revision': 'v2'}, {'id': 'b'}, {'id': 'c'}]

        def add(ident, items, **attrs):
            return s.put(
                'experiments',
                {
                    'id': ident,
                    'manifest': {'datasets': items, 'prompt': 'private'},
                    **attrs,
                },
            )

        runs = [
            add('perf', [current[0]], grading_kind='benchmark'),
            add('latest', [current[2], {'id': 'a', 'revision': 'v1'}, {'id': 'retired'}], batch_id='x'),
            add('sibling', [current[2]], batch_id='x'),
            add('older', [current[1], current[2]]),
            add('legacy', []),
        ]
        self.assertEqual(s.recent_dataset_ids(runs, current), ['c', 'b'])
        self.assertEqual(s.recent_dataset_ids([], current), [])
        self.assertEqual(s.recent_dataset_ids(runs, []), [])

    def test_readonly_sql_and_correct_join(self):
        cfg = self.ds['databases']['retail']
        out = databases.query(cfg, "SELECT SUM(amount) FROM orders WHERE status='paid'")
        self.assertEqual(out['rows'], [[470]])
        with self.assertRaises(ValueError):
            databases.query(cfg, 'DELETE FROM orders')
        with self.assertRaises(ValueError):
            databases.query(cfg, "ATTACH DATABASE 'x.db' AS x")
        with self.assertRaises(Exception):
            databases.query(cfg, "SELECT load_extension('anything')")
        self.assertEqual(databases.query(cfg, 'SELECT COUNT(*) FROM orders')['rows'], [[6]])

    def test_strict_scoring(self):
        self.assertFalse(grading.score('The answer is 2020 or 2021', {'expected': '2020'}))
        self.assertTrue(grading.score(' 2020 ', {'expected': '2020'}))
        self.assertTrue(grading.score(1.00000001, {'expected': 1}))
        self.assertFalse(grading.score(True, {'expected': 1}))
        self.assertFalse(grading.score(float('nan'), {'expected': 1}))
        self.assertIsNone(grading.score('whatever', {}))
        self.assertTrue(grading.score([2, 1], {'expected': [1, 2], 'validator': 'set'}))

    def test_sql_literals_are_not_mistaken_for_commands(self):
        result = databases.query(self.ds['databases']['retail'], "SELECT 'install and import' AS note")
        self.assertEqual(result['rows'], [['install and import']])

    def test_dpapi_and_public_redaction(self):
        self.assertEqual(s.model_key(self.model), 'unit-test-not-a-real-key')
        pub = s.public_model(self.model)
        self.assertNotIn('secret', pub)
        self.assertNotIn('unit-test', json.dumps(pub))
        self.assertTrue(pub['has_key'])

    def test_react_tool_loop_no_answer_leak(self):
        seen = []
        outputs = iter(
            [
                response(
                    'query_db',
                    {'database': 'retail', 'query': "SELECT SUM(amount) FROM orders WHERE status='paid'"},
                ),
                response('return_answer', {'answer': 470}),
            ]
        )

        def fake(model, messages, *a, **kw):
            seen.append(json.loads(json.dumps(messages)))
            return next(outputs)

        with patch.object(client, 'api_call', side_effect=fake):
            result = engine.run_trial(self.exp, self.model, self.ds, self.ds['tasks'][0], 0, lambda x: None)
        self.assertTrue(result['passed'])
        self.assertEqual(result['tokens'], 30)
        self.assertNotIn('470', json.dumps(seen[0]))
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['trace'][1]['result']['rows'], [[470]])

    def test_single_shot(self):
        self.exp['config']['architecture'] = 'single'
        with patch.object(
            client,
            'api_call',
            return_value=(
                {
                    'role': 'assistant',
                    'content': json.dumps(
                        {'database': 'retail', 'query': "SELECT SUM(amount) FROM orders WHERE status='paid'"}
                    ),
                },
                {'prompt_tokens': 2, 'completion_tokens': 3},
            ),
        ) as mock:
            result = engine.run_trial(self.exp, self.model, self.ds, self.ds['tasks'][0], 0, lambda x: None)
        self.assertTrue(result['passed'])
        self.assertEqual(mock.call_count, 1)

    def test_plan_then_execute(self):
        self.exp['config']['architecture'] = 'plan'
        with patch.object(
            client,
            'api_call',
            side_effect=[
                ({'role': 'assistant', 'content': 'Sum paid orders.'}, {'prompt_tokens': 7}),
                response('return_answer', {'answer': 470}),
            ],
        ) as mock:
            result = engine.run_trial(self.exp, self.model, self.ds, self.ds['tasks'][0], 0, lambda x: None)
        self.assertTrue(result['passed'])
        self.assertEqual(mock.call_count, 2)
        self.assertEqual(result['tokens'], 22)

    def test_time_budget_allows_answer_after_thirty_rounds(self):
        self.cfg['max_steps'] = None
        pending = ({'role': 'assistant', 'content': 'still working'}, {})
        for arch in ('react', 'plan'):
            self.cfg['architecture'] = arch
            outputs = [pending] * 33 + [response('return_answer', {'answer': 470})]
            with patch.object(client, 'api_call', side_effect=outputs) as model:
                result = engine.run_trial(
                    self.exp, self.model, self.ds, self.ds['tasks'][0], 0, lambda _: None
                )
            self.assertTrue(result['passed'])
            self.assertEqual(model.call_count, 34)

    def test_deadline_covers_plan_and_last_response(self):
        self.cfg.update(max_steps=None, architecture='plan', trial_timeout=10)
        now = [100.0]

        def fake(*args):
            if args[2] is None:
                now[0] += 9.75
                return {'role': 'assistant', 'content': 'plan'}, {}
            self.assertEqual(args[5], 0.25)
            now[0] += 0.25
            return response('return_answer', {'answer': 470})

        with (
            patch.object(engine.time, 'monotonic', side_effect=lambda: now[0]),
            patch.object(client, 'api_call', side_effect=fake),
        ):
            result = engine.run_trial(self.exp, self.model, self.ds, self.ds['tasks'][0], 0, lambda _: None)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('单题达到时间上限', result['error'])

    def test_explicit_loop_limit_still_applies(self):
        self.cfg['max_steps'] = 2
        with patch.object(
            client, 'api_call', return_value=({'role': 'assistant', 'content': 'pending'}, {})
        ) as model:
            result = engine.run_trial(self.exp, self.model, self.ds, self.ds['tasks'][0], 0, lambda _: None)
        self.assertEqual(model.call_count, 2)
        self.assertIn('迭代上限', result['error'])

    def test_cancel_and_failure_denominators(self):
        s.patch('experiments', self.exp['id'], {'cancel_requested': True})
        result = engine.run_trial(self.exp, self.model, self.ds, self.ds['tasks'][0], 0, lambda x: None)
        self.assertEqual(result['status'], 'cancelled')
        self.assertIsNone(result['passed'])
        s.patch('experiments', self.exp['id'], {'cancel_requested': False})
        with patch.object(client, 'api_call', side_effect=ValueError('offline')):
            result = engine.run_trial(self.exp, self.model, self.ds, self.ds['tasks'][0], 0, lambda x: None)
        self.assertEqual(result['status'], 'failed')
        self.assertFalse(result['passed'])

    def test_dataset_macro_average(self):
        rows = [
            {'dataset_id': 'a', 'task_id': 'q1', 'passed': True},
            {'dataset_id': 'a', 'task_id': 'q2', 'passed': True},
            {'dataset_id': 'b', 'task_id': 'q3', 'passed': False},
        ]
        self.assertEqual(grading.stats(rows)['pass1'], 0.5)

    def test_paired_compare_excludes_unmatched(self):
        models = [{'id': 'a', 'name': 'A', 'model': 'a'}, {'id': 'b', 'name': 'B', 'model': 'b'}]
        rows = [
            {'model_id': m, 'dataset_id': 'd', 'task_id': q, 'repeat': 0, 'passed': p}
            for m, q, p in [
                ('a', 'q1', False),
                ('b', 'q1', True),
                ('a', 'q2', True),
                ('b', 'q2', True),
                ('b', 'unmatched', False),
            ]
        ]
        result = engine.compare({'models': models, 'results': rows})['pairs'][0]
        self.assertEqual(result['delta'], 0.5)
        self.assertEqual(result['paired_questions'], 2)
        self.assertEqual(result['ci95'], [0, 1])

    def test_manifest_changes_with_data_and_prompt(self):
        before = engine.manifest(self.cfg, [self.ds])
        changed = json.loads(json.dumps(before))
        changed['datasets'][0]['tasks'][0]['expected'] = 999
        self.assertNotEqual(s.digest(before), s.digest(changed))
        self.assertIn('single_system_prompt', before)

    def test_custom_grading_inputs_validated_before_writes(self):
        task = dict(id='q', question='Count?', validator='numeric')
        ds = dict(name='score', databases=self.ds['databases'], tasks=[task])
        for invalid in (
            dict(expected=1, atol=-1),
            dict(expected=1, rtol='inf'),
            dict(expected=True),
            dict(expected='NaN'),
            dict(validator='set', expected='a'),
        ):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'q'):
                catalog.import_json({'dataset': dict(ds, tasks=[dict(task, **invalid)])})
        ds['tasks'].append(dict(id='s', question='Which?', validator='set'))
        saved = catalog.import_json({'dataset': ds})
        self.assertEqual(saved['scored_count'], 0)
        with self.assertRaisesRegex(ValueError, 's'):
            catalog.save_answers(dict(id=saved['id'], answers={'q': 1, 's': 'a'}))
        self.assertNotIn('expected', s.get('datasets', saved['id'])['tasks'][0])
        valid = catalog.save_answers(dict(id=saved['id'], answers={'q': '1', 's': ['a']}))
        self.assertEqual(valid['scored_count'], 2)

    def test_database_credentials_rejected_in_import(self):
        self.ds['databases']['retail']['password'] = 'sensitive'
        with self.assertRaises(ValueError):
            databases.validate_dataset(self.ds)

    def test_duckdb_readonly_adapter(self):
        import duckdb

        path = s.DATA / 'adapter.duckdb'
        conn = duckdb.connect(str(path))
        conn.execute('CREATE TABLE IF NOT EXISTS items AS SELECT 7 AS n')
        conn.close()
        cfg = {'type': 'duckdb', 'path': str(path)}
        self.assertEqual(databases.query(cfg, 'SELECT SUM(n) FROM items')['rows'], [[7]])
        with self.assertRaises(Exception):
            databases.query(cfg, "SELECT * FROM read_csv('C:/Windows/win.ini')")

    def test_dab_import_does_not_read_validator(self):
        root = s.DATA / 'dab'
        (root / 'query1').mkdir(parents=True, exist_ok=True)
        (root / 'db_config.yaml').write_text(
            'db_clients:\n  retail:\n    db_type: sqlite\n    db_path: '
            + self.ds['databases']['retail']['path'].replace('\\', '/')
            + '\n',
            encoding='utf-8',
        )
        (root / 'db_description_withhint.txt').write_text('fixed description', encoding='utf-8')
        (root / 'query1' / 'query.json').write_text(json.dumps('How many rows?'), encoding='utf-8')
        (root / 'query1' / 'validate.py').write_text('raise Exception("NEVER EXECUTE")', encoding='utf-8')
        result = databases.import_dab(root, 'test-commit')
        self.assertEqual(len(result['tasks']), 1)
        self.assertNotIn('expected', result['tasks'][0])
        self.assertNotIn('NEVER EXECUTE', json.dumps(result))

    def test_experiment_snapshots_are_immutable(self):
        s.put('models', self.model)
        exp = experiments.create_experiment(
            {'model_ids': ['default'], 'dataset_ids': ['demo-retail'], 'architecture': 'react'}
        )
        original = s.get('experiments', exp['id'])
        ds = s.get('datasets', 'demo-retail')
        ds['tasks'][0]['expected'] = 123
        s.put('datasets', ds)
        try:
            self.assertEqual(
                s.get('experiments', exp['id'])['manifest']['datasets'][0]['tasks'][0]['expected'], 470
            )
            self.assertNotIn('secret', experiments.public_experiment(original, True)['models'][0])
        finally:
            s.put('datasets', self.ds)


class HttpBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.auth_temp = tempfile.TemporaryDirectory()
        cls.auth_path = patch.object(s, 'DATA', Path(cls.auth_temp.name))
        cls.auth_path.start()
        s.seed()
        cls.server = app.Server(('127.0.0.1', 0), app.Handler)
        cls.base = 'http://127.0.0.1:' + str(cls.server.server_port)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.auth_path.stop()
        cls.auth_temp.cleanup()

    def test_state_redacts_credentials(self):
        accounts = self.server.accounts
        cookie = accounts.authenticate(
            'setup',
            dict(username='lab', password='test account password', code=accounts.code.read_text()),
            None,
        )
        req = urllib.request.Request(self.base + '/api/state', headers={'Cookie': cookie.split(';')[0]})
        with urllib.request.urlopen(req) as r:
            body = r.read().decode()
            state = json.loads(body)
        self.assertTrue(state['datasets'])
        self.assertNotIn('"secret"', body)

    def test_cross_origin_and_untrusted_host_rejected(self):
        for headers in ({'Origin': 'https://untrusted.example'}, {'Host': 'untrusted.example'}):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(urllib.request.Request(self.base + '/api/state', headers=headers))
            self.assertEqual(ctx.exception.code, 403)

    def test_write_requires_application_header(self):
        req = urllib.request.Request(
            self.base + '/api/models/test',
            data=b'{"id":"default"}',
            headers={'Content-Type': 'application/json'},
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req)
        self.assertEqual(ctx.exception.code, 403)


if __name__ == '__main__':
    unittest.main()
