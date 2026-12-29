"""One browser-selected project per read-only connection across DSH, MCP and HTTP."""

import base64
import json
import secrets
import unittest
from unittest.mock import patch

from dataforge import storage
from dataforge.agents import registry, workspace
from dataforge.assets import files
from dataforge.platform import migrate, projects
from dataforge.platform.access import ProjectContext
from tests import test_agents

NAMES = {'project_catalog', 'project_fields', 'project_tasks', 'project_report'}


class ProjectTools(unittest.TestCase):
    request = test_agents.AgentTests.request
    web = test_agents.AgentTests.web
    invoke = test_agents.AgentTests.invoke

    def setUp(self):
        test_agents.AgentTests.setUp(self)
        migrate.change('upgrade', self.accounts.path, None)
        self.ctx = ProjectContext(self.login['username'], True, False)
        self.private = projects.index(self.ctx)['projects'][0]['id']
        self.pid = projects.write(self.ctx, None, 'create', dict(name='Synthetic team'))['project_id']
        self.scope = dict(project_id=self.pid, revision=1)
        self.version = self.upload('Approved')

    def upload(self, name, **kw):
        body = dict(
            **self.scope,
            format='csv',
            name=name,
            content=base64.b64encode(b'order,amount\nprivate-row,81\nother,25\n').decode(),
            **kw,
        )
        preview = files.preview(self.ctx, body)
        saved = files.save(
            self.ctx,
            dict(
                body,
                review=preview['review'],
                base_version=preview['base_version'],
                submission_id=secrets.token_hex(16),
            ),
        )
        return saved['version_id']

    def issue(self, **values):
        return self.web(
            '/connections', dict(dict(self.scope, label='test', scopes=['projects'], minutes=15), **values)
        )

    chat_turn = test_agents.AgentTests.chat_turn
    wait_turn = test_agents.AgentTests.wait_turn
    need_runtime = test_agents.AgentTests.need_runtime

    def test_project_only_real_dsh(self):
        self.need_runtime()
        self.web('/reset', self.scope)
        calls = []

        def local(model, messages, tools, **kwargs):
            counts = dict(prompt_tokens=9, completion_tokens=4)
            calls.append(messages)
            if len(calls) == 1:
                self.assertEqual({t['function']['name'] for t in tools}, NAMES)
                return dict(
                    tool_calls=[dict(id='lookup', function=dict(name='project_catalog', arguments='{}'))]
                ), counts
            self.assertIn(self.version, messages[-1]['content'])
            self.assertNotIn('private-row', messages[-1]['content'])
            return dict(content='查询已完成'), counts

        with patch('dataforge.models.client.api_call', side_effect=local):
            self.chat_turn(prompt='列出已授权项目的表')
            turn = self.wait_turn()
        self.assertEqual(turn['status'], 'done', turn)
        self.assertEqual(len(calls), 2)
        self.assertTrue(turn['trace'][0]['ok'])
        self.web(
            '/chat',
            dict(prompt='其他引用', model_id='default', references=[dict(kind='model', id='default')]),
            400,
        )

    def test_read_only_visibility_mcp_http_and_pagination(self):
        token = self.issue()
        headers = {'Authorization': 'Bearer ' + token['token']}
        schema = json.loads(self.request('/api/v1/openapi.json', headers=headers)[0])
        self.assertEqual({p.split('/')[-1] for p in schema['paths']}, NAMES)
        grant = self.server.agents.lookup(token['token'])
        self.assertTrue(all(not r.writes for r in registry.visible(grant).values()))
        self.invoke(token, 'lab_catalog', status=403)
        self.invoke(token, 'project_catalog', dict(project_id=self.private), status=400)
        self.upload('Another')
        page = self.invoke(token, 'project_catalog', dict(limit=1))
        self.assertEqual(page['total'], 2)
        self.assertEqual(page['next_offset'], 1)
        later = self.invoke(token, 'project_catalog', dict(limit=1, offset=1))
        self.assertNotEqual(page['items'], later['items'])
        fields = self.invoke(token, 'project_fields', dict(version_id=self.version))
        self.assertNotIn('private-row', str(fields))
        self.assertEqual({c['name'] for c in fields['items']}, {'order', 'amount'})
        self.assertEqual(fields['rows'], 2)
        body = dict(
            jsonrpc='2.0',
            id=1,
            method='tools/call',
            params=dict(name='project_fields', arguments=dict(version_id=self.version)),
        )
        raw = self.request('/mcp/lab', body, headers=headers)[0]
        self.assertIn('amount', raw.decode())
        self.assertNotIn('private-row', raw.decode())
        self.invoke(token, 'project_report', dict(version_id=self.version), status=400)
        other = self.issue(project_id=self.private)
        self.invoke(other, 'project_fields', dict(version_id=self.version), status=400)
        self.assertTrue(self.invoke(token, 'project_tasks')['items'])

    def test_masking_egress_and_revocation(self):
        masked = self.upload('Masked', policies={'order': dict(mask=True)})
        hidden = self.upload('Local only', policies={'amount': dict(egress=False)})
        grant = self.issue()
        result = self.invoke(grant, 'project_fields', dict(version_id=masked))
        self.assertEqual([c['name'] for c in result['items']], ['amount'])
        self.invoke(grant, 'project_fields', dict(version_id=hidden), status=400)
        self.assertNotIn(hidden, str(self.invoke(grant, 'project_catalog')))
        with storage.connect() as db:
            db.execute('UPDATE team_spaces SET revision=revision+1 WHERE id=?', (self.pid,))
        self.invoke(grant, 'project_catalog', status=401)
        renewed = self.issue(revision=2)
        self.web('/revoke', dict(grant_id=renewed['grant_id']))
        self.invoke(renewed, 'project_catalog', status=401)

    def test_no_mixed_or_unbound_access_and_dsh_reset(self):
        for extra in [dict(scopes=['reports', 'projects']), dict(revision=55), dict(project_id='foreign')]:
            self.web(
                '/connections', dict(dict(self.scope, label='test', scopes=['projects']), **extra), status=400
            )
        plain = self.web('/connections', dict(label='test', scopes=['catalog']))
        self.invoke(plain, 'project_catalog', status=403)
        self.web('/reset', self.scope)
        hub = self.server.agents
        owner = self.accounts.key(self.cookie)
        grant = hub.chat(owner)
        self.assertEqual(set(registry.visible(grant)), NAMES)
        result = hub.dispatch(grant, 'project_catalog', {})
        self.assertEqual(result['items'][0]['version_id'], self.version)
        self.web('/reset', {})
        with self.assertRaises(workspace.Unauthorized):
            hub.dispatch(grant, 'project_tasks', {})
        self.assertFalse(set(registry.visible(hub.chat(owner))) & NAMES)

    def test_reports_and_error_fields_are_allowlisted(self):
        token = self.issue(project_id=self.private)
        item = dict(
            version_id='a' * 64,
            kind='experiment',
            name='Metric',
            native_id='x',
            report=dict(kind='evaluation', secret='hidden', models=[dict(secret='hidden')]),
        )
        with patch('dataforge.assets.catalog.build', return_value=dict(assets=[item], revision=1)):
            report = self.invoke(token, 'project_report', dict(version_id=item['version_id']))
        self.assertEqual(report['kind'], 'evaluation')
        self.assertNotIn('hidden', str(report))
        with patch(
            'dataforge.platform.tasks.listing',
            return_value=dict(
                tasks=[
                    dict(
                        id='a',
                        kind='etl',
                        status='failed',
                        name='private',
                        reason='raw-secret',
                        message='raw-secret',
                    )
                ],
                revision=1,
            ),
        ):
            result = self.invoke(token, 'project_tasks')
        self.assertNotIn('raw-secret', str(result))
        self.assertEqual(result['items'][0]['error'], 'failed')
