"""Grain, precision, nulls and lineage of the fixed table operators."""

import unittest

from dataforge.assets import files, graphs, transforms
from dataforge.ingestion import graph_v2
from dataforge.training import recipes
from tests import test_graph_tables as tables

COLS = ['id', 'region', 'month', 'value']
ROWS = [
    ['001', 'W', 'jan', '0.1'],
    ['002', 'E', 'feb', ''],
    ['003', 'W', 'jan', '0.2'],
    ['004', 'W', 'feb', '5'],
]
AGG = dict(groups=['region'], column='value', method='sum', name='total')
PIVOT = dict(AGG, category='month', levels=['jan', 'feb'])


class Tabulate(unittest.TestCase):
    setUp = tables.Tables.setUp
    request = tables.Tables.request
    reviewed = tables.Tables.reviewed
    versions = tables.Tables.versions
    node = staticmethod(tables.Tables.node)
    publish = tables.Tables.publish
    table = tables.Tables.table

    def run_table(self, op, options, cols=COLS, rows=ROWS):
        result = graph_v2.execute(
            {'v': recipes.csv_bytes(cols, rows).decode()},
            [
                dict(id='data', op='input', version='v'),
                self.node('change', 'data', op, **options),
                self.node('out', 'change', 'output', name='Result'),
            ],
            None,
        )
        info = result['steps'][1]
        self.assertEqual(list(info['metrics']['lineage']), info['columns'])
        return recipes.read_csv(result['outputs']['out'].encode())

    def test_sum_pivot_unpivot(self):
        self.assertEqual(self.run_table('aggregate', AGG), (['region', 'total'], [['W', '5.3'], ['E', '']]))
        header, rows = self.run_table('pivot', PIVOT)
        self.assertEqual(header, ['region', 'total_jan', 'total_feb'])
        self.assertEqual(rows, [['W', '0.3', '5'], ['E', '', '']])
        result = self.run_table(
            'unpivot', dict(columns=header[1:], label='month', name='amount'), header, rows
        )
        self.assertEqual(
            result,
            (
                ['region', 'month', 'amount'],
                [
                    ['W', 'total_jan', '0.3'],
                    ['W', 'total_feb', '5'],
                    ['E', 'total_jan', ''],
                    ['E', 'total_feb', ''],
                ],
            ),
        )
        self.assertEqual(self.run_table('aggregate', dict(AGG, method='count'))[1], [['W', '3'], ['E', '0']])

    def test_strict_cast_and_split(self):
        stamp = '2026-03-01T00:00:00+08:00'
        self.assertEqual(
            self.run_table('convert', dict(column='a', kind='utc'), ['a'], [[stamp]])[1],
            [['2026-02-28T16:00:00Z']],
        )
        self.assertEqual(
            self.run_table(
                'split', dict(column='a', separator='|', names=['x', 'y']), ['a'], [['01|2'], ['']]
            ),
            (['x', 'y'], [['01', '2'], ['', '']]),
        )
        for op, cfg, value in [
            ('convert', dict(kind='decimal'), '0.0000001'),
            ('convert', dict(kind='integer'), '3.4'),
            ('convert', dict(kind='utc'), '2026-03-01'),
            ('split', dict(separator='|', names=['x', 'y']), 'a|b|c'),
            ('split', dict(separator='|', names=['x', 'y']), 'a|=A1'),
        ]:
            with self.assertRaises(ValueError):
                self.run_table(op, dict(cfg, column='a'), ['a'], [[value]])

    def test_reject_ambiguous_groups_unknown_levels_and_expansion(self):
        for cfg in [
            dict(PIVOT, groups=[]),
            dict(PIVOT, groups=['value']),
            dict(PIVOT, levels=['jan']),
            dict(PIVOT, levels=list(map(str, range(33)))),
            dict(PIVOT, levels=['jan', 'JAN', 'feb']),
        ]:
            with self.assertRaises(ValueError):
                self.run_table('pivot', cfg)
        with self.assertRaises(ValueError):
            self.run_table('unpivot', dict(columns=['id', 'value'], label='k', name='v'), rows=ROWS * 2501)

    def test_restricted_measure_survives_rename_and_aggregation(self):
        from dataforge.web.auth import Denied

        body = dict(self.request(data=recipes.csv_bytes(COLS, ROWS)), policies={'value': {'download': False}})
        preview = files.preview(self.ctx, body)
        v = files.save(
            self.ctx, dict(body, review=preview['review'], base_version=None, submission_id='e' * 32)
        )['version_id']
        nodes = [
            dict(id='data', op='input', version=v),
            self.node('totals', 'data', 'aggregate', **AGG),
            self.node('rename', 'totals', 'select', columns=['total'], mapping={'total': 'renamed'}),
            self.node('out', 'rename', 'output', name='Restricted'),
        ]
        self.body = dict(project_id=self.pid, revision=1, processor=graphs.CURRENT, nodes=nodes)
        key = self.publish(graphs.review(self.ctx, self.body))['outputs']['out']
        with self.assertRaises(Denied):
            files.read(self.ctx, self.pid, key, download=True)

    def test_branched_publish_and_replay(self):
        v = self.table('Data', COLS, ROWS)
        nodes = [dict(id='data', op='input', version=v)]
        for k, options in [('pivot', PIVOT), ('aggregate', AGG)]:
            nodes.extend([self.node(k, 'data', k, **options), self.node(k + 'Out', k, 'output', name=k)])
        self.body = dict(project_id=self.pid, revision=1, processor=graphs.CURRENT, nodes=nodes)
        review = graphs.review(self.ctx, self.body)
        outputs = self.publish(review)['outputs']
        self.assertEqual(len(outputs), 2)
        for version in outputs.values():
            self.assertEqual(
                transforms.replay(self.ctx, self.pid, version), files.read(self.ctx, self.pid, version)
            )
