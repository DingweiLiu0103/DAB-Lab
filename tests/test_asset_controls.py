"""Field restrictions persist through transformation, removal and retention checks."""

import json
import secrets
import unittest
from unittest.mock import patch

from dataforge import storage
from dataforge.assets import controls, files, quality, transforms
from dataforge.platform import commands
from dataforge.scenarios import agent
from dataforge.training.queue import Queue
from dataforge.web.auth import Denied
from tests import test_project_recipes


class FieldControls(unittest.TestCase):
    setUp = test_project_recipes.ProjectRecipes.setUp
    request = test_project_recipes.ProjectRecipes.request
    reviewed = test_project_recipes.ProjectRecipes.reviewed
    plan = test_project_recipes.ProjectRecipes.plan
    publish = test_project_recipes.ProjectRecipes.publish
    versions = test_project_recipes.ProjectRecipes.versions

    def prepare(self, fields=None, days=None):
        raw = b'order,units,price,state\nsecret-order,2,12,paid\nsecond-order,3,14,paid\n'
        body = dict(self.request(data=raw), policies=fields or {}, retain_days=days)
        preview = files.preview(self.ctx, body)
        self.assertNotIn('secret-order', str(preview))
        return dict(
            body,
            submission_id=secrets.token_hex(16),
            review=preview['review'],
            base_version=preview['base_version'],
        )

    def save(self, *args):
        return files.save(self.ctx, self.prepare(*args))['version_id']

    def consume(self, version, what, **body):
        return commands.submit(
            self.ctx,
            getattr(self, 'q', None),
            what,
            dict(
                project_id=self.pid, revision=1, source=version, submission_id=secrets.token_hex(16), **body
            ),
        )

    def removal(self, version):
        report = controls.inspect(self.ctx, getattr(self, 'q', None), self.pid, version)
        return dict(project_id=self.pid, revision=1, version=version, proof=report['proof'], confirmed=True)

    def test_mask_before_canonical_storage_and_agent_samples(self):
        version = self.save({'order': dict(mask=True)})
        data = files.read(self.ctx, self.pid, version, download=True)
        self.assertNotIn(b'secret-order', data)
        doc = self.consume(
            version, 'questions', title='Total', brief='Check', quantity=1, columns=['order', 'units']
        )
        self.assertNotIn('secret-order', json.dumps(doc))
        self.assertNotIn('secret-order', str(agent.context(dict(doc, share_examples=True))))
        self.assertNotIn('secret-order', str(self.versions()))

    def test_inherit_across_alias_calculated_column_and_filter(self):
        version = self.save(
            {'order': dict(download=False), 'price': dict(train=False), 'state': dict(egress=False)}
        )
        with self.assertRaises(Denied):
            files.read(self.ctx, self.pid, version, download=True)
        self.q = Queue(storage.DATA / 'jobs')
        draft = transforms.review(self.ctx, self.plan(version))
        key = self.publish(draft)['version_id']
        with self.assertRaises(Denied):
            files.read(self.ctx, self.pid, key, download=True)
        with self.assertRaises(Denied):
            self.consume(
                key,
                'dataset',
                name='pay',
                purpose='train',
                task='regression',
                features=['units'],
                target='amount',
            )
        with self.assertRaises(Denied):
            self.consume(key, 'questions', title='Total', brief='Check', quantity=1, columns=['units'])
        doc = self.consume(version, 'questions', title='Units', brief='Check', quantity=1, columns=['units'])
        self.assertEqual(len(doc['table']['columns']), 1)
        self.assertFalse(self.q.state()['datasets'])

    def test_revoke_requires_current_dependency_list_and_purges_copies(self):
        body = self.prepare()
        original = files.save(self.ctx, body)['version_id']
        old = self.removal(original)
        draft = transforms.review(self.ctx, self.plan(original))
        other = self.publish(draft)['version_id']
        with self.assertRaises(ValueError):
            controls.remove(self.ctx, None, old)
        req = self.removal(original)
        with self.assertRaises(Denied):
            controls.remove(self.member, None, req)
        receipt = controls.remove(self.ctx, None, req)
        self.assertEqual(receipt['removed'], 2)
        self.assertEqual(receipt, controls.remove(self.ctx, None, req))
        self.assertFalse(self.versions())
        self.assertFalse(transforms.options(self.ctx, self.pid)['plans'])
        with self.assertRaises(Denied):
            files.save(self.ctx, body)
        with self.assertRaises(Denied):
            transforms.replay(self.ctx, self.pid, other)
        for v in (original, other):
            with self.assertRaises(Denied):
                files.read(self.ctx, self.pid, v, download=True)
            with self.assertRaises(Denied):
                quality.report(self.ctx, None, self.pid, v)
        with storage.connect() as db:
            self.assertEqual(
                db.execute('SELECT length(original)+length(normalized) FROM project_files').fetchone()[0], 0
            )

    def test_expired_read_and_replay_before_cleanup_and_reconcile(self):
        with patch.object(controls, 'now', return_value=1000):
            key = self.save({}, 1)
            derived = self.publish(transforms.review(self.ctx, self.plan(key)))['version_id']
            with self.assertRaises(Denied):
                self.consume(key, 'questions', title='Total', brief='Check', quantity=1, columns=['units'])
        with patch.object(controls, 'now', return_value=87400):
            self.assertFalse(self.versions())
            self.assertFalse(transforms.options(self.ctx, self.pid)['sources'])
            for v in (key, derived):
                with self.assertRaises(Denied):
                    files.read(self.ctx, self.pid, v)
            with self.assertRaises(Denied):
                transforms.replay(self.ctx, self.pid, derived)
            req = dict(project_id=self.pid, revision=1, confirmed=True)
            self.assertEqual(controls.cleanup(self.ctx, None, req)['removed'], 2)
            self.assertEqual(controls.cleanup(self.ctx, None, req)['removed'], 0)

    def test_old_report_blocks_retirement_and_expired_links_do_not_restore_rows(self):
        version = self.save({'order': dict(mask=True)})
        token = self.removal(version)
        snapshot = dict(project_source=dict(project_id=self.pid, version=version))
        storage.put('experiments', dict(id='old', manifest=dict(datasets=[snapshot])))
        report = controls.inspect(self.ctx, None, self.pid, version)
        self.assertEqual(report['locks'], [['experiments', 'old']])
        self.assertNotIn('secret-order', str(report))
        with self.assertRaisesRegex(ValueError, '依赖'):
            controls.remove(self.ctx, None, token)

    def test_training_still_references_deleted_dataset_and_cannot_be_retired(self):
        version = self.save()
        self.q = Queue(storage.DATA / 'jobs')
        key = self.consume(
            version,
            'dataset',
            name='price',
            purpose='train',
            task='regression',
            features=['units'],
            target='price',
        )['id']
        report = controls.inspect(self.ctx, self.q, self.pid, version)
        self.assertEqual(report['locks'], [['dataset_plans', key]])
        with self.q.open(True) as db:
            db.execute(
                "INSERT INTO jobs(id,config,owner,status) VALUES('test',?,'','done')",
                (json.dumps(dict(workbench=dict(asset_version=version, project_id=self.pid))),),
            )
        self.q.change(key, 'remove-dataset')
        self.assertEqual(controls.inspect(self.ctx, self.q, self.pid, version)['locks'], [['jobs', 'test']])
        with self.assertRaisesRegex(ValueError, '依赖'):
            controls.remove(self.ctx, self.q, self.removal(version))

    def test_no_policy_tampering_and_no_delete_over_live_delivery(self):
        for fields in (
            {'order': dict(train='no')},
            {'order': dict(extra=False)},
            {'ghost': dict(train=False)},
        ):
            with self.assertRaises(ValueError):
                self.prepare(fields)
        body = self.prepare({'order': dict(derive=False)})
        with self.assertRaises(ValueError):
            files.save(self.ctx, dict(body, policies={}))
        version = files.save(self.ctx, body)['version_id']
        with self.assertRaises(Denied):
            transforms.review(self.ctx, self.plan(version))
        self.consume(version, 'questions', title='Orders', brief='Check', quantity=1, columns=['units'])
        with self.assertRaisesRegex(ValueError, '依赖'):
            controls.remove(self.ctx, None, self.removal(version))
        self.assertTrue(self.versions())
