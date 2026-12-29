"""Private SSH broker for operator-approved targets. No TCP listener, workspace mounts or Docker socket."""

import asyncio
import base64
import json
import os
import secrets
import shlex
import time
from collections import deque
from pathlib import Path

import asyncssh

if __package__:
    from . import targets
else:
    import targets

SOCKET = Path('/run/dab-ops/control.sock')
LIMIT = 3_000_000
SESSIONS = {}
CONNECTING = set()
FILES = {'list', 'read', 'write', 'mkdir', 'rename', 'delete', 'extract'}
COMMANDS = {
    k: 'python3 -I -B -S -c ' + shlex.quote(Path(__file__).with_name(k + '.py').read_text())
    for k in ('files', 'probe')
}
HOST = os.getenv('OPS_HOST', '')
USER = os.getenv('OPS_USER', '')
SFTP_ONLY = os.getenv('OPS_SFTP_ONLY', '0') == '1'
SFTP_LOCK = asyncio.Lock()
ROOT = os.getenv('OPS_ROOT', '')
PORT = int(os.getenv('OPS_PORT', '22'))
PYTHON = os.getenv('OPS_PYTHON', 'python3')
SCOPE = os.getenv('OPS_SCOPE', 'host')


def defaults():
    return dict(
        id='default',
        host=HOST,
        user=USER,
        port=PORT,
        root=ROOT,
        scope=SCOPE,
        python=PYTHON,
        sftp_only=SFTP_ONLY,
    )


def audit(actor, action, ok, target=None):
    target = target or defaults()
    if action not in ('exchange', 'sample', 'keepalive'):
        print(
            json.dumps(
                dict(
                    at=int(time.time()),
                    actor=actor,
                    action=action,
                    target=target['id'],
                    host=target['host'],
                    port=target['port'],
                    user=target['user'],
                    scope=target['scope'],
                    success=ok,
                )
            ),
            flush=True,
        )


def dimensions(data):
    cols, rows = data.get('cols'), data.get('rows')
    if type(cols) is not int or type(rows) is not int or not (2 <= cols <= 600 and 1 <= rows <= 240):
        raise ValueError('终端尺寸无效')
    return cols, rows


class Terminal:
    def __init__(self, process):
        self.process = process
        self.n = 0
        self.output = asyncio.Queue(maxsize=24)
        self.reader = asyncio.create_task(self.pump())

    async def pump(self):
        try:
            while data := await self.process.stdout.read(16384):
                await self.output.put(data)
        except (asyncssh.Error, OSError):
            pass

    def close(self):
        self.reader.cancel()
        self.process.close()

    def exchange(self, data):
        if type(data.get('n')) is not int or data['n'] != self.n:
            raise ValueError('终端请求顺序不一致，请重新连接')
        self.n += 1
        if 'cols' in data:
            self.process.change_terminal_size(*dimensions(data))
        if raw := data.get('input'):
            value = base64.b64decode(raw, validate=True)
            if len(value) > 16384:
                raise ValueError('单次终端输入过长')
            self.process.stdin.write(value)
        chunks = []
        while len(chunks) < 4 and not self.output.empty():
            chunks.append(self.output.get_nowait())
        return dict(
            output=base64.b64encode(b''.join(chunks)).decode(),
            ended=self.reader.done() and self.output.empty(),
        )


