"""Browser-only audit hooks, using disposable accounts and no outbound requests."""

import json
import secrets
import sqlite3
import unittest
from unittest.mock import patch

from dataforge import storage
from dataforge.agents import workspace
from dataforge.platform import audit, migrate
from dataforge.platform.access import ProjectContext
from dataforge.web import audit_events, server
from tests import test_auth
from tests.fixtures import experiment


class AuditWebTests(unittest.TestCase):
    setUp = test_auth.LoginTests.setUp
    request = test_auth.LoginTests.request
    create = test_auth.LoginTests.create

    def dashboard(self, cookie, suffix=''):
        return json.loads(self.request('/api/audit' + suffix, cookie=cookie)[0])

    def test_member_lifecycle_and_restricted_entry(self):
        self.request('/api/audit', status=401)
        admin = self.create()
        person = dict(username='alice', password=secrets.token_urlsafe(18))
        self.request('/api/users/create', person, admin)
        member = self.request('/api/auth/login', person)[1].split(';')[0]
        self.request('/api/audit', cookie=member, status=403)
        self.request('/api/audit', cookie=admin, headers={'Origin': 'https://other.invalid'}, status=403)
        self.request('/api/audit?before=2&before=1', cookie=admin, status=400)
        self.request('/api/audit?owner=alice', cookie=admin, status=400)
        self.request('/api/users/active', dict(username='alice', active=False), admin)
        self.request('/api/audit', cookie=member, status=401)
        self.request('/api/users/active', dict(username='alice', active=True), admin)
        page = self.dashboard(admin)
        self.assertNotIn(person['password'], json.dumps(page))
        events = [r for r in page['events'] if r['action'].startswith('member.')]
        self.assertEqual([r['action'] for r in events], ['member.enable', 'member.disable', 'member.create'])
        self.assertEqual([r['version'] for r in events], ['3', '2', '1'])
        with patch.object(self.server, 'training_origin', 'https://training.example'):
            headers = {'Host': 'training.example', 'Origin': 'https://training.example'}
            self.request('/api/audit', cookie=admin, headers=headers, status=403)

    def test_logout_before_upload_commit_leaves_no_version_or_success_event(self):
        from dataforge.assets import catalog, quality
        from dataforge.platform import projects
        from tests.test_project_files import ProjectFiles

        cookie = self.create()
        migrate.change('upgrade', self.accounts.path, None)
        ctx = ProjectContext(self.login['username'], True, False)
        fixture = ProjectFiles()
        fixture.ctx = ctx
        fixture.pid = projects.index(ctx)['projects'][0]['id']
        body = fixture.reviewed(data=b'buyer,amount\nA,5\n')
        headers = {'Origin': f'http://127.0.0.1:{self.port}'}
        path = '/api/projects/files/save'
        previous = catalog.build(ctx, None, fixture.pid)
        record = quality.record

        def logout(*args):
            record(*args)
            self.accounts.logout(cookie)

        with patch.object(quality, 'record', side_effect=logout) as checked:
            self.request(path, body, cookie, headers, status=403)
            checked.assert_called_once()
        self.assertEqual(catalog.build(ctx, None, fixture.pid), previous)
        self.request(path, body, cookie, headers, status=401)
        new_cookie = self.request('/api/auth/login', self.login)[1].split(';')[0]
        result = self.request(path, body, new_cookie, headers)[0]
        self.assertEqual(self.request(path, body, new_cookie, headers)[0], result)
        with storage.connect() as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM platform_audit WHERE action='data.import'").fetchone()[0], 1
            )

    def test_logout_during_order_copy_rolls_back_data_receipt_and_audit(self):
        from dataforge.assets import files
        from dataforge.platform import projects
        from dataforge.training.queue import Queue
        from tests.test_project_files import ProjectFiles

        cookie = self.create()
        queue = self.server.training = Queue(storage.DATA / 'training')
        migrate.change('upgrade', self.accounts.path, queue.path)
        ctx = ProjectContext(self.login['username'], True, False)
        fixture = ProjectFiles()
        fixture.ctx = ctx
        fixture.pid = projects.index(ctx)['projects'][0]['id']
        raw = b'buyer,amount,label\nA,5,1\nB,8,0\n'
        version = files.save(ctx, fixture.reviewed(data=raw))['version_id']
        base = dict(project_id=fixture.pid, revision=1, source=version)
        headers = {'Origin': f'http://127.0.0.1:{self.port}'}
        record = audit.record

        def logout(*args, **kwargs):
            record(*args, **kwargs)
            if args[1] == 'data.import':
                self.accounts.logout(cookie)

        for purpose in ('questions', 'train', 'test'):
            with self.subTest(purpose=purpose):
                action = 'questions' if purpose == 'questions' else 'dataset'
                path = '/api/projects/' + action
                body = dict(base, submission_id=secrets.token_hex(16))
                if purpose == 'questions':
                    body.update(title='Orders', brief='Revenue', quantity=1, columns=['amount'])
                else:
                    body.update(
                        name=purpose,
                        purpose=purpose,
                        task='classification',
                        features=['amount'],
                        target='label',
                        group='buyer',
                    )
                with patch.object(audit, 'record', side_effect=logout):
                    self.request(path, body, cookie, headers, status=403)
                self.request(path, body, cookie, headers, status=401)
                self.assertFalse(storage.all_of('scenarios'))
                self.assertFalse(list((storage.DATA / 'scenario-data').glob('*.sqlite')))
                with storage.connect() as db, queue.open() as jobs:
                    self.assertEqual(
                        db.execute(
                            "SELECT count(*) FROM platform_audit WHERE action='data.import'"
                        ).fetchone()[0],
                        1,
                    )
                    for connection, table in [
                        (db, 'draft_receipts'),
                        (jobs, 'datasets'),
                        (jobs, 'dataset_plans'),
                        (jobs, 'dataset_receipts'),
                        (jobs, 'asset_cohorts'),
                    ]:
                        if connection.execute(
                            'SELECT 1 FROM sqlite_schema WHERE name=?', (table,)
                        ).fetchone():
                            self.assertFalse(connection.execute(f'SELECT 1 FROM {table}').fetchone())
            cookie = self.request('/api/auth/login', self.login)[1].split(';')[0]
        # An explicit new submission after login can still use the same rows.
        body['submission_id'] = secrets.token_hex(16)
        result = self.request(path, body, cookie, headers, status=201)[0]
        self.assertEqual(self.request(path, body, cookie, headers, status=201)[0], result)

    def test_revoked_project_reader_gets_no_second_page(self):
        from dataforge.platform import projects

        cookie = self.create()
        login = dict(username='reviewer', password=secrets.token_urlsafe(18))
        self.request('/api/users/create', login, cookie)
        member = self.request('/api/auth/login', login)[1].split(';')[0]
        migrate.change('upgrade', storage.DATA / 'state.sqlite', None)
        ctx = ProjectContext(self.login['username'], True, False)
        pid = projects.write(ctx, None, 'create', {'name': 'test'})['project_id']
        other = projects.write(ctx, None, 'create', {'name': 'other'})['project_id']
        body = dict(project_id=pid, username='reviewer', permissions=['audit'], revision=1)
        projects.write(ctx, None, 'grant', body)
        with patch.object(audit, 'PAGE_SIZE', 1):
            page = self.dashboard(member, '?project=' + pid)
            self.assertEqual(page['events'][0]['action'], 'project.grant')
            self.assertFalse(page['alerts'])
            self.request('/api/audit?project=' + other, cookie=member, status=403)
            suffix = f"?project={pid}&before={page['next_before']}"
            require = projects.require

            def revoke_during_read(reader, *args, **kwargs):
                scope = require(reader, *args, **kwargs)
                if not reader.admin:
                    projects.write(ctx, None, 'revoke', dict(body, revision=2))
                return scope

            with patch.object(projects, 'require', side_effect=revoke_during_read):
                self.request('/api/audit' + suffix, cookie=member, status=403)
            self.request('/api/audit' + suffix, cookie=member, status=403)

    def test_model_and_approval_evidence_contains_no_secrets(self):
        admin = self.create()
        key = secrets.token_urlsafe(18)
        model = dict(provider='deepseek', model='synthetic', api_key=key)
        saved = json.loads(self.request('/api/models', model, admin)[0])
        with patch.object(server.connections, 'probe', return_value={'ok': True}):
            self.request('/api/models/test', {'id': saved['id']}, admin)
        with patch.object(server.connections, 'probe', side_effect=ValueError('test')):
            self.request('/api/models/test', {'id': saved['id']}, admin, status=400)
        grant = self.server.agents.chat(self.accounts.key(admin))
        for approved in (True, False):
            action = grant.request('publish', {'prompt': key}, {'private': key})
            with patch.dict(workspace.DECISIONS, publish=lambda *_: {'dataset_id': 'test'}):
                self.request(
                    '/api/agents/decide', dict(action_id=action['action_id'], approve=approved), admin
                )
        issued = json.loads(
            self.request('/api/agents/connections', dict(label=key, scopes=['catalog']), admin)[0]
        )
        self.request('/api/agents/revoke', {'grant_id': issued['grant_id']}, admin)
        page = self.dashboard(admin)
        self.assertNotIn(key, json.dumps(page))
        self.assertNotIn(issued['token'], json.dumps(page))
        events = [(e['action'], e['result']) for e in page['events']]
        for item in [
            ('model.egress', 'success'),
            ('model.egress', 'failed'),
            ('agent.approve', 'approved'),
            ('agent.reject', 'rejected'),
            ('agent.grant', 'success'),
            ('agent.revoke', 'success'),
        ]:
            self.assertIn(item, events)
        saved_event = next(e for e in page['events'] if e['action'] == 'model.update')
        self.assertEqual((saved_event['target'], saved_event['version']), (saved['id'], saved['snapshot_id']))

    def test_export_and_delete_keep_only_identifiers(self):
        admin = self.create()
        ident = storage.uid()
        storage.put('experiments', experiment(ident, ('a',), (1,), repeats=1))
        self.request(f'/api/experiments/{ident}/export', cookie=admin)
        self.request(f'/api/experiments/{ident}/csv', cookie=admin)
        self.request('/api/experiments/delete', {'ids': [ident]}, admin)
        page = self.dashboard(admin)
        self.assertNotIn('private-', json.dumps(page))
        self.assertEqual(
            [e['action'] for e in page['events'] if e['target'] == ident],
            ['experiment.delete', 'report.export', 'report.export'],
        )

    def test_audit_storage_error_cannot_turn_a_receipt_into_a_retry(self):
        admin = self.create()
        receipt = dict(id=storage.uid(), models=[dict(id=storage.uid())], protocol_hash='c' * 64)
        with patch.object(server, 'create_experiment', return_value=receipt) as submit:
            with patch.object(audit, 'record', side_effect=sqlite3.OperationalError('private detail')):
                with self.assertLogs(level='WARNING') as logs:
                    result = self.request('/api/experiments', {}, admin, status=201)[0]
                self.assertNotIn('private detail', str(logs.output))
                self.assertEqual(json.loads(result), receipt)
                submit.assert_called_once()
            self.request('/api/experiments', {}, admin, status=201)
        page = self.dashboard(admin)
        self.assertIn(('experiment.run', receipt['id']), [(e['action'], e['target']) for e in page['events']])
        self.assertIn(('model.egress', 'pending'), [(e['action'], e['result']) for e in page['events']])

    def test_deployment_sampler_lifecycle(self):
        admin = self.create()
        self.server.container = True
        for _ in range(2):
            close = audit_events.start(self.server)
            close()
        changes = [r for r in self.dashboard(admin)['events'] if r['action'] == 'deployment.change']
        self.assertEqual(len(changes), 1)
        self.assertIn('container', changes[0]['after'])
