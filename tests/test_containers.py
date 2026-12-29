"""Synthetic Docker replies and a private disposable job database."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from dataforge.training.queue import Queue
from maintenance.containers import Trainer
from tests.test_training import JOB


class Containers(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.queue = Queue(self.root)
        self.queue.heartbeat('token', {'torch': 'test'})
        self.job = self.queue.submit(JOB)['id']
        self.queue.claim('token')
        self.cfg = dict(
            engine='engine',
            context='test',
            project='temporary',
            container='a' * 64,
            image='sha256:' + 'b' * 64,
            volume='temporary_training',
        )
        self.file = self.root / 'trainer.json'
        self.file.write_text(json.dumps(self.cfg))
        self.details = [
            self.cfg['container'],
            self.cfg['image'],
            'temporary',
            'trainer',
            'running',
            '1',
            0,
            [
                dict(
                    Type='volume',
                    Name='temporary_training',
                    Destination='/var/lib/dab-training',
                    Source=str(self.root),
                )
            ],
        ]
        self.calls = []
        self.lease = 'token'
        self.trainer = Trainer(self.file, self.docker)

    def docker(self, *args, interactive=False):
        self.calls.append(args)
        if args[0] == 'info':
            return 'engine'
        if args[0] == 'inspect':
            return '\n'.join(map(json.dumps, self.details))
        if args[0] == 'stats':
            return '{"CPUPerc":"3%","MemUsage":"20MiB / 4GiB"}'
        if args[0] == 'logs':
            return '2026-01-01T00:00:00Z RuntimeError: sensitive input\n'
        if args[0] == 'exec' and not interactive:
            return hashlib.sha256(self.lease.encode()).hexdigest()
        return 'ok'

    def test_status_and_terminal_require_exact_lease_and_job(self):
        state = self.trainer.status()
        self.assertEqual(state['image'], self.cfg['image'])
        self.assertIn(self.job, str(state['tasks']))
        self.assertEqual(state['resources']['CPUPerc'], '3%')
        self.assertNotIn('sensitive', str(state))
        self.assertIn('RuntimeError', str(state['logs']))
        with self.assertRaises(ValueError):
            self.trainer.preview('shell', '0' * 32)
        self.lease = 'different'
        with self.assertRaises(ValueError):
            self.trainer.preview('shell', self.job)
        self.lease = 'token'
        plan = self.trainer.preview('shell', self.job)
        self.trainer.execute('shell', self.job, plan['confirm'])
        self.assertIn(self.cfg['container'], self.calls[-1])
        self.assertIn('-it', self.calls[-1])

    def test_inner_shell_rechecks_task_after_confirmation(self):
        import sys
        from unittest.mock import patch

        from maintenance.containers import SHELL

        script = SHELL.replace('file:/var/lib/dab-training/jobs.sqlite', self.queue.path.as_uri())
        (self.root / 'dab-trainer.lease').write_text('token', encoding='ascii')
        with (
            patch('tempfile.gettempdir', return_value=str(self.root)),
            patch.object(sys, 'argv', ['shell', self.job]),
            patch('os.execv') as run,
        ):
            exec(script, {})
            run.assert_called_once_with('/bin/sh', ['sh'])
            self.queue.finish(self.job, 'done')
            with self.assertRaises(SystemExit):
                exec(script, {})
            self.assertEqual(run.call_count, 1)

    def test_expired_review_does_not_stop_container(self):
        from unittest.mock import patch

        plan = self.trainer.preview('stop')
        with patch('time.time', return_value=plan['expires'] + 1), self.assertRaises(ValueError):
            self.trainer.execute('stop', None, plan['confirm'])
        self.assertFalse(any(c[0] == 'stop' for c in self.calls))

    def test_replacement_restart_task_change_and_replay(self):
        plan = self.trainer.preview('restart')
        self.details[5] = '2'
        with self.assertRaises(ValueError):
            self.trainer.execute('restart', None, plan['confirm'])
        plan = self.trainer.preview('stop')
        self.queue.submit(JOB)
        with self.assertRaises(ValueError):
            self.trainer.execute('stop', None, plan['confirm'])
        plan = self.trainer.preview('shell', self.job)
        self.details[0] = 'c' * 64
        with self.assertRaises(ValueError):
            self.trainer.execute('shell', self.job, plan['confirm'])
        self.details[0] = self.cfg['container']
        plan = self.trainer.preview('restart')
        self.trainer.execute('restart', None, plan['confirm'])
        with self.assertRaises(ValueError):
            self.trainer.execute('restart', None, plan['confirm'])
        self.assertEqual([x[0] for x in self.calls if x[0] in ('stop', 'restart', 'rm')], ['restart'])

    def test_only_stopped_drained_containers_can_be_removed_without_volumes(self):
        with self.assertRaises(ValueError):
            self.trainer.preview('remove')
        self.details[4] = 'exited'
        with self.assertRaises(ValueError):
            self.trainer.preview('remove')
        with self.queue.open(True) as db:
            db.execute('UPDATE worker SET seen=0')
        with self.assertRaises(ValueError):
            self.trainer.preview('remove')
        self.queue.finish(self.job, 'ended')
        launch = self.trainer.preview('start')
        self.trainer.execute('start', None, launch['confirm'])
        self.assertEqual(self.calls[-1], ('start', self.cfg['container']))
        plan = self.trainer.preview('remove')
        self.trainer.execute('remove', None, plan['confirm'])
        self.assertEqual(self.calls[-1], ('rm', self.cfg['container']))
        self.assertTrue(self.queue.path.is_file())
        self.details[-1][0]['Name'] = 'another'
        with self.assertRaises(ValueError):
            self.trainer.preview('start')
