"""Synthetic NVIDIA inventory and real temporary queue, no CUDA or user workspace."""

import importlib.util
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from uuid import UUID

from dataforge.training.queue import Queue
from tests.test_training import JOB

A, B = ['GPU-' + str(UUID(int=i)) for i in (1, 2)]
DATA = f'{A}, 8192, 4096, 20\n{B}, 16384, 12288, 0\n'


class Child:
    def __init__(self, slot):
        self.slot = slot
        self.status = None
        self.waited = False

    def kill(self):
        self.status = -9

    def poll(self):
        return self.status

    def wait(self, timeout=None):
        self.waited = True
        return self.status


class Multi(unittest.TestCase):
    def setUp(self):
        from dataforge.training import gpu_pool

        self.gpu = gpu_pool
        self.q = Queue(self.enterContext(tempfile.TemporaryDirectory()))
        self.q.heartbeat('worker', dict(gpu='test', torch='test'))
        self.procs = {}

        def launch(queue, ident, device):
            self.procs[ident] = Child(device)
            return self.procs[ident]

        self.enterContext(patch('dataforge.training.gpu_pool.launch', side_effect=launch))
        self.pool = gpu_pool.Pool(self.q, 'worker', [A, B], 2048)
        self.addCleanup(self.pool.close)

    def job(self, owner='alice', device='cuda'):
        return self.q.submit(dict(JOB, device=device), owner)['id']

    def test_concurrent_quota_cancel_and_fence(self):
        x, y, z = (self.job() for _ in range(3))
        with self.assertRaises(ValueError):
            self.job()
        cpu = self.job('bob', 'cpu')
        status = self.pool.refresh(DATA)
        self.assertEqual({k: v.slot for k, v in self.procs.items()}, {x: B, y: A, cpu: ''})
        self.assertEqual(sum(i['waiting'] for i in status), 1)
        self.assertNotIn('alice', str(status))
        self.assertNotIn(x, str(status))
        self.q.change(x, 'cancel', 'alice')
        self.pool.tick()
        self.assertTrue(self.procs[x].waited)
        self.assertNotIn(z, self.procs)
        self.pool.refresh(DATA)
        self.assertEqual(self.procs[z].slot, B)
        self.assertTrue(self.q.running(y))
        with self.q.open(True) as db:
            db.execute('DELETE FROM worker')
        with self.assertRaises(RuntimeError):
            self.pool.tick()
        self.pool.close()
        self.assertTrue(all(p.waited for p in self.procs.values()))

    def test_low_memory_fault_recovery_and_pause(self):
        a, b, c = self.job(), self.job(), self.job()
        self.q.schedule(dict(action='pause'))
        self.pool.refresh(DATA)
        self.assertFalse(self.procs)
        self.q.schedule(dict(action='resume'))
        self.pool.refresh(DATA.replace('4096', '64'))
        self.assertEqual(list(self.procs), [a])
        self.pool.refresh(DATA)
        self.assertEqual(self.procs[b].slot, A)
        for _ in range(2):
            cards = self.pool.refresh(DATA.splitlines()[0])
        self.assertFalse(cards[1]['healthy'])
        self.assertFalse(self.q.running(a))
        self.assertTrue(self.procs[a].waited)
        self.assertTrue(self.q.running(b))
        self.assertNotIn(c, self.procs)
        self.pool.refresh(DATA)
        self.assertEqual(self.procs[c].slot, B)
        self.assertEqual(self.q.state('alice')['jobs'][-1]['status'], 'failed')

    def test_telemetry_requires_a_unique_matching_cuda_device(self):
        from dataforge.training.worker import resources

        torch = MagicMock()
        cuda = torch.cuda
        cuda.mem_get_info.return_value = (512, 2048)
        with patch.dict(sys.modules, torch=torch), patch('subprocess.check_output') as smi:
            for count, actual, output in (
                (1, B, A + ', 73'),
                (1, None, A + ', 73'),
                (2, A, A + ', 73'),
                (1, A, 'N/A, 73'),
                (1, A, A + ', 73\n' + B + ', 12'),
            ):
                with self.subTest(count=count, actual=actual, output=output):
                    cuda.device_count.return_value = count
                    cuda.get_device_properties.return_value.uuid = actual
                    smi.return_value = output
                    reading = resources(dict(gpu='test'))
                    self.assertNotIn('gpu_uuid', reading)
                    self.assertNotIn('utilization', reading)
            cuda.device_count.return_value = 1
            cuda.get_device_properties.return_value.uuid = A[4:].upper()
            smi.return_value = A + ', 0'
            reading = resources(dict(gpu='test'))
            self.assertEqual((reading['gpu_uuid'], reading['utilization']), (A, 0))
            smi.return_value = A + ', N/A'
            reading = resources(dict(gpu='test'))
            self.assertEqual(reading['gpu_uuid'], A)
            self.assertNotIn('utilization', reading)

    @unittest.skipUnless(importlib.util.find_spec('torch'), 'trainer')
    def test_child_verifies_physical_card_before_fit_and_records_it_on_success(self):
        from dataforge.training import run

        with (
            patch.object(run, 'configured', return_value=self.q),
            patch.object(run.torch, 'cuda') as cuda,
            patch.object(run, 'train') as fit,
            patch.dict(os.environ, DATAFORGE_ASSIGNED_GPU=A, CUDA_VISIBLE_DEVICES=A),
        ):
            cuda.device_count.return_value = 1
            fit.return_value = (b'synthetic', dict(train=32, validation=8, classes=['a', 'b']))
            for actual in (B, None, 'GPU-invalid'):
                ident = self.job()
                self.assertEqual(self.q.claim('worker', device='cuda'), ident)
                cuda.get_device_properties.return_value.uuid = actual
                run.main(ident)
                fit.assert_not_called()
                job = self.q.state('alice', ident)['jobs'][0]
                self.assertEqual(job['status'], 'failed')
                self.assertIsNone(job['size'])
                self.assertNotIn(B, job['message'])
            ident = self.job()
            self.assertEqual(self.q.claim('worker', device='cuda'), ident)
            cuda.get_device_properties.return_value.uuid = UUID(A[4:])
            run.main(ident)
            fit.assert_called_once()
            job = self.q.state('alice', ident)['jobs'][0]
            self.assertEqual(job['status'], 'done')
            self.assertEqual(job['validation']['gpu_uuid'], A)

    def test_single_gpu_worker_pins_the_card_seen_by_pytorch(self):
        from dataforge.training.worker import launch

        job = self.job()
        self.q.claim('worker', device='cuda')
        torch = MagicMock()
        torch.cuda.device_count.return_value = 1
        torch.cuda.get_device_properties.return_value.uuid = A[4:]
        with (
            patch.dict(sys.modules, torch=torch),
            patch.dict(os.environ, DATAFORGE_REQUIRE_CUDA='1'),
            patch('subprocess.Popen') as process,
        ):
            launch(self.q, job)
            env = process.call_args.kwargs['env']
            self.assertEqual((env['DATAFORGE_ASSIGNED_GPU'], env['CUDA_VISIBLE_DEVICES']), (A, A))
            torch.cuda.device_count.return_value = 2
            with self.assertRaises(ValueError):
                launch(self.q, job)
            torch.cuda.device_count.return_value = 1
            torch.cuda.get_device_properties.return_value.uuid = None
            with self.assertRaises(ValueError):
                launch(self.q, job)
            process.assert_called_once()

    def test_inventory_and_process_masks(self):
        for bad in [A, A + ',' + A, '0,1', 'GPU-short,' + B]:
            with self.assertRaises(ValueError):
                self.gpu.devices(bad)
        self.assertEqual(self.gpu.devices(A + ',' + B), [A, B])
        self.assertFalse(self.pool.refresh(DATA + DATA)[0]['healthy'])
        x = self.job()
        self.q.claim('worker', device='cuda')
        from dataforge.training.worker import launch

        with patch('subprocess.Popen') as process:
            with patch.dict(os.environ, CUDA_VISIBLE_DEVICES='all'):
                launch(self.q, x, B)
                self.assertEqual(process.call_args.kwargs['env']['CUDA_VISIBLE_DEVICES'], B)
                self.assertEqual(os.environ['CUDA_VISIBLE_DEVICES'], 'all')
                with self.assertRaises(ValueError):
                    launch(self.q, x, '')
        self.assertEqual(process.call_count, 1)
