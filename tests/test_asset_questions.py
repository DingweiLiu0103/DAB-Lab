"""Local project table drafts and independent egress review, no training or live model."""

import secrets
import unittest

from dataforge import storage
from dataforge.assets import catalog, files
from dataforge.evaluation import experiments
from dataforge.platform import commands
from dataforge.scenarios import agent, exchange, workshop
from dataforge.web.auth import Denied
from tests import test_project_files


class AssetQuestions(unittest.TestCase):
    request = test_project_files.ProjectFiles.request
    reviewed = test_project_files.ProjectFiles.reviewed

    def setUp(self):
        test_project_files.ProjectFiles.setUp(self)
        self.source = self.save(b'order,customer,amount\n001,private-person,10\n002,private-person,14\n')
        self.spec = dict(
            project_id=self.pid,
            revision=1,
            source=self.source,
            title='Orders',
            brief='Revenue',
            quantity=1,
            columns=['order', 'amount'],
            submission_id=secrets.token_hex(16),
        )

    def save(self, data):
        return files.save(self.ctx, self.reviewed(data=data, name=secrets.token_hex(4)))['version_id']

    def make(self, **kwargs):
        return commands.submit(self.ctx, None, 'questions', dict(self.spec, **kwargs))

    def test_projection_and_local_reference_sql_without_trainer(self):
        doc = self.make()
        self.assertEqual(doc, self.make())
        self.assertNotIn('private-person', str(doc))
        self.assertEqual([c['name'] for c in doc['table']['columns']], ['order', 'amount'])
        self.assertNotIn('sample', agent.context(doc)['request'])
        with self.assertRaises(ValueError):
            workshop.edit(
                dict(
                    id=doc['id'],
                    version=1,
                    tasks=[dict(question='客户数？', sql='select count(customer) from records')],
                )
            )
        edit = workshop.edit(
            dict(
                id=doc['id'],
                version=1,
                share_examples=True,
                tasks=[dict(question='总金额？', sql='select sum(amount) from records')],
            )
        )
        self.assertIn('sample', agent.context(edit)['request'])
        self.assertEqual(edit['tasks'][0]['expected'], 24)
        key = dict(id=doc['id'], version=edit['version'])
        published = workshop.publish(dict(key, reviewed=True))['dataset']
        for req in (
            dict(id=doc['id'], version=edit['version'] + 1),
            dict(dataset_id=published['id'], revision=published['revision']),
        ):
            copy = exchange.duplicate(req)
            self.assertFalse(copy['share_examples'])
            self.assertNotIn('published', copy)
            self.assertEqual(copy['project_source'], doc['project_source'])
        entry = next(
            a for a in catalog.build(self.ctx, None, self.pid)['assets'] if a['kind'] == 'question_set'
        )
        self.assertEqual(entry['parents'], [self.source])
        self.assertNotIn('sample', published)
        self.assertNotIn('share_examples', published)

    def test_egress_requires_separate_review_of_both_snapshots(self):
        doc = self.make()
        edit = workshop.edit(
            dict(
                id=doc['id'],
                version=1,
                share_examples=True,
                tasks=[dict(question='总金额？', sql='select sum(amount) from records')],
            )
        )
        ds = workshop.publish(dict(id=doc['id'], version=edit['version'], reviewed=True))['dataset']
        storage.seed()
        model = storage.patch(
            'models', 'default', {'secret': storage.protect('testing-only'), 'version': 'v1'}
        )
        spec = dict(name='local', dataset_ids=[ds['id']], model_ids=['default'], architectures=['single'])
        snapshots = dict(models={'default': storage.digest(model)}, datasets={ds['id']: ds['snapshot_id']})
        for change in (
            {},
            {'snapshots': snapshots},
            {'project_egress': True},
            {'snapshots': snapshots, 'project_egress': 1},
        ):
            with self.assertRaisesRegex(ValueError, '外发'):
                experiments.create_batch(dict(spec, **change))
        batch = experiments.create_batch(dict(spec, snapshots=snapshots, project_egress=True))
        saved = storage.get('experiments', batch['experiments'][0]['id'])
        self.assertEqual(saved['manifest']['datasets'][0]['project_source']['version'], self.source)
        self.assertNotIn('project_egress', saved['config'])
        storage.patch('experiments', saved['id'], dict(status='completed'))
        rows = {a['native_id']: a for a in catalog.build(self.ctx, None, self.pid)['assets']}
        record = rows[saved['id']]
        self.assertIn(self.source, record['parents'])
        self.assertIn(rows['default']['version_id'], record['parents'])
        self.assertEqual(record['report']['kind'], 'evaluation')
        self.assertEqual(record['protocol'], saved['protocol_hash'])
        storage.patch('models', 'default', {'version': 'v2'})
        with self.assertRaisesRegex(ValueError, '变更'):
            experiments.create_batch(dict(spec, snapshots=snapshots, project_egress=True))

    def test_no_silent_truncation_or_empty_projected_records(self):
        wide = [f'c{i}' for i in range(41)]
        data = (','.join(wide) + '\n' + ','.join(['10'] * 41) + '\n').encode()
        large = self.save(b'x\n' + b'1\n' * 5001)
        for source, columns in [
            (self.source, ['order', 'unknown']),
            (self.source, ['order', 'order']),
            (self.source, []),
            (large, ['x']),
            (self.save(data), wide),
            (self.save(b'x,X\n1,2\n'), ['x', 'X']),
            (self.save(b'x,y\n1,2\n,3\n'), ['x']),
        ]:
            with self.assertRaisesRegex(ValueError, '派生'):
                self.make(source=source, columns=columns, submission_id=secrets.token_hex(16))
        self.assertEqual(workshop.summaries(), [])
        self.assertEqual(self.make(source=self.save(data), columns=wide[:40])['table']['rows'], 1)

    def test_over_4_mib_after_projection_is_never_silently_cut(self):
        from unittest.mock import patch

        data = b'order,amount\n' + (b'1' * 510 + b',' + b'2' * 510 + b'\n') * 4200
        with (
            patch.object(files, 'read', return_value=data),
            self.assertRaisesRegex(ValueError, '4 MiB.*派生'),
        ):
            self.make()
        self.assertEqual(workshop.summaries(), [])

    def test_no_injected_grants_or_member_and_cross_project_access(self):
        with self.assertRaises(Denied):
            commands.submit(self.member, None, 'questions', self.spec)
        with self.assertRaises(Denied):
            self.make(project_id='1' * 32, submission_id=secrets.token_hex(16))
        for key in ('share_examples', 'project_egress', 'reviewed', 'file', 'project_source'):
            with self.assertRaises(ValueError):
                self.make(**{key: True}, submission_id=secrets.token_hex(16))
        self.assertEqual(workshop.summaries(), [])
