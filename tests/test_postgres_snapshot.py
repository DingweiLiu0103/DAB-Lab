"""Synthetic loopback PostgreSQL with a dedicated non-writing login."""

import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from dataforge.assets import catalog, files, quality
from dataforge.ingestion import selection, snapshots
from dataforge.web.auth import Denied
from tests import pg_fixture, test_sources


@unittest.skipUnless(os.environ.get('DATAFORGE_TEST_PG_BIN'), 'temporary PostgreSQL binaries')
class Snapshot(unittest.TestCase):
    request = test_sources.SourceTests.request
    reviewed = test_sources.SourceTests.reviewed
    configure = test_sources.SourceTests.configure
    params = test_sources.SourceTests.params
    grant = test_sources.SourceTests.grant

    def setUp(self):
        test_sources.SourceTests.setUp(self)
        self.endpoint, self.passwords, self.db = self.enterContext(pg_fixture.cluster())
        self.grant('data', 'source_view', 'source_use')
        self.configure()

    def plan(self):
        p = self.params(self.member)
        return dict(
            project_id=self.team,
            revision=p.pop('revision'),
            inputs=[dict(source='orders', version=p['version'], table='public.orders')],
            output=[dict(index=0, column=c, name=c) for c in ('buyer', 'amount')],
            order='buyer',
        )

    def review(self):
        plan = self.plan()
        review = selection.preview(self.member, plan)
        self.assertEqual(review['database']['isolation'], 'repeatable read')
        self.assertTrue(review['database']['timezone'])
        self.assertTrue(review['database']['server_version'])
        return dict(**plan, proof=review['proof'])

    def versions(self):
        return catalog.build(self.member, None, self.team)['assets']

    def test_revocation_before_commit_cannot_leave_an_import(self):
        confirmed = self.review()
        live = True
        record = quality.record

        def expire(*args):
            nonlocal live
            record(*args)
            live = False

        with patch.object(quality, 'record', side_effect=expire), self.assertRaises(Denied):
            snapshots.save(self.member, confirmed, current=lambda: live)
        self.assertEqual(self.versions(), [])
        saved = snapshots.save(self.member, confirmed)
        with self.assertRaises(Denied):
            snapshots.save(self.member, confirmed, current=lambda: False)
        self.assertEqual(saved, snapshots.save(self.member, confirmed))
        self.assertEqual(len(self.versions()), 1)

    def test_precision_replay_immutable_and_revoke(self):
        self.db.execute("INSERT INTO public.orders VALUES('B',9876543210.01,'private')")
        self.db.execute("ALTER TABLE public.orders ADD COLUMN day date DEFAULT DATE '2026-01-01'")
        self.db.execute("INSERT INTO public.orders VALUES('C',1,'private',DATE '2026-01-02')")
        self.source['tables']['public.orders'].append('day')
        self.configure()
        body = self.plan()
        body['inputs'][0]['period'] = dict(column='day', start='2026-01-01', end='2026-01-01')
        review = selection.preview(self.member, body)
        confirmed = dict(**body, proof=review['proof'])
        accepted = snapshots.save(self.member, confirmed)
        self.assertEqual(accepted, snapshots.save(self.member, confirmed))
        (asset,) = self.versions()
        self.assertEqual(asset['delivery']['database'], review['database'])
        self.assertEqual(asset['content'], review['sha256'])
        raw = b'buyer,amount\nA,12.50\nB,9876543210.01\n'
        self.assertEqual(files.read(self.member, self.team, asset['version_id']), raw)
        other = files.save(self.ctx, self.reviewed(data=raw))
        self.assertEqual(asset['content'], catalog.build(self.ctx, None, self.pid)['assets'][0]['content'])
        self.assertNotEqual(other['version_id'], asset['version_id'])
        self.assertNotIn('127.0.0.1', str(asset))
        self.assertNotIn('private', str(asset))
        self.db.execute('UPDATE public.orders SET amount=7')
        self.assertEqual(files.read(self.member, self.team, asset['version_id']), raw)
        self.grant('data', 'source_view')
        self.assertFalse(self.versions())
        with self.assertRaises(Denied):
            snapshots.save(self.member, confirmed)

    def test_changed_after_preview_timeout_and_overflow(self):
        body = self.review()
        self.db.execute("INSERT INTO public.orders VALUES('B',1,'private')")
        with self.assertRaises(ValueError):
            snapshots.save(self.member, body)
        with self.db.transaction():
            self.db.execute('LOCK TABLE public.orders IN ACCESS EXCLUSIVE MODE')
            with self.assertRaises(ValueError):
                snapshots.save(self.member, body)
        self.db.execute("INSERT INTO public.orders SELECT i::text,i,'x' FROM generate_series(1,20001)i")
        with self.assertRaises(ValueError):
            snapshots.save(self.member, body)
        self.assertEqual(self.versions(), [])

    def test_concurrent_update_and_connection_loss(self):
        self.db.execute('ALTER TABLE public.orders RENAME TO orders_data')
        self.db.execute("""CREATE VIEW public.orders AS
            SELECT buyer,amount FROM public.orders_data, LATERAL pg_sleep(0.8)""")
        self.db.execute('GRANT SELECT ON public.orders TO first_reader')
        body = self.review()
        with ThreadPoolExecutor(1) as pool:
            for disconnect in (True, False):
                response = pool.submit(snapshots.save, self.member, body)
                until = time.monotonic() + 6
                while time.monotonic() < until:
                    reader = self.db.execute("""SELECT pid FROM pg_stat_activity WHERE usename='first_reader'
                        AND application_name='dab-catalog' AND wait_event='PgSleep'""").fetchone()
                    if reader:
                        break
                    time.sleep(0.02)
                self.assertTrue(reader)
                if disconnect:
                    self.db.execute('SELECT pg_terminate_backend(%s)', (reader[0],))
                    with self.assertRaises(ValueError):
                        response.result(timeout=6)
                    self.assertFalse(self.versions())
                else:
                    self.db.execute('UPDATE public.orders_data SET amount=9')
                    version = response.result(timeout=6)['version_id']
                    self.assertIn(b'12.50', files.read(self.member, self.team, version))
