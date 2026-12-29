"""One workspace administrator and optional training members with scoped access."""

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
SESSIONS_PER_ACCOUNT = 12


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
            db.execute("""CREATE TABLE IF NOT EXISTS training_members (
                username TEXT PRIMARY KEY, salt BLOB NOT NULL, verifier BLOB NOT NULL,
                active INTEGER NOT NULL DEFAULT 1, revision INTEGER NOT NULL DEFAULT 1)""")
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

    @staticmethod
    def member(db, username):
        return db.execute(
            'SELECT username,salt,verifier,revision FROM training_members WHERE username=? AND active=1',
            (username,),
        ).fetchone()

    def users(self):
        with self.open() as db:
            rows = db.execute('SELECT username,active FROM training_members ORDER BY username')
            return [{'username': self.account(db)[0], 'admin': True, 'active': True}] + [
                {'username': name, 'admin': False, 'active': bool(active)} for name, active in rows
            ]

    def manage(self, action, body, *, on_change=None):
        name = body.get('username')
        if not isinstance(name, str):
            raise Denied(400, '请选择账号。')
        name = name.strip()
        with self.lock, self.open() as db:
            if name == self.account(db)[0]:
                raise Denied(400, '不能在此修改管理员账号。')
            db.row_factory = sqlite3.Row
            db.execute('BEGIN IMMEDIATE')
            if action == 'create':
                values = credentials(name, body.get('password'))
                try:
                    db.execute('INSERT INTO training_members(username,salt,verifier) VALUES(?,?,?)', values)
                except sqlite3.IntegrityError:
                    raise Denied(409, '账号已存在。') from None
            elif action == 'active' and type(body.get('active')) is bool:
                if not db.execute(
                    'UPDATE training_members SET active=?,revision=revision+1 WHERE username=?',
                    (body['active'], name),
                ).rowcount:
                    raise Denied(404, '没有这个成员。')
            else:
                raise Denied(400, '未知账号操作。')
            if on_change:
                on_change(name, db)
            db.commit()
            if action == 'active':
                self.revoke(name)
            return {'ok': True}

    def revoke(self, username):
        for key, item in list(self.sessions.items()):
            if item['username'] == username:
                self.sessions.pop(key)

    def reset(self, username, password):
        # Local CLI only. A new salt invalidates sessions in every running process.
        values = credentials(username, password)
        with self.lock, self.open() as db:
            if db.execute('SELECT 1 FROM training_members WHERE username=?', (username,)).fetchone():
                raise Denied(400, '该账号已分配给训练成员。')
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

    def principal(self, header):
        """Read identity and role from the same validated session under the account lock."""
        with self.lock:
            key = self.key(header)
            name = self.session_by_key(key)
            return name, bool(name and not self.sessions[key]['member'])

    def session_by_key(self, key, touch=False):
        """Check a server-held session digest without retaining the login cookie."""
        with self.lock:
            item = self.sessions.get(key)
            if not item:
                return None
            now = time.monotonic()
            with self.open() as db:
                account = self.member(db, item['username']) if item['member'] else self.account(db)
            if (
                not account
                or account[1] != item['salt']
                or (item['member'] and account[3] != item['revision'])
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

    def verify_admin(self, header, password):
        with self.lock, self.open() as db:
            username, admin = self.principal(header)
            if not admin or not isinstance(password, str) or len(password) > 128:
                raise Denied(403, '需要管理员身份验证')
            delay = self.retry_after('password')
            if delay:
                raise Denied(429, '连续验证失败，请稍后重试。', delay)
            account = self.account(db)
            if (
                not account
                or username != account[0]
                or not hmac.compare_digest(derive(password, account[1]), account[2])
            ):
                self.fail('password')
            self.failures.pop('password', None)

    def authenticate(self, action, body, header):
        username = body.get('username', '')
        password = body.get('password', '')
        if not isinstance(username, str) or not isinstance(password, str) or len(password) > 128:
            raise Denied(400, '账号或密码格式不正确。')
        username = username.strip()
        with self.lock, self.open() as db:
            account = self.account(db)
            member = False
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
                if username != account[0]:
                    candidate = self.member(db, username)
                    if candidate:
                        member = True
                        account = candidate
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
                    target = 'training_members' if member else 'local_admin'
                    if (
                        db.execute(
                            f'UPDATE {target} SET salt=?,verifier=? WHERE username=? AND salt=?',
                            (updated[1], updated[2], username, account[1]),
                        ).rowcount
                        != 1
                    ):
                        raise Denied(401, '密码已更改，请重新登录。')
                    self.revoke(username)
                    account = (*updated, account[3]) if member else updated
            else:
                raise Denied(404, '接口不存在')
            if action in ('login', 'password'):
                self.failures.pop(action, None)
            else:
                self.failures.clear()
            self.logout(header)
            owned = [key for key, item in self.sessions.items() if item['username'] == account[0]]
            if len(owned) >= SESSIONS_PER_ACCOUNT:
                self.sessions.pop(min(owned, key=lambda k: self.sessions[k]['last']))
            token = secrets.token_urlsafe(32)
            now = time.monotonic()
            self.sessions[hashlib.sha256(token.encode('ascii')).digest()] = dict(
                member=member,
                revision=account[3] if member else None,
                username=account[0],
                salt=account[1],
                expires=now + LIFETIME,
                last=now,
            )
            return self.cookie(token)
