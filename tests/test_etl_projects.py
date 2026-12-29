"""Two isolated DAB spaces, remote submission controls and masked receipt recovery."""

import json
import os
import unittest
from unittest.mock import patch

from dataforge import storage
from dataforge.etl import ledger, scoped
from dataforge.platform import audit, migrate, projects
from dataforge.platform.access import ProjectContext
from dataforge.web.auth import Accounts, Denied
from tests import test_etl


class ScopedETL(unittest.TestCase):
    reload_bridge = test_etl.ETL.reload_bridge
    file = test_etl.ETL.file

    def setUp(self):
        test_etl.ETL.setUp(self)
        accounts = Accounts(storage.DATA, 8771)
        with storage.connect() as db:
            db.execute("INSERT INTO local_admin VALUES(1,'admin',X'00',X'00')")
            db.execute("INSERT INTO training_members VALUES('alice',X'00',X'00',1,1)")
        migrate.change('upgrade', accounts.path, self.training.path)
        self.admin = ProjectContext('admin', True, False)
        self.alice = ProjectContext('alice', False, False)
        self.first, self.other = [
            projects.write(self.admin, self.training, 'create', {'name': name})['project_id']
            for name in ('Alpha', 'Beta')
        ]
        self.grant('etl_run')
        self.mapping = dict(
            config=str(self.path),
            landing=str(self.landing),
            worker='dedicated',
            tenant='isolated',
            service='service_a',
        )
        self.bindings = self.root / 'projects.json'
        self.bindings.write_text(json.dumps({self.first: self.mapping}))
        self.enterContext(
            patch.dict(
                os.environ, DATAFORGE_ETL_PROJECTS_FILE=str(self.bindings), DATAFORGE_ETL_CONFIG='', DATAFORGE_ETL_LANDING=''
            )
        )
        self.mock.definition['taskDefinitionList'][0].update(
            projectCode=123, workerGroup='dedicated', failRetryTimes=0
        )
        self.mock.instance.update(workerGroup='dedicated', tenantCode='isolated')
        self.mock.tasks[0].update(workerGroup='dedicated', projectCode=123)

    def grant(self, *flags):
        scope = projects.require(self.admin, self.first)
        projects.write(
            self.admin,
            self.training,
            'grant' if flags else 'revoke',
            dict(
                project_id=self.first, revision=scope['revision'], username='alice', permissions=list(flags)
            ),
        )

    def write(self, who, action, **kwargs):
        return scoped.write(
            who,
            dict(
                action=action,
                project_id=self.first,
                revision=projects.require(who, self.first)['revision'],
                **kwargs,
            ),
        )

    def release(self):
        proposal = self.write(self.admin, 'design', workflow='orders', version=2)
        self.write(self.admin, 'publish', workflow='orders', version=2, proof=proposal['proof'])
        return proposal

    def test_only_pinned_release_and_scoped_worker_no_legacy_reads_or_direct_cross_project(self):
        self.assertEqual(scoped.listing(self.alice, self.first)['flows'], [])
        for op in ('design', 'publish'):
            with self.assertRaises(Denied):
                self.write(self.alice, op, workflow='orders', version=2)
        release = self.release()
        run = self.write(self.alice, **self.start, proof=release['proof'])
        self.assertEqual(self.mock.calls[-1][-1]['workerGroup'], 'dedicated')
        self.assertEqual(self.mock.calls[-1][-1]['tenantCode'], 'isolated')
        self.assertEqual(run, self.write(self.alice, **self.start, proof=release['proof']))
        self.assertEqual(len([c for c in self.mock.calls if c[0] == 'POST']), 1)
        self.assertNotIn('never-display-token', str(run))
        self.assertNotIn('private', str(scoped.listing(self.alice, self.first)))
        self.assertEqual(ledger.pending(), [])
        self.assertEqual(self.bridge.status()['runs'], [])
        with self.assertRaises(ValueError):
            self.bridge.dispatch(dict(action='read', id=run['id']), 'admin')
        with self.assertRaises(Denied):
            scoped.write(self.admin, dict(project_id=self.other, revision=1, action='refresh', id=run['id']))
        with self.assertRaises(Denied):
            self.write(self.alice, 'preview', id=run['id'])
        self.file(run)
        self.mock.instance['state'] = 'SUCCESS'
        refreshed = self.write(self.alice, 'refresh', id=run['id'])
        self.assertEqual(refreshed['state'], 'ready')
        self.assertNotIn('sha256', refreshed)
        self.grant('data', 'etl_read')
        sample = self.write(self.alice, 'preview', id=run['id'])
        self.assertNotIn('东区', str(sample))
        self.assertEqual(sample['rows'], 2)
        self.assertTrue(
            any(
                e['action'] == 'etl.start' and e['actor'] == 'alice'
                for e in audit.dashboard(self.admin)['events']
            )
        )

    def test_service_identity_before_design_or_submit(self):
        approved = self.release()
        for change in (
            dict(userName='other'),
            dict(tenantCode='other'),
            dict(userType='ADMIN_USER'),
            dict(state=0),
        ):
            with self.subTest(change=change):
                self.mock.identity = change
                with self.assertRaisesRegex(ValueError, '服务账号'):
                    self.write(self.alice, **self.start, proof=approved['proof'])
        self.assertFalse(any(c[0] == 'POST' for c in self.mock.calls))

    def test_changed_worker_token_and_definition_rejected_before_submit(self):
        approved = self.release()
        self.mock.definition['taskDefinitionList'][0]['taskParams'] = 'changed'
        with self.assertRaises(ValueError):
            self.write(self.alice, **self.start, proof=approved['proof'])
        self.mock.definition['taskDefinitionList'][0]['workerGroup'] = 'default'
        with self.assertRaises(ValueError):
            self.write(self.admin, 'design', workflow='orders', version=2)
        self.config['token'] = 'rotated'
        self.path.write_text(json.dumps(self.config))
        with self.assertRaises(ValueError):
            self.write(self.alice, **self.start, proof=approved['proof'])
        self.assertFalse(any(c[0] == 'POST' for c in self.mock.calls))

    def test_revocation_and_disable_during_remote_verification(self):
        release = self.release()

        def revoke():
            self.grant()
            return True

        with self.assertRaises(Denied):
            scoped.write(
                self.alice,
                dict(project_id=self.first, revision=2, **self.start, proof=release['proof']),
                current=revoke,
            )
        self.assertFalse(any(c[0] == 'POST' for c in self.mock.calls))
        self.grant('etl_run')
        with storage.connect() as db:
            db.execute("UPDATE training_members SET active=0 WHERE username='alice'")
        with self.assertRaises(Denied):
            scoped.listing(self.alice, self.first)

    def test_withdrawal_keeps_remote_control_and_hides_data(self):
        proposal = self.release()
        run = self.write(self.alice, **self.start, proof=proposal['proof'])
        self.write(self.admin, 'withdraw', workflow='orders', version=2, proof=proposal['proof'])
        with self.assertRaises(Denied):
            self.write(self.alice, **self.start, proof=proposal['proof'])
        self.assertFalse(scoped.listing(self.alice, self.first)['flows'])
        self.assertEqual(scoped.listing(self.alice, self.first)['runs'][0]['id'], run['id'])
        with self.assertRaises(ValueError):
            self.write(self.admin, 'design', workflow='orders', version=2)
        self.assertEqual(self.write(self.alice, 'cancel', id=run['id'])['state'], 'stopping')
        self.mock.instance.update(state='STOP')
        self.assertEqual(self.write(self.admin, 'refresh', id=run['id'])['state'], 'cancelled')
        self.assertFalse(scoped.listing(self.alice, self.first)['runs'])

    def test_two_projects_and_rotation(self):
        first = self.release()
        run = self.write(self.alice, **self.start, proof=first['proof'])
        other = self.root / 'beta'
        other.mkdir()
        config = self.root / 'beta.json'
        config.write_text(json.dumps(dict(self.config, project=234, token='isolated-beta')))
        second = dict(
            self.mapping,
            config=str(config),
            landing=str(other),
            worker='second',
            service='beta',
            tenant='other',
        )
        self.bindings.write_text(json.dumps({self.first: self.mapping, self.other: second}))
        self.mock.token = 'isolated-beta'
        self.mock.project = 234
        self.mock.identity = dict(userName='beta', tenantCode='other')
        self.mock.definition['workflowDefinition']['projectCode'] = 234
        self.mock.definition['taskDefinitionList'][0].update(projectCode=234, workerGroup='second')

        def write_beta(action, **fields):
            return scoped.write(self.admin, dict(action=action, project_id=self.other, revision=1, **fields))

        proposal = write_beta('design', workflow='orders', version=2)
        write_beta('publish', workflow='orders', version=2, proof=proposal['proof'])
        with self.assertRaises(Denied):
            write_beta('refresh', id=run['id'])
        with self.assertRaises(Denied):
            scoped.listing(self.alice, self.other)
        self.assertFalse(scoped.listing(self.admin, self.other)['runs'])
        self.mock.token = 'rotated-beta'
        with self.assertRaises(ValueError):
            write_beta(
                'start', workflow='orders', version=2, date=self.start['date'], proof=proposal['proof']
            )
        config.write_text(json.dumps(dict(self.config, project=234, token=self.mock.token)))
        beta = write_beta(
            'start', workflow='orders', version=2, date=self.start['date'], proof=proposal['proof']
        )
        self.assertNotEqual(run['id'], beta['id'])
        self.assertEqual(
            scoped.listing(self.alice, self.first)['runs'], [dict(run, can_cancel=True, can_register=False)]
        )
        with self.assertRaises(Denied):
            self.write(self.admin, 'cancel', id=beta['id'])

    def test_landing_must_not_overlap_training_or_keys(self):
        for key in ('DATAFORGE_TRAINING_DIR', 'DATAFORGE_KEY_DIR'):
            with patch.dict(os.environ, {key: str(self.landing / 'private')}), self.assertRaises(ValueError):
                scoped.listing(self.admin, self.first)

    def test_deny_duplicate_scheduler_or_landing_and_cross_receipts(self):
        self.bindings.write_text(json.dumps({self.first: self.mapping, self.other: self.mapping}))
        with self.assertRaises(ValueError):
            scoped.listing(self.admin, self.first)
