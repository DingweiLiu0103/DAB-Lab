"""Run explicitly on an isolated Linux Docker host. Only own the random Compose project."""

import json
import os
import pty
import select
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from maintenance.containers import Trainer


def docker(*args):
    return subprocess.check_output(['docker', '--context', 'default', *args], text=True, timeout=100).strip()


def approved(trainer, action, job=None):
    ticket = trainer.preview(action, job)
    return trainer.execute(action, job, ticket['confirm'])


class Engine(unittest.TestCase):
    def compose(self, *args):
        return docker(
            'compose', '-p', self.project, '-f', str(Path(__file__).with_name('compose.yaml')), *args
        )

    def register(self):
        cid = self.compose('ps', '-q', 'trainer')
        image = docker('inspect', '--format', '{{.Image}}', cid)
        self.path.write_text(
            json.dumps(
                dict(
                    context='default',
                    container=cid,
                    image=image,
                    engine=docker('info', '--format', '{{.ID}}'),
                    project=self.project,
                    volume=self.volume,
                )
            )
        )
        return Trainer(self.path)

    def shell(self, job):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        try:
            shell = subprocess.Popen(
                [sys.executable, '-B', '-m', 'tests.container_project.run', 'shell', str(self.path), job],
                stdin=slave,
                stdout=slave,
                stderr=slave,
            )
        finally:
            os.close(slave)
        self.addCleanup(shell.wait, 10)
        self.addCleanup(shell.kill)
        output = b''
        sent = False
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if not select.select([master], [], [], 1)[0]:
                continue
            output += os.read(master, 4096)
            if not sent and (b'$ ' in output or b'# ' in output):
                sent = True
                os.write(master, b"printf 'connected=%s\\n' \"$(id -u)\"\n")
                output = b''
            if b'connected=10001' in output:
                return shell
        self.fail('No response from task terminal')

    def test_engine(self):
        self.project = 'dab-container-' + uuid4().hex
        self.volume = self.project + '_training'
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'registry.json'
        self.addCleanup(self.compose, 'down', '--volumes')
        self.compose('up', '--wait', '-d')
        trainer = self.register()
        state = trainer.status()
        self.assertTrue(state['resources']['MemUsage'])
        self.assertEqual(state['logs'][-1]['event'], 'RuntimeError')
        self.assertNotIn('synthetic-private-detail', str(state))
        job = state['tasks'][0]['id']
        stale = trainer.preview('stop')
        terminal = self.shell(job)
        self.compose('up', '--wait', '-d', '--force-recreate')
        terminal.wait(timeout=15)
        with self.assertRaises(ValueError):
            trainer.execute('stop', None, stale['confirm'])
        current = self.register()
        self.assertNotEqual(current.cid, trainer.cid)
        with self.assertRaises(ValueError):
            current.preview('shell', job)
        for action in ('restart', 'stop', 'start', 'stop', 'remove'):
            if action in ('restart', 'stop'):
                self.compose('up', '--wait', '-d')
            approved(current, action)
        mount = docker('volume', 'inspect', '--format', '{{.Mountpoint}}', self.volume)
        uri = (Path(mount) / 'jobs.sqlite').as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM jobs WHERE status='failed'").fetchone()[0], 4)
            self.assertEqual(db.execute('SELECT count(*) FROM jobs WHERE id=?', (job,)).fetchone()[0], 1)


if __name__ == '__main__':
    if sys.argv[1:2] == ['shell']:
        approved(Trainer(Path(sys.argv[2])), 'shell', sys.argv[3])
    else:
        unittest.main(verbosity=2)
