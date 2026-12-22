"""Synthetic fixtures only. Install the trainer dependencies for numerical checks."""

import base64
import importlib.util
import io
import sqlite3
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from dab.training.queue import Queue, validate

JOB = dict(name='合成样例', algorithm='logistic', device='cpu', epochs=3, lr=0.01, source='sample')


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.queue = Queue(self.enterContext(tempfile.TemporaryDirectory()))
        self.cpu = dict(gpu=None, torch='test')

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
        with patch('dab.training.queue.time.time', return_value=10**10):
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
    def test_recipes_and_portable_weights(self):
        import torch

        from dab.training.run import model, train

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

        from dab.training.data import images, split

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
