"""Multiple immutable inputs and bounded row cardinality in the visual editor."""

import unittest

from dataforge.assets import controls, files, graphs, transforms
from dataforge.training import recipes
from tests import test_graphs, test_project_files, test_selection


class Tables(unittest.TestCase):
    setUp = test_project_files.ProjectFiles.setUp
    request = test_project_files.ProjectFiles.request
    reviewed = test_project_files.ProjectFiles.reviewed
    versions = test_project_files.ProjectFiles.versions
    node = staticmethod(test_graphs.Graphs.node)
    publish = test_graphs.Graphs.publish

    def table(self, name, header, rows):
        return files.save(self.ctx, self.reviewed(data=recipes.csv_bytes(header, rows), name=name))[
            'version_id'
        ]

    def build(self, a, b, op, **params):
        nodes = [
            dict(id='main', op='input', version=a),
            dict(id='lookup', op='input', version=b),
            self.node(
                'merged', 'main', op, other=dict(node='lookup', output='table', input='other'), **params
            ),
            self.node('saved', 'merged', 'output', name='Merged'),
        ]
        self.body = dict(project_id=self.pid, revision=1, processor=graphs.CURRENT, nodes=nodes)
        return self.body

    def test_lookup_expansion_and_both_parents(self):
        buyers = test_selection.BUYERS
        a = self.table('Orders', ['buyer', 'days'], [[r[0], r[2]] for r in test_selection.ROWS])
        b = self.table('Region', ['buyer', 'region'], buyers)
        cfg = dict(left='buyer', right='buyer', cardinality='many_to_one')
        review = graphs.review(self.ctx, self.build(a, b, 'join', **cfg))
        self.assertEqual(review['steps'][-1]['rows'], 120)
        v = self.publish(review)['outputs']['saved']
        record = next(x for x in self.versions() if x['version_id'] == v)
        self.assertEqual(set(record['parents']), {a, b})
        self.assertIn(v, controls.inspect(self.ctx, None, self.pid, b)['derived'])
        self.assertEqual(transforms.replay(self.ctx, self.pid, v), files.read(self.ctx, self.pid, v))
        c = self.table('Repeated', ['buyer', 'region'], buyers + [r for r in buyers if r[1] == 'E'])
        with self.assertRaisesRegex(ValueError, '160'):
            graphs.review(self.ctx, self.build(a, c, 'join', **cfg))
        cfg['cardinality'] = 'one_to_many'
        self.assertEqual(graphs.review(self.ctx, self.build(b, a, 'join', **cfg))['steps'][-1]['rows'], 120)
        for data in (buyers[1:], buyers + [['', 'E']]):
            wrong = self.table('Wrong', ['buyer', 'region'], data)
            with self.assertRaises(ValueError):
                graphs.review(
                    self.ctx,
                    self.build(a, wrong, 'join', left='buyer', right='buyer', cardinality='many_to_one'),
                )

    def test_secondary_restriction_and_retirement(self):
        a = self.table('Main', ['buyer', 'amount'], [['A', 1], ['B', 2]])
        raw = recipes.csv_bytes(['buyer', 'region'], [['A', 'West'], ['B', 'East']])
        body = dict(self.request(data=raw, name='Region'), policies={'region': {'download': False}})
        review = files.preview(self.ctx, body)
        b = files.save(
            self.ctx, dict(body, review=review['review'], base_version=None, submission_id='a' * 32)
        )['version_id']
        review = graphs.review(
            self.ctx, self.build(a, b, 'join', left='buyer', right='buyer', cardinality='many_to_one')
        )
        v = self.publish(review)['outputs']['saved']
        from dataforge.web.auth import Denied

        with self.assertRaises(Denied):
            files.read(self.ctx, self.pid, v, download=True)
        deps = controls.inspect(self.ctx, None, self.pid, b)
        controls.remove(
            self.ctx,
            None,
            dict(project_id=self.pid, revision=1, version=b, confirmed=True, proof=deps['proof']),
        )
        with self.assertRaises(Denied):
            transforms.replay(self.ctx, self.pid, v)
        self.assertEqual({x['version_id'] for x in self.versions()}, {a})

    def test_union_schema_and_name_collision(self):
        a = self.table('North', ['buyer', 'amount'], [['A', 1], ['B', 2]])
        b = self.table('South', ['buyer', 'amount'], [['A', 1], ['C', 3]])
        result = graphs.review(self.ctx, self.build(a, b, 'union'))
        version = self.publish(result)['outputs']['saved']
        self.assertEqual(files.read(self.ctx, self.pid, version), b'buyer,amount\nA,1\nB,2\nA,1\nC,3\n')
        with self.assertRaises(ValueError):
            graphs.review(
                self.ctx, self.build(a, b, 'join', left='buyer', right='buyer', cardinality='many_to_one')
            )
        other = self.table('Other', ['amount', 'buyer'], [[1, 'A']])
        with self.assertRaises(ValueError):
            graphs.review(self.ctx, self.build(a, other, 'union'))
