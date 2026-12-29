"""Two disposable loopback services. Never contact a configured workspace endpoint."""

import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from dataforge import storage
from tests import test_auth
from tests.fixtures import experiment


class Responder(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.calls.append(body)
        if self.server.block:
            self.server.started.set()
            self.server.resume.wait(5)
        if self.server.reject:
            self.send_error(503)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(
            b'{"choices":[{"message":{"content":"OK"},"finish_reason":"stop"}],"usage":{"prompt_tokens":3,"completion_tokens":1}}'
        )


class Rollout(unittest.TestCase):
    request = test_auth.LoginTests.request
    create = test_auth.LoginTests.create
    path = '/api/models/rollout'

    def setUp(self):
        test_auth.LoginTests.setUp(self)
        self.cookie = self.create()
        self.headers = {'Origin': f'http://127.0.0.1:{self.port}'}
        self.runs = experiment('a' * 16, repeats=5)
        self.hosts = {}
        for model in self.runs['models']:
            server = ThreadingHTTPServer(('127.0.0.1', 0), Responder)
            server.calls = []
            server.block = server.reject = False
            server.started, server.resume = threading.Event(), threading.Event()
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            self.addCleanup(server.resume.set)
            self.hosts[model['id']] = server
            model.update(
                provider='custom',
                secret=storage.protect('test-credential'),
                base_url=f'http://127.0.0.1:{server.server_port}/v1',
                model='order-' + model['id'],
                private_endpoint=dict(
                    scope='loopback', context=4096, tools=True, stream=False, vision=False, usage=True
                ),
            )
            storage.put('models', model)
        storage.put('experiments', self.runs)
        self.params = dict(experiment_ids=[self.runs['id']], baseline_id='a', rules={})

    def call(self, body, status=200):
        data = self.request(self.path, body, self.cookie, self.headers, status)[0]
        for text in (b'test-credential', b'127.0.0.1', b'private-', b'probe_id'):
            self.assertNotIn(text, data)
        return json.loads(data)

    def shadow(self):
        gate = json.loads(
            self.request(
                '/api/reports/check', dict(self.params, endpoint_check=True), self.cookie, self.headers
            )[0]
        )
        return dict(
            action='shadow',
            confirmed=True,
            revision=self.call(dict(action='status'))['revision'],
            evidence=gate['rollout']['evidence'],
            params=self.params,
        )

    def act(self, item, action, status=200, **kw):
        return self.call(dict(action=action, confirmed=True, revision=item['revision'], **kw), status)

    def test_shadow_canary_promote_and_return_to_baseline(self):
        request = self.shadow()
        review = self.call(request)
        self.assertEqual(review['stage'], 'review')
        self.call(request, 409)
        self.act(review, 'promote', 400)
        canary = self.act(review, 'approve')
        self.act(canary, 'promote', 400)
        self.act(canary, 'send', 400, message=' ')
        for i in range(20):
            old = canary
            canary = self.act(old, 'send', message='private-input')
            self.assertEqual(canary['served'], 'b' if i == 19 else 'a')
            self.assertEqual(canary['reply'], 'OK')
        self.act(old, 'send', 409, message='private-input')
        self.assertEqual(canary['stats']['candidate']['completed'], 1)
        self.assertEqual(canary['stats']['baseline']['completed'], 19)
        self.assertEqual(canary['stats']['baseline']['tokens'], 76)
        self.assertIsNone(canary['stats']['baseline']['cost'])
        self.assertEqual(canary['stats']['candidate']['errors'], 0)
        self.assertGreaterEqual(canary['stats']['candidate']['max_ms'], 0)
        promoted = self.act(canary, 'promote')
        live = self.act(promoted, 'send', message='private-input')
        self.assertEqual(live['served'], 'b')
        old = self.act(live, 'rollback')
        self.assertEqual(self.act(old, 'send', message='private-input')['served'], 'a')
        self.assertEqual([len(s.calls) for s in self.hosts.values()], [21, 3])
        from dataforge.platform import usage

        with storage.connect() as db:
            entries = [
                r for r in usage._evaluations(db, 'admin', usage._tables(db)) if r['kind'] == 'rollout'
            ]
            self.assertEqual(len(entries), 24)
            self.assertTrue(all(r['unknown_cost_calls'] == 1 for r in entries))
        with storage.connect() as db:
            rows = str([tuple(row) for row in db.execute('SELECT * FROM private_rollout')])
            self.assertNotIn('private-input', rows)
            self.assertNotIn('test-credential', rows)
            self.assertGreaterEqual(
                db.execute("SELECT count(*) FROM platform_audit WHERE action='deployment.change'").fetchone()[
                    0
                ],
                4,
            )

    def test_approval_retains_evidence_after_replacement(self):
        initial = self.call(self.shadow())
        canary = self.act(initial, 'approve')
        self.act(canary, 'rollback')
        self.call(self.shadow())
        with storage.connect() as db:
            records = [
                json.loads(r[0])
                for r in db.execute('SELECT proof FROM private_approvals WHERE release=?', (initial['id'],))
            ]
        self.assertEqual([r['stage'] for r in records], ['review', 'canary', 'rolled_back'])
        self.assertEqual(records[1]['evidence'], initial['evidence'])
        self.assertEqual(records[1]['pair'], initial['pair'])
        self.assertEqual(records[1]['environment'], 'workspace-text-v1')
        self.assertNotIn('secret', str(records))

    def test_no_authority_no_consent_and_changed_report_do_not_call(self):
        request = self.shadow()
        self.request(self.path, request, self.cookie, status=403)
        with patch.object(self.accounts, 'principal', return_value=('member', False)):
            self.request(self.path, request, self.cookie, self.headers, status=403)
        for change in (
            dict(confirmed=1),
            dict(evidence='stale'),
            dict(params=dict(self.params, rules=dict(max_drop_pp=90))),
            dict(url='override'),
        ):
            self.call(dict(request, **change), 400)
        storage.patch('experiments', self.runs['id'], dict(status='interrupted'))
        self.call(request, 400)
        self.assertFalse(any(s.calls for s in self.hosts.values()))

    def test_change_or_failed_shadow_cannot_authorize(self):
        self.hosts['b'].reject = True
        failed = self.call(self.shadow())
        self.assertEqual(failed['stage'], 'failed')
        self.act(failed, 'approve', 400)
        self.hosts['b'].reject = False
        review = self.call(self.shadow())
        storage.patch('models', 'b', dict(version='new'))
        self.act(review, 'approve', 400)
        self.act(review, 'rollback')
        self.assertEqual([len(s.calls) for s in self.hosts.values()], [2, 2])

    def test_lost_response_or_rollback_never_reissues_call(self):
        canary = self.act(self.call(self.shadow()), 'approve')
        host = self.hosts['a']
        host.block = True
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(self.act, canary, 'send', 409, message='private-input')
            try:
                self.assertTrue(host.started.wait(3))
                active = self.call(dict(action='status'))
                self.assertTrue(active['busy'])
                self.act(canary, 'send', 409, message='private-input')
                self.act(active, 'send', 409, message='private-input')
                self.act(active, 'rollback')
            finally:
                host.resume.set()
            pending.result()
        self.assertEqual(self.call(dict(action='status'))['stage'], 'rolled_back')
        self.assertEqual(len(host.calls), 2)

    def test_failed_candidate_freezes_switch_without_request_replay(self):
        canary = self.act(self.call(self.shadow()), 'approve')
        self.hosts['b'].reject = True
        for _ in range(20):
            canary = self.act(canary, 'send', message='private-input')
        self.assertEqual(canary['stats']['candidate']['errors'], 1)
        self.assertNotIn('reply', canary)
        self.act(canary, 'promote', 400)
        self.assertEqual([len(s.calls) for s in self.hosts.values()], [20, 2])
        self.assertEqual(canary['stage'], 'rolled_back')
        self.assertEqual(self.act(canary, 'send', message='private-input')['served'], 'a')
