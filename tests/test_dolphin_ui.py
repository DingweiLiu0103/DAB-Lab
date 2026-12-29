"""Isolation boundary for the optional, local DolphinScheduler console."""

import http.client
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlsplit

from dataforge.web import dolphin_ui as ui


class ConsoleTests(unittest.TestCase):
    def test_gateway_objects_must_belong_to_current_project(self):
        from dataforge.web import dolphin_scope

        client = Mock(project=42)
        protected = {123}
        prefix = 'projects/42/'

        def owned(method, path, params=None):
            return dolphin_scope.owned(client, method, prefix + path, protected, params or {})

        client._request.return_value = dict(id=8, projectCode=34, workflowDefinitionCode=456)
        self.assertFalse(owned('GET', 'workflow-instances/8/tasks'))
        self.assertFalse(owned('POST', 'schedules/8/online'))
        self.assertFalse(
            dolphin_scope.owned(client, 'GET', 'log/detail', protected, dict(taskInstanceId=['8']))
        )
        client._request.return_value = dict(id=8, projectCode=42, workflowDefinitionCode=123)
        self.assertTrue(owned('GET', 'workflow-instances/8/tasks'))
        self.assertFalse(owned('PUT', 'schedules/8', dict(workflowDefinitionCode=['456'])))
        self.assertFalse(
            owned('POST', 'workflow-definition/batch-copy', dict(targetProjectCode=['42'], codes=['123']))
        )
        client._request.return_value = dict(workflowDefinition=dict(code=456, projectCode=42))
        self.assertTrue(
            owned('POST', 'workflow-definition/batch-copy', dict(targetProjectCode=['42'], codes=['456']))
        )
        self.assertFalse(
            owned(
                'POST', 'workflow-definition/batch-copy', dict(targetProjectCode=['42'], codes=['456', '123'])
            )
        )
        self.assertFalse(owned('GET', 'workflow-definition', dict(projectCode=['123'])))
        self.assertFalse(
            owned('POST', 'workflow-definition', dict(taskDefinitionJson=['[{"projectCode":33}]']))
        )
        self.assertFalse(
            owned(
                'POST',
                'workflow-definition',
                dict(taskDefinitionJson=['[{"taskParams":{"resourceList":[{"id":3}]}}]']),
            )
        )
        client._request.return_value = dict(
            workflowDefinition=dict(code=123, projectCode=42), taskDefinitionList=[dict(code=55)]
        )
        self.assertFalse(owned('POST', 'workflow-definition', dict(taskDefinitionJson=['[{"code":55}]'])))

    def test_resource_and_instance_scope(self):
        from dataforge.web import dolphin_scope

        client = Mock(project=42)
        client._request.return_value = dict(id=8, projectCode=42, workflowDefinitionCode='123')
        self.assertFalse(
            dolphin_scope.owned(
                client, 'POST', 'projects/42/executors/execute', {123}, dict(workflowInstanceId=['8'])
            )
        )
        response = dict(data=[dict(code=42), dict(code=43)])
        self.assertTrue(dolphin_scope.restrict(response, 'projects/created-and-authed', 42))
        self.assertEqual(response['data'], [dict(code=42)])
        for path in ('resources/list', 'data-sources/list'):
            response = dict(data=[dict(name='private')])
            self.assertTrue(dolphin_scope.restrict(response, path, 42))
            self.assertEqual(response['data'], [])
        self.assertFalse(
            dolphin_scope.restrict(
                dict(data=dict(tasks=[dict(projectCode=43)])), 'projects/42/workflow-instances', 42
            )
        )

    def test_scope(self):
        for path in (
            'access-tokens',
            'users/update',
            'projects/84/workflow-definition',
            'projects/42/../users',
            'projects/42/workflow-definition/%2e%2e',
            'projects/42/workflow-definition/batch-delete',
            'projects/42/workflow-instances/trigger',
            'login',
            'users/create',
            'resources',
            'projects/42/task-definition/1/release',
            'projects/42/task-definition/1/versions/2',
            'projects/42/workflow-definition/123/versions/1',
        ):
            for method in ('GET', 'POST', 'DELETE', 'PUT'):
                with self.subTest(path=path, method=method):
                    self.assertFalse(ui.permitted(method, path, 42, {123}, {}))
        for method, path in [
            ('GET', 'workflow-definition/123'),
            ('POST', 'workflow-definition'),
            ('POST', 'workflow-definition/456/release'),
            ('PUT', 'workflow-definition/456'),
            ('GET', 'workflow-instances/1/tasks'),
            ('GET', 'task-instances'),
            ('POST', 'schedules/1/online'),
            ('GET', 'schedules'),
        ]:
            self.assertTrue(ui.permitted(method, 'projects/42/' + path, 42, {123}, {}), path)

    def test_approved_template_is_read_only(self):
        for method, path in [
            ('PUT', 'workflow-definition/123'),
            ('POST', 'workflow-definition/123/release'),
            ('DELETE', 'workflow-definition/123'),
        ]:
            self.assertFalse(ui.permitted(method, 'projects/42/' + path, 42, {123}, {}))
        for endpoint in ('executors/start-workflow-instance', 'schedules'):
            for codes in ([], ['123'], ['0123'], ['123', '456']):
                self.assertFalse(
                    ui.permitted(
                        'POST', 'projects/42/' + endpoint, 42, {123}, {'workflowDefinitionCode': codes}
                    )
                )
            self.assertTrue(
                ui.permitted(
                    'POST', 'projects/42/' + endpoint, 42, {123}, {'workflowDefinitionCode': ['456']}
                )
            )


