"""A local cursor source. No external targets, model requests or live credentials."""

import json
import secrets
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from dataforge import storage
from dataforge.assets import files
from dataforge.ingestion import selection, snapshots, sources
from dataforge.web.auth import Denied
from tests import test_sources


class API(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        server = self.server
        server.calls.append(self.path)
        server.authorized.append(self.headers.get('Authorization') == 'Bearer ' + server.token)
        second = self.path == '/orders?cursor=two'
        mode = server.mode
        if mode == 'redirect':
            self.send_response(302)
            self.send_header('Location', server.redirect)
            self.end_headers()
            return
        if second and mode == 'rate':
            self.send_response(429)
            self.send_header('Retry-After', '1')
            self.end_headers()
            return
        rows = [dict(buyer='002' if second else '001', amount=42, unselected='sensitive')]
        if second and mode == 'repeat':
            rows[0]['buyer'] = '001'
        if mode == 'missing':
            del rows[0]['amount']
        if mode == 'large':
            rows[0]['amount'] = 'x' * (1024 * 1024 + 1)
        data = json.dumps(
            dict(
                rows=rows,
                next=None if second and mode != 'cycle' else 'two',
                snapshot='other' if second and mode == 'drift' else 'v1',
            )
        ).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass


class HTTPSource(unittest.TestCase):
    configure = test_sources.SourceTests.configure
    params = test_sources.SourceTests.params
    grant = test_sources.SourceTests.grant

    def server(self):
        srv = ThreadingHTTPServer(('127.0.0.1', 0), API)
        srv.token = secrets.token_hex(24)
        srv.mode = 'ok'
        srv.calls = []
        srv.authorized = []
        thread = threading.Thread(target=srv.serve_forever, kwargs={'poll_interval': 0.03}, daemon=True)
        thread.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(srv.shutdown)
        return srv

    def setUp(self):
        test_sources.SourceTests.setUp(self)
        self.grant('data', 'source_view', 'source_use')
        self.srv = self.server()
        self.target = dict(scheme='http', host='127.0.0.1', port=self.srv.server_port, path='/orders')
        self.source.update(
            kind='api',
            connector='http',
            tables={'records': ['buyer', 'amount']},
            credentials=['a'],
            key='buyer',
            interval_ms=100,
        )
        self.config.write_text(json.dumps(dict(endpoints=dict(east=self.target), sources=[self.source])))
        self.vault.write_text(json.dumps({'a': dict(target=self.target, token=self.srv.token)}))

    def plan(self):
        p = self.params(self.member)
        return dict(
            project_id=self.team,
            revision=p['revision'],
            inputs=[dict(source='orders', version=p['version'], table='records')],
            output=[dict(index=0, column=c, name=c) for c in ('buyer', 'amount')],
            order='buyer',
        )

    def test_probe_and_credentials_bound_to_one_route(self):
        response = sources.write(self.member, 'probe', self.params(self.member))
        self.assertEqual(response['metadata']['records'][0], dict(name='buyer', type='text'))
        self.assertNotIn('001', str(response['metadata']))
        self.vault.write_text(
            json.dumps({'a': dict(target=dict(self.target, path='/other'), token=self.srv.token)})
        )
        with self.assertRaises(ValueError):
            selection.preview(self.member, self.plan())
        self.assertEqual(self.srv.calls, ['/orders'])

    def test_revocation_between_pages_sends_no_further_request(self):
        from unittest.mock import patch

        from dataforge.ingestion import isolation

        run = isolation._Job.run

        def revoke(job, name, *args):
            data = run(job, name, *args)
            if name == 'http-page':
                self.grant('data')
            return data

        with patch.object(isolation._Job, 'run', revoke), self.assertRaises(Denied):
            selection.preview(self.member, self.plan())
        self.assertEqual(self.srv.calls, ['/orders'])

    def test_paginate_mask_and_recheck_snapshot(self):
        info = sources.listing(self.member, self.team)
        body = self.plan()
        preview = selection.preview(self.member, body)
        self.assertEqual(preview['rows'], 2)
        self.assertEqual(preview['database']['pages'], 2)
        values = json.dumps([info, preview])
        for value in ('127.0.0.1', 'sensitive', self.srv.token, '/orders'):
            self.assertNotIn(value, values)
        request = dict(body, proof=preview['proof'])
        saved = snapshots.save(self.member, request)
        self.assertEqual(saved, snapshots.save(self.member, request))
        self.assertEqual(self.srv.calls, ['/orders', '/orders?cursor=two'] * 2)
        self.assertTrue(all(self.srv.authorized))
        self.assertEqual(
            files.read(self.member, self.team, saved['version_id']), b'buyer,amount\n001,42\n002,42\n'
        )
        self.grant('data')
        with self.assertRaises(Denied):
            files.read(self.member, self.team, saved['version_id'])

    def test_recycle_http_receipt(self):
        from dataforge.assets import controls

        body = self.plan()
        version = snapshots.save(
            self.member, dict(body, proof=selection.preview(self.member, body)['proof'])
        )['version_id']
        proof = controls.inspect(self.ctx, None, self.team, version)['proof']
        reply = controls.remove(
            self.ctx,
            None,
            dict(
                project_id=self.team, revision=body['revision'], version=version, proof=proof, confirmed=True
            ),
        )
        self.assertEqual(reply['removed'], 1)

    def test_reject_bad_responses_without_following_redirect(self):
        other = self.server()
        self.srv.redirect = f'http://127.0.0.1:{other.server_port}/orders'
        for mode in ('large', 'missing', 'repeat', 'cycle', 'drift', 'redirect'):
            self.srv.mode = mode
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                selection.preview(self.member, self.plan())
        self.assertFalse(other.calls)

    def test_limited_save_resumes_from_checkpoint(self):
        import time

        plan = self.plan()
        preview = selection.preview(self.member, plan)
        req = dict(plan, proof=preview['proof'])
        self.srv.calls.clear()
        self.srv.mode = 'rate'
        import os
        import subprocess
        import sys

        script = """import json,sys
from dataforge.platform.access import ProjectContext
from dataforge.ingestion import snapshots
try:
    snapshots.save(ProjectContext('alice',False,False),json.load(sys.stdin))
except ValueError as exc:
    if '限流' in str(exc):
        sys.exit(17)
    raise
"""
        proc = subprocess.run(
            [sys.executable, '-B', '-c', script],
            input=json.dumps(req),
            text=True,
            timeout=20,
            env=dict(os.environ, DATAFORGE_DATA_DIR=str(storage.DATA)),
        )
        self.assertEqual(proc.returncode, 17)
        with storage.connect() as db:
            payload = db.execute('SELECT content FROM http_checkpoints').fetchone()[0]
        self.assertNotIn('"buyer"', payload)
        self.assertEqual(self.srv.calls, ['/orders', '/orders?cursor=two'])
        self.srv.mode = 'ok'
        time.sleep(1.1)
        saved = snapshots.save(self.member, req)
        self.assertEqual(self.srv.calls, ['/orders', '/orders?cursor=two', '/orders?cursor=two'])
        self.assertEqual(len(files.read(self.member, self.team, saved['version_id']).splitlines()), 3)
        with storage.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM http_checkpoints').fetchone()[0], 0)
