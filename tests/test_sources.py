"""Operator-pinned connections and fail-closed project authorization."""

import json
import os
import secrets
import unittest
from unittest.mock import patch

from dataforge import storage
from dataforge.assets import files
from dataforge.ingestion import sources
from dataforge.platform import audit, projects
from dataforge.web.auth import Denied
from tests import test_project_files


class SourceTests(unittest.TestCase):
    request = test_project_files.ProjectFiles.request
    reviewed = test_project_files.ProjectFiles.reviewed

    def setUp(self):
        test_project_files.ProjectFiles.setUp(self)
        self.team = projects.write(self.ctx, None, 'create', dict(name='Sales'))['project_id']
        self.config = storage.DATA / 'connections.json'
        self.vault = storage.DATA / 'bindings.json'
        self.enterContext(
            patch.dict(os.environ, DATAFORGE_SOURCES_FILE=str(self.config), DATAFORGE_SOURCE_SECRETS=str(self.vault))
        )
        self.endpoint = dict(host='127.0.0.1', port=5432, dbname='postgres')
        self.source = dict(
            id='orders',
            name='订单数仓',
            kind='warehouse',
            project=self.team,
            connector='postgres',
            endpoint='east',
            credentials=['a', 'b'],
            tables={'public.orders': ['buyer', 'amount']},
        )
        self.passwords = {'first_reader': secrets.token_urlsafe(24), 'next_reader': secrets.token_urlsafe(24)}
        self.configure()

    def configure(self):
        self.config.write_text(
            json.dumps(dict(endpoints=dict(east=self.endpoint), sources=[self.source])), encoding='utf8'
        )
        self.vault.write_text(
            json.dumps(
                {
                    alias: dict(target=self.endpoint, user=name, password=self.passwords[name])
                    for alias, name in zip(('a', 'b'), ('first_reader', 'next_reader'))
                }
            ),
            encoding='utf8',
        )

    def grant(self, *permissions):
        rev = projects.require(self.ctx, self.team)['revision']
        projects.write(
            self.ctx,
            None,
            'grant' if permissions else 'revoke',
            dict(project_id=self.team, revision=rev, username='alice', permissions=list(permissions)),
        )

    def params(self, ctx):
        result = sources.listing(ctx, self.team)
        return dict(
            project_id=self.team,
            revision=result['revision'],
            source='orders',
            version=result['sources'][0]['version'],
        )

    def test_separate_rights_and_no_credentials_in_catalog_or_audit(self):
        self.grant('data')
        with self.assertRaises(Denied):
            sources.listing(self.member, self.team)
        self.grant('source_view')
        self.assertFalse(sources.listing(self.ctx, self.pid)['sources'])
        view = sources.listing(self.member, self.team)
        self.assertEqual(view['sources'][0]['tables'], self.source['tables'])
        req = self.params(self.member)
        for action in ('probe', 'rotate'):
            with self.assertRaises(Denied):
                sources.write(self.member, action, req)
        self.grant('source_view', 'source_use')
        old = self.params(self.member)
        with self.assertRaises(Denied):
            sources.write(self.member, 'rotate', old)
        with self.assertRaises(ValueError):
            sources.write(self.member, 'probe', dict(old, host='localhost'))
        with patch.object(sources, '_probe', return_value={'public.orders': []}) as probe:
            self.source['tables'] = {'public.orders': ['amount']}
            self.configure()
            with self.assertRaises(Denied):
                sources.write(self.member, 'probe', old)
            probe.assert_not_called()
        self.grant()
        with self.assertRaises(Denied):
            sources.write(self.member, 'probe', old)
        visible = json.dumps([view, audit.dashboard(self.ctx)])
        for token in (*self.passwords.values(), 'credentials', 'first_reader', '127.0.0.1', 'bindings.json'):
            self.assertNotIn(token, visible)

    def test_failed_probe_sanitizes_error_and_address_change_invalidates_target(self):
        req = self.params(self.ctx)
        failure = self.passwords['first_reader']
        with patch.object(sources, '_probe', side_effect=RuntimeError(failure)):
            with self.assertRaises(ValueError) as caught:
                sources.write(self.ctx, 'probe', req)
        self.assertNotIn(failure, str(caught.exception))
        self.assertNotIn(failure, str(audit.dashboard(self.ctx)))
        snapshot = self.vault.read_bytes()
        self.endpoint['port'] += 1
        self.configure()
        self.vault.write_bytes(snapshot)
        with patch.object(sources, '_probe') as connect:
            with self.assertRaises(Denied):
                sources.write(self.ctx, 'probe', req)
            with self.assertRaises(ValueError):
                sources.write(self.ctx, 'probe', self.params(self.ctx))
            connect.assert_not_called()

    def test_revoke_during_request_and_failed_rotation_leave_no_result(self):
        self.grant('source_view', 'source_use')
        req = self.params(self.member)

        def revoke(*args):
            self.grant()
            return {'public.orders': [{'name': 'amount', 'type': 'numeric'}]}

        with patch.object(sources, '_probe', side_effect=revoke):
            with self.assertRaises(Denied):
                sources.write(self.member, 'probe', req)
        self.grant('source_view', 'source_rotate')
        req = self.params(self.member)
        with patch.object(sources, '_probe', side_effect=ValueError):
            with self.assertRaises(ValueError):
                sources.write(self.member, 'rotate', req)
        self.assertEqual(req, self.params(self.member))

    def test_bound_project_csv_report_contains_no_rows_or_other_columns(self):
        version = files.save(self.ctx, self.reviewed())['version_id']
        self.source = dict(
            id='sheet',
            name='受控订单',
            project=self.pid,
            kind='file',
            connector='project_csv',
            version=version,
            tables={'records': ['order', 'amount']},
        )
        self.configure()
        result = sources.listing(self.ctx, self.pid)
        request = dict(
            project_id=self.pid, revision=1, source='sheet', version=result['sources'][0]['version']
        )
        data = sources.write(self.ctx, 'probe', request)
        self.assertEqual([c['name'] for c in data['metadata']['records']], ['order', 'amount'])
        for item in ('customer', 'secretperson', '00071', '012.30'):
            self.assertNotIn(item, str(data))
        self.assertEqual(sources.listing(self.ctx, self.team)['sources'], [])

    @unittest.skipUnless(os.environ.get('DATAFORGE_TEST_PG_BIN'), 'isolated PostgreSQL binaries')
    def test_real_postgres_metadata_and_rotation(self):
        from tests.pg_fixture import cluster

        self.endpoint, self.passwords, db = self.enterContext(cluster())
        self.configure()
        first = self.params(self.ctx)
        result = sources.write(self.ctx, 'probe', first)
        self.assertEqual(
            result['metadata']['public.orders'],
            [dict(name='buyer', type='text'), dict(name='amount', type='numeric(12,2)')],
        )
        self.assertNotIn('hidden', str(result))
        self.assertNotIn('private sample', str(result))
        sources.write(self.ctx, 'rotate', first)
        with self.assertRaises(Denied):
            sources.write(self.ctx, 'probe', first)
        db.execute('ALTER ROLE first_reader NOLOGIN')
        second = self.params(self.ctx)
        self.assertNotEqual(first, second)
        self.assertEqual(sources.write(self.ctx, 'probe', second)['metadata'], result['metadata'])
        db.execute('GRANT UPDATE ON public.orders TO next_reader')
        with self.assertRaises(ValueError):
            sources.write(self.ctx, 'probe', second)
        self.assertEqual(db.execute('SELECT count(*) FROM public.orders').fetchone()[0], 1)
