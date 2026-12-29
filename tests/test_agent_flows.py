"""Explicit single-draft grants and independent browser approvals for local computation."""

import base64
import secrets
import unittest
from unittest.mock import patch

from dataforge.assets import files, graphs
from tests import test_agent_projects, test_agents


class FlowTools(unittest.TestCase):
    request = test_agents.AgentTests.request
    web = test_agents.AgentTests.web
    invoke = test_agents.AgentTests.invoke
    upload = test_agent_projects.ProjectTools.upload
    issue = test_agent_projects.ProjectTools.issue

    def setUp(self):
        test_agent_projects.ProjectTools.setUp(self)
        self.token = self.issue(scopes=['flows'])
        self.plan = dict(version=0, source=self.version, columns=['amount'], name='Summary', deduplicate=True)

    def draft(self, **patches):
        return self.invoke(self.token, 'flow_draft', dict(self.plan, **patches))

    def apply(self, op, version=1, **kwargs):
        return self.invoke(self.token, 'request_flow', dict(operation=op, version=version, **kwargs))

    def approve(self, action, status=200):
        return self.web('/decide', dict(action_id=action['action_id'], approve=True), status)

    def test_separate_approval_and_recover(self):
        readonly = self.issue()
        self.invoke(readonly, 'flow_draft', self.plan, status=403)
        self.assertEqual(self.draft()['version'], 1)
        self.assertEqual(self.draft()['version'], 1)
        self.invoke(self.token, 'request_flow', dict(operation='publish', version=1), status=400)
        with patch.object(graphs, 'review', wraps=graphs.review) as check:
            start = self.apply('run')
            self.assertEqual(start, self.apply('run'))
            self.assertEqual(check.call_count, 0)
            self.invoke(self.token, 'decide', dict(action_id=start['action_id'], approve=True), status=403)
            result = self.approve(start)
            self.assertEqual(result['result']['rows'], 2)
            self.approve(start, 400)
            self.assertEqual(check.call_count, 1)
        self.assertEqual(self.invoke(self.token, 'flow_status', {})['state'], 'reviewed')
        publish = self.apply('publish')
        self.assertEqual(publish['preview']['columns'], ['amount'])
        self.assertEqual(len(graphs.options(self.ctx, self.pid)['flows']), 0)
        with patch.object(graphs, 'publish', wraps=graphs.publish) as save:
            result = self.approve(publish)
            self.approve(publish, 400)
            recovered = self.invoke(self.token, 'flow_status', {})
            self.assertEqual(recovered['output'], result['result']['output'])
            self.assertEqual(save.call_count, 1)
        self.assertNotIn('private-row', str(recovered))
        self.assertEqual(len(graphs.options(self.ctx, self.pid)['flows']), 1)

    def test_edited_plan_replaces_approval_and_rejects_commands(self):
        self.draft()
        start = self.apply('run')
        new = self.draft(version=1, columns=['order'])
        self.assertEqual(new['version'], 2)
        self.approve(start, 400)
        self.assertEqual(self.web()['actions'][-1]['status'], 'replaced')
        self.invoke(self.token, 'request_flow', dict(operation='run', version=1), status=400)
        for change in (
            dict(command='shell'),
            dict(credentials='x'),
            dict(columns=['unknown']),
            dict(source='external'),
        ):
            self.invoke(self.token, 'flow_draft', dict(self.plan, version=2, **change), status=400)
        start = self.apply('run', 2)
        self.approve(start)
        publish = self.apply('publish', 2)
        self.draft(version=2, name='Changed')
        self.approve(publish, 400)
        self.assertFalse(graphs.options(self.ctx, self.pid)['flows'])

    def test_separate_row_budget(self):
        data = b'id,amount\n' + b''.join(f'{i},1\n'.encode() for i in range(1001))
        body = dict(self.scope, name='Large', format='csv', content=base64.b64encode(data).decode())
        review = files.preview(self.ctx, body)
        source = files.save(
            self.ctx,
            dict(
                body,
                review=review['review'],
                base_version=review['base_version'],
                submission_id=secrets.token_hex(16),
            ),
        )['version_id']
        self.draft(source=source)
        self.invoke(self.token, 'request_flow', dict(operation='run', version=1), status=400)
        proposal = self.apply('increase', limit=1200)
        self.assertEqual(self.invoke(self.token, 'flow_status', {})['limit'], 1000)
        self.assertEqual(self.approve(proposal)['result']['limit'], 1200)
        self.assertEqual(self.invoke(self.token, 'flow_status', {})['state'], 'draft')
        self.assertEqual(self.approve(self.apply('run', 2))['result']['rows'], 1)

    def test_revocation_and_project_swap(self):
        self.draft()
        action = self.apply('run')
        self.web('/revoke', dict(grant_id=self.token['grant_id']))
        self.approve(action, 400)
        other = self.issue(scopes=['flows'], project_id=self.private)
        self.invoke(other, 'flow_draft', self.plan, status=400)
        self.assertFalse(graphs.options(self.ctx, self.pid)['flows'])