class Session:
    def __init__(self, connection, owner, actor, target=None):
        self.target = target or defaults()
        self.events = deque(maxlen=100)
        self.log('connect', True)
        self.conn = connection
        self.owner = owner
        self.actor = actor
        self.terminals = {}
        self.started = self.contact = self.active = time.monotonic()
        self.opening = 0
        self.busy = set()

    def log(self, action, ok):
        if action not in ('exchange', 'events', 'sample', 'keepalive'):
            self.events.append(dict(target=self.target['id'], at=int(time.time()), action=action, success=ok))

    def expired(self):
        if targets.ENABLED:
            try:
                if targets.inventory().get(self.target['id']) != self.target:
                    return True
            except ValueError:
                return True
        now = time.monotonic()
        return (
            now - self.contact > 60
            or now - self.active > 600
            or now - self.started > 3600
            or self.conn.is_closed()
        )

    def close(self):
        for term in self.terminals.values():
            term.close()
        self.conn.close()

    async def call(self, action, data):
        self.contact = time.monotonic()
        if action not in ('sample', 'exchange', 'keepalive') or (action == 'exchange' and data.get('input')):
            self.active = self.contact
        if action == 'keepalive':
            return {}
        if action == 'events':
            return dict(items=list(reversed(self.events)))
        if self.target['sftp_only']:
            if action not in FILES:
                raise ValueError('目标仅开放 SFTP 文件管理')
        if action == 'open':
            if len(self.terminals) + self.opening >= 4:
                raise ValueError('每次连接最多打开四个终端')
            self.opening += 1
            try:
                proc = await self.conn.create_process(
                    term_type='xterm-256color',
                    term_size=dimensions(data),
                    encoding=None,
                    stderr=asyncssh.STDOUT,
                )
                key = secrets.token_hex(16)
                self.terminals[key] = Terminal(proc)
                return dict(terminal=key)
            finally:
                self.opening -= 1
        if action in ('exchange', 'close'):
            key = data['terminal']
            term = self.terminals.get(key)
            if not term:
                raise ValueError('终端已关闭')
            result = term.exchange(data) if action == 'exchange' else dict(ended=True)
            if action == 'exchange' and data.get('input'):
                await term.process.stdin.drain()
            if result['ended']:
                self.terminals.pop(key).close()
            return result
        group = 'files' if action in FILES else 'probe'
        slot = 'files' if group == 'files' else action
        if slot in self.busy:
            raise ValueError('上一项操作仍在进行，请稍后再试')
        self.busy.add(slot)
        try:
            if self.target['sftp_only']:
                if __package__:
                    from .sftp_files import operate
                else:
                    from sftp_files import operate

                async with SFTP_LOCK, self.conn.start_sftp_client() as client:
                    return await operate(client, self.target['root'], action, data)
            payload = json.dumps(
                dict(root=self.target['root'], action=action, data=data, python=self.target['python'])
            )
            response = await self.conn.run(COMMANDS[group], input=payload, timeout=20, encoding='utf-8')
            if response.exit_status != 0:
                raise ValueError('目标主机无法运行检查程序，请检查 Python 3 和 SSH 权限')
            try:
                return json.loads(response.stdout)
            except ValueError:
                raise ValueError('目标响应异常，请检查 Python 环境和非交互登录输出') from None
        finally:
            self.busy.remove(slot)


def remove(key, reason):
    session = SESSIONS.pop(key)
    session.close()
    audit(session.actor, reason, True, session.target)


