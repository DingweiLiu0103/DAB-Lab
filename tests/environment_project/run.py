"""Use a fresh registry and queue in an isolated CPU trainer. No network or model requests."""

import errno
import json
import os
import sys
import unittest

from dataforge import env as runtime_env
from dataforge.training import environments as env
from dataforge.training.queue import Queue
from dataforge.training.worker import supervise
from tests.test_environments import synthetic_registry
from tests.test_training import JOB


class Releases(unittest.TestCase):
    def setUp(self):
        self.root = env.directory()
        self.q = Queue(runtime_env.required('DATAFORGE_TRAINING_DIR'))

    def beat(self):
        self.q.heartbeat('synthetic', dict(torch='test', environment=env.active()))

    def switch(self, name):
        plan = env.preview(name)
        return env.activate(name, plan['confirm'])

    def prepare(self):
        registry = synthetic_registry(self.root)
        registry['analysis'] = dict(kind='conda', python=os.environ['DATAFORGE_TEST_CONDA_PYTHON'])
        (self.root / 'registry.json').write_text(json.dumps(registry))
        for name in ('release1', 'analysis', 'release2'):
            selected = self.switch(name)
            self.beat()
            self.q.submit(dict(JOB, name=name))
            self.assertEqual(env.active(), selected)
        with self.assertRaises(ValueError):
            self.switch('release3')
        self.assertEqual(env.active(), selected)

    def train(self):
        with self.assertRaises(OSError) as blocked:
            (self.root / 'writable').touch()
        self.assertEqual(blocked.exception.errno, errno.EROFS)
        self.assertEqual(env.active()['name'], 'release2')
        for name in ('release1', 'analysis', 'release2'):
            self.beat()
            job = self.q.claim('synthetic')
            cfg = self.q.inputs(job)[0]
            self.assertEqual(cfg['environment']['name'], name)
            python = env.executable(cfg)
            if name == 'analysis':
                self.assertEqual(python, os.environ['DATAFORGE_TEST_CONDA_PYTHON'])
            else:
                code = 'import dab_example; print(dab_example.VERSION)'
                self.assertEqual(env.run(python, '-c', code).decode().strip(), name[-1] + '.0')
            supervise(self.q, job, self.beat, 'synthetic')
            row = next(r for r in self.q.state()['jobs'] if r['id'] == job)
            self.assertEqual(row['status'], 'done', row['message'])
            self.assertEqual(row['config']['environment'], cfg['environment'])
            print('PASS read-only training', name, flush=True)


if __name__ == '__main__':
    case = Releases()
    case.setUp()
    if sys.argv[1:] == ['prepare']:
        case.prepare()
    else:
        case.train()
