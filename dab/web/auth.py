"""Local single-account authentication. Passwords and session tokens never enter experiment snapshots."""

import hashlib
import hmac
import math
import os
import re
import secrets
import sqlite3
import threading
import time
from http.cookies import CookieError, SimpleCookie
from pathlib import Path

IDLE = 30 * 60
LIFETIME = 8 * 3600
CODE_FILE = 'setup-code.txt'
MIN_PASSWORD = 8
BACKOFF = (10, 20, 40, 60)
FAILURE_LIMIT = 5


class Denied(Exception):
    def __init__(self, status, message, retry_after=0):
        self.status = status
        self.retry_after = retry_after
        super().__init__(message)


def derive(value, salt):
    return hashlib.scrypt(value.encode('utf-8'), salt=salt, n=2**17, r=8, p=1, maxmem=192 * 1024**2, dklen=32)


def credentials(username, password):
    if not isinstance(username, str) or not re.fullmatch(r'[\w.@-]{2,32}', username):
        raise Denied(400, '账号需为 2–32 位文字、数字、点、连字符、@ 或下划线。')
    if not isinstance(password, str) or not MIN_PASSWORD <= len(password) <= 128 or not password.strip():
        raise Denied(400, f'请使用 {MIN_PASSWORD}–128 个字符的密码。')
    if password.casefold() == username.casefold() or len(set(password)) < 3:
        raise Denied(400, '密码过于简单，请使用更长且不易猜测的口令。')
    salt = secrets.token_bytes(16)
    return username, salt, derive(password, salt)


class Accounts:
    def __init__(self, folder, port):
        self.path = Path(folder) / 'state.sqlite'
        self.code = self.path.with_name(CODE_FILE)
        self.name = f'__Host-dab-{port}'
        self.lock = threading.RLock()
        self.sessions = {}
        self.failures = {}
        with self.open() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS local_admin (
                id INTEGER PRIMARY KEY CHECK(id=1), username TEXT NOT NULL,
                salt BLOB NOT NULL, verifier BLOB NOT NULL)""")
            if not self.account(db) and not self.code.exists():
                with os.fdopen(
                    os.open(self.code, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='ascii'
                ) as f:
                    f.write(secrets.token_urlsafe(24))

    def open(self):
        from contextlib import closing

        return closing(sqlite3.connect(self.path, timeout=5, isolation_level=None))

    @staticmethod
    def account(db):
        return db.execute('SELECT username,salt,verifier FROM local_admin WHERE id=1').fetchone()

    def needs_setup(self):
        with self.open() as db:
            return not self.account(db)

    def reset(self, username, password):
        # Local CLI only. A new salt invalidates sessions in every running process.
        values = credentials(username, password)
        with self.lock, self.open() as db:
            db.execute('INSERT OR REPLACE INTO local_admin VALUES(1,?,?,?)', values)
            self.sessions.clear()
            self.failures.clear()
            self.discard_code()

    def discard_code(self):
        try:
            self.code.unlink(missing_ok=True)
        except OSError:
            pass  # An existing account permanently disables setup even if the file was open.

    def cookie(self, token=''):
        return f'{self.name}={token}; Path=/; Secure; HttpOnly; SameSite=Strict' + (
            '' if token else '; Max-Age=0'
        )

    def key(self, header):
        try:
            jar = SimpleCookie()
            jar.load(header or '')
            token = jar[self.name].value
        except (CookieError, KeyError):
            return None
        if re.fullmatch('[A-Za-z0-9_-]{43}', token):
            return hashlib.sha256(token.encode('ascii')).digest()
        return None

    def session(self, header, touch=False):
        return self.session_by_key(self.key(header), touch)

    def session_by_key(self, key, touch=False):
        """Check a server-held session digest without retaining the login cookie."""
        with self.lock:
            item = self.sessions.get(key)
            if not item:
                return None
            now = time.monotonic()
            with self.open() as db:
                account = self.account(db)
            if (
                not account
                or account[1] != item['salt']
                or now >= item['expires']
                or now - item['last'] >= IDLE
            ):
                self.sessions.pop(key, None)
                return None
            if touch:
                item['last'] = now
            return item['username']

    def logout(self, header):
        with self.lock:
            self.sessions.pop(self.key(header), None)

    def retry_after(self, action):
        with self.lock:
            count, last = self.failures.get(action, (0, 0))
            if count < FAILURE_LIMIT:
                return 0
            delay = BACKOFF[min(count - FAILURE_LIMIT, len(BACKOFF) - 1)]
            return max(0, math.ceil(last + delay - time.monotonic()))

    def fail(self, action):
        now = time.monotonic()
        count, last = self.failures.get(action, (0, 0))
        # Test the absolute boundary to avoid cancellation at exactly five minutes.
        count = 1 if now >= last + 300 else count + 1
        self.failures[action] = (count, now)
        message = {
            'setup': '初始化码不正确，请选择当前工作台的 setup-code.txt。',
            'login': '账号或密码不正确。',
            'password': '当前密码不正确。',
        }[action]
        delay = self.retry_after(action)
        if delay:
            raise Denied(429, message, delay)
        raise Denied(403, message)

    def authenticate(self, action, body, header):
        username = body.get('username', '')
        password = body.get('password', '')
        if not isinstance(username, str) or not isinstance(password, str) or len(password) > 128:
            raise Denied(400, '账号或密码格式不正确。')
        username = username.strip()
        with self.lock, self.open() as db:
            account = self.account(db)
            delay = self.retry_after(action)
            if delay:
                raise Denied(429, '连续验证失败，请稍后重试。', delay)
            if action == 'setup':
                if account:
                    raise Denied(409, '管理员已设置，请刷新后登录。')
                code = body.get('code')
                if (
                    not isinstance(code, str)
                    or not re.fullmatch('[A-Za-z0-9_-]{32}', code)
                    or not hmac.compare_digest(code, self.code.read_text(encoding='ascii').strip())
                ):
                    self.fail(action)
                account = credentials(username, password)
                try:
                    db.execute('INSERT INTO local_admin VALUES(1,?,?,?)', account)
                except sqlite3.IntegrityError:
                    raise Denied(409, '管理员已设置，请刷新后登录。') from None
                self.discard_code()
            elif action in ('login', 'password'):
                if not account:
                    raise Denied(409, '请在本机完成首次设置。')
                if action == 'password':
                    username = self.session(header)
                    if not username:
                        raise Denied(401, '请重新登录。')
                if (
                    not hmac.compare_digest(derive(password, account[1]), account[2])
                    or username != account[0]
                ):
                    self.fail(action)
                if action == 'password':
                    new = body.get('new_password')
                    if new == password:
                        raise Denied(400, '新密码不能与当前密码相同。')
                    updated = credentials(username, new)
                    if (
                        db.execute(
                            'UPDATE local_admin SET salt=?,verifier=? WHERE id=1 AND salt=?',
                            (updated[1], updated[2], account[1]),
                        ).rowcount
                        != 1
                    ):
                        raise Denied(401, '密码已更改，请重新登录。')
                    self.sessions.clear()
                    account = updated
            else:
                raise Denied(404, '接口不存在')
            if action == 'login':
                self.failures.pop(action, None)
            else:
                self.failures.clear()
            self.logout(header)
            if len(self.sessions) >= 12:
                self.sessions.pop(min(self.sessions, key=lambda k: self.sessions[k]['last']))
            token = secrets.token_urlsafe(32)
            now = time.monotonic()
            self.sessions[hashlib.sha256(token.encode('ascii')).digest()] = dict(
                username=account[0], salt=account[1], expires=now + LIFETIME, last=now
            )
            return self.cookie(token)
