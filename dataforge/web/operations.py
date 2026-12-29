"""Browser-only bridge to the optional, isolated Linux operations service."""

import hashlib
import hmac
import json
import secrets
import socket
from pathlib import Path

from dataforge import env as runtime_env

from . import auth

LIMIT = 3_000_000
ASSETS = {
    '/ops/terminal.html': ('terminal.html', 'text/html'),
    '/ops/xterm.js': ('node_modules/@xterm/xterm/lib/xterm.js', 'text/javascript'),
    '/ops/fit.js': ('node_modules/@xterm/addon-fit/lib/addon-fit.js', 'text/javascript'),
    '/ops/xterm.css': ('node_modules/@xterm/xterm/css/xterm.css', 'text/css'),
}
ACTIONS = {
    'connect',
    'targets',
    'events',
    'disconnect',
    'sample',
    'keepalive',
    'diagnose',
    'list',
    'mkdir',
    'read',
    'write',
    'delete',
    'rename',
    'extract',
    'open',
    'exchange',
    'close',
}


def asset(path):
    name, mime = ASSETS[path]
    return (Path(__file__).resolve().parents[2] / 'ops-ui' / name).read_bytes(), mime + '; charset=utf-8'


class Bridge:
    def __init__(self):
        self.path = runtime_env.get('DATAFORGE_OPS_SOCKET', '')
        self.secret = secrets.token_bytes(32)

    def request(self, key, username, action, data):
        # Use a process-specific scope. Never share the browser cookie or its digest.
        owner = hmac.digest(self.secret, key, hashlib.sha256).hex()
        message = json.dumps(dict(owner=owner, actor=username, action=action, data=data)).encode() + b'\n'
        if len(message) > LIMIT:
            raise ValueError('运维请求过大')
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(2 if action in ('revoke', 'revoke_account') else 25)
                sock.connect(self.path)
                sock.sendall(message)
                with sock.makefile('rb') as stream:
                    result = json.loads(stream.readline(LIMIT))
        except (OSError, ValueError, AttributeError):
            raise auth.Denied(503, '运维服务不可用，请检查部署。操作结果未知，请核对后再试。') from None
        if 'error' in result:
            raise auth.Denied(409 if result.get('expired') else 400, result['error'])
        return result

    def revoke(self, key, account=''):
        if self.path and key:
            try:
                self.request(key, account, 'revoke_account' if account else 'revoke', {})
            except auth.Denied:
                pass  # Every request rechecks the login. The isolated service also expires leases.

    def dispatch(self, accounts, header, body):
        data = dict(body)
        action = data.pop('action', None)
        user, admin = accounts.principal(header)
        if not self.path or not admin or not isinstance(action, str) or action not in ACTIONS:
            raise auth.Denied(403, '仅工作台管理员可使用已开启的运维服务')
        if action == 'connect':
            if set(data) not in ({'password'}, {'password', 'target', 'revision'}):
                raise ValueError('请重新核验管理员密码')
            accounts.verify_admin(header, data.pop('password'))
        key = accounts.key(header)
        result = self.request(key, user, action, data)
        if accounts.principal(header) != (user, True):
            self.revoke(key)
            raise auth.Denied(403, '会话失效')
        return result
