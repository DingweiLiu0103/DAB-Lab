"""Manage only subprocesses created for this test."""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dataforge.training.queue import Queue
from tests.test_training import JOB


@unittest.skipUnless(importlib.util.find_spec('psutil'), '需部署管理依赖 psutil')
class Processes(unittest.TestCase):
    def setUp(self):
        from maintenance import processes

        self.ops = processes
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / 'process.json'

    def launch(self, job=None):
        self.child = subprocess.Popen(
            [
                sys._base_executable,
                '-c',
                'import time; time.sleep(90)',
                *(['-m', 'dataforge.training.run', job] if job else []),
            ]
        )

        def cleanup():
            if self.child.poll() is None:
                self.child.terminate()
            self.child.wait(timeout=8)

        self.addCleanup(cleanup)
        info = self.ops.inspect(self.child.pid)
        self.assertGreater(info['memory'], 0)
        self.assertGreaterEqual(info['cpu_seconds'], 0)
        self.assertIn('cpu_percent', info)
        self.assertNotIn('sleep', str(info))
        self.record = info['identity']
        self.cfg = dict(identity=self.record, kind='training' if job else 'other')
        if job:
            self.cfg.update(job=job, queue=str(self.root / 'training'))
        self.save()
        return self.ops.Managed(self.path)

    def save(self):
        self.path.write_text(json.dumps(self.cfg))

    def test_pid_reuse_host_permission_and_confirmed_termination(self):
        managed = self.launch()
        plan = managed.preview()
        self.assertEqual(plan['action'], 'terminate')
        for key in ('started', 'host', 'owner'):
            with self.subTest(key=key):
                actual = self.record[key]
                self.record[key] = str(actual) + '-changed'
                self.save()
                with self.assertRaises(ValueError):
                    managed.execute(plan['confirm'])
                self.record[key] = actual
                self.save()
                self.assertIsNone(self.child.poll())
        with self.assertRaises(ValueError):
            managed.execute('not-approved')
        self.assertIsNone(self.child.poll())
        managed.execute(plan['confirm'])
        self.child.wait(timeout=8)
        with self.assertRaises(ValueError):
            managed.execute(plan['confirm'])

    def test_training_only_cancels_queue(self):
        q = Queue(self.root / 'training')
        q.heartbeat('lease', {'torch': 'test'})
        job = q.submit(JOB)['id']
        q.claim('lease')
        managed = self.launch(job)
        plan = managed.preview()
        self.assertEqual(plan['action'], 'cancel')
        self.cfg['kind'] = 'other'
        self.save()
        del self.cfg['job']
        self.save()
        with self.assertRaises(ValueError):
            managed.preview()
        self.cfg['job'] = job
        self.cfg['kind'] = 'training'
        self.save()
        managed.execute(plan['confirm'])
        self.assertEqual(q.state()['jobs'][0]['status'], 'cancelled')
        self.assertIsNone(self.child.poll())

    def test_project_queue_and_changed_attempt(self):
        q = Queue(self.root / 'training')
        job = 'team-' + 'a' * 32
        with q.open(True) as db:
            db.execute(
                """INSERT INTO project_jobs(id,project,actor,owner,source,dataset,submission,created,started,config,status)
            VALUES(?,'p','a','member','s','d','key',1,2,'{}','running')""",
                (job,),
            )
        managed = self.launch(job)
        plan = managed.preview()
        with q.open(True) as db:
            db.execute("UPDATE project_jobs SET started=3")
        with self.assertRaises(ValueError):
            managed.execute(plan['confirm'])
        managed.execute(managed.preview()['confirm'])
        with q.open() as db:
            self.assertEqual(db.execute('SELECT status FROM project_jobs').fetchone()[0], 'cancelled')
        self.assertIsNone(self.child.poll())

    def test_ownership_rechecked_and_gpu_unknown(self):
        managed = self.launch()
        plan = managed.preview()
        with patch.object(self.ops, 'owner', return_value='someone-else'), self.assertRaises(ValueError):
            managed.execute(plan['confirm'])
        self.assertIsNone(self.child.poll())
        with patch('subprocess.check_output', side_effect=OSError):
            self.assertIsNone(self.ops.gpu_memory(self.child.pid))
        with patch(
            'subprocess.check_output', return_value=f'{self.child.pid}, 9\n3, 55\n{self.child.pid}, 2'
        ):
            self.assertEqual(self.ops.gpu_memory(self.child.pid), 11)
