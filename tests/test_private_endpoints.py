"""Local OpenAI-compatible endpoint, explicit consent and no implicit capability calls."""

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from dataforge import storage as s
from dataforge.evaluation import experiments
from dataforge.models import client, connections


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        doc = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.calls.append(doc)
        self.send_response(200)
        self.end_headers()
        if doc['stream']:
            self.wfile.write(b'data: {"choices":[{"delta":{"content":"private"}}]}\n\n')
            if not self.server.interrupt:
                self.wfile.write(
                    b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
                )
        else:
            self.wfile.write(b'{"choices":[{"message":{"content":"private"}}]}')


class PrivateEndpoints(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(s, 'DATA', Path(temp)))
        s.init()
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), Stub)
        self.http.calls = []
        self.http.interrupt = False
        worker = threading.Thread(target=self.http.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.profile = dict(
            scope='loopback', context=4096, tools=False, vision=False, usage=False, stream=True
        )
        self.body = dict(
            base_url=f'http://127.0.0.1:{self.http.server_port}/v1',
            api_key='synthetic',
            model='orders',
            version='rev-7',
            private_endpoint=self.profile,
        )
        self.saved = connections.configure(self.body)
        self.model = s.get('models', self.saved['id'])
        self.approval = dict(confirm=True, snapshot=self.saved['snapshot_id'], probe_id='e' * 32)

    def test_profile_validation_no_network_and_unsupported_capabilities(self):
        self.assertEqual(self.saved['private_endpoint'], self.profile)
        self.assertNotIn('synthetic', str(self.saved))
        for overrides in (
            dict(version=''),
            dict(private_endpoint=dict(self.profile, scope='private')),
            dict(private_endpoint=dict(self.profile, vision='yes')),
            dict(private_endpoint=dict(self.profile, context=0)),
            dict(base_url='https://example.com/v1'),
            dict(api_key=''),
        ):
            with self.assertRaises(ValueError):
                connections.configure(dict(self.body, **overrides))
        for messages, opts in (
            ([], dict(tools=[{}])),
            ([], dict(max_tokens=4096)),
            ([dict(role='user', content=[dict(type='image_url')])], {}),
        ):
            with self.assertRaises(ValueError):
                client.api_call(self.model, messages, **opts)
        self.assertEqual(self.http.calls, [])

    def test_probe_consent_replay_interruption_and_unknown_cost(self):
        for approval in (None, dict(self.approval, confirm=False), dict(self.approval, snapshot='stale')):
            with self.assertRaises(ValueError):
                connections.probe(self.model['id'], approval)
        self.assertEqual(self.http.calls, [])
        result = connections.probe(self.model['id'], self.approval)
        self.assertTrue(result['ok'])
        self.assertIsNone(result['cost'])
        self.assertFalse(result['usage_known'])
        self.assertNotIn('private', json.dumps(result))
        self.assertEqual(result, connections.probe(self.model['id'], self.approval))
        self.assertEqual(len(self.http.calls), 1)
        self.assertTrue(self.http.calls[0]['stream'])
        self.http.interrupt = True
        approval = dict(self.approval, probe_id='f' * 32)
        with self.assertRaisesRegex(ValueError, '中断'):
            connections.probe(self.model['id'], approval)
        with self.assertRaises(ValueError):
            connections.probe(self.model['id'], approval)
        self.assertEqual(len(self.http.calls), 2)

    def test_reconfigured_connection_rejects_prior_consent(self):
        key = self.model['id']
        saved = connections.configure(
            dict(
                self.body,
                id=key,
                base_url='http://10.0.0.1/v1',
                private_endpoint=dict(self.profile, scope='private'),
            )
        )
        self.assertEqual(saved['private_endpoint']['scope'], 'private')
        connections.configure(dict(self.body, id=key, private_endpoint=None))
        with self.assertRaises(ValueError):
            connections.probe(key, self.approval)
        self.assertFalse(self.http.calls)

    def test_benchmark_approval_and_capability_snapshot(self):
        key = self.model['id']
        req = dict(
            id=key,
            levels=[1],
            submission_id='c' * 32,
            snapshots=dict(models={key: self.saved['snapshot_id']}, datasets={}),
        )
        for change in ({}, dict(confirm=True), dict(confirm=True, usage=True)):
            with self.assertRaises(ValueError):
                experiments.create_benchmark(dict(req, **change))
        saved = connections.configure(
            dict(self.body, id=key, private_endpoint=dict(self.profile, usage=True))
        )
        req.update(confirm=True, snapshots=dict(models={key: saved['snapshot_id']}, datasets={}))
        with self.assertRaises(ValueError):
            experiments.create_benchmark(dict(req, short_tokens=4096))
        with self.assertRaises(ValueError):
            experiments.create_benchmark(dict(req, confirm=False))
        run = experiments.create_benchmark(req)
        self.assertEqual(run['models'][0]['private_endpoint']['context'], 4096)
        self.assertEqual(experiments.create_benchmark(req)['id'], run['id'])
        self.assertEqual(self.http.calls, [])
