"""A query template does not authorize execution or store bound values."""

import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from dataforge.assets import files
from dataforge.ingestion import isolation, queries
from dataforge.platform import audit
from dataforge.training import recipes
from dataforge.web.auth import Denied
from tests import test_postgres_snapshot as fixture


class Grammar(unittest.TestCase):
    def test_subset_requires_named_values_and_explicit_projection(self):
        for sql in (
            'SELECT * FROM public.orders',
            'DELETE FROM public.orders',
            'SELECT buyer FROM public.orders; SELECT 1',
            'SELECT count(*) FROM public.orders',
            'SELECT buyer FROM public.orders WHERE buyer = 1',
            'SELECT buyer FROM public.orders -- notes',
            'SELECT buyer FROM public.orders WHERE buyer=:id OR 1=1',
            'SELECT buyer FROM public.orders ORDER BY hidden',
            'SELECT buyer FROM public.orders LIMIT 200',
            'SELECT buyer, amount AS buyer FROM public.orders',
        ):
            with self.subTest(sql=sql), self.assertRaises(ValueError):
                queries.parse(sql)


@unittest.skipUnless(os.environ.get('DATAFORGE_TEST_PG_BIN'), 'temporary PostgreSQL binaries')
class SQLWorkspace(unittest.TestCase):
    setUp = fixture.Snapshot.setUp
    grant = fixture.Snapshot.grant
    configure = fixture.Snapshot.configure
    params = fixture.Snapshot.params
    versions = fixture.Snapshot.versions

    def body(self):
        return dict(
            **self.params(self.member),
            sql='SELECT buyer, amount AS price FROM public.orders WHERE amount >= :minimum ORDER BY buyer',
            params={'minimum': '12.50'},
        )

    def test_save_preview_and_publish_all_201(self):
        self.db.execute("INSERT INTO public.orders SELECT 'B'||i,i+12,'hidden' FROM generate_series(1,200)i")
        body = self.body()
        saved = queries.write(self.member, 'save', dict(body, params={}, name='Orders'))
        self.assertEqual(len(queries.listing(self.member, self.team)['queries']), 1)
        self.assertNotIn('12.50', str(saved))
        self.assertFalse(self.versions())
        preview = queries.write(self.member, 'preview', body)
        self.assertEqual(preview['rows'], 201)
        self.assertEqual(len(preview['sample']), 5)
        self.assertNotIn('12.50', str(preview))
        self.assertFalse(self.versions())
        with self.assertRaises(ValueError):
            queries.write(
                self.member, 'publish', dict(body, proof=preview['proof'], params={'minimum': '50'})
            )
        result = queries.write(self.member, 'publish', dict(body, proof=preview['proof']))
        raw = files.read(self.member, self.team, result['version_id'])
        header, rows = recipes.read_csv(raw)
        self.assertEqual(header, ['buyer', 'price'])
        self.assertEqual(len(rows), 201)
        self.assertIn(['A', '12.50'], rows)
        self.assertNotIn('hidden', str(raw))
        self.assertNotIn('12.50', str(audit.dashboard(self.ctx)))
        self.assertNotIn('12.50', str(self.versions()))
        self.grant('data', 'source_view')
        self.assertFalse(self.versions())
        with self.assertRaises(Denied):
            queries.listing(self.member, self.team)

    def test_unapproved_filter_binding_and_bytes(self):
        body = self.body()
        for sql in (
            'SELECT hidden FROM public.orders',
            'SELECT buyer FROM public.orders WHERE hidden=:minimum',
            'SELECT buyer FROM public.unlisted',
            'SELECT buyer FROM public.orders WHERE buyer=:absent',
        ):
            with self.assertRaises((Denied, ValueError)):
                queries.write(self.member, 'preview', dict(body, sql=sql))
        safe = dict(
            body, sql='select buyer from public.orders where buyer = :x', params={'x': "A' OR '1'='1"}
        )
        self.assertFalse(queries.write(self.member, 'preview', safe)['valid'])
        self.db.execute(
            "INSERT INTO public.orders SELECT repeat('x',500),13,'test' FROM generate_series(1,8500)i"
        )
        with self.assertRaises(ValueError):
            queries.write(self.member, 'preview', body)
        self.assertFalse(self.versions())

    def test_cancel_during_actual_read(self):
        self.db.execute('ALTER TABLE public.orders RENAME TO orders_data')
        self.db.execute(
            'CREATE VIEW public.orders AS SELECT buyer,amount FROM public.orders_data,LATERAL pg_sleep(3)'
        )
        self.db.execute('GRANT SELECT ON public.orders TO first_reader')
        body = self.body()
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(queries.write, self.member, 'preview', body)
            until = time.monotonic() + 6
            while time.monotonic() < until:
                if self.db.execute(
                    "SELECT 1 FROM pg_stat_activity WHERE usename='first_reader' AND wait_event='PgSleep'"
                ).fetchone():
                    break
                time.sleep(0.02)
            (job,) = isolation.active(self.member, self.team)
            isolation.cancel(self.member, dict(project_id=self.team, id=job['id']))
            with self.assertRaisesRegex(ValueError, '取消'):
                future.result(timeout=4)
        self.assertFalse(self.versions())
        self.assertFalse(isolation.active(self.member, self.team))
