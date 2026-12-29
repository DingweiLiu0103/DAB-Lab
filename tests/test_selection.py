"""Bounded read-only preflight for the published order fixture."""

import hashlib
import json
import os
import unittest

from dataforge.assets import files
from dataforge.ingestion import selection, sources
from dataforge.platform import audit
from dataforge.training import recipes
from dataforge.web.auth import Denied
from tests import pg_fixture, test_sources

COLUMNS = ['buyer', 'region', 'days', 'units', 'price', 'refund_7d']
ROWS = [
    [f'C{i % 30:02d}', 'E' if i % 3 == 0 else 'W', i + 1, i % 4 + 1, 10, int(i % 7 < 2)] for i in range(120)
]
BUYERS = [r[:2] for r in ROWS[:30]]
BASE = ['buyer', 'days', 'units', 'price', 'refund_7d']


class Selections(unittest.TestCase):
    request = test_sources.SourceTests.request
    reviewed = test_sources.SourceTests.reviewed
    configure = test_sources.SourceTests.configure
    grant = test_sources.SourceTests.grant

    def setUp(self):
        test_sources.SourceTests.setUp(self)
        self.primary = self.file('sales', BASE, [[r[0], *r[2:]] for r in ROWS])
        self.dimension = self.file('buyers', ['buyer', 'region'], BUYERS)
        self.single = self.file('all_orders', COLUMNS, ROWS)

    def file(self, name, columns, rows):
        version = files.save(self.ctx, self.reviewed(name=name, data=recipes.csv_bytes(columns, rows)))[
            'version_id'
        ]
        return dict(
            id=name,
            name=name,
            project=self.pid,
            kind='file',
            connector='project_csv',
            version=version,
            tables={'records': columns},
        )

    def plan(self, *specs, endpoints=None):
        self.config.write_text(json.dumps(dict(endpoints=endpoints or {}, sources=specs)))
        view = sources.listing(self.ctx, self.pid)
        chosen = []
        for i, s in enumerate(view['sources']):
            item = dict(source=s['id'], version=s['version'], table=next(iter(s['tables'])))
            if i:
                item['join'] = dict(left='buyer', right='buyer')
            chosen.append(item)
        fields = [dict(index=int(k == 'region' and len(specs) > 1), column=k, name=k) for k in COLUMNS]
        return dict(project_id=self.pid, revision=1, inputs=chosen, output=fields, order='days')

    def verify_orders(self, body):
        result = selection.preview(self.ctx, body)
        self.assertEqual(result['rows'], 120)
        self.assertEqual(result['columns'], COLUMNS)
        self.assertEqual(result['sha256'][:12], 'c0e332aa3ece')
        self.assertEqual(result['sha256'], hashlib.sha256(recipes.csv_bytes(COLUMNS, ROWS)).hexdigest())
        self.assertEqual(result['duplicates'], 0)
        self.assertEqual(result['unmatched'], 0)
        self.assertTrue(result['valid'])
        self.assertEqual(result['sample'], [['•••'] * 6] * 5)
        visible = json.dumps([result, audit.dashboard(self.ctx)])
        for private in ('C01', '127.0.0.1', 'password', 'first_reader', 'SELECT ', *self.passwords.values()):
            self.assertNotIn(private, visible)
        return result

    def test_single_and_joined_have_same_rows_distinct_proofs(self):
        a = self.verify_orders(self.plan(self.single))
        b = self.verify_orders(self.plan(self.primary, self.dimension))
        self.assertNotEqual(a['proof'], b['proof'])
        self.assertEqual([s['rows'] for s in b['inputs']], [120, 30])

    def test_dates_renaming_and_missing_key_diagnostics(self):
        dated = self.file(
            'recent', ['buyer', 'date', 'old'], [['C01', '2026-01-01', '1'], ['C02', '2026-01-02', '2']]
        )
        spec = self.plan(dated)
        spec['inputs'][0]['period'] = dict(column='date', start='2026-01-02', end='2026-01-02')
        spec.update(output=[dict(index=0, column='old', name='amount')], order='amount')
        self.assertEqual(selection.preview(self.ctx, spec)['rows'], 1)
        broken = self.file('ambiguous', ['buyer', 'region'], BUYERS[1:] + [BUYERS[1]])
        result = selection.preview(self.ctx, self.plan(self.primary, broken))
        self.assertFalse(result['valid'])
        self.assertEqual(result['duplicates'], 1)
        self.assertEqual(result['unmatched'], 4)
        self.assertIsNone(result['sha256'])
        self.assertIsNone(result['proof'])
        self.assertEqual(result['sample'], [])

    def test_four_sources_identify_each_bad_lookup_without_double_counting(self):
        # Missing buyer 00 affects the same four orders in two lookups.
        bad_regions = self.file('regions', ['buyer', 'region'], BUYERS[1:] + [BUYERS[1], BUYERS[1]])
        tiers = self.file('tiers', ['buyer', 'tier'], [[k, 'priority'] for k, _ in BUYERS[2:]])
        stores = self.file('stores', ['buyer', 'store'], [[k, 'north'] for k, _ in BUYERS])
        body = self.plan(self.primary, bad_regions, tiers, stores)
        body['output'].extend(
            [dict(index=i, column=name, name=name) for i, name in [(2, 'tier'), (3, 'store')]]
        )
        result = selection.preview(self.ctx, body)
        self.assertFalse(result['valid'])
        self.assertEqual((result['duplicates'], result['unmatched']), (2, 8))
        self.assertEqual(
            result['joins'],
            [
                dict(index=1, duplicates=2, empty=0, unmatched=4),
                dict(index=2, duplicates=0, empty=0, unmatched=8),
                dict(index=3, duplicates=0, empty=0, unmatched=0),
            ],
        )
        self.assertEqual(result['sample'], [])
        for key in ('sha256', 'proof', 'template'):
            self.assertIsNone(result[key])
        for text in ('C00', 'C01', 'priority', 'north'):
            self.assertNotIn(text, json.dumps(result))

        tiers = self.file('alltiers', ['buyer', 'tier'], [[k, 'priority'] for k, _ in BUYERS])
        clean = self.plan(self.primary, self.dimension, tiers, stores)
        clean['output'] = body['output']
        fixed = selection.preview(self.ctx, clean)
        self.assertTrue(fixed['valid'])
        self.assertEqual(fixed['rows'], 120)
        self.assertEqual(
            fixed['joins'], [dict(index=i, duplicates=0, empty=0, unmatched=0) for i in range(1, 4)]
        )
        self.assertTrue(fixed['proof'] and fixed['template'])

    def test_empty_lookup_key_is_reported_even_when_all_orders_match(self):
        lookup = self.file('nullkey', ['buyer', 'region'], BUYERS + [['', 'hidden-region']])
        result = selection.preview(self.ctx, self.plan(self.primary, lookup))
        self.assertFalse(result['valid'])
        self.assertEqual(result['joins'], [dict(index=1, duplicates=0, empty=1, unmatched=0)])
        self.assertIsNone(result['proof'])
        self.assertNotIn('hidden-region', json.dumps(result))

    def test_block_extra_sql_missing_columns_revocation_and_cross_project(self):
        spec = self.plan(self.single)
        with self.assertRaises(Denied):
            selection.preview(self.member, spec)
        with self.assertRaises(Denied):
            selection.preview(self.ctx, spec, current=lambda: False)
        for change in (
            dict(sql='SELECT 1'),
            dict(inputs=[dict(spec['inputs'][0], table='x')]),
            dict(output=[dict(spec['output'][0], column='secret')]),
            dict(output=spec['output'] * 2),
        ):
            with self.assertRaises(ValueError):
                selection.preview(self.ctx, dict(spec, **change))
        with self.assertRaises(Denied):
            selection.preview(self.ctx, dict(spec, project_id=self.team))

    def clusters(self):
        endpoints = {}
        vault = {}
        specs = []
        for i, (table, definition, rows) in enumerate(
            (
                (
                    'sales',
                    'buyer text, days integer, units integer, price integer, refund_7d integer',
                    [[r[0], *r[2:]] for r in ROWS],
                ),
                ('buyers', 'buyer text, region text', BUYERS),
            )
        ):
            endpoint, passwords, db = self.enterContext(pg_fixture.cluster())
            endpoints[table] = endpoint
            db.execute(f'CREATE TABLE public.{table}({definition})')
            db.execute(f'GRANT SELECT ON public.{table} TO first_reader,next_reader')
            with db.cursor() as cur:
                cur.executemany(
                    f'INSERT INTO public.{table} VALUES(' + ','.join(['%s'] * len(rows[0])) + ')', rows
                )
            credentials = []
            for name in ('first_reader', 'next_reader'):
                ref = table + '_' + name
                credentials.append(ref)
                vault[ref] = dict(target=endpoint, user=name, password=passwords[name])
            specs.append(
                dict(
                    self.source,
                    id=table,
                    project=self.pid,
                    endpoint=table,
                    credentials=credentials,
                    tables={'public.' + table: BASE if not i else ['buyer', 'region']},
                )
            )
        self.vault.write_text(json.dumps(vault))
        return specs, endpoints, db

    @unittest.skipUnless(os.environ.get('DATAFORGE_TEST_PG_BIN'), 'temporary PostgreSQL binaries')
    def test_two_readonly_clusters_and_file_substitution(self):
        specs, endpoints, db = self.clusters()
        body = self.plan(*specs, endpoints=endpoints)
        result = self.verify_orders(body)
        self.assertEqual(result['types'][2], 'integer')
        hybrid = self.plan(specs[0], self.dimension, endpoints=endpoints)
        self.verify_orders(hybrid)
        sources.write(
            self.ctx,
            'rotate',
            dict(project_id=self.pid, revision=1, source='sales', version=hybrid['inputs'][0]['version']),
        )
        with self.assertRaises(Denied):
            selection.preview(self.ctx, hybrid)
        self.verify_orders(self.plan(specs[0], self.dimension, endpoints=endpoints))
        db.execute('ALTER TABLE public.buyers ALTER COLUMN buyer TYPE integer USING 1')
        with self.assertRaisesRegex(ValueError, '类型'):
            selection.preview(self.ctx, self.plan(*specs, endpoints=endpoints))
        db.execute('REVOKE SELECT ON public.buyers FROM first_reader,next_reader')
        with self.assertRaisesRegex(ValueError, '只读'):
            selection.preview(self.ctx, self.plan(*specs, endpoints=endpoints))
