"""Use a disposable local workspace. No production account, endpoints or credentials."""

import http.client
import json
import secrets
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from dataforge import storage
from dataforge.models import providers
from dataforge.web import auth
from dataforge.web import server as app


class LocalClient(http.client.HTTPConnection):
    """Send these tiny fixture requests together. A server may decline a POST as
    soon as it sees the headers, before a separate body write reaches Windows."""

    def request(self, *args, **kwargs):
        with patch.object(self, 'send') as buffered:
            super().request(*args, **kwargs)
        self.send(b''.join(call.args[0] for call in buffered.call_args_list))


class LoginTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(storage, 'DATA', Path(root)))
        storage.seed()
        server = self.enterContext(app.Server(('127.0.0.1', 0), app.Handler))
        self.server = server
        self.accounts = server.accounts
        self.port = server.server_port
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.login = {'username': 'test-user', 'password': secrets.token_urlsafe(22)}
        self.code = self.accounts.code.read_text(encoding='ascii')

    def request(self, path, body=None, cookie='', headers=None, status=200):
        connection = LocalClient('127.0.0.1', self.port, timeout=12)
        try:
            fields = {
                'Cookie': cookie,
                'Content-Type': 'application/json',
                'X-DAB-Client': 'web',
                **(headers or {}),
            }
            connection.request(
                'GET' if body is None else 'POST',
                path,
                body=None if body is None else json.dumps(body),
                headers=fields,
            )
            response = connection.getresponse()
            content = response.read()
            self.assertEqual(response.status, status, path)
            if status == 429:
                self.assertEqual(int(response.getheader('Retry-After')), json.loads(content)['retry_after'])
            self.assertEqual(response.getheader('Cache-Control'), 'no-store')
            self.assertNotIn(self.code.encode(), content)
            self.assertNotIn(self.login['password'].encode(), content)
            return content, response.getheader('Set-Cookie', '')
        finally:
            connection.close()

    def create(self):
        _, cookie = self.request('/api/auth/setup', {**self.login, 'code': self.code})
        for value in ['HttpOnly', 'Secure', 'SameSite=Strict', 'Path=/']:
            self.assertIn(value, cookie)
        self.assertFalse(self.accounts.code.exists())
        return cookie.split(';')[0]

    def test_etl_requires_full_workspace_and_same_origin_browser(self):
        cookie = self.create()
        origin = {'Origin': f'http://127.0.0.1:{self.port}'}
        self.request('/api/etl', status=401)
        search = '/api/etl?day=2024-02-29&group=active'
        self.request(search, status=401)
        self.request('/api/etl', {'action': 'check'}, cookie, status=403)
        self.request('/api/etl', {'action': 'check'}, cookie, {'Origin': 'https://other.invalid'}, status=403)
        with patch.object(self.accounts, 'principal', return_value=('member', False)):
            self.request('/api/etl', cookie=cookie, status=403)
            self.request('/api/etl?workflow=orders&version=2', cookie=cookie, status=403)
            self.request(search, cookie=cookie, status=403)
            self.request('/api/etl', {'action': 'check'}, cookie, origin, status=403)
        with patch.object(self.server, 'training_origin', 'https://training.example'):
            fields = {'Host': 'training.example', 'Origin': 'https://training.example'}
            self.request('/api/etl', cookie=cookie, headers=fields, status=403)
            self.request(search, cookie=cookie, headers=fields, status=403)
            self.request('/api/etl', {'action': 'check'}, cookie, fields, status=403)
        with patch.object(self.server, 'etl', app.etl.Integration(None, None, None)):
            status = json.loads(self.request('/api/etl', cookie=cookie)[0])
            self.assertFalse(status['enabled'])
            self.request('/api/etl', {'action': 'check'}, cookie, origin, status=400)
            self.request('/api/etl', {'action': 'x' * 5000}, cookie, origin, status=413)

    def test_etl_binding_query(self):
        cookie = self.create()
        with patch.object(self.server.etl, 'status', return_value={}) as status:
            for query in (
                'workflow=orders',
                'version=2',
                'workflow=&version=2',
                'workflow=orders&version=',
                'workflow=orders&version=0',
                'workflow=orders&version=-1',
                'workflow=orders&version=1.5',
                'workflow=orders&workflow=orders&version=2',
                'workflow=orders&version=2&version=2',
                'offset=',
                'offset=-1',
                'offset=20&offset=0',
                'day=',
                'day=2026-02-29',
                'day=20260203',
                'day=2026-02-03&day=2026-02-04',
                'group=',
                'group=other',
                'group=ready&group=active',
            ):
                self.request('/api/etl?' + query, cookie=cookie, status=400)
            status.assert_not_called()
            self.request('/api/etl?workflow=orders&version=2&offset=20', cookie=cookie)
            status.assert_called_once_with(20, 'orders', 2)
            status.reset_mock()
            self.request(
                '/api/etl?workflow=orders&version=2&offset=20&day=2026-02-03&group=ready', cookie=cookie
            )
            status.assert_called_once_with(20, 'orders', 2, day='2026-02-03', group='ready')

    def test_assets_are_limited_to_public_endpoints(self):
        for path, marker in [
            ("/app.js", b"function newExperiment("),
            ("/dsh-chat.js", b"DeepSeek Harness Web"),
            ("/dsh-LICENSES.txt", b"Copyright (c) 2026 DeepSeek"),
            ("/reports.js", b"function benchmarkChart("),
            ("/style.css", b".brand-wordmark"),
            ("/login.js", b"/api/auth/"),
            ("/retry.js", b"waitToRetry"),
        ]:
            with self.subTest(path=path):
                self.assertIn(marker, self.request(path)[0])
        for path in ["/bundles.json", "/js/main.js", "/../dataforge/storage.py", "/index.html"]:
            self.request(path, status=401)

    def test_training_gateway_and_workspace_separation(self):
        self.request('/api/training', status=401)
        self.request('/api/training', {}, status=401)
        cookie = self.create()
        self.request('/api/training', {}, cookie, status=503)
        self.server.training = app.queue.Queue(storage.DATA / 'training')
        self.server.training.heartbeat('test', {'gpu': None})
        self.server.training_origin = 'https://train.example.org'
        fields = {'Host': 'train.example.org', 'Origin': self.server.training_origin}
        self.request('/healthz')
        self.request('/api/training', cookie=cookie, status=403)
        self.request('/api/training', {}, cookie, {'Host': fields['Host']}, 403)
        self.request('/api/training', {}, cookie, dict(fields, Origin='https://other.example.org'), 403)
        self.request('/api/state', cookie=cookie, headers=fields, status=403)
        self.request('/api/models', {}, cookie, fields, 403)
        self.request(app.transport.MCP, {}, cookie, fields, 403)
        self.assertIn(b'app.js', self.request('/', cookie=cookie, headers=fields)[0])
        workspace = json.loads(self.request('/api/workspace', cookie=cookie, headers=fields)[0])
        self.assertFalse(workspace['can_evaluate'])
        self.assertEqual(workspace['models'], [])
        self.request('/api/users', cookie=cookie, headers=fields, status=403)
        body = dict(algorithm='cnn', device='cpu', name='test', epochs=1, lr=0.001, source='sample')
        ident = json.loads(self.request('/api/training', body, cookie, fields, 202)[0])['id']
        path = f'/api/training/{ident}/model'
        self.request(path, headers=fields, status=401)
        self.request(path, cookie=cookie, headers=fields, status=400)
        self.request('/api/training/cancel', {'id': ident}, cookie, fields)
        self.request('/api/training/delete', {'id': ident}, cookie, fields)

    def test_platform_origin_and_shared_shell(self):
        cookie = self.create()
        self.request('/training', cookie=cookie, status=302)
        self.server.platform_origin = 'https://lab.example.org'
        self.server.platform_alias = 'https://public.example.org'
        self.server.platform_domain = 'https://domain.example.org'
        self.server.platform_https = 'https://domain.example.org'
        domain = {'Host': 'domain.example.org', 'Origin': self.server.platform_domain}
        self.request('/api/auth/touch', {}, cookie, domain)
        self.request('/api/auth/touch', {}, cookie, dict(domain, Origin=self.server.platform_alias), 403)
        fields = {'Host': 'lab.example.org', 'Origin': self.server.platform_origin}
        alternate = {'Host': 'public.example.org', 'Origin': self.server.platform_alias}
        self.request('/api/auth/touch', {}, cookie, alternate)
        self.request('/api/auth/touch', {}, cookie, dict(alternate, Origin=fields['Origin']), 403)
        self.request('/api/auth/touch', {}, cookie, dict(fields, Origin=alternate['Origin']), 403)
        self.request('/api/workspace', cookie=cookie, status=403)
        workspace = json.loads(self.request('/api/workspace', cookie=cookie, headers=fields)[0])
        self.assertTrue(workspace['can_evaluate'])
        self.assertTrue(workspace['admin'])
        self.request('/api/auth/touch', {}, cookie, fields)
        self.request('/api/auth/touch', {}, cookie, dict(fields, Origin='https://elsewhere.example.org'), 403)
        self.request(app.transport.MCP, {}, cookie, fields, 403)
        self.request(app.bridge.ROUTE, {}, cookie, fields, 403)
        self.request('/api/v1/tools', cookie=cookie, headers=fields, status=403)

    @patch.object(auth, 'SESSIONS_PER_ACCOUNT', 1)
    def test_session_limit_is_per_account(self):
        admin = self.create()
        self.server.training = app.queue.Queue(storage.DATA / 'training')
        member = dict(username='trainer', password=secrets.token_urlsafe(18))
        self.request('/api/users/create', member, admin)
        first = self.request('/api/auth/login', member)[1].split(';')[0]
        second = self.request('/api/auth/login', member)[1].split(';')[0]
        self.request('/api/workspace', cookie=first, status=401)
        self.request('/api/workspace', cookie=second)
        self.request('/api/users', cookie=admin)

    def test_member_cannot_read_admin_data_or_use_connections(self):
        cookie = self.create()
        self.server.training = app.queue.Queue(storage.DATA / 'training')
        self.server.training.heartbeat('test', {'gpu': None})
        member = dict(username='member', password=secrets.token_urlsafe(18))
        self.request('/api/users/create', member, cookie)
        self.request('/api/users/create', member, cookie, status=409)
        self.assertNotIn(member['password'].encode(), self.request('/api/users', cookie=cookie)[0])
        token = self.request('/api/auth/login', member)[1].split(';')[0]
        for path in ['users', 'agents', 'scenarios', 'datasets/demo-retail', 'state']:
            self.request('/api/' + path, cookie=token, status=403)
        for path in ['models', 'batches', 'agents/decide', 'users/create', 'training/schedule']:
            self.request('/api/' + path, {}, token, status=403)
        w = json.loads(self.request('/api/workspace', cookie=token)[0])
        self.assertFalse(w['admin'] or w['can_evaluate'] or w['experiments'] or w['models'])
        job = dict(algorithm='cnn', device='cpu', name='test', epochs=1, lr=0.001, source='sample')
        admin_id = json.loads(self.request('/api/training', job, cookie, status=202)[0])['id']
        own_id = json.loads(self.request('/api/training', job, token, status=202)[0])['id']
        self.assertNotIn(admin_id.encode(), self.request('/api/training', cookie=token)[0])
        self.request('/api/training/cancel', {'id': admin_id}, token, status=400)
        self.request('/api/training/cancel', {'id': own_id}, token)
        self.assertIn(own_id.encode(), self.request('/api/training', cookie=cookie)[0])
        updated = secrets.token_urlsafe(18)
        rotated = self.request(
            '/api/auth/password', dict(password=member['password'], new_password=updated), token
        )[1].split(';')[0]
        self.request('/api/training', cookie=token, status=401)
        self.request('/api/training', cookie=rotated)
        self.request('/api/state', cookie=rotated, status=403)
        self.request('/api/users/active', dict(username='member', active=False), cookie)
        self.request('/api/training', cookie=rotated, status=401)
        self.request('/api/auth/login', dict(member, password=updated), status=403)
        self.request('/api/users/active', dict(username='member', active=True), cookie)
        self.request('/api/auth/login', dict(member, password=updated))
        self.request('/api/training', cookie=rotated, status=401)

    def test_unauthenticated_read_and_write_gates(self):
        self.assertIn(b'login.js', self.request('/')[0])
        self.assertIn(b'PNG', self.request('/logo.png')[0])
        for path in [
            'state',
            'datasets/demo-retail',
            'invoices/bill-01-p1',
            'experiments/x',
            'experiments/x/export',
            'experiments/x/csv',
            'experiments/x/compare',
        ]:
            self.request('/api/' + path, status=401)
        for path in [
            'models',
            'models/test',
            'models/list',
            'reports',
            'datasets/check',
            'batches',
            'auth/password',
            'auth/touch',
        ]:
            self.request('/api/' + path, {}, status=401)

    def test_named_connection(self):
        cookie = self.create()
        body = dict(provider='deepseek', model='deepseek-flash', api_key='local-test-token')
        data, _ = self.request('/api/models', body, cookie)
        self.assertNotIn(b'local-test-token', data)
        m = json.loads(data)
        self.assertTrue(m['has_key'])
        self.assertEqual(m['base_url'], 'https://api.deepseek.com')
        self.request('/api/models', dict(id=m['id'], provider='siliconflow', model='x'), cookie, status=400)
        self.request(
            '/api/models/list', dict(id=m['id'], base_url='https://invalid.example'), cookie, status=400
        )
        with patch.object(providers, 'model_ids', return_value=['example']) as fetch:
            data, _ = self.request('/api/models/list', dict(id=m['id'], provider='deepseek'), cookie)
            self.assertEqual(json.loads(data)['models'], ['example'])
            self.assertEqual(fetch.call_args.args[-1], 'local-test-token')
        self.assertEqual(storage.get('models', 'default')['model'], 'Qwen4-35B-A3B')

    def test_password_length_boundary(self):
        self.assertEqual(json.loads(self.request('/api/auth/status')[0])['min_password'], 8)
        self.login['password'] = 'Test-123'
        short = self.login['password'][:-1]
        self.request('/api/auth/setup', {**self.login, 'password': short, 'code': self.code}, status=400)
        cookie = self.create()
        self.request('/api/auth/password', {**self.login, 'new_password': short}, cookie, status=400)
        self.request('/api/auth/password', {**self.login, 'new_password': 'Test-456'}, cookie)
        self.request('/api/auth/login', {**self.login, 'password': 'Test-456'})
        with self.assertRaises(auth.Denied):
            self.accounts.reset('test-user', short)
        self.accounts.reset('test-user', self.login['password'])
        self.request('/api/auth/login', self.login)

    def test_first_use_is_one_time_and_origin_checked(self):
        initial = {**self.login, 'code': self.code}
        for headers in [
            {'Origin': 'https://other.example'},
            {'Sec-Fetch-Site': 'cross-site'},
            {'X-DAB-Client': ''},
            {'Content-Type': 'text/plain'},
        ]:
            self.request('/api/auth/setup', initial, headers=headers, status=403)
        self.request('/api/auth/setup', self.login, status=403)
        self.request('/api/auth/setup', {**initial, 'password': 'short'}, status=400)
        session = self.create()
        self.assertIn(b'app.js', self.request('/', cookie=session)[0])
        self.assertNotIn(b'"secret"', self.request('/api/state', cookie=session)[0])
        self.request('/api/auth/setup', initial, status=409)
        self.assertNotIn(self.login['password'].encode(), self.accounts.path.read_bytes())
        self.assertNotIn(session.split('=')[1].encode(), self.accounts.path.read_bytes())
        self.assertFalse(auth.Accounts(storage.DATA, self.port).needs_setup())

    def test_session_rotation_password_change_and_logout(self):
        first = self.create()
        _, other = self.request('/api/auth/login', self.login)
        old = other.split(';')[0]
        self.assertNotEqual(first, old)
        new = secrets.token_urlsafe(24)
        _, rotated = self.request('/api/auth/password', {**self.login, 'new_password': new}, first)
        current = rotated.split(';')[0]
        for expired in [old, first]:
            self.request('/api/state', cookie=expired, status=401)
        self.request('/api/auth/login', self.login, status=403)
        self.request('/api/auth/touch', {}, current)
        _, expired_cookie = self.request('/api/auth/logout', {}, current)
        self.assertIn('Max-Age=0', expired_cookie)
        self.request('/api/state', cookie=current, status=401)
        self.request('/api/auth/login', {**self.login, 'password': new})

    def test_expiry_and_reset(self):
        cookie = self.create()
        start = time.monotonic()
        with patch.object(auth.time, 'monotonic', return_value=start + auth.IDLE - 15):
            self.request('/api/auth/status', cookie=cookie)
        with patch.object(auth.time, 'monotonic', return_value=start + auth.IDLE + 1):
            self.request('/api/state', cookie=cookie, status=401)
        _, other = self.request('/api/auth/login', self.login)
        cookie = other.split(';')[0]
        with patch.object(auth.time, 'monotonic', return_value=start + auth.LIFETIME + 5):
            self.request('/api/auth/touch', {}, cookie, status=401)
        _, other = self.request('/api/auth/login', self.login)
        auth.Accounts(storage.DATA, self.port).reset('updated', secrets.token_urlsafe(22))
        self.request('/api/state', cookie=other.split(';')[0], status=401)

    def test_throttle(self):
        with patch.object(auth, 'time') as clock:
            clock.monotonic.return_value = 1000
            for _ in range(4):
                self.request('/api/auth/setup', self.login, status=403)
            for wait in (10, 20, 40, 60, 60):
                body, _ = self.request('/api/auth/setup', self.login, status=429)
                self.assertEqual(json.loads(body)['retry_after'], wait)
                clock.monotonic.return_value += wait - 0.5
                self.assertEqual(json.loads(self.request('/api/auth/status')[0])['retry_after'], 1)
                self.request('/api/auth/setup', {**self.login, 'code': self.code}, status=429)
                clock.monotonic.return_value += 0.5
            self.create()
            self.assertEqual(self.accounts.retry_after('setup'), 0)

    def test_exact_five_minute_boundary_on_short_uptime(self):
        # This clock value makes (last + 300) - last round down to 299.99999999999994.
        last = 500.00000000000006
        with patch.object(auth, 'time') as clock:
            self.accounts.failures['login'] = (5, last)
            clock.monotonic.return_value = last + 300
            with self.assertRaises(auth.Denied) as denied:
                self.accounts.fail('login')
        self.assertEqual(denied.exception.status, 403)
        self.assertEqual(self.accounts.failures['login'][0], 1)

    def test_login_cooldown_reset_and_scope(self):
        cookie = self.create()
        with patch.object(auth, 'time') as clock:
            clock.monotonic.return_value = time.monotonic()
            with patch.object(auth, 'derive', return_value=b'incorrect'):
                for i in range(5):
                    self.request('/api/auth/login', self.login, status=403 if i < 4 else 429)
            self.assertEqual(json.loads(self.request('/api/auth/status')[0])['retry_after'], 10)
            self.assertEqual(json.loads(self.request('/api/auth/status', cookie=cookie)[0])['retry_after'], 0)
            clock.monotonic.return_value += 10
            self.request('/api/auth/login', self.login)
            self.assertNotIn('login', self.accounts.failures)
            with patch.object(auth, 'derive', return_value=b'incorrect'):
                for i in range(5):
                    self.request('/api/auth/password', self.login, cookie, status=403 if i < 4 else 429)
                clock.monotonic.return_value += 300
                self.request('/api/auth/password', self.login, cookie, status=403)
