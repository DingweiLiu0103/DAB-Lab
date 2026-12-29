"""Versioned DAG execution with synthetic files and no external Worker."""

import copy
import json
import os
import unittest
from unittest.mock import patch

from dataforge import storage
from dataforge.assets import files, graphs, transforms
from dataforge.etl import delivery
from dataforge.ingestion import selection, sources
from dataforge.platform import projects
from dataforge.web.auth import Denied
from tests import test_project_recipes


class Graphs(unittest.TestCase):
    request = test_project_recipes.ProjectRecipes.request
    reviewed = test_project_recipes.ProjectRecipes.reviewed
    source = test_project_recipes.ProjectRecipes.source
    versions = test_project_recipes.ProjectRecipes.versions

    def setUp(self):
        test_project_recipes.ProjectRecipes.setUp(self)
        self.version = self.source()
        self.nodes = [
            dict(id='orders', op='input', version=self.version),
            self.node('paid', 'orders', 'filter', column='state', test='eq', value='paid'),
            self.node('codes', 'paid', 'select', columns=['order'], mapping={'order': 'order_id'}),
            self.node('ids', 'codes', 'output', name='Paid IDs'),
            self.node('prices', 'paid', 'derive', left='price', method='square', name='sq'),
            self.node('priced', 'prices', 'output', name='Paid prices'),
        ]
        self.body = dict(project_id=self.pid, revision=1, processor=graphs.CURRENT, nodes=self.nodes)

    @staticmethod
    def node(key, parent, op, **options):
        return dict(id=key, op=op, edge=dict(node=parent, output='table', input='rows'), **options)

    def publish(self, review):
        return graphs.publish(self.ctx, dict(self.body, proof=review['proof'], confirmed=True))

    def test_step_never_publishes_branch_reuse_and_version_replay(self):
        step = graphs.review(self.ctx, dict(self.body, step='codes'))
        self.assertNotIn('proof', step)
        self.assertEqual([r['id'] for r in step['steps']], ['orders', 'paid', 'codes'])
        with self.assertRaises(ValueError):
            self.publish(dict(proof='0' * 64))
        result = graphs.review(self.ctx, self.body)
        self.assertEqual([x['id'] for x in result['steps']].count('paid'), 1)
        self.assertEqual(next(x for x in result['steps'] if x['id'] == 'codes')['columns'], ['order_id'])
        self.assertEqual(set(result), {'steps', 'proof'})
        self.assertRegex(result['proof'], r'^[0-9a-f]{64}$')
        self.assertNotIn('001', str(result['steps']))
        self.assertEqual(len(self.versions()), 1)
        saved = self.publish(result)
        self.assertEqual(saved, self.publish(result))
        self.assertEqual(len(self.versions()), 3)
        self.assertEqual(len(graphs.options(self.ctx, self.pid)['flows']), 1)
        self.assertFalse(transforms.options(self.ctx, self.pid)['plans'])
        version = saved['outputs']['ids']
        raw = b'order_id\n001\n003\n001\n'
        self.assertEqual(files.read(self.ctx, self.pid, version), raw)
        with patch.object(graphs, 'CURRENT', 'graph-future'):
            with self.assertRaises(ValueError):
                self.publish(result)
            self.assertEqual(transforms.replay(self.ctx, self.pid, version), raw)
        with self.assertRaises(Denied):
            graphs.review(self.member, self.body)

    def test_only_published_outputs_are_available_to_the_scheduler(self):
        config = storage.DATA / 'sources.json'
        self.enterContext(patch.dict(os.environ, DATAFORGE_SOURCES_FILE=str(config)))

        def bind(version):
            spec = dict(
                id='paid',
                name='Paid',
                connector='project_csv',
                kind='file',
                project=self.pid,
                version=version,
                tables={'records': ['order_id']},
            )
            config.write_text(json.dumps(dict(endpoints={}, sources=[spec])))
            return sources.listing(self.ctx, self.pid)['sources']

        preview = graphs.review(self.ctx, self.body)
        self.assertFalse(bind(preview['proof']))
        version = self.publish(preview)['outputs']['ids']
        (item,) = bind(version)
        picked = dict(
            inputs=[dict(source='paid', version=item['version'], table='records')],
            output=[dict(index=0, column='order_id', name='order_id')],
            order='order_id',
        )
        check = selection.preview(self.ctx, dict(picked, project_id=self.pid, revision=1))
        scope = projects.require(self.ctx, self.pid)
        flow = dict(selection=check['template'], columns=['order_id'], min_rows=1, max_rows=4)
        review, stage = delivery.prepare(self.ctx, scope, flow, dict(picked, proof=check['proof']), None)
        self.assertEqual(review['inputs'][0]['asset_version'], version)
        self.assertEqual(stage[0], files.read(self.ctx, self.pid, version))

    def test_cycle_ports_dependency_type_failure_and_atomicity(self):
        for index, fields in [
            (1, dict(edge=dict(node='codes', output='table', input='rows'))),
            (1, dict(edge=dict(node='absent', output='table', input='rows'))),
            (2, dict(edge=dict(node='paid', output='table', input='metrics'))),
            (4, dict(left='state')),
            (4, dict(left='unknown')),
        ]:
            body = copy.deepcopy(self.body)
            body['nodes'][index].update(fields)
            with self.assertRaises(ValueError) as caught:
                graphs.review(self.ctx, body)
            self.assertIn(body['nodes'][index]['id'], str(caught.exception))
        review = graphs.review(self.ctx, self.body)
        self.nodes[-1]['name'] = 'Other'
        with self.assertRaises(ValueError):
            self.publish(review)
        self.nodes[-1]['name'] = 'Paid prices'
        with patch.object(files, 'COUNT_LIMIT', 2), self.assertRaises(ValueError):
            self.publish(review)
        self.assertEqual(len(self.versions()), 1)
        with storage.connect() as db:
            self.assertFalse(
                transforms.installed(db) and db.execute('SELECT 1 FROM project_recipes').fetchone()
            )
