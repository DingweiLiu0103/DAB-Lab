"""Selected, immutable, read-only SQLite uploads. No file names or SQL from the browser."""

import json
import secrets
import sqlite3
import unittest

from dataforge.assets import files
from dataforge.web.auth import Denied
from tests import test_project_files


def sample():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE orders(id INTEGER PRIMARY KEY,code TEXT,amount REAL)')
    db.execute('CREATE TABLE other(id INTEGER PRIMARY KEY,code TEXT,amount REAL)')
    db.executemany(
        'INSERT INTO orders VALUES(?,?,?)',
        [(i, f'{i:06}', 1.25 if i % 2 else None) for i in reversed(range(1, 521))],
    )
    db.execute('INSERT INTO other SELECT * FROM orders')
    db.commit()
    return db


class SQLiteUpload(unittest.TestCase):
    request = test_project_files.ProjectFiles.request
    versions = test_project_files.ProjectFiles.versions

    def setUp(self):
        test_project_files.ProjectFiles.setUp(self)
        self.db = sample()
        self.addCleanup(self.db.close)

    def source(self):
        return dict(self.request(data=self.db.serialize(), fmt='sqlite'), sqlite_table='orders')

    def test_cross_page_order_nulls_types_and_publication(self):
        body = self.source()
        catalog = files.preview(self.ctx, {k: v for k, v in body.items() if k != 'sqlite_table'})
        self.assertEqual(catalog['sqlite_tables'], ['orders', 'other'])
        result = files.preview(self.ctx, body)
        self.assertNotIn('000011', json.dumps(result))
        self.assertEqual(result['count'], 520)
        self.assertEqual(
            result['sqlite']['types'], {'amount': ['null', 'real'], 'id': ['integer'], 'code': ['text']}
        )
        self.assertEqual(self.versions(), [])
        token = dict(body, review=result['review'], base_version=None, submission_id=secrets.token_hex(16))
        with self.assertRaises(ValueError):
            files.save(self.ctx, dict(token, sqlite_table='other'))
        self.db.execute('DELETE FROM orders WHERE id=257')
        with self.assertRaises(ValueError):
            files.save(
                self.ctx,
                dict(
                    self.source(),
                    review=result['review'],
                    base_version=None,
                    submission_id=token['submission_id'],
                ),
            )
        saved = files.save(self.ctx, token)
        self.assertEqual(saved, files.save(self.ctx, token))
        rows = files.read(self.ctx, self.pid, saved['version_id']).decode().splitlines()
        self.assertEqual(rows[256:258], ['256,000256,', '257,000257,1.25'])
        self.assertEqual([int(line.split(',')[0]) for line in rows[1:]], list(range(1, 521)))
        self.assertEqual(self.versions()[0]['sqlite']['table'], 'orders')

    def test_ungranted_and_non_tables_rejected(self):
        with self.assertRaises(Denied):
            files.preview(self.member, self.source())
        self.db.execute('CREATE VIEW summary AS SELECT * FROM orders')
        for table in ('summary', 'sqlite_schema', 'missing', 'orders; drop table orders'):
            with self.subTest(table=table), self.assertRaises(ValueError):
                files.preview(self.ctx, dict(self.source(), sqlite_table=table))
        with self.assertRaises(ValueError):
            files.preview(self.ctx, self.request(data=b'/absolute/path', fmt='sqlite'))

    def test_composite_key_and_quoted_name(self):
        self.db.execute('CREATE TABLE "订单""表"(a text,b int,detail text,primary key(a,b)) WITHOUT ROWID')
        self.db.executemany(
            'INSERT INTO "订单""表" VALUES(?,?,?)', [('B', 2, '{"x":2}'), ('A', 1, '{"x":1}')]
        )
        req = dict(self.source(), sqlite_table='订单"表')
        preview = files.preview(self.ctx, req)
        self.assertEqual(preview['sqlite']['order'], ['a', 'b'])
        self.assertEqual(preview['sqlite']['types']['detail'], ['text'])
        self.assertNotIn('{"x"', str(preview))
        for i in range(30):
            self.db.execute(f'CREATE TABLE extra{i}(k integer)')
        with self.assertRaisesRegex(ValueError, '32'):
            files.preview(self.ctx, self.source())

    def test_read_only_and_limits(self):
        from dataforge.ingestion import sqlite_upload

        with sqlite_upload.open_snapshot(self.db.serialize()) as source:
            with self.assertRaises(sqlite3.Error):
                source.execute('DELETE FROM orders')
        self.db.execute("UPDATE orders SET code=x'1100' WHERE id=1")
        with self.assertRaises(ValueError):
            files.preview(self.ctx, self.source())
        self.db.execute("UPDATE orders SET code='x' WHERE id=1")
        self.db.executemany("INSERT INTO orders(code) VALUES('x')", [()] * 20000)
        with self.assertRaises(ValueError):
            files.preview(self.ctx, self.source())
