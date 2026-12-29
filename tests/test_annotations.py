"""Two independent labelers, immutable adjudication and derived version isolation."""

import base64
import json
import secrets
import unittest

from dataforge.assets import files, transforms
from dataforge.web.auth import Denied
from tests import test_projects as fixtures


class Annotations(unittest.TestCase):
    write = fixtures.ProjectTests.write
    edit = fixtures.ProjectTests.edit
    view = fixtures.ProjectTests.view

    def setUp(self):
        fixtures.ProjectTests.setUp(self)
        self.edit('grant', username='bob', permissions=['data', 'export'])
        self.spec = dict(
            name='Issue labels',
            source=self.upload(),
            key='id',
            text='comment',
            choices=['delayed', 'damaged'],
            assignees=['alice', 'bob'],
            percent=100,
        )

    def upload(self, policies=None):
        req = dict(
            project_id=self.project,
            revision=self.view(self.admin)['project']['revision'],
            name='tickets',
            format='csv',
            policies=policies or {},
            content=base64.b64encode(
                b'id,comment,private\nA,late order,never-share\nB,box broken,private-value\n'
            ).decode(),
        )
        info = files.preview(self.admin, req)
        return files.save(
            self.admin,
            dict(
                req,
                base_version=info['base_version'],
                review=info['review'],
                submission_id=secrets.token_hex(16),
            ),
        )['version_id']

    def call(self, ctx, action, **body):
        from dataforge.assets import annotations

        return annotations.handle(
            ctx,
            dict(
                project_id=self.project,
                revision=self.view(self.admin)['project']['revision'],
                action=action,
                **body,
            ),
        )

    def open(self):
        return self.call(self.admin, 'create', **self.spec)['id']

    def label(self, actor, task, index, choice):
        sample = self.call(actor, 'read', id=task)['samples'][index]
        return self.call(actor, 'label', id=task, sample=sample['id'], round=sample['round'], choice=choice)

    def review(self, task, index, choice):
        sample = self.call(self.admin, 'read', id=task)['samples'][index]
        return self.call(
            self.admin, 'review', id=task, sample=sample['id'], round=sample['round'], choice=choice
        )

    def publish(self, task):
        info = self.call(self.admin, 'read', id=task)
        return self.call(self.admin, 'publish', id=task, proof=info['proof'])['version_id']

    def test_conflict_rework_sampling_new_version_and_replay(self):
        task = self.open()
        self.label(self.alice, task, 0, 'delayed')
        other = self.call(self.bob, 'read', id=task)
        self.assertNotIn('alice', json.dumps(other))
        self.assertNotIn('never-share', json.dumps(other))
        with self.assertRaises(ValueError):
            self.label(self.alice, task, 0, 'damaged')
        self.label(self.bob, task, 0, 'damaged')
        for actor in (self.alice, self.bob):
            self.label(actor, task, 1, 'damaged')
        detail = self.call(self.admin, 'read', id=task)
        self.assertEqual([s['status'] for s in detail['samples']], ['conflict', 'sampled'])
        self.review(task, 0, 'delayed')
        self.review(task, 1, None)
        with self.assertRaises(ValueError):
            self.publish(task)
        with self.assertRaises(ValueError):
            self.call(
                self.alice, 'label', id=task, sample=other['samples'][1]['id'], round=1, choice='delayed'
            )
        for actor in (self.alice, self.bob):
            self.label(actor, task, 1, 'damaged')
        self.review(task, 1, 'damaged')
        version = self.publish(task)
        raw = files.read(self.alice, self.project, version, download=True)
        self.assertEqual(raw, b'id,comment,label\nA,late order,delayed\nB,box broken,damaged\n')
        self.assertEqual(transforms.replay(self.admin, self.project, version), raw)
        with self.assertRaises(ValueError):
            self.review(task, 0, 'damaged')
        newer = self.open()
        for i in (0, 1):
            for actor in (self.alice, self.bob):
                self.label(actor, newer, i, 'damaged')
            self.review(newer, i, 'damaged')
        self.assertNotEqual(version, self.publish(newer))
        self.assertEqual(files.read(self.admin, self.project, version), raw)

    def test_sampled_review_proof_policy_and_purge(self):
        from dataforge import storage
        from dataforge.assets import controls

        self.spec.update(source=self.upload({'comment': {'train': False, 'egress': False}}), percent=50)
        task = self.open()
        for actor in (self.alice, self.bob):
            for i in (0, 1):
                self.label(actor, task, i, 'damaged')
        detail = self.call(self.admin, 'read', id=task)
        statuses = [s['status'] for s in detail['samples']]
        self.assertCountEqual(statuses, ['accepted', 'sampled'])
        self.review(task, statuses.index('sampled'), 'damaged')
        with self.assertRaises(ValueError):
            self.call(self.admin, 'publish', id=task, proof=detail['proof'])
        version = self.publish(task)
        self.assertEqual(self.publish(task), version)
        self.assertNotIn('labels-v1', json.dumps(transforms.options(self.admin, self.project)))
        with storage.connect() as db:
            for flag in ('train', 'egress'):
                with self.assertRaises(Denied):
                    controls.allow(db, self.project, version, flag, ['label'])
        detail = controls.inspect(self.admin, self.queue, self.project, self.spec['source'])
        reply = controls.remove(
            self.admin,
            self.queue,
            dict(
                project_id=self.project,
                revision=self.view(self.admin)['project']['revision'],
                version=self.spec['source'],
                confirmed=True,
                proof=detail['proof'],
            ),
        )
        self.assertEqual(reply['removed'], 2)
        with self.assertRaises(Denied):
            self.call(self.alice, 'read', id=task)
        with self.assertRaises(Denied):
            files.read(self.admin, self.project, version)

    def test_revocation_blocks_unfinished_work_and_field_policy(self):
        bad = self.upload({'comment': {'download': False}})
        with self.assertRaises(Denied):
            self.call(self.admin, 'create', **dict(self.spec, source=bad))
        task = self.open()
        with self.assertRaises(Denied):
            self.call(self.alice, 'create', **self.spec)
        with self.assertRaises(Denied):
            self.review_as_member(task)
        self.label(self.alice, task, 0, 'delayed')
        self.edit('revoke', username='alice')
        with self.assertRaises(Denied):
            self.call(self.alice, 'read', id=task)
        with self.assertRaises(Denied):
            self.call(self.bob, 'read', id=task)

    def review_as_member(self, task):
        self.call(self.alice, 'review', id=task, sample='unknown', round=1, choice='delayed')
