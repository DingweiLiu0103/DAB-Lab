"""A failed job is evidence. Suggestions have no tool surface, retry is a separate action."""

import json
import unittest
from unittest.mock import patch

from dataforge import storage
from dataforge.platform import diagnosis
from dataforge.training import node_logs
from dataforge.web.auth import Denied
from tests import test_nodes, test_training


class Diagnosis(unittest.TestCase):
    send = test_nodes.Nodes.send

    def setUp(self):
        test_nodes.Nodes.setUp(self)
        self.send(0, 'first', 'worker-one')
        from dataforge.training.queue import validate

        self.job = 'a' * 32
        config, _ = validate(dict(test_training.JOB, name='private subject'))
        with self.q.open(True) as db:
            db.execute("UPDATE jobs SET config='{}'")
            db.execute("UPDATE jobs SET status='cancelled' WHERE id='mine'")
            db.execute(
                "INSERT INTO jobs(id,config,status,message,created,started,finished) VALUES(?,?,'failed',?,1,2,3)",
                (self.job, json.dumps(config), '设备内存不足 --key=sensitive'),
            )
        node_logs.append(
            self.root,
            self.identities[0],
            'first',
            'worker-one',
            self.job,
            'failed',
            dict(epoch=2, password='bad'),
        )
        storage.put(
            'models',
            dict(
                id='model',
                name='local',
                model='test',
                version='v1',
                price_configured=True,
                input_price=1,
                output_price=2,
                secret=storage.protect('temporary'),
            ),
        )
        self.send_model = self.enterContext(
            patch(
                'dataforge.models.client.api_call',
                return_value=(
                    dict(content='Review batch size.'),
                    dict(prompt_tokens=10, completion_tokens=5),
                ),
            )
        )

    def call(self, action, ctx=None, **body):
        return diagnosis.handle(
            ctx or self.ctx, self.q, self.targets, action, dict(job=self.job, **body), current=lambda: True
        )

    def test_failed_job_logs_approved_fragment_and_new_submission(self):
        panel = self.call('detail')
        self.assertEqual(panel['target'], 'linux-a')
        self.assertEqual(panel['logs'][0]['event'], 'failed')
        self.assertEqual(panel['reason'], 'memory')
        before = self.q.state()['jobs']
        plan = self.call('preview', model='model')
        self.assertFalse(self.send_model.called)
        self.assertNotIn('sensitive', str(plan))
        consent = dict(id=plan['id'], snapshot=plan['snapshot'], budget=0.01, confirm=True)
        with self.assertRaises(ValueError):
            self.call('confirm', **dict(consent, fragment='unreviewed'))
        answer = self.call('confirm', **consent)
        self.assertEqual(answer['status'], 'done')
        self.assertEqual(answer, self.call('confirm', **consent))
        self.assertEqual(self.send_model.call_count, 1)
        self.assertEqual(plan['messages'], self.send_model.call_args.args[1])
        self.assertFalse(self.send_model.call_args.kwargs.get('tools'))
        for marker in ('sensitive', 'private subject', self.job, 'linux-a', 'password', 'worker-one'):
            self.assertNotIn(marker, str(plan['messages']))
        self.assertEqual(self.q.state()['jobs'], before)
        body = dict(retry_from=self.job, submission_id='1' * 32)
        new = self.q.submit(body)
        self.assertEqual(new, self.q.submit(body))
        self.assertNotEqual(new['id'], self.job)
        with self.q.open() as db:
            self.assertEqual(
                db.execute('SELECT status FROM jobs WHERE id=?', (self.job,)).fetchone()[0], 'failed'
            )
            row = db.execute('SELECT status,config FROM jobs WHERE id=?', (new['id'],)).fetchone()
            self.assertEqual(row[0], 'queued')
            self.assertEqual(json.loads(row[1])['retry_from'], self.job)

    def test_denied_overbudget_changed_model_or_unverified_host(self):
        with self.assertRaises(Denied):
            self.call('detail', self.member)
        self.targets = []
        self.assertIsNone(self.call('detail')['target'])
        plan = self.call('preview', model='model')
        consent = dict(id=plan['id'], snapshot=plan['snapshot'], budget=0, confirm=True)
        with self.assertRaises(ValueError):
            self.call('confirm', **consent)
        storage.patch('models', 'model', dict(version='other'))
        with self.assertRaises(ValueError):
            self.call('confirm', **dict(consent, budget=1))
        self.assertFalse(self.send_model.called)
        with self.assertRaises(ValueError):
            self.q.submit(dict(retry_from=self.job, submission_id='2' * 32), 'alice')
        with self.assertRaises(ValueError):
            self.q.submit(dict(retry_from=self.job))

    def test_interruption_only_reads_reservation(self):
        plan = self.call('preview', model='model')
        self.send_model.side_effect = TimeoutError('private-error')
        body = dict(id=plan['id'], snapshot=plan['snapshot'], budget=0.01, confirm=True)
        self.assertEqual(self.call('confirm', **body)['status'], 'unknown')
        self.assertEqual(self.call('confirm', **body)['status'], 'unknown')
        self.assertEqual(self.send_model.call_count, 1)
        self.assertNotIn('private-error', str(self.call('detail')))