async def dispatch(owner, actor, action, data):
    if action in ('revoke', 'revoke_account'):
        for key, item in list(SESSIONS.items()):
            if item.owner == owner or (action == 'revoke_account' and item.actor == actor):
                remove(key, 'revoked')
        return {}
    if action == 'targets':
        return dict(targets=targets.listing() if targets.ENABLED else [])
    if action == 'connect':
        if targets.ENABLED:
            target = targets.choose(data)
        else:
            if data:
                raise ValueError('目标选择无效')
            target = defaults()
        for key, item in list(SESSIONS.items()):
            if targets.ENABLED and item.owner == owner:
                remove(key, 'switched')
        if len(SESSIONS) + len(CONNECTING) >= 6 or owner in CONNECTING:
            raise ValueError('已达到连接上限或正在连接，请稍后再试')
        CONNECTING.add(owner)
        try:
            keys, hosts = (
                await asyncio.to_thread(targets.keys, target)
                if targets.ENABLED
                else (['/keys/id'], '/keys/known_hosts')
            )
            conn = await asyncssh.connect(
                target['host'],
                port=target['port'],
                username=target['user'],
                config=None,
                known_hosts=hosts,
                client_keys=keys,
                agent_path=None,
                preferred_auth='publickey',
                connect_timeout=10,
                keepalive_interval=10,
                keepalive_count_max=3,
            )
        finally:
            CONNECTING.discard(owner)
        key = secrets.token_hex(24)
        session = Session(conn, owner, actor, target)
        if session.expired():
            session.close()
            raise ValueError('目标已撤销或更新，请重新核对')
        SESSIONS[key] = session
        return dict(session=key, **{k: v for k, v in target.items() if k != 'host_key'})
    key = data.pop('session', '')
    current = SESSIONS.get(key)
    if current and current.owner == owner and current.expired():
        remove(key, 'expired')
        current = None
    if not current or current.owner != owner:
        return dict(error='运维连接已结束，请重新验证', expired=True)
    if action == 'disconnect':
        remove(key, 'closed')
        return {}
    if action not in FILES | {'events', 'keepalive', 'diagnose', 'sample', 'open', 'close', 'exchange'}:
        raise ValueError('不支持此操作')
    try:
        result = await current.call(action, data)
    except Exception:
        current.log(action, False)
        raise
    if SESSIONS.get(key) is not current or current.expired():
        return dict(error='运维连接已结束，请重新验证', expired=True)
    current.log(action, 'error' not in result)
    return result


async def client(reader, writer):
    async with LIMITER:
        actor = action = ''
        target = None
        try:
            raw = await asyncio.wait_for(reader.readline(), 5)
            if not raw:
                return
            req = json.loads(raw)
            actor, action = req['actor'], req['action']
            existing = SESSIONS.get(req['data'].get('session'))
            if existing and existing.owner == req['owner']:
                target = existing.target
            if action == 'connect' and targets.ENABLED:
                target = targets.choose(req['data'])
            result = await asyncio.wait_for(dispatch(**req), 22)
        except asyncssh.HostKeyNotVerifiable:
            result = dict(error='SSH 主机指纹不匹配或未登记，已停止连接，请核实 known_hosts')
        except asyncssh.PermissionDenied:
            result = dict(error='SSH 公钥认证失败，请检查运维账号与密钥')
        except (TimeoutError, asyncssh.Error, OSError):
            result = dict(error='SSH 连接中断或超时，操作结果未知，请核对目标状态')
        except ValueError as exc:
            result = dict(
                error=str(exc)[:120]
                if str(exc).startswith(('终端', '每次', '已达', '目标', '上一', '单次'))
                else '配置或请求参数无效'
            )
        except Exception:
            result = dict(error='运维操作失败，请核对配置和连接状态')
        finally:
            if not action:
                writer.close()
        audit(actor, action, 'error' not in result, target)
        try:
            encoded = json.dumps(result).encode()
            if len(encoded) >= LIMIT:
                encoded = json.dumps(dict(error='响应过大，请缩小操作范围')).encode()
            writer.write(encoded + b'\n')
            await writer.drain()
        finally:
            writer.close()


LIMITER = asyncio.Semaphore(16)


async def main():
    if targets.ENABLED:
        targets.inventory()
    elif not targets.valid(HOST, USER, PORT, ROOT, SCOPE, PYTHON):
        raise SystemExit('请核对 OPS_HOST、OPS_USER、OPS_PORT、OPS_ROOT 和 OPS_SCOPE')
    os.umask(0o077)
    server = await asyncio.start_unix_server(client, path=str(SOCKET), limit=LIMIT)
    async with server:
        while True:
            await asyncio.sleep(3)
            for key, item in list(SESSIONS.items()):
                if item.expired():
                    remove(key, 'expired')


if __name__ == '__main__':
    asyncio.run(main())
