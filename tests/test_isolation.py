"""Exercise the same short-lived interpreter as production, without a training server."""

import os
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from dataforge.assets import transforms
from dataforge.ingestion import isolation
from dataforge.platform import tasks
from dataforge.platform.access import ProjectContext
from dataforge.web.auth import Denied
from tests import test_project_recipes


class Isolation(unittest.TestCase):
    setUp = test_project_recipes.ProjectRecipes.setUp
    request = test_project_recipes.ProjectRecipes.request
    reviewed = test_project_recipes.ProjectRecipes.reviewed
    source = test_project_recipes.ProjectRecipes.source
    plan = test_project_recipes.ProjectRecipes.plan

    def test_sealed_process_fixed_operation_and_size(self):
        start = isolation.subprocess.Popen
        seen = []

        def record(*args, **kw):
            process = start(*args, **kw)
            seen.append((process, kw))
            return process

        with (
            patch.dict(os.environ, DATAFORGE_SOURCE_SECRETS='never-inherit', PGPASSWORD='private'),
            patch.object(isolation.subprocess, 'Popen', record),
        ):
            result = transforms.review(self.ctx, self.plan(self.source()))
        self.assertEqual(result['count'], 2)
        ((process, kw),) = seen
        self.assertEqual(process.returncode, 0)
        self.assertNotIn('PGPASSWORD', kw['env'])
        self.assertNotIn('DATAFORGE_SOURCE_SECRETS', kw['env'])
        self.assertNotIn('paid', str(process.args))
        self.assertFalse(Path(kw['cwd']).exists())
        with isolation.claim(self.ctx, self.pid, 'transform') as job:
            with self.assertRaises(ValueError):
                job.run('shell', 'rejected')
            with self.assertRaises(ValueError):
                job.run('metadata', {}, {}, {})
            with patch.object(isolation, 'MAX_BYTES', 128), self.assertRaises(ValueError):
                job.run('project', 'x' * 129, {}, {})

    def test_cancel_only_own_active_request_no_publication_or_orphan(self):
        plan = self.plan(self.source())
        ready = threading.Event()
        resume = threading.Event()
        original = isolation._exchange
        observed = []

        def wait(job, process, data):
            observed.append(process)
            ready.set()
            resume.wait(6)
            return original(job, process, data)

        with ThreadPoolExecutor(1) as pool, patch.object(isolation, '_exchange', wait):
            future = pool.submit(transforms.review, self.ctx, plan)
            try:
                self.assertTrue(ready.wait(6))
                job = next(
                    x for x in tasks.listing(self.ctx, None, self.pid)['tasks'] if x['status'] == 'running'
                )
                body = dict(project_id=self.pid, id=job['id'])
                with self.assertRaises(Denied):
                    isolation.cancel(ProjectContext('other', False, False), body)
                with self.assertRaises(ValueError):
                    transforms.review(self.ctx, plan)
                self.assertTrue(isolation.cancel(self.ctx, body)['cancelled'])
                with self.assertRaises(Denied):
                    isolation.cancel(self.ctx, body)
            finally:
                resume.set()
            with self.assertRaisesRegex(ValueError, '取消'):
                future.result(timeout=6)
        self.assertIsNotNone(observed[0].poll())
        self.assertEqual(transforms.options(self.ctx, self.pid)['plans'], [])
        self.assertEqual(transforms.review(self.ctx, plan)['count'], 2)

    def test_limits_in_fresh_interpreter(self):
        # Lower the same per-process ceiling for a small deterministic allocation test.
        code = """
import socket, sys
from dataforge.ingestion import worker
worker.MEMORY=96*1024**2
worker._limits()
try:
    data=bytearray(worker.MEMORY+1)
except MemoryError:
    pass
else:
    raise AssertionError('memory limit')
sys.addaudithook(worker._guard)
for attempt in (lambda: open(worker.__file__, 'rb'), socket.socket, lambda:open('scratch','xb')):
    try:
        attempt()
    except PermissionError:
        continue
    raise AssertionError('non-input resource')
"""
        root = Path(__file__).resolve().parents[1]
        with isolation.tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(
                [
                    sys.executable,
                    '-I',
                    '-B',
                    '-c',
                    'import sys;sys.path.insert(0,' + repr(str(root)) + ')\n' + code,
                ],
                cwd=tmp,
                capture_output=True,
                timeout=10,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_timeout_cleanup_and_capacity(self):
        with isolation.claim(self.ctx, self.pid, 'transform'):
            with isolation.claim(self.ctx, 'second', 'transform'):
                with self.assertRaises(ValueError):
                    with isolation.claim(self.ctx, 'third', 'transform'):
                        self.fail()
        with patch.object(isolation, 'TIMEOUT', 0.001), self.assertRaisesRegex(ValueError, '超时'):
            transforms.review(self.ctx, self.plan(self.source()))
        self.assertFalse(isolation.active(self.ctx, self.pid))
        self.assertEqual(transforms.options(self.ctx, self.pid)['plans'], [])