class GatewayTests(unittest.TestCase):
    def setUp(self):
        calls = self.calls = []

        class Fixture(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                calls.append((self.path, self.headers))
                self.send_response(201 if self.command == 'POST' else 200)
                self.send_header('Set-Cookie', 'not-dab')
                self.end_headers()
                if self.path == ui.UI:
                    self.wfile.write(b'<head></head>')
                elif self.path.endswith('/log/detail'):
                    self.wfile.write(b'{"data":"test-private-value"}')
                else:
                    self.wfile.write(b'{"code":0,"data":{}}')

            do_POST = do_GET

        upstream = self.serve(Fixture)
        self.gateway = self.serve(ui.Handler)
        client = SimpleNamespace(
            project=42,
            token='test-private-value',
            url=urlsplit(f'http://127.0.0.1:{upstream.server_port}/dolphinscheduler'),
        )
        self.accounts = Mock()
        self.accounts.principal.return_value = ('test', True)
        self.gateway.web = SimpleNamespace(
            accounts=self.accounts,
            server_port=8773,
            etl=SimpleNamespace(client=client, flows=[dict(code=123, id='orders')]),
        )
        self.origin = f'http://127.0.0.1:{self.gateway.server_port}'

    def serve(self, handler):
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return server

    def request(self, route, method='GET', headers=None, status=200):
        conn = http.client.HTTPConnection('127.0.0.1', self.gateway.server_port, timeout=3)
        self.addCleanup(conn.close)
        h = {
            'Cookie': 'test-login',
            'Sec-Fetch-Site': 'same-origin',
            'Content-Type': 'application/x-www-form-urlencoded',
            **(headers or {}),
        }
        conn.request(method, ui.ROOT + route, headers=h)
        response = conn.getresponse()
        self.assertEqual(response.status, status)
        self.assertIsNone(response.getheader('Set-Cookie'))
        body = response.read()
        self.assertNotIn(b'test-private-value', body)
        return body

    def test_admin_session_origin_and_project_are_required(self):
        route = 'projects/42/workflow-definition'
        for identity in ((None, False), ('member', False)):
            self.accounts.principal.return_value = identity
            self.request('ui/', status=403)
            self.request(route, status=403)
        self.accounts.principal.return_value = ('test', True)
        self.request(route, 'POST', status=403)
        self.request(route, 'POST', {'Origin': 'https://elsewhere.invalid'}, 403)
        self.request(route, headers={'Sec-Fetch-Site': 'same-site'}, status=403)
        self.request('projects/11/workflow-definition', status=403)
        self.request('access-tokens', status=403)
        self.request('ui/', headers={'Host': 'other.invalid'}, status=403)
        self.assertEqual(self.calls, [])

    def test_https_console_requires_explicit_matching_host_and_admin_origin(self):
        web = self.gateway.web
        web.training_origin = ''
        web.platform_origin = 'https://lab.example:8773'
        web.dolphin_origin = ''
        self.assertIsNone(ui.start(web, '8775'))
        for origin in ('https://other.example:8775', 'https://lab.example:8773'):
            web.dolphin_origin = origin
            with self.assertRaises(ValueError):
                ui.start(web, '8775')
        host = f'lab.example:{self.gateway.server_port}'
        web.dolphin_origin = 'https://' + host
        self.request('ui/', status=403)
        route = 'projects/42/workflow-definition'
        self.request(route, 'POST', {'Host': host, 'Origin': web.platform_origin}, 403)
        self.request(route, 'POST', {'Host': host, 'Origin': 'http://' + host}, 403)
        self.request(route, 'POST', {'Host': host, 'Origin': web.dolphin_origin})
        web.platform_alias = 'https://public.example:8773'
        web.platform_domain = 'https://domain.example:8773'
        web.platform_https = 'https://domain.example'
        domain = f'domain.example:{self.gateway.server_port}'
        html = self.request('ui/?parent=443', headers={'Host': domain})
        self.assertIn(b'data-parent-origin="https://domain.example"', html)
        html = self.request('ui/?parent=443', headers={'Host': host})
        self.assertIn(b'data-parent="8773" data-parent-origin=""', html)
        self.request(route, 'POST', {'Host': domain, 'Origin': 'https://' + domain})
        self.request(route, 'POST', {'Host': domain, 'Origin': web.dolphin_origin}, 403)
        second = f'public.example:{self.gateway.server_port}'
        self.request(route, 'POST', {'Host': second, 'Origin': 'https://' + second})
        self.request(route, 'POST', {'Host': second, 'Origin': web.dolphin_origin}, 403)
        self.request(route, 'POST', {'Host': host, 'Origin': 'https://' + second}, 403)
        web.training_origin = web.platform_origin
        self.assertIsNone(ui.start(web, str(self.gateway.server_port)))

    def test_asset_separation_and_created_response(self):
        self.assertIn(b'dab.js', self.request('ui/projects/42/workflow-definition'))
        self.assertIsNone(self.calls[0][1].get('token'))
        result = self.request('projects/42/workflow-definition', 'POST', {'Origin': self.origin})
        self.assertIn(b'"code": 0', result)
        self.assertEqual(self.calls[-1][1]['token'], 'test-private-value')
        self.request('log/detail', status=502)
        for _, headers in self.calls:
            self.assertIsNone(headers.get('Cookie'))

    def test_native_binding_keeps_definition_read_only(self):
        self.gateway.web.etl.flows.append(dict(code=456, id='flow-123', native=True))
        markup = self.request('ui/projects/42/workflow-definition')
        self.assertIn(b'data-native="flow-123"', markup)
        self.request('projects/42/workflow-definition/456/release', 'POST', {'Origin': self.origin}, 403)
        self.assertEqual(len(self.calls), 1)

    def test_revocation_during_call(self):
        self.accounts.principal.side_effect = [('admin', True), (None, False)]
        self.request('projects/42/workflow-definition', status=403)
        self.assertEqual(len(self.calls), 1)
