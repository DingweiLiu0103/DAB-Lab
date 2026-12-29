"""Synthetic fixtures only. Install the trainer dependencies for numerical checks."""

import base64
import importlib.util
import io
import sqlite3
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from dataforge.training.architecture import default_layers, plan
from dataforge.training.queue import Queue, validate

JOB = dict(name='合成样例', algorithm='logistic', device='cpu', epochs=3, lr=0.01, source='sample')


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.queue = Queue(self.enterContext(tempfile.TemporaryDirectory()))
        self.cpu = dict(gpu=None, torch='test')

    def test_layer_snapshots(self):
        q = self.queue
        layers = default_layers('mlp')
        layers[0].update(units=48, activation='gelu', dropout=15)
        job = dict(JOB, algorithm='mlp', layers=layers)
        q.heartbeat('one', self.cpu)
        with self.assertRaisesRegex(ValueError, '升级'):
            q.submit(job)
        q.heartbeat('one', dict(self.cpu, custom_layers=True))
        ident = q.submit(job)['id']
        layers.clear()
        self.assertEqual(q.claim('one'), ident)
        config, _ = q.inputs(ident)
        self.assertEqual(config['layers'][0]['units'], 48)
        self.assertEqual(q.state()['jobs'][0]['config'], config)
        self.assertEqual(validate(dict(JOB, algorithm='mlp'))[0]['layers'][0]['units'], 64)

    def test_reject_invalid_structures(self):
        dense, _ = default_layers('mlp')
        conv, pool, *_ = default_layers('cnn')
        for algorithm, layers in [
            ('mlp', None),
            ('mlp', []),
            ('logistic', [dense]),
            ('mlp', [conv]),
            ('mlp', [dense] * 13),
            ('mlp', [dict(dense, units=True)]),
            ('mlp', [dict(dense, activation='other')]),
            ('mlp', [dict(dense, dropout=91)]),
            ('mlp', [dict(dense, inputs=7)]),
            ('mlp', [dict(dense, units=1024)] * 6),
            ('cnn', [pool]),
            ('cnn', [conv, dense, pool]),
            ('cnn', [conv] + [pool] * 6),
            ('cnn', [dict(conv, padding=3)]),
            ('cnn', [dict(conv, stride=0)]),
            ('cnn', [conv, dict(pool, mode='other')]),
            ('cnn', [dict(conv, channels=128)] * 5),
        ]:
            with self.subTest(algorithm=algorithm, layers=layers), self.assertRaises(ValueError):
                validate(dict(JOB, algorithm=algorithm, layers=layers))
        with self.assertRaisesRegex(ValueError, '400 万'):
            plan('cnn', [dict(conv, channels=128)], 0, 50)

    def test_branch_validation(self):
        dense, _ = default_layers('mlp')
        conv, pool, *_ = default_layers('cnn')
        merge = dict(type='merge', mode='add', skip=1)
        for layers in [
            [dense, dict(dense, source=0)],
            [dense, dict(dense, source=2), merge],
            [dense, dense, dict(merge, skip=True)],
            [dense, dense, dict(merge, skip=2)],
            [dense, dense, dict(merge, mode='other')],
            [dense, dict(dense, units=1), merge],
        ]:
            with self.subTest(layers=layers), self.assertRaises(ValueError):
                plan('mlp', layers, 4, 2)
        with self.assertRaisesRegex(ValueError, '高和宽'):
            plan('cnn', [conv, pool, dict(merge, mode='concat')], 0, 2)
        with self.assertRaises(ValueError):
            plan('cnn', [conv, dense, dict(dense, source=0), merge], 0, 2)
        sample = [dense, dict(merge, skip=0)]
        plan('mlp', sample, None, 2)
        with self.assertRaisesRegex(ValueError, '相加'):
            plan('mlp', sample, 4, 2)
        self.queue.heartbeat('one', dict(self.cpu, custom_layers=True))
        with self.assertRaisesRegex(ValueError, '分支'):
            self.queue.submit(dict(JOB, algorithm='mlp', layers=[dense, dense, merge]))

    def test_designer_components(self):
        dense = default_layers('mlp')[0]
        conv = dict(default_layers('cnn')[0], type='separable', activation='silu')
        gap = dict(type='global', mode='avg')
        norm = dict(type='norm')
        for layer in (
            conv,
            gap,
            dict(type='channel', dropout=15),
            dict(type='dropout', dropout=-1),
            dict(type='activation', activation='none'),
            dict(norm, units=1),
        ):
            with self.subTest(layer=layer), self.assertRaises(ValueError):
                plan('mlp', [dense, layer], 4, 2)
        with self.assertRaises(ValueError):
            plan('cnn', [conv, dict(gap, mode='median')], 0, 2)
        self.assertEqual(plan('cnn', [conv, gap, norm], 0, 2)[-1], ('linear', (16, 2)))
        with self.assertRaisesRegex(ValueError, '400 万'):
            plan('mlp', [norm], 500_000, 7)
        self.queue.heartbeat('one', dict(self.cpu, custom_layers=True))
        job = dict(JOB, algorithm='cnn', layers=[conv, gap, norm])
        with self.assertRaisesRegex(ValueError, '升级'):
            self.queue.submit(job)
        self.queue.heartbeat('one', dict(self.cpu, custom_layers=True, extended_layers=True))
        self.queue.submit(job)

    def test_old_workspace_migration(self):
        with self.queue.open(True) as db:
            db.execute('DROP TABLE jobs')
            db.execute(
                'CREATE TABLE jobs(id TEXT PRIMARY KEY,created REAL,started REAL,finished REAL,config TEXT,status TEXT,message TEXT,metrics TEXT,input BLOB,artifact BLOB)'
            )
            db.execute(
                "INSERT INTO jobs(id,status,config,metrics,artifact) VALUES('old','done','{}','[]',?)",
                (sqlite3.Binary(b'weights'),),
            )
        queue = Queue(self.queue.path.parent)
        self.assertEqual(queue.artifact('old'), b'weights')
        self.assertEqual(queue.state('member')['jobs'], [])
        self.assertEqual(queue.state()['jobs'][0]['owner'], '')

    def test_submission_recovery(self):
        q = self.queue
        q.heartbeat('worker', self.cpu)
        key = 'a' * 32
        body = dict(JOB, submission_id=key, source='upload', data=base64.b64encode(b'x,y\n1,a').decode())
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: q.submit(body, 'alice'), range(4)))
        receipt = Queue(q.path.parent).submission(key, 'alice')
        self.assertEqual(results, [receipt] * 4)
        self.assertEqual(len(q.state()['jobs']), 1)
        self.assertNotIn('submission_id', q.state()['jobs'][0]['config'])
        self.assertEqual(q.submission(key, 'bob'), {})
        self.assertEqual(q.submission(key), {})
        self.assertNotEqual(q.submit(body, 'bob'), receipt)
        with q.open(True) as db:
            db.execute('DELETE FROM worker')
        self.assertEqual(q.submit(body, 'alice'), receipt)
        for change in (dict(epochs=2), dict(data=base64.b64encode(b'x,y\n2,b').decode())):
            with self.assertRaisesRegex(ValueError, '不一致'):
                q.submit({**body, **change}, 'alice')
        for bad in (None, [], '', 'x' * 32):
            with self.assertRaisesRegex(ValueError, '编号无效'):
                q.submit(dict(body, submission_id=bad), 'alice')
        q.change(receipt['id'], 'cancel', 'alice')
        q.change(receipt['id'], 'delete', 'alice')
        self.assertEqual(q.submission(key, 'alice'), {'id': None})
        with self.assertRaisesRegex(ValueError, '已删除'):
            q.submit(body, 'alice')

    def test_failed_submission_can_be_corrected(self):
        q = self.queue
        q.heartbeat('worker', self.cpu)
        key = 'b' * 32
        with self.assertRaisesRegex(ValueError, 'CUDA'):
            q.submit(dict(JOB, device='cuda', submission_id=key))
        self.assertEqual(q.submission(key), {})
        self.assertEqual(q.submit(dict(JOB, submission_id=key)), q.submission(key))

    def test_members_datasets_and_scheduler(self):
        q = self.queue
        q.heartbeat('one', self.cpu)
        data = b'x,label\n1,a\n'
        body = dict(name='train', kind='csv', data=base64.b64encode(data).decode())
        ident = q.save_dataset(body, 'alice')['id']
        self.assertEqual(q.state('bob')['datasets'], [])
        self.assertNotIn('data', q.state()['datasets'][0])
        config = dict(JOB, source='dataset', dataset_id=ident)
        with self.assertRaises(ValueError):
            q.submit(config, 'bob')
        with self.assertRaises(ValueError):
            q.submit(dict(config, algorithm='cnn'), 'alice')
        with self.assertRaises(ValueError):
            q.change(ident, 'remove-dataset', 'bob')
        q.schedule({'action': 'pause'})
        a = q.submit(JOB, 'bob')['id']
        b = q.submit(config, 'alice')['id']
        q.change(ident, 'remove-dataset', 'alice')
        self.assertIsNone(q.claim('one'))
        self.assertEqual(q.state('alice')['jobs'][0]['position'], 2)
        q.schedule(dict(action='first', id=b))
        q.schedule(dict(action='resume'))
        self.assertEqual(q.claim('one'), b)
        self.assertEqual(q.inputs(b)[1], data)
        q.finish(b, 'ok', b'model', {'classes': ['secret']})
        with self.assertRaises(ValueError):
            q.artifact(b, 'bob')
        self.assertNotIn('secret', str(q.state('bob', b)))
        self.assertEqual(q.artifact(b, 'alice'), b'model')
        self.assertEqual(q.state('alice', b)['jobs'][0]['validation']['classes'], ['secret'])
        self.assertEqual(q.claim('one'), a)

    def test_limits_and_no_silent_fallback(self):
        for change in [
            dict(epochs=True),
            dict(epochs=101),
            dict(lr=float('nan')),
            dict(device='auto'),
            dict(algorithm='other'),
            dict(source='upload'),
            dict(path='../private'),
            dict(source='upload', data='!!!!'),
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate(dict(JOB, **change))
        with self.assertRaises(ValueError):
            self.queue.submit(JOB)
        self.queue.heartbeat('one', self.cpu)
        with self.assertRaises(ValueError):
            self.queue.submit(dict(JOB, device='cuda'))
        self.queue.heartbeat('one', dict(gpu='test'))
        self.queue.submit(dict(JOB, device='cuda'))
        self.assertEqual(self.queue.state()['jobs'][0]['config']['device'], 'cuda')

    def test_restored_heartbeat_is_not_local_readiness(self):
        from dataforge.training.worker import healthy

        q = self.queue
        q.heartbeat('old', self.cpu)
        marker = q.path.with_name('trainer.lease')
        self.assertFalse(healthy(q, marker))
        marker.write_text('other', encoding='ascii')
        self.assertFalse(healthy(q, marker))
        marker.write_text('old', encoding='ascii')
        self.assertTrue(healthy(q, marker))
        with patch('dataforge.training.queue.time.time', return_value=10**10):
            self.assertFalse(healthy(q, marker))
            q.heartbeat('new', self.cpu)
            self.assertFalse(healthy(q, marker))
            marker.write_text('new', encoding='ascii')
            self.assertTrue(healthy(q, marker))

    def test_fifo_cancel_race_cleanup_and_restart(self):
        q = self.queue
        q.heartbeat('one', self.cpu)
        with self.assertRaises(RuntimeError):
            q.heartbeat('two', self.cpu)
        a, b, c = [
            q.submit(dict(JOB, source='upload', data=base64.b64encode(b'private').decode()))['id']
            for _ in range(3)
        ]
        self.assertNotIn('private', str(q.state()))
        self.assertEqual(q.claim('one'), a)
        self.assertEqual(q.inputs(a)[1], b'private')
        q.change(a, 'cancel')
        q.finish(a, 'late', b'model')
        with self.assertRaises(ValueError):
            q.artifact(a)
        self.assertEqual(q.claim('one'), b)
        with patch('dataforge.training.queue.time.time', return_value=10**10):
            q.heartbeat('two', self.cpu)
            self.assertEqual(q.claim('two'), c)
        q.finish(c, 'ok', b'model')
        self.assertEqual([j['status'] for j in q.state()['jobs']], ['done', 'failed', 'cancelled'])
        self.assertEqual(q.artifact(c), b'model')
        with q.open() as db:
            self.assertEqual(db.execute('SELECT count(input) FROM jobs').fetchone()[0], 0)
        q.change(c, 'delete')
        with self.assertRaises(ValueError):
            q.artifact(c)


@unittest.skipUnless(importlib.util.find_spec('torch') and importlib.util.find_spec('numpy'), 'trainer deps')
class TrainingTests(unittest.TestCase):
    def test_designer_components_reload(self):
        import torch

        from dataforge.training.run import model, train

        dense = dict(default_layers('mlp')[0], activation='leaky_relu')
        conv = dict(default_layers('cnn')[0], type='separable', activation='silu')
        common = [
            dict(type='norm'),
            dict(type='activation', activation='elu'),
            dict(type='dropout', dropout=20),
            dict(type='normalize'),
        ]
        for algorithm, layers, shape, count in [
            ('mlp', [dense, *common], (1, 4), 320 + 128 + 130),
            (
                'cnn',
                [conv, dict(type='channel', dropout=20), dict(type='global', mode='avg'), *common],
                (1, 3, 32, 32),
                27 + 64 + 32 + 34,
            ),
            (
                'cnn',
                [conv, dict(type='global', mode='max'), dense, *common],
                (1, 3, 32, 32),
                27 + 64 + 17 * 64 + 128 + 130,
            ),
        ]:
            config = dict(JOB, algorithm=algorithm, layers=layers, epochs=1)
            data, report = train(config, None, lambda _: None)
            saved = torch.load(io.BytesIO(data), map_location='cpu', weights_only=True)
            net = model(algorithm, report['features'], 2, saved['config']['layers'])
            net.load_state_dict(saved['state_dict'])
            self.assertEqual(sum(p.numel() for p in net.parameters()), count)
            net.eval()
            result = net(torch.randn(shape))
            self.assertEqual(result.shape, (1, 2))
            self.assertTrue(torch.isfinite(result).all())

    def test_branch_training_and_reload(self):
        import torch

        from dataforge.training.run import model, train

        dense, _ = default_layers('mlp')
        conv, pool, *_ = default_layers('cnn')
        merge = dict(type='merge', mode='concat', skip=1)
        for algorithm, layers, shape, incoming in [
            ('mlp', [dense, dict(dense, source=0, units=11), merge], (3, 4), 75),
            ('cnn', [conv, conv, dict(merge, mode='add'), pool], (2, 3, 32, 32), 4096),
            ('cnn', [conv, pool, dense, dict(dense, source=2), dict(merge, skip=3)], (2, 3, 32, 32), 128),
        ]:
            with self.subTest(algorithm=algorithm, incoming=incoming):
                config = dict(JOB, algorithm=algorithm, layers=layers, epochs=1)
                data, report = train(config, None, lambda _: None)
                saved = torch.load(io.BytesIO(data), map_location='cpu', weights_only=True)
                net = model(algorithm, report['features'], 2, saved['config']['layers'])
                net.load_state_dict(saved['state_dict'])
                self.assertEqual(net.blocks[-1].in_features, incoming)
                x = torch.randn(shape)
                result = net(x)
                if algorithm == 'mlp':
                    a = net.blocks[1](net.blocks[0](x))
                    b = net.blocks[3](net.blocks[2](x))
                    torch.testing.assert_close(result, net.blocks[-1](torch.cat((b, a), dim=1)))
                result.sum().backward()
                self.assertTrue(all(p.grad is not None for p in net.parameters()))

    def test_custom_networks(self):
        import torch

        from dataforge.training.run import model, train

        dense = dict(default_layers('mlp')[0], units=11, activation='gelu', dropout=10)
        conv, pool, *_ = default_layers('cnn')
        layers = [
            dict(conv, channels=7, kernel=5, stride=2, padding=0, activation='tanh'),
            dict(pool, mode='avg', size=3),
            dense,
        ]
        for algorithm, structure, shape, incoming in [
            ('mlp', [dense], (3, 4), 4),
            ('cnn', layers, (3, 3, 32, 32), 7 * 6 * 6),
        ]:
            with self.subTest(algorithm=algorithm):
                config = dict(JOB, algorithm=algorithm, layers=structure, epochs=1)
                data, report = train(config, None, lambda _: None)
                saved = torch.load(io.BytesIO(data), map_location='cpu', weights_only=True)
                net = model(algorithm, report['features'], 2, saved['config']['layers'])
                net.load_state_dict(saved['state_dict'])
                self.assertEqual(net[-4].in_features, incoming)
                self.assertIsInstance(net[-3], torch.nn.GELU)
                self.assertEqual(net[-2].p, 0.1)
                self.assertEqual(net[-1].in_features, 11)
                self.assertEqual(tuple(net(torch.zeros(shape)).shape), (3, 2))

    def test_recipes_and_portable_weights(self):
        import torch

        from dataforge.training.run import model, train

        for algorithm in ('logistic', 'mlp', 'cnn'):
            with self.subTest(algorithm=algorithm):
                config = dict(JOB, algorithm=algorithm, lr=0.001 if algorithm == 'cnn' else 0.01)
                data, report = train(config, None, lambda _: None)
                result = torch.load(io.BytesIO(data), map_location='cpu', weights_only=True)
                meta = result['meta']
                net = model(algorithm, len(meta['columns']), len(meta['classes']))
                net.load_state_dict(result['state_dict'])
                self.assertEqual(len(result['metrics']), 3)
                self.assertGreater(result['metrics'][-1]['accuracy'], 0.65)
                self.assertEqual(meta['train'], 4 * meta['validation'])
                matrix = report['matrix']
                self.assertEqual(sum(map(sum, matrix)), meta['validation'])
                self.assertAlmostEqual(
                    sum(row[i] for i, row in enumerate(matrix)) / meta['validation'],
                    result['metrics'][-1]['accuracy'],
                )

    def test_uploaded_inputs(self):
        from PIL import Image

        from dataforge.training.data import images, split

        rows = 'x,label\n' + ''.join(f'{i},{i % 2}\n' for i in range(10))
        x, _, train, valid, meta = split('mlp', rows.encode())
        self.assertFalse(set(train) & set(valid))
        self.assertAlmostEqual(float(x[train].mean()), 0, places=5)
        self.assertEqual(meta['columns'], ['x'])
        for data in (b'x,y\nnan,a', b'x,x\n1,a', b'x,y\n1,a\n2,b'):
            with self.assertRaises(ValueError):
                split('logistic', data)
        image = io.BytesIO()
        Image.new('RGB', (10, 12)).save(image, 'PNG')
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as z:
            for i in range(10):
                z.writestr(f'{i % 2}/{i}.png', image.getvalue())
        self.assertEqual(split('cnn', archive.getvalue())[0].shape, (10, 3, 32, 32))
        with zipfile.ZipFile(archive, 'a') as z:
            z.writestr('../bad.jpg', image.getvalue())
        with self.assertRaises(ValueError):
            images(archive.getvalue())
