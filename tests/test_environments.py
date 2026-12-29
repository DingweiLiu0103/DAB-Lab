"""Offline, synthetic wheels. Never install into the interpreter running these tests."""

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from dataforge.training import environments as env
from dataforge.training.queue import Queue
from tests.test_training import JOB


def synthetic_registry(root):
    registry = {}
    for v in ('1.0', '2.0', '3.0'):
        name = f'dab_example-{v}'
        wheel = root / f'{name}-py3-none-any.whl'
        with zipfile.ZipFile(wheel, 'w') as archive:
            archive.writestr('dab_example/__init__.py', f'VERSION="{v}"')
            meta = f'{name}.dist-info/'
            needs = 'Requires-Dist: dab-missing==1\n' if v == '3.0' else ''
            archive.writestr(
                meta + 'METADATA', f'Metadata-Version: 2.1\nName: dab-example\nVersion: {v}\n{needs}'
            )
            archive.writestr(meta + 'WHEEL', 'Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n')
            archive.writestr(
                meta + 'RECORD', ''.join(f'{item},,\n' for item in archive.namelist() + [meta + 'RECORD'])
            )
        registry['release' + v[0]] = dict(
            kind='create', wheels={wheel.name: hashlib.sha256(wheel.read_bytes()).hexdigest()}
        )
    return registry


class Environments(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, DATAFORGE_ENV_DIRECTORY=str(self.root)))
        self.registry = synthetic_registry(self.root)
        self.save()

    def save(self):
        (self.root / 'registry.json').write_text(json.dumps(self.registry), encoding='utf8')

    def activate(self, name):
        plan = env.preview(name)
        env.activate(name, plan['confirm'])
        return env.active()

    @unittest.skipUnless(os.getenv('DATAFORGE_TEST_CONDA_PYTHON'), '需要独立的 Conda 测试环境')
    def test_registered_conda_interpreter_and_pinned_queue(self):
        python = Path(os.environ['DATAFORGE_TEST_CONDA_PYTHON']).resolve(strict=True)
        self.registry['conda_test'] = dict(kind='conda', python=str(python))
        self.save()
        plan = env.preview('conda_test')
        expected = plan['target']['inventory']
        self.assertIn('python', expected['conda'])
        self.assertIn('pip', expected['packages'])
        self.assertIn('python', plan['conda_changes'])
        current = env.activate('conda_test', plan['confirm'])
        self.assertEqual(current['kind'], 'conda')
        queue = Queue(self.root / 'training')
        queue.heartbeat('one', dict(torch='test', environment=current))
        job = queue.submit(JOB)['id']
        self.assertIsNone(self.activate('builtin'))
        queue.heartbeat('one', dict(torch='test'))
        second = queue.submit(JOB)['id']
        self.assertEqual(queue.claim('one'), job)
        cfg = queue.inputs(job)[0]
        self.assertEqual(Path(env.executable(cfg)), python)
        self.assertEqual(
            env.run(python, '-c', 'import platform;print(platform.python_version())').strip().decode(),
            expected['python'],
        )
        queue.finish(job, 'test')
        self.assertEqual(queue.claim('one'), second)
        self.assertEqual(env.executable(queue.inputs(second)[0]), sys.executable)
        del self.registry['conda_test']
        self.save()
        with self.assertRaises(ValueError):
            env.executable(cfg)

    def test_switch_pinned_job_and_rollback(self):
        q = Queue(self.root / 'queue')
        q.heartbeat('w', dict(torch='test'))
        old = q.submit(JOB)['id']
        self.assertEqual(q.claim('w'), old)
        self.assertEqual(env.executable(q.inputs(old)[0]), sys.executable)
        q.finish(old, 'failed')
        first = self.activate('release1')
        self.assertNotIn(str(self.root), json.dumps(first))
        q.heartbeat('w', dict(torch='test', environment=first))
        with self.assertRaises(ValueError):
            q.submit(dict(JOB, environment={'id': '..'}))
        ident = q.submit(JOB)['id']
        plan = env.preview('release2')
        self.assertEqual(plan['changes']['dab-example'], ['1.0', '2.0'])
        env.activate('release2', plan['confirm'])
        with self.assertRaises(ValueError):
            env.activate('release2', plan['confirm'])
        q.heartbeat('w', dict(torch='test', environment=env.active()))
        next_id = q.submit(JOB)['id']
        for job, version in ((ident, '1.0'), (next_id, '2.0')):
            self.assertEqual(q.claim('w'), job)
            config = q.inputs(job)[0]
            python = env.executable(config)
            self.assertEqual(
                subprocess.check_output([python, '-I', '-c', 'import dab_example;print(dab_example.VERSION)'])
                .strip()
                .decode(),
                version,
            )
            q.finish(job, 'failed')
        self.assertIsNone(self.activate('builtin'))
        self.assertEqual(self.activate('release1'), first)
        del self.registry['release2']
        self.save()
        with self.assertRaises(ValueError):
            env.executable(config)

    @unittest.skipUnless(importlib.util.find_spec('torch'), '需要 CPU 训练依赖')
    def test_real_job_in_selected_environment(self):
        from dataforge.training.worker import supervise

        selected = self.activate('release1')
        folder = self.root / 'training'
        q = Queue(folder)

        def beat():
            q.heartbeat('worker', dict(torch='test', environment=selected))

        beat()
        job = q.submit(JOB)['id']
        self.assertEqual(q.claim('worker'), job)
        with patch.dict(os.environ, DATAFORGE_TRAINING_DIR=str(folder)):
            supervise(q, job, beat, 'worker')
        row = q.state()['jobs'][0]
        self.assertEqual(row['status'], 'done', row['message'])
        self.assertEqual(row['config']['environment'], selected)

    def test_failed_install_is_audited_and_recoverable(self):
        current = self.activate('release1')
        with self.assertRaises(ValueError):
            self.activate('release3')
        self.assertEqual(env.active(), current)
        self.assertEqual(
            json.loads((self.root / 'changes.jsonl').read_text().splitlines()[-1])['status'], 'failed'
        )
        self.assertIsNone(self.activate('builtin'))

    def test_registered_venv_and_conda_metadata(self):
        self.activate('release1')
        python = Path(env.executable(dict(environment=env.active())))
        prefix = python.parent.parent
        self.registry['staged'] = dict(kind='venv', python=str(python))
        self.save()
        self.assertEqual(env.inventory('staged')['packages']['dab-example'], '1.0')
        (prefix / 'conda-meta').mkdir()
        (prefix / 'conda-meta' / 'demo.json').write_text('{"name":"demo","version":"4"}')
        self.registry['staged']['kind'] = 'conda'
        self.save()
        self.assertEqual(env.inventory('staged')['conda'], {'demo': '4'})
        with self.assertRaises(ValueError):
            env.executable(dict(environment=env.active()))

    def test_refuse_tampered_wheel_and_unapproved_names(self):
        with self.assertRaises(ValueError):
            env.activate('release1', 'unreviewed')
        with self.assertRaises(ValueError):
            env.preview('../release1')
        next(self.root.glob('*1.0-*.whl')).write_bytes(b'changed')
        with self.assertRaises(ValueError):
            env.preview('release1')
        self.assertIsNone(env.active())
