"""Use fixed, paired synthetic results for HTTP and CLI. No new model calls."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dataforge import storage
from dataforge.paths import ROOT
from tests import test_auth
from tests.fixtures import experiment


class ReportGate(unittest.TestCase):
    setUp = test_auth.LoginTests.setUp
    request = test_auth.LoginTests.request
    create = test_auth.LoginTests.create

    def test_fixed_report_http_matches_cli(self):
        cookie = self.create()
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        report, rulefile = folder / 'report.json', folder / 'rules.json'
        exp = experiment('d' * 16, repeats=5)
        for row in exp['results']:
            if row['model_id'] == 'b':
                row['cost'] = 0.12
        storage.put('experiments', exp)
        params = dict(experiment_ids=[exp['id']], baseline_id='a')
        report.write_bytes(self.request('/api/reports', params, cookie)[0])
        before = storage.get('experiments', exp['id'])
        with patch('dataforge.models.client.api_call', side_effect=AssertionError) as model:
            for rules, code in [
                (dict(max_drop_pp=1, max_cost_increase_pct=25), 0),
                (dict(max_cost_increase_pct=10), 1),
                (dict(critical_questions=dict(db0=['missing'])), 2),
                (dict(max_drop_pp=-1), 3),
            ]:
                rulefile.write_text(json.dumps(rules))
                run = subprocess.run(
                    [sys.executable, str(ROOT / 'check_report.py'), str(report), '--rules', str(rulefile)],
                    capture_output=True,
                    timeout=15,
                    cwd=folder,
                )
                self.assertEqual(run.returncode, code, run.stderr)
                response = self.request(
                    '/api/reports/check', dict(params, rules=rules), cookie, status=400 if code == 3 else 200
                )[0]
                if code != 3:
                    self.assertEqual(json.loads(response), json.loads(run.stdout))
                else:
                    self.assertIn('error', json.loads(response))
                self.assertNotIn(b'private-', response)
            # A stale candidate average must not turn a real 20% increase into a pass.
            stale = json.loads(report.read_bytes())
            stale['groups'][0]['models'][1]['avg_cost'] = 0.1
            report.write_text(json.dumps(stale))
            rulefile.write_text('{"max_cost_increase_pct":10}')
            run = subprocess.run(
                [sys.executable, str(ROOT / 'check_report.py'), str(report), '--rules', str(rulefile)],
                capture_output=True,
                timeout=15,
                cwd=folder,
            )
            self.assertEqual(run.returncode, 2, run.stdout)
            self.assertEqual(json.loads(run.stdout)['status'], 'review')
            model.assert_not_called()
        self.assertEqual(before, storage.get('experiments', exp['id']))

    def test_ambiguous_json_is_input_error_in_http_and_cli(self):
        cookie = self.create()
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        report, rulefile = folder / 'report.json', folder / 'rules.json'
        exp = experiment('f' * 16, repeats=5)
        storage.put('experiments', exp)
        params = dict(experiment_ids=[exp['id']], baseline_id='b')
        original = self.request('/api/reports', params, cookie)[0]
        report.write_bytes(original)

        def cli():
            return subprocess.run(
                [sys.executable, str(ROOT / 'check_report.py'), str(report), '--rules', str(rulefile)],
                capture_output=True,
                timeout=15,
                cwd=folder,
            )

        with patch('dataforge.models.client.api_call', side_effect=AssertionError) as model:
            for rules in (
                r'{"max_drop_pp":0,"max_drop_\u0070p":100}',
                '{"critical_questions":{"db0":["0"],"db0":["missing"]}}',
                '{"max_cost_increase_pct":NaN}',
                '{"max_cost_increase_pct":1e999}',
                '{"max_cost_increase_pct":' + '9' * 400 + '}',
            ):
                with self.subTest(rules=rules[:40]):
                    rulefile.write_text(rules)
                    result = cli()
                    self.assertEqual(result.returncode, 3, result.stdout)
                    self.assertFalse(result.stdout)
                    payload = json.dumps(params)[:-1] + ',"rules":' + rules + '}'
                    conn = test_auth.LocalClient('127.0.0.1', self.port, timeout=12)
                    try:
                        conn.request(
                            'POST',
                            '/api/reports/check',
                            payload,
                            {'Cookie': cookie, 'Content-Type': 'application/json', 'X-DAB-Client': 'web'},
                        )
                        response = conn.getresponse()
                        self.assertEqual(response.status, 400)
                        self.assertIn('error', json.loads(response.read()))
                    finally:
                        conn.close()
            rulefile.write_text('{}')
            report.write_bytes(b'{"groups":[],' + original[1:])
            self.assertEqual(cli().returncode, 3)
            model.assert_not_called()

    def test_reverse_baseline_and_restricted_user(self):
        cookie = self.create()
        exp = experiment('e' * 16, repeats=5)
        storage.put('experiments', exp)
        params = dict(
            experiment_ids=[exp['id']], baseline_id='b', rules=dict(critical_questions=dict(db0=['0']))
        )
        path = '/api/reports/check'
        self.request(path, params, status=401)
        account = dict(username='member', password=self.login['password'])
        self.request('/api/users/create', account, cookie)
        user = self.request('/api/auth/login', account)[1].split(';')[0]
        self.request(path, params, user, status=403)
        result = json.loads(self.request(path, params, cookie)[0])
        self.assertEqual(result['status'], 'failed')
        self.assertIn('db0/0', str(result))
        self.request(path, dict(params, rules=None), cookie, status=400)
        self.request(path, dict(params, report={}), cookie, status=400)
