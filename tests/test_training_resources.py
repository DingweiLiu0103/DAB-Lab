"""Synthetic capacity, real queue and isolated training process checks."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from dataforge.training import resources
from dataforge.training.queue import Queue, training_plan
from dataforge.training.resources import MIB
from tests.test_automl import WORKER, request
from tests.test_training import JOB


class Allocation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(os.environ, DATAFORGE_TRAINER_THREADS='auto', DATAFORGE_GPU_MEMORY_MIB='0')
        )
        self.queue = Queue(self.root)
        self.maximum = dict(cpus=128, memory_mib=128536, vram_mib=49140)
        self.host = dict(memory=128536 * MIB, memory_used=100000 * MIB)
        self.info = dict(
            WORKER,
            gpu='test',
            resource_limits=self.maximum,
            host=self.host,
            vram=49140 * MIB,
            vram_used=38000 * MIB,
            batches=True,
        )
        self.beat()

    def beat(self):
        self.queue.heartbeat('worker', self.info)

    def test_host_delta_and_unlimited_cgroup(self):
        (self.root / 'meminfo').write_text(
            'MemTotal: 2048 kB\nMemAvailable: 512 kB\nSwapTotal: 8 kB\nSwapFree: 0 kB'
        )
        path = self.root / 'stat'
        path.write_text('cpu 10 0 0 50 0 0 0 0 9 0\ncpu0 1\ncpu1 1')
        sample = resources.HostSampler(self.root)
        initial = sample.read()
        self.assertNotIn('cpu_percent', initial)
        self.assertEqual(
            (initial['cpus'], initial['memory_used'], initial['swap_used']), (2, 1536 * 1024, 8192)
        )
        path.write_text('cpu 20 0 0 70 10 0 0 0 15 0')
        self.assertEqual(sample.read()['cpu_percent'], 25)
        path.write_text('cpu 1 0 0 0 0 0 0 0')
        self.assertNotIn('cpu_percent', sample.read())
        (self.root / 'cpu.max').write_text('max 100000')
        (self.root / 'memory.max').write_text('max')
        (self.root / 'memory.current').write_text('200')
        with (
            patch('os.sched_getaffinity', return_value=set(range(128)), create=True),
            patch.object(resources.HostSampler, 'read', return_value=self.host),
        ):
            actual = resources.limits(self.root)
            self.assertEqual(actual, dict(cpus=128, memory=self.host['memory'], memory_used=200))
            (self.root / 'cpu.max').write_text('350000 100000')
            self.assertEqual(resources.limits(self.root)['cpus'], 3.5)
        self.assertIn('host', self.queue.state()['worker'])
        self.assertNotIn('host', self.queue.state('member')['worker'])

    def test_full_memory_wait_backfill_and_release(self):
        budget = dict(self.maximum, vram_mib=0)
        large = self.queue.submit(dict(JOB, resources=budget))['id']
        small = self.queue.submit(JOB)['id']
        self.assertEqual(self.queue.claim('worker'), small)
        self.assertEqual(self.queue.inputs(small)[0]['resources'], dict(cpus=4, memory_mib=4096, vram_mib=0))
        self.assertIn('100000 MiB', self.queue.state()['jobs'][-1]['message'])
        self.queue.finish(small, 'done')
        self.host['memory_used'] = 0
        self.beat()
        self.assertEqual(self.queue.claim('worker'), large)
        self.assertEqual(self.queue.inputs(large)[0]['resources'], budget)
        self.assertEqual(self.queue.state()['jobs'][-1]['message'], '')

    def test_strict_budget_and_duplicate_submission(self):
        base = dict(cpus=4, memory_mib=8192, vram_mib=0)
        for change in [
            dict(cpus=True),
            dict(cpus=129),
            dict(memory_mib=1.5),
            dict(memory_mib=128537),
            dict(vram_mib=256),
            dict(memory_mib=0),
            dict(extra=2),
        ]:
            with self.assertRaises(ValueError):
                self.queue.submit(dict(JOB, resources=dict(base, **change)))
        body = dict(JOB, resources=base, submission_id='a' * 32)
        self.assertEqual(self.queue.submit(body), self.queue.submit(body))
        with self.assertRaises(ValueError):
            self.queue.submit(dict(body, resources=dict(base, cpus=5)))
        batch, _ = training_plan(dict(JOB, resources=base, alternatives=['mlp']))
        self.assertEqual([item['resources'] for item in batch], [base, base])

    def test_gpu_automl_and_live_capacity(self):
        budget = dict(cpus=8, memory_mib=8192, vram_mib=12000)
        body = dict(request(algorithms=['mlp'], neural_device='cuda'), resources=budget)
        job = self.queue.submit(body)['id']
        self.assertIsNone(self.queue.claim('worker', device='cpu'))
        self.assertIsNone(self.queue.claim('worker', device='cuda'))
        self.assertIn('860 MiB', self.queue.state()['jobs'][0]['message'])
        self.assertEqual(self.queue.claim('worker', device='cuda', free_vram=12000), job)
        self.assertTrue(resources.uses_gpu(self.queue.inputs(job)[0]))
        cuda = MagicMock()
        cuda.mem_get_info.return_value = (13000 * MIB, 48000 * MIB)
        resources.restrict_cuda(cuda, body)
        cuda.set_per_process_memory_fraction.assert_called_once_with(0.25)
        cuda.mem_get_info.return_value = (10000 * MIB, 48000 * MIB)
        with self.assertRaises(ValueError):
            resources.restrict_cuda(cuda, body)

    def test_child_limits(self):
        budget = dict(cpus=12, memory_mib=8192, vram_mib=0)
        env = resources.child_environment(dict(JOB, resources=budget), dict(cpus=128, memory=128536 * MIB))
        self.assertEqual(set(env.values()), {'12'})
        with (
            patch.dict(os.environ, env),
            patch('os.sched_getaffinity', return_value=set(range(8, 30)), create=True),
            patch('os.sched_setaffinity', create=True) as assign,
            patch.object(resources, 'limits', return_value={'cpus': 20}),
        ):
            resources.restrict_cpu()
            assign.assert_called_once_with(0, list(range(8, 20)))
        child = SimpleNamespace(pid=12, memory_mib=512)
        (self.root / '12').mkdir()
        (self.root / '12/status').write_text('VmRSS: 524289 kB')
        self.assertTrue(resources.exceeded(child, self.root))
        child.memory_mib = 513
        self.assertFalse(resources.exceeded(child, self.root))
