"""A project can transform small tables without the numerical worker or an external service."""

import base64
import secrets
import unittest
from unittest.mock import patch

from dataforge.assets import catalog, files, transforms
from dataforge.platform import commands, projects
from dataforge.scenarios import workshop
from dataforge.web.auth import Denied
from tests import test_project_files


class ProjectRecipes(unittest.TestCase):
    setUp = test_project_files.ProjectFiles.setUp
    request = test_project_files.ProjectFiles.request
    reviewed = test_project_files.ProjectFiles.reviewed
    versions = test_project_files.ProjectFiles.versions

    def source(self):
        self.data = (
            b'order,units,price,state\n001,2,12,paid\n002,3,10,cancelled\n003,,5,paid\n001,2,12,paid\n'
        )
        return files.save(self.ctx, self.reviewed())['version_id']

    def plan(self, source):
        return dict(
            project_id=self.pid,
            revision=1,
            source=source,
            name='Paid orders',
            mapping={'order': 'order_id'},
            plan=dict(
                task='unsupervised',
                features=['order', 'units'],
                deduplicate=True,
                impute='mean',
                scaling='standard',
                filters=[dict(column='state', op='eq', value='paid')],
                derived=[dict(name='amount', op='multiply', left='units', right='price')],
            ),
        )

    def publish(self, draft, **extra):
        body = dict(
            project_id=self.pid,
            revision=1,
            source=draft['source'],
            draft_id=draft['id'],
            review=draft['review'],
            reviewed=True,
        )
        return transforms.publish(self.ctx, {**body, **extra})

    def test_saved_draft_exact_replay_no_fitting_and_lineage(self):
        source = self.source()
        draft = transforms.review(self.ctx, self.plan(source))
        self.assertEqual(draft['columns'], ['order_id', 'units', 'amount'])
        self.assertEqual(draft['removed']['duplicates'], 1)
        self.assertEqual(draft['removed']['filtered'], 1)
        self.assertEqual(draft['count'], 2)
        self.assertNotIn('001', str(draft['rows']))
        self.assertEqual(len(self.versions()), 1)
        (saved,) = transforms.options(self.ctx, self.pid)['plans']
        self.assertEqual(saved['plan']['impute'], 'mean')
        self.assertEqual(saved['mapping'], {'order': 'order_id'})
        with self.assertRaises(ValueError):
            self.publish(draft, reviewed=False)
        result = self.publish(draft)
        self.assertEqual(result, self.publish(draft))
        data = files.read(self.ctx, self.pid, result['version_id'])
        self.assertEqual(data, b'order_id,units,amount\n001,2,24\n003,,\n')
        child = next(a for a in self.versions() if a['kind'] == 'derived')
        self.assertEqual(child['parents'], [source])
        self.assertTrue(child['recipe'])
        self.assertEqual(transforms.replay(self.ctx, self.pid, result['version_id']), data)
        with self.assertRaises(Denied):
            transforms.replay(self.member, self.pid, result['version_id'])

    def test_source_change_requires_new_review_and_old_version_survives(self):
        source = self.source()
        draft = transforms.review(self.ctx, self.plan(source))
        first = self.publish(draft)
        next_version = files.save(self.ctx, self.reviewed(data=self.data.replace(b',12,', b',13,')))[
            'version_id'
        ]
        with self.assertRaises((Denied, ValueError)):
            self.publish(draft, source=next_version)
        updated = transforms.review(self.ctx, self.plan(next_version))
        with self.assertRaises((Denied, ValueError)):
            self.publish(updated, review=draft['review'])
        second = self.publish(updated)
        self.assertNotEqual(first, second)
        self.assertIn(b',24', transforms.replay(self.ctx, self.pid, first['version_id']))
        self.assertIn(b',26', transforms.replay(self.ctx, self.pid, second['version_id']))

    def test_mappings_remain_bounded_and_processor_changes_refuse_stale_review(self):
        settings = self.plan(self.source())
        for mapping in ({'missing': 'new'}, {'order': 'amount'}, {'order': 'UNITS'}, {'order': '=formula'}):
            with self.assertRaises(ValueError):
                transforms.review(self.ctx, dict(settings, mapping=mapping))
        draft = transforms.review(self.ctx, settings)
        with patch.object(transforms, 'PROCESSOR', 'future'), self.assertRaises(ValueError):
            self.publish(draft)
        with patch.object(files, 'COUNT_LIMIT', 1), self.assertRaises(ValueError):
            self.publish(draft)
        self.assertEqual(len(self.versions()), 1)

    def test_without_trainer_create_and_publish_sql_question(self):
        result = self.publish(transforms.review(self.ctx, self.plan(self.source())))
        data = files.read(self.ctx, self.pid, result['version_id'], download=True)
        body = dict(
            title='Paid',
            kind='table',
            brief='Check totals',
            quantity=1,
            submission_id=secrets.token_hex(16),
            file=dict(name='derived.csv', content=base64.b64encode(data).decode()),
        )
        draft = commands.submit(self.ctx, None, 'draft', body)
        edited = workshop.edit(
            dict(
                id=draft['id'],
                version=draft['version'],
                tasks=[dict(question='实付金额合计是多少？', sql='SELECT sum(amount) FROM records')],
            )
        )
        self.assertEqual(edited['tasks'][0]['expected'], 24)
        self.assertFalse(edited['share_examples'])
        published = workshop.publish(dict(id=draft['id'], version=edited['version'], reviewed=True))
        self.assertEqual(published['dataset']['source'], 'scenario-table')

    def test_team_revocation_rejects_outstanding_draft(self):
        pid = projects.write(self.ctx, None, 'create', dict(name='Team'))['project_id']
        projects.write(
            self.ctx, None, 'grant', dict(project_id=pid, revision=1, username='alice', permissions=['data'])
        )
        body = dict(self.request(data=b'order,units,price,state\n01,1,10,paid'), project_id=pid, revision=2)
        review = files.preview(self.member, body)
        source = files.save(
            self.member, dict(body, review=review['review'], submission_id=secrets.token_hex(16))
        )['version_id']
        draft = transforms.review(self.member, dict(self.plan(source), project_id=pid, revision=2))
        self.assertFalse(transforms.options(self.ctx, pid)['plans'])
        projects.write(self.ctx, None, 'revoke', dict(project_id=pid, revision=2, username='alice'))
        with self.assertRaises(Denied):
            transforms.publish(
                self.member,
                dict(
                    project_id=pid,
                    revision=2,
                    source=source,
                    draft_id=draft['id'],
                    review=draft['review'],
                    reviewed=True,
                ),
            )
        self.assertEqual(len(catalog.build(self.ctx, None, pid)['assets']), 1)
