"""PostgreSQL current-state feed and atomic publication of its UTC watermark."""

import os
import unittest
from unittest.mock import patch

from dataforge.assets import files, receipts
from dataforge.ingestion import selection, snapshots
from tests import test_postgres_snapshot


@unittest.skipUnless(os.getenv('DATAFORGE_TEST_PG_BIN'), 'temporary PostgreSQL binaries')
class Incremental(unittest.TestCase):
    configure = test_postgres_snapshot.Snapshot.configure
    params = test_postgres_snapshot.Snapshot.params
    grant = test_postgres_snapshot.Snapshot.grant

    def setUp(self):
        test_postgres_snapshot.Snapshot.setUp(self)
        self.db.execute("""ALTER TABLE public.orders ADD COLUMN changed timestamptz NOT NULL DEFAULT '2026-01-01 08:00+08',
            ADD COLUMN removed boolean NOT NULL DEFAULT FALSE""")
        self.db.execute("INSERT INTO public.orders(buyer,amount) VALUES('B',2),('C',3)")
        self.source['tables']['public.orders'] += ['changed', 'removed']
        self.configure()
        self.plan = test_postgres_snapshot.Snapshot.plan(self)
        self.plan['sync'] = dict(key='buyer', stamp='changed', deleted='removed', hours=24, mode='merge')

    def review(self):
        result = selection.preview(self.member, self.plan)
        return result, dict(self.plan, proof=result['proof'])

    def publish(self):
        preview, request = self.review()
        item = snapshots.save(self.member, request)
        self.assertEqual(item, snapshots.save(self.member, request))
        return preview, item['version_id']

    def read(self, version):
        return files.read(self.member, self.team, version)

    def test_ties_late_updates_tombstones_and_rebuild(self):
        first, base = self.publish()
        self.assertEqual(first['database']['sync']['watermark'], '2026-01-01T00:00:00+00:00')
        self.assertEqual(self.publish()[1], base)
        self.db.execute("UPDATE public.orders SET amount=4,changed='2026-01-03 12:00+00' WHERE buyer='B'")
        _, second = self.publish()
        self.db.execute("""UPDATE public.orders SET removed=true,changed='2026-01-03 12:00+00' WHERE buyer='C';
            INSERT INTO public.orders(buyer,amount,changed) VALUES('D',5,'2026-01-03 11:00+00'),('E',6,'2026-01-03 12:00+00')""")
        preview, last = self.publish()
        self.assertEqual(preview['database']['sync']['removed'], 1)
        self.assertEqual(preview['database']['sync']['scanned'], 4)
        self.assertEqual(self.read(last), b'buyer,amount\nA,12.50\nB,4.00\nD,5.00\nE,6.00\n')
        self.assertIn(b'C,3.00', self.read(second))
        self.assertIn(b'B,2.00', self.read(base))
        self.plan['sync']['mode'] = 'rebuild'
        rebuilt, _ = self.publish()
        self.assertEqual(rebuilt['sha256'], preview['sha256'])

    def test_backfill_and_physical_delete_require_rebuild(self):
        self.publish()
        self.db.execute("UPDATE public.orders SET changed='2026-01-06 00:00+00' WHERE buyer='B'")
        _, base = self.publish()
        self.db.execute("""DELETE FROM public.orders WHERE buyer='C';
            INSERT INTO public.orders(buyer,amount,changed) VALUES('L',9,'2026-01-02 00:00+00')""")
        _, same = self.publish()
        self.assertEqual(same, base)
        self.plan['sync']['mode'] = 'rebuild'
        _, fresh = self.publish()
        self.assertNotIn(b'C,', self.read(fresh))
        self.assertIn(b'L,9.00', self.read(fresh))
        self.assertIn(b'C,', self.read(base))

    def test_late_publisher_never_overwrites_newer_commit(self):
        self.publish()
        self.db.execute("UPDATE public.orders SET amount=8,changed='2026-01-04 00:00+00' WHERE buyer='A'")
        _, old = self.review()
        real = selection.preview

        def race(*args, **kwargs):
            snapshot = real(*args, **kwargs)
            with patch.object(selection, 'preview', real):
                self.db.execute(
                    "UPDATE public.orders SET amount=9,changed='2026-01-05 00:00+00' WHERE buyer='A'"
                )
                self.publish()
            return snapshot

        with patch.object(selection, 'preview', race), self.assertRaisesRegex(ValueError, '基线'):
            snapshots.save(self.member, old)
        status, _ = self.review()
        self.assertEqual(status['database']['sync']['watermark'], '2026-01-05T00:00:00+00:00')

    def test_changed_input_duplicate_and_rollback(self):
        _, base = self.publish()
        _, request = self.review()
        self.db.execute("UPDATE public.orders SET amount=8,changed='2026-01-04 00:00+00' WHERE buyer='B'")
        with self.assertRaises(ValueError):
            snapshots.save(self.member, request)
        preview, request = self.review()
        with (
            patch.object(
                receipts.audit,
                'record',
                side_effect=lambda ctx, action, **kwargs: (
                    (_ for _ in ()).throw(RuntimeError()) if action == 'data.import' else None
                ),
            ),
            self.assertRaises(RuntimeError),
        ):
            snapshots.save(self.member, request)
        repeated, _ = self.review()
        self.assertEqual(preview['proof'], repeated['proof'])
        self.assertEqual(repeated['database']['sync']['base'], base)
        self.db.execute("INSERT INTO public.orders(buyer,amount) VALUES('B',9)")
        with self.assertRaises(ValueError):
            self.review()
