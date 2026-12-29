"""Feature history is independent of query order, future corrections and other folds."""

import copy
import unittest

from dataforge.assets import files, graphs, transforms
from dataforge.ingestion import graph_v2
from dataforge.training import recipes
from tests import test_graph_tables as tables


def day(n):
    return f'2026-03-{n:02}T00:00:00Z'


QUERY = ['buyer', 'at']
LOOKUP = ['customer', 'day', 'seen', 'credit', 'tier']
ROWS = [
    ['A', day(2), day(6), '91', 'late correction'],
    ['A', day(3), day(5), '7', 'delayed'],
    ['B', day(1), day(1), '3', 'other'],
    ['A', day(2), day(2), '2', 'first'],
    ['A', day(8), day(1), '9', 'future'],
    ['A', day(2), day(4), '6', 'updated'],
]
CFG = dict(
    left='buyer',
    right='customer',
    at='at',
    event='day',
    available='seen',
    features=['tier', 'credit'],
    missing='empty',
    calculation='asof-v1',
    fit='none',
)


class Features(unittest.TestCase):
    setUp = tables.Tables.setUp
    request = tables.Tables.request
    reviewed = tables.Tables.reviewed
    versions = tables.Tables.versions
    node = staticmethod(tables.Tables.node)
    publish = tables.Tables.publish
    table = tables.Tables.table
    build = tables.Tables.build

    def compute(self, queries, history=ROWS, **changes):
        body = self.build('a', 'b', 'asof', **dict(CFG, **changes))
        result = graph_v2.execute(
            dict(a=recipes.csv_bytes(QUERY, queries).decode(), b=recipes.csv_bytes(LOOKUP, history).decode()),
            body['nodes'],
            None,
        )
        return recipes.read_csv(result['outputs']['saved'].encode()), result['steps'][2]['metrics']

    def test_cross_fold_and_inference(self):
        queries = [
            ['A', day(7)],
            ['A', day(3)],
            ['B', day(5)],
            ['A', day(1)],
            ['A', '2026-03-04T08:00:00+08:00'],
            ['C', day(9)],
        ]
        (columns, rows), summary = self.compute(queries)
        self.assertEqual(columns, QUERY + ['tier', 'credit'])
        self.assertEqual(
            [r[2:] for r in rows],
            [['delayed', '7'], ['first', '2'], ['other', '3'], ['', ''], ['updated', '6'], ['', '']],
        )
        self.assertEqual(summary['unmatched'], 2)
        for query, row in zip(queries, rows, strict=True):
            (header, single), proof = self.compute([query], ROWS[::-1])
            self.assertEqual((header, single), (columns, [row]))
            self.assertEqual(proof['definition'], summary['definition'])
        self.assertEqual(self.compute([queries[1]], ROWS[2:])[0][1], [rows[1]])
        self.assertNotEqual(
            self.compute(queries, features=['credit', 'tier'])[1]['definition'], summary['definition']
        )

    def test_reject_bad_times_ties_missing_and_learned_fill(self):
        queries = [['A', day(1)]]
        for patch in [
            dict(missing='reject'),
            dict(fit='all'),
            dict(features=['seen']),
            dict(features=['tier', 'tier']),
            dict(calculation='new'),
        ]:
            with self.assertRaises(ValueError):
                self.compute(queries, **patch)
        for invalid in ('', '2026-03-02', '2026-03-02T00:00:00', '2026-03-02T01:00:00+00:61'):
            with self.assertRaises(ValueError):
                self.compute([['A', invalid]])
        for history in (ROWS + [ROWS[0]], [['', day(1), day(1), 1, 'unknown']]):
            with self.assertRaises(ValueError):
                self.compute(queries, history)

    def test_train_and_score_same_pinned_definition(self):
        a = self.table('Training', QUERY + ['target'], [['A', day(3), 0], ['B', day(2), 1]])
        b = self.table('Events', LOOKUP, ROWS)
        c = self.table('Score', QUERY, [['A', day(3)]])
        review = graphs.review(self.ctx, self.build(a, b, 'asof', **CFG))
        version = self.publish(review)['outputs']['saved']
        self.assertEqual(
            transforms.replay(self.ctx, self.pid, version), files.read(self.ctx, self.pid, version)
        )
        saved = copy.deepcopy(graphs.options(self.ctx, self.pid)['flows'][0]['nodes'])
        next(n for n in saved if n['id'] == 'main')['version'] = c
        self.body['nodes'] = saved
        scoring = graphs.review(self.ctx, self.body)
        self.assertEqual(scoring['steps'][2]['metrics'], dict(review['steps'][2]['metrics'], left=1))
        output = self.publish(scoring)['outputs']['saved']
        self.assertEqual(recipes.read_csv(files.read(self.ctx, self.pid, output))[1][0][2:], ['first', '2'])
        from dataforge import storage
        from dataforge.assets import serving
        from dataforge.platform import projects
        from dataforge.web.auth import Denied

        with storage.connect() as db:
            scope = projects.require(self.ctx, self.pid, 'data', db=db)
            self.assertEqual(serving.feature_rows(db, scope, output, ['credit', 'tier']), [['2', 'first']])
            with self.assertRaises(Denied):
                serving.feature_rows(db, scope, a, ['target'])
            with self.assertRaises(ValueError):
                serving.feature_rows(db, scope, output, ['target'])
