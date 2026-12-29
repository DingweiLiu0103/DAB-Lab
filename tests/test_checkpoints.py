"""Only a previously committed epoch of an interrupted job can be resumed."""

import importlib.util
import io
import tempfile
import unittest

from dataforge.training.queue import Queue, training_plan

REQUEST = dict(
    name='monitor',
    algorithm='mlp',
    source='sample',
    device='cpu',
    epochs=8,
    lr=0.01,
    layers=[dict(type='dense', units=16, activation='relu', dropout=30)],
    control=dict(patience=4, step=2),
)


class CheckpointQueue(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.q = Queue(temp.name)
        self.info = dict(custom_layers=True, epoch_control=True, torch='test')
        self.q.heartbeat('w', self.info)

    def interrupt(self, body=REQUEST):
        q = self.q
        job = q.submit(body, 'alice')['id']
        self.assertEqual(job, q.claim('w'))
        q.save_epoch(job, 2, b'private')
        q.finish(job, 'interrupted')
        self.assertNotIn('private', str(q.state('alice', job)))
        self.assertEqual(q.state('alice', job)['jobs'][0]['checkpoint'], 2)
        return job

    def test_recover_once_and_keep_previous_attempt_closed(self):
        q = self.q
        job = self.interrupt()
        request = dict(resume_from=job, submission_id='a' * 32)
        for user in ('mallory', ''):
            with self.assertRaises(ValueError):
                q.submit(request, user)
        child = q.submit(request, 'alice')['id']
        self.assertNotEqual(job, child)
        self.assertEqual(q.submit(request, 'alice')['id'], child)
        with self.assertRaises(ValueError):
            q.submit(dict(resume_from=job), 'alice')
        self.assertEqual(child, q.claim('w'))
        q.finish(job, 'late', b'bad')
        self.assertEqual(q.epoch(child), b'private')
        q.change(child, 'cancel', 'alice')
        self.assertIsNone(q.epoch(child))
        with self.assertRaises(ValueError):
            q.save_epoch(child, 4, b'late')

    def test_invalid_options_and_replaced_data(self):
        for fields in (dict(patience=True, step=1), dict(step=0, patience=2), dict(step=1, patience=101)):
            with self.assertRaises(ValueError):
                training_plan(dict(REQUEST, control=fields))
        with self.assertRaises(ValueError):
            training_plan(dict(REQUEST, alternatives=['logistic']))
        import base64

        key = self.q.save_dataset(
            dict(name='v1', data=base64.b64encode(b'price,label\n10,a\n').decode(), kind='csv'), 'alice'
        )['id']
        job = self.interrupt(dict(REQUEST, source='dataset', dataset_id=key))
        with self.q.open(True) as db:
            db.execute("UPDATE datasets SET data=x'00' WHERE id=?", (key,))
        with self.assertRaisesRegex(ValueError, '版本'):
            self.q.submit(dict(resume_from=job), 'alice')
        self.q.change(job, 'delete', 'alice')
        self.assertIsNone(self.q.epoch(job))


@unittest.skipUnless(importlib.util.find_spec('torch') and importlib.util.find_spec('numpy'), 'trainer')
class ControlledTraining(unittest.TestCase):
    def test_restored_dropout_and_adam_bit_exact(self):
        import torch

        from dataforge.training.run import train

        config = training_plan(REQUEST)[0][0]

        def execute(**kwargs):
            result, summary = train(config, None, lambda _: None, **kwargs)
            return torch.load(io.BytesIO(result), weights_only=True, map_location='cpu'), summary['control']

        full, evidence = execute()
        committed = []

        def crash(epoch, blob):
            if epoch == 3:
                committed.append(blob)
                raise InterruptedError

        with self.assertRaises(InterruptedError):
            execute(save_epoch=crash)
        restored, after = execute(checkpoint=committed[0])
        self.assertEqual(after, evidence)
        self.assertEqual([m['lr'] for m in full['metrics'][:3]], [0.01, 0.01, 0.005])
        self.assertEqual(full['metrics'], restored['metrics'])
        self.assertTrue(all('accuracy' not in m for m in full['metrics'][:-1]))
        for key, tensor in full['state_dict'].items():
            self.assertTrue(torch.equal(tensor, restored['state_dict'][key]))
        config['lr'] = 0.02
        with self.assertRaisesRegex(ValueError, '断点'):
            execute(checkpoint=committed[0])

    def test_worker_restart_replays_last_committed_epoch(self):
        from unittest.mock import patch

        from dataforge.training import run

        with tempfile.TemporaryDirectory() as temp:
            q = Queue(temp)
            info = dict(custom_layers=True, epoch_control=True, torch='test')
            q.heartbeat('w', info)
            job = q.submit(REQUEST, 'alice')['id']
            q.claim('w')
            commit = q.save_epoch

            def stop(ident, epoch, state):
                commit(ident, epoch, state)
                if epoch == 2:
                    raise SystemExit

            with (
                patch.object(run, 'configured', return_value=q),
                patch.object(q, 'save_epoch', side_effect=stop),
            ):
                with self.assertRaises(SystemExit):
                    run.main(job)
            with q.open(True) as db:
                db.execute("UPDATE worker SET seen=0")
            q.heartbeat('after', info)
            new = q.submit(dict(resume_from=job), 'alice')['id']
            self.assertEqual(new, q.claim('after'))
            with patch.object(run, 'configured', return_value=q):
                run.main(new)
            status = q.state('alice', new)['jobs'][0]
            self.assertEqual(status['status'], 'done')
            self.assertGreater(len(status['metrics']), 2)
            self.assertIsNone(q.epoch(new))

    def test_early_stop_uses_inner_rows_and_restores_best(self):
        from unittest.mock import patch

        import torch

        from dataforge.training import data
        from dataforge.training.run import train

        config = training_plan(dict(REQUEST, control=dict(patience=2, step=1)))[0][0]
        raw = data.source_split(config, None)
        prepared, _ = data.training_sets(config, None)
        monitor = prepared[-1]['_monitor']
        self.assertFalse(set(monitor) & set(raw[3]))
        self.assertFalse(set(monitor) & set(prepared[2]))
        self.assertEqual(set(prepared[2] + monitor), set(raw[2]))
        with patch('dataforge.training.epochs.monitor_loss', side_effect=[0.3, 0.4, 0.5]):
            buf, summary = train(config, None, lambda _: None)
        self.assertEqual(summary['control']['best_epoch'], 1)
        best = torch.load(io.BytesIO(buf), weights_only=True)
        self.assertEqual(len(best['metrics']), 3)
        self.assertNotIn('_monitor', best['meta'])
        once, _ = train(dict(config, epochs=1), None, lambda _: None)
        original = torch.load(io.BytesIO(once), weights_only=True)
        for key, tensor in best['state_dict'].items():
            self.assertTrue(torch.equal(tensor, original['state_dict'][key]))
