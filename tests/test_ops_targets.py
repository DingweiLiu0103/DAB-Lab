"""Two temporary loopback SSH servers. No host commands or user credentials."""

import asyncio
import importlib.util
import json
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec('asyncssh'), 'operations container dependency')
class Targets(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import asyncssh

        from ops import service, targets

        self.ops = service
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.unlock = self.base / 'unlock'
        self.unlock.mkdir()
        self.enterContext(patch.object(targets, 'DIRECTORY', self.base))
        self.enterContext(patch.object(targets, 'UNLOCK', self.unlock))
        self.enterContext(patch.object(targets, 'ENABLED', True))
        self.enterContext(patch.dict(service.SESSIONS, {}, clear=True))
        self.hosts = []
        self.mocks = {}
        self.keys = {}
        for name in ('east', 'west'):
            host = asyncssh.generate_private_key('ssh-ed25519')
            self.rotate(name)
            self.mocks[name] = []
            server = await asyncssh.listen(
                '127.0.0.1',
                0,
                server_factory=self.factory(name),
                server_host_keys=[host],
                process_factory=self.process(name),
                encoding=None,
            )
            self.addAsyncCleanup(self.stop, server)
            self.hosts.append(
                dict(
                    id=name,
                    group='lab',
                    label='Orders ' + name,
                    host='127.0.0.1',
                    port=server.get_port(),
                    user='runner',
                    scope='sandbox',
                    root='/data/' + name,
                    python='python3',
                    sftp_only=False,
                    host_key=host.export_public_key().decode().strip(),
                )
            )
        self.save()
        self.addAsyncCleanup(self.close)

    def rotate(self, name):
        import asyncssh

        key = asyncssh.generate_private_key('ssh-ed25519')
        self.keys[name] = key
        password = secrets.token_hex(32)
        (self.unlock / name).write_text(password)
        (self.base / (name + '.key')).write_bytes(key.export_private_key('pkcs8-pem', passphrase=password))

    def factory(self, name):
        import asyncssh

        outer = self

        class Host(asyncssh.SSHServer):
            def begin_auth(self, username):
                return True

            def public_key_auth_supported(self):
                return True

            def validate_public_key(self, username, key):
                return username == 'runner' and key == outer.keys[name].convert_to_public()

        return Host

    def process(self, name):
        async def run(p):
            if p.command:
                data = json.loads(await p.stdin.read())
                self.mocks[name].append(data)
                p.stdout.write(json.dumps(dict(host=name, root=data['root'])).encode())
            else:
                p.stdout.write(name.encode())
                await p.stdin.read()
            p.exit(0)

        return run

    async def stop(self, server):
        server.close()
        await server.wait_closed()

    async def close(self):
        await self.call('revoke')

    def save(self):
        (self.base / 'targets.json').write_text(json.dumps(self.hosts))

    async def call(self, action, **data):
        return await self.ops.dispatch('one', 'operator', action, data)

    async def connect(self, i):
        entry = (await self.call('targets'))['targets'][i]
        self.assertEqual(entry['group'], 'lab')
        self.assertFalse({'host_key', 'credential', 'private_key', 'password'} & entry.keys())
        return (await self.call('connect', target=entry['id'], revision=entry['revision']))['session']

    async def test_switch_terminal_files_monitor_and_logs(self):
        import base64

        old = None
        for i, name in enumerate(('east', 'west')):
            session = await self.connect(i)
            if old:
                self.assertTrue((await self.call('sample', session=old))['expired'])
            for op in ('list', 'sample'):
                result = await self.call(op, session=session)
                self.assertEqual(result, dict(host=name, root='/data/' + name))
            term = await self.call('open', session=session, cols=80, rows=25)
            for n in range(50):
                res = await self.call('exchange', session=session, n=n, **term)
                if res.get('output'):
                    break
                await asyncio.sleep(0.01)
            self.assertEqual(base64.b64decode(res['output']).decode(), name)
            logs = (await self.call('events', session=session))['items']
            self.assertTrue(logs)
            self.assertEqual({r['target'] for r in logs}, {name})
            old = session
        self.assertEqual([len(x) for x in self.mocks.values()], [2, 2])

    async def test_rotation_revocation_host_key_and_sftp(self):
        import asyncssh

        original = (await self.call('targets'))['targets'][0]
        session = await self.connect(0)
        self.rotate('east')
        self.assertTrue((await self.call('sample', session=session))['expired'])
        with self.assertRaises(ValueError):
            await self.call('connect', target='east', revision=original['revision'])
        current = await self.connect(0)
        self.hosts[0]['host_key'] = self.hosts[1]['host_key']
        self.save()
        self.assertTrue((await self.call('sample', session=current))['expired'])
        with self.assertRaises(asyncssh.HostKeyNotVerifiable):
            await self.connect(0)
        self.hosts.pop(0)
        self.hosts[0]['sftp_only'] = True
        self.save()
        file_only = await self.connect(0)
        for op in ('sample', 'open', 'diagnose'):
            with self.assertRaises(ValueError):
                await self.call(op, session=file_only)
        self.hosts.clear()
        self.save()
        self.assertTrue((await self.call('keepalive', session=file_only))['expired'])
        self.assertFalse(self.mocks['east'] or self.mocks['west'])

    async def test_reject_plaintext_duplicate_and_connection_overrides(self):
        (self.base / 'east.key').write_bytes(self.keys['east'].export_private_key())
        with self.assertRaises(ValueError):
            await self.connect(0)
        self.hosts.append(self.hosts[0])
        self.save()
        with self.assertRaises(ValueError):
            await self.call('targets')
        with self.assertRaises(ValueError):
            await self.call('connect', host='127.0.0.1')
