"""Exercise the production broker against two private Linux/OpenSSH fixtures."""

import asyncio
import base64
import os
import secrets
import sys
import tempfile
import unittest
from pathlib import Path

import asyncssh

from ops import targets
from tests.test_ops_targets import Targets

NAMES = ('east', 'west')


def prepare():
    for name in NAMES:
        root = Path('/') / name
        keys = [asyncssh.generate_private_key('ssh-ed25519') for _ in range(2)]
        # Both public keys are temporarily authorized to simulate a rotation window.
        with (root / 'id.pub').open('xb') as out:
            for key in keys:
                out.write(key.export_public_key())
        for filename, key in zip(('id', 'next'), keys, strict=True):
            private = root / filename
            private.write_bytes(key.export_private_key())
            os.chown(private, 10001, 10001)


class OpenSSH(unittest.IsolatedAsyncioTestCase):
    call = Targets.call
    connect = Targets.connect
    save = Targets.save
    close = Targets.close

    async def asyncSetUp(self):
        from ops import service

        self.ops = service
        self.base = targets.DIRECTORY = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.unlock = targets.UNLOCK = self.base / 'unlock'
        self.unlock.mkdir()
        self.hosts = []
        for name in NAMES:
            self.install(name, 'id')
            key = (Path('/') / name / 'known_hosts').read_text().split(' ', 1)[1].strip()
            self.hosts.append(
                dict(
                    id=name,
                    group='lab',
                    label=name,
                    host=name,
                    port=22,
                    user='lab',
                    root='/home/lab/work',
                    scope='sandbox',
                    python='python3',
                    sftp_only=False,
                    host_key=key,
                )
            )
        self.save()
        self.addAsyncCleanup(self.close)

    def install(self, name, key):
        fixture = asyncssh.read_private_key(Path('/') / name / key)
        secret = secrets.token_hex(32)
        (self.unlock / name).write_text(secret)
        (self.base / (name + '.key')).write_bytes(fixture.export_private_key('pkcs8-pem', passphrase=secret))

    async def test_switch(self):
        old = None
        for i, name in enumerate(NAMES):
            session = await self.connect(i)
            if old:
                for op in ('events', 'read', 'exchange', 'sample'):
                    self.assertTrue((await self.call(op, session=old))['expired'])
            value = base64.b64encode(name.encode()).decode()
            await self.call('write', session=session, path='server.txt', content=value)
            self.assertEqual((await self.call('read', session=session, path='server.txt'))['content'], value)
            stats = await self.call('sample', session=session)
            self.assertTrue(stats['system'].startswith('Linux'))
            self.assertGreater(stats['memory'][1], 0)
            self.assertEqual(stats['disk'][1], (16 << i) * 1024**2)
            terminal = await self.call('open', session=session, cols=80, rows=25)
            command = base64.b64encode(b'printf "host=%s:" "$HOSTNAME"; cat ~/work/server.txt\n').decode()
            output = b''
            for n in range(80):
                reply = await self.call(
                    'exchange', session=session, n=n, input=command if n == 0 else '', **terminal
                )
                output += base64.b64decode(reply['output'])
                if f'host={name}:{name}'.encode() in output:
                    break
                await asyncio.sleep(0.05)
            else:
                self.fail('missing host-specific terminal output')
            logs = (await self.call('events', session=session))['items']
            self.assertEqual({r['target'] for r in logs}, {name})
            self.assertTrue({'connect', 'open', 'write', 'read'} <= {r['action'] for r in logs})
            old = session
        first = await self.connect(0)
        self.install('east', 'next')
        self.assertTrue((await self.call('sample', session=first))['expired'])
        new = await self.connect(0)
        self.assertEqual(
            base64.b64decode((await self.call('read', session=new, path='server.txt'))['content']), b'east'
        )
        self.hosts[0]['host_key'] = self.hosts[1]['host_key']
        self.save()
        self.assertTrue((await self.call('sample', session=new))['expired'])
        with self.assertRaises(asyncssh.HostKeyNotVerifiable):
            await self.connect(0)
        self.hosts.pop(0)
        self.hosts[0]['sftp_only'] = True
        self.save()
        files = await self.connect(0)
        self.assertEqual(
            base64.b64decode((await self.call('read', session=files, path='server.txt'))['content']), b'west'
        )
        with self.assertRaises(ValueError):
            await self.call('open', session=files, cols=80, rows=25)
        self.hosts.clear()
        self.save()
        self.assertTrue((await self.call('keepalive', session=files))['expired'])


if __name__ == '__main__':
    os.umask(0o077)
    if sys.argv[1:] == ['prepare']:
        prepare()
    else:
        unittest.main(defaultTest='OpenSSH', verbosity=2)
