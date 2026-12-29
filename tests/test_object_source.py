"""Versioned objects served only by a loopback fixture. Real CSV and Parquet payloads."""

import json
import secrets
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from dataforge import storage
from dataforge.assets import files
from dataforge.ingestion import selection, snapshots
from tests import test_sources


class Objects(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        s = self.server
        route = urlsplit(self.path)
        params = parse_qs(route.query)
        if self.headers.get('Authorization') != 'Bearer ' + s.token:
            return self.send_error(401)
        if route.path == '/storage/v1/b/orders-test/o' and params.get('prefix') == ['daily/']:
            s.lists += 1
            items = [dict(name=k, size=str(len(v)), generation=s.generation) for k, v in s.objects.items()]
            if s.mode == 'overflow':
                items[0]['size'] = str(5 * 1024**2)
            if s.mode == 'escape':
                items[0]['name'] = 'foreign/dt=2026-01-01/part-0-of-1.csv'
            if s.mode == 'replace' and s.lists % 2 == 0:
                items[0]['generation'] = '77'
            content = json.dumps(dict(items=items)).encode()
        elif route.path.startswith('/storage/v1/b/orders-test/o/'):
            name = unquote(route.path.split('/o/', 1)[1])
            if (
                name not in s.objects
                or params.get('generation') != [s.generation]
                or params.get('alt') != ['media']
                or s.mode == 'missing'
            ):
                return self.send_error(404)
            s.reads.append(name)
            content = s.objects[name]
        else:
            return self.send_error(400)
        self.send_response(200)
        self.send_header('Content-Length', str(len(content)))
        self.end_headers()
        self.wfile.write(content)


def service():
    server = ThreadingHTTPServer(('127.0.0.1', 0), Objects)
    server.token = secrets.token_hex(20)
    server.mode = 'ok'
    server.generation = '16'
    server.lists = 0
    server.reads = []
    server.objects = {
        f'daily/dt=2026-01-01/part-{i}-of-2.csv': f'buyer,amount\n00{i},12\n'.encode() for i in range(2)
    }
    return server


class ObjectSource(unittest.TestCase):
    configure = test_sources.SourceTests.configure
    params = test_sources.SourceTests.params
    grant = test_sources.SourceTests.grant

    def setUp(self):
        test_sources.SourceTests.setUp(self)
        self.grant('data', 'source_view', 'source_use')
        self.srv = service()
        thread = threading.Thread(target=self.srv.serve_forever, kwargs={'poll_interval': 0.03}, daemon=True)
        thread.start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.srv.shutdown)
        target = dict(
            host='127.0.0.1', scheme='http', port=self.srv.server_port, bucket='orders-test', prefix='daily/'
        )
        self.source.update(
            kind='object', connector='gcs', tables={'records': ['buyer', 'amount']}, credentials=['a']
        )
        self.config.write_text(json.dumps(dict(endpoints=dict(east=target), sources=[self.source])))
        self.vault.write_text(json.dumps({'a': dict(target=target, token=self.srv.token)}))

    def plan(self):
        p = self.params(self.member)
        return dict(
            project_id=self.team,
            revision=p['revision'],
            inputs=[dict(source='orders', version=p['version'], table='records')],
            output=[dict(index=0, column=c, name=c) for c in ('buyer', 'amount')],
            order='buyer',
        )

    def test_frozen_csv_manifest_recheck_and_local_copy(self):
        body = self.plan()
        review = selection.preview(self.member, body)
        manifest = review['database']['objects']
        self.assertEqual(len(manifest), 2)
        self.assertEqual(manifest[0]['partition'], '2026-01-01')
        self.assertEqual(manifest[1]['generation'], '16')
        self.assertEqual(len(manifest[1]['sha256']), 64)
        self.assertNotIn('orders-test', json.dumps(review))
        request = dict(body, proof=review['proof'])
        self.srv.generation = '17'
        with self.assertRaises(ValueError):
            snapshots.save(self.member, request)
        self.srv.generation = '16'
        saved = snapshots.save(self.member, request)
        self.srv.objects.clear()
        self.assertEqual(
            files.read(self.member, self.team, saved['version_id']), b'buyer,amount\n000,12\n001,12\n'
        )

    def test_recycle_without_etl_database(self):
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

    def test_fail_closed_on_changes_gaps_and_quota(self):
        for mode in ('overflow', 'escape', 'replace', 'missing'):
            self.srv.mode = mode
            self.srv.lists = 0
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                selection.preview(self.member, self.plan())
        self.srv.mode = 'ok'
        self.srv.objects.popitem()
        with self.assertRaises(ValueError):
            selection.preview(self.member, self.plan())

    def test_compressed_input_cannot_bypass_output_quota(self):
        import duckdb

        path = Path(storage.DATA) / 'compressed.parquet'
        with duckdb.connect(config={'threads': '1'}) as db:
            db.execute(
                "COPY (SELECT repeat('a',480) AS buyer, i AS amount FROM range(10000) t(i)) TO ? (FORMAT PARQUET)",
                [str(path)],
            )
        self.assertLess(path.stat().st_size, 1024**2)
        self.srv.objects = {'daily/dt=2026-01-01/part-0-of-1.parquet': path.read_bytes()}
        with self.assertRaisesRegex(ValueError, '解码结果超限'):
            selection.preview(self.member, self.plan())

    def test_parquet_and_schema_drift(self):
        import duckdb

        path = Path(storage.DATA) / 'sample.parquet'
        with duckdb.connect(config={'threads': '1'}) as db:
            db.execute("COPY (SELECT '0003' AS buyer, 23 AS amount) TO ? (FORMAT PARQUET)", [str(path)])
        self.srv.objects = {'daily/dt=2026-01-01/part-0-of-1.parquet': path.read_bytes()}
        body = self.plan()
        preview = selection.preview(self.member, body)
        self.assertEqual(preview['rows'], 1)
        self.assertEqual(preview['database']['objects'][0]['format'], 'parquet')
        saved = snapshots.save(self.member, dict(body, proof=preview['proof']))
        self.assertIn(b'0003,23', files.read(self.member, self.team, saved['version_id']))
        self.srv.objects['daily/dt=2026-01-02/part-0-of-1.csv'] = b'buyer,price\n0002,14\n'
        with self.assertRaises(ValueError):
            selection.preview(self.member, body)
