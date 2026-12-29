"""Disposable workspace, no Docker or real model calls in HTTP tests."""

import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from dataforge import storage
from dataforge.models import sft
from dataforge.web.auth import Denied
from tests import test_auth

RUN = 'a' * 64
IMAGE = 'b' * 64
ADAPTER = 'c' * 64


def stage(count=4, run=RUN):
    return sft.stage(
        dict(
            run=run,
            inputs='d' * 64,
            plan=dict(
                r=4,
                lora_alpha=8,
                learning_rate=0.01,
                lora_dropout=0.0,
                seed=73,
                batch_size=4,
                target_modules=['q_proj', 'v_proj'],
                max_steps=16,
                max_length=64,
                gpu_mib=0,
            ),
            data={
                k: dict(sha256='e' * 64, examples=n)
                for k, n in [('train', 16), ('validation', 4), ('test', count)]
            },
        ),
        IMAGE,
        '2099-12-31',
    )


def common():
    return dict(run=RUN, image=IMAGE, device='cpu', gpu_bytes=None, seconds=1.5, cost=None)


def trained():
    return dict(
        common(),
        frozen=True,
        rollback=True,
        reloaded=True,
        updated=True,
        first_loss=4.0,
        last_loss=3.9,
        validation=dict(loss=3.7, samples=4),
        train=dict(samples=16),
        steps=16,
    )


def compared(count=4):
    trials = [
        dict(id=i + 1, base=i < count // 2, adapted=i % 2 == 0, base_ms=5.0, adapted_ms=6.0)
        for i in range(count)
    ]

    def summary(ms):
        return dict(samples=count, passed=count // 2, latency_ms=ms, cost=None, gpu_bytes=None)

    return dict(
        common(),
        adapter=ADAPTER,
        test_sha256='e' * 64,
        decoding='greedy',
        max_new_tokens=32,
        trials=trials,
        base=summary(5),
        adapted=summary(6),
    )


class Jobs(unittest.TestCase):
    request = test_auth.LoginTests.request
    create = test_auth.LoginTests.create
    path = '/api/models/sft'

    def setUp(self):
        test_auth.LoginTests.setUp(self)
        self.cookie = self.create()
        self.origin = {'Origin': f'http://127.0.0.1:{self.port}'}
        stage()

    def call(self, body, status=200):
        raw = self.request(self.path, body, self.cookie, self.origin, status)[0]
        self.assertNotIn(b'private-raw', raw)
        return json.loads(raw)

    def state(self):
        return self.call(dict(action='list'))['jobs'][0]

    def approve(self, action='train'):
        row = self.state()
        body = dict(action=action, run=RUN, revision=row['revision'], confirmed=True)
        self.assertEqual(self.call(body)['status'], 'queued')
        return body

    def test_browser_only_explicit_approval_and_one_worker(self):
        body = dict(action='list')
        self.request(self.path, body, self.cookie, status=403)
        with patch.object(self.accounts, 'principal', return_value=('member', False)):
            self.request(self.path, body, self.cookie, self.origin, status=403)
        self.request(self.path, body, self.cookie, {'Origin': 'https://other.invalid'}, status=403)
        state = self.state()
        self.assertEqual(state['status'], 'ready')
        submit = dict(action='train', run=RUN, revision=state['revision'])
        self.call(submit, 400)
        self.call(dict(submit, confirmed=True, command='bad'), 400)
        self.assertRaises(ValueError, sft.claim, RUN, IMAGE, 'train')
        request = self.approve()
        self.call(request, 409)
        self.assertRaises(ValueError, sft.claim, RUN, '0' * 64, 'train')

        def take(_):
            try:
                return sft.claim(RUN, IMAGE, 'train')
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            winners = [job for job in pool.map(take, range(2)) if job]
        self.assertEqual(len(winners), 1)
        self.assertEqual(self.state()['status'], 'running')
        self.assertNotIn('token', self.state())
        self.assertFalse(sft.stopping(winners[0]))
        self.call(dict(action='cancel', run=RUN, revision=self.state()['revision'], confirmed=True))
        self.assertTrue(sft.stopping(winners[0]))
        sft.finish(winners[0], trained(), ADAPTER)
        self.assertEqual(self.state()['status'], 'cancelled')
        self.assertNotIn('adapter', self.state())
        self.assertRaises(ValueError, sft.finish, winners[0], trained(), ADAPTER)

    def test_cancel_before_pickup_reapproval_and_no_silent_replay(self):
        self.approve()
        cancelled = self.call(
            dict(action='cancel', run=RUN, revision=self.state()['revision'], confirmed=True)
        )
        self.assertEqual(cancelled['status'], 'cancelled')
        self.assertRaises(ValueError, sft.claim, RUN, IMAGE, 'train')
        self.approve()
        job = sft.claim(RUN, IMAGE, 'train')
        sft.finish(job, None)
        self.assertEqual(self.state()['status'], 'failed')
        self.assertRaises(ValueError, sft.claim, RUN, IMAGE, 'train')
        self.assertEqual(stage()['status'], 'failed')

    def test_separate_evaluation_and_paginated_redacted_report(self):
        self.approve()
        job = sft.claim(RUN, IMAGE, 'train')
        sft.finish(job, dict(trained(), path='private-raw'), ADAPTER)
        self.assertEqual(self.state()['status'], 'trained')
        self.assertRaises(ValueError, sft.claim, RUN, IMAGE, 'compare')
        self.approve('compare')
        task = sft.claim(RUN, IMAGE, 'compare')
        result = compared()
        result['trials'][0]['answer'] = 'private-raw'
        for invalid in (
            dict(adapter='0' * 64),
            dict(test_sha256='a' * 64),
            dict(base=dict(result['base'], passed=3)),
            dict(trials=result['trials'][:-1]),
        ):
            self.assertRaises(ValueError, sft.finish, task, dict(result, **invalid))
        sft.finish(task, result)
        self.assertEqual(self.state()['status'], 'completed')
        self.assertNotIn('trials', self.state()['comparison'])
        query = dict(action='report', run=RUN, offset=0)
        page = self.call(query)
        self.assertEqual(len(page['trials']), 4)
        self.assertEqual(page['trials'][1]['base'], True)
        self.assertEqual(page['trials'][1]['adapted'], False)
        self.assertEqual(self.call(dict(query, offset=3))['trials'][0]['id'], 4)
        self.call(dict(query, offset=-1), 400)
        self.assertRaises(ValueError, sft.claim, RUN, IMAGE, 'compare')
        self.assertEqual(stage()['status'], 'completed')

    def train(self):
        self.approve()
        sft.finish(sft.claim(RUN, IMAGE, 'train'), trained(), ADAPTER)

    def change(self, action, status=200):
        return self.call(
            dict(action=action, run=RUN, revision=self.state()['revision'], confirmed=True), status
        )

    def test_operator_verify_is_read_only_and_pinned(self):
        from maintenance import sft_jobs

        with self.assertRaises(ValueError):
            sft.adapter_snapshot(RUN, IMAGE)
        self.train()
        before = self.change('archive')
        with self.assertRaises(ValueError):
            sft.adapter_snapshot(RUN, 'f' * 64)
        snapshot = sft.adapter_snapshot(RUN, IMAGE)
        self.assertEqual(snapshot['adapter'], ADAPTER)
        with tempfile.TemporaryDirectory() as root:
            with patch.object(
                sft_jobs.registry,
                'register',
                return_value=dict(adapter='f' * 64, run=RUN, plan=before['plan']),
            ) as check:
                with self.assertRaises(ValueError):
                    sft_jobs.operate('verify', Path(root), IMAGE, RUN)
                self.assertTrue(check.call_args.kwargs['existing_only'])
            self.assertEqual(list(Path(root).iterdir()), [])
        self.assertEqual(self.state(), before)

    def test_archival_preserves_history_and_rejects_expired_restore(self):
        self.change('archive', 400)
        self.train()
        stale = dict(action='compare', run=RUN, revision=self.state()['revision'], confirmed=True)
        self.assertTrue(self.change('archive')['archived'])
        self.call(stale, 409)
        self.change('archive', 400)
        self.change('compare', 400)
        with patch.object(sft, 'today', return_value='2100-01-01'):
            self.change('restore', 400)
        self.assertFalse(self.change('restore')['archived'])
        self.approve('compare')
        self.change('archive', 400)
        job = sft.claim(RUN, IMAGE, 'compare')
        self.change('archive', 400)
        sft.finish(job, compared())
        before = self.call(dict(action='analysis', run=RUN))
        self.change('archive')
        self.assertEqual(self.call(dict(action='analysis', run=RUN)), before)
        self.assertEqual(len(self.call(dict(action='report', run=RUN, offset=0))['trials']), 4)
        with storage.connect() as db:
            events = db.execute("SELECT action FROM platform_audit WHERE action LIKE 'sft.%' ORDER BY rowid")
            self.assertEqual(
                [row[0] for row in events],
                ['sft.train', 'sft.archive', 'sft.restore', 'sft.compare', 'sft.archive'],
            )

    def completed(self):
        self.train()
        self.approve('compare')
        return sft.finish(sft.claim(RUN, IMAGE, 'compare'), compared())

    def test_serving_needs_live_approval_and_rolls_back_without_reusing_a_session(self):
        self.change('serve', 400)
        self.completed()
        old = self.call(dict(action='analysis', run=RUN))
        self.change('archive')
        self.change('serve', 400)
        self.change('restore')
        self.change('promote', 400)
        pending = self.change('serve')
        self.change('archive', 400)
        self.change('promote', 400)
        self.assertRaises(ValueError, sft.claim_service, RUN, 'e' * 64, pending['revision'])
        worker = sft.claim_service(RUN, IMAGE, pending['revision'])
        self.assertNotIn(worker['token'], json.dumps(self.state()))
        self.assertRaises(ValueError, sft.claim_service, RUN, IMAGE, pending['revision'])
        self.change('promote', 400)
        sft.ready_service(worker)
        mode, rev = sft.service_route(worker)
        self.assertEqual(mode, 'base')
        stale = dict(action='promote', run=RUN, revision=rev, confirmed=True)
        self.call(dict(stale, confirmed=False), 400)
        self.call(stale)
        self.call(stale, 409)
        self.assertEqual(sft.service_route(worker)[0], 'adapted')
        self.change('rollback')
        self.assertEqual(sft.service_route(worker)[0], 'base')
        self.assertNotEqual(sft.service_route(worker)[1], rev)
        self.change('stop')
        self.assertIsNone(sft.service_route(worker))
        again = self.change('serve')
        other = sft.claim_service(RUN, IMAGE, again['revision'])
        sft.close_service(worker)
        sft.ready_service(other)
        self.assertEqual(sft.service_route(other)[0], 'base')
        sft.close_service(other)
        self.assertNotIn('service', self.state())
        self.assertEqual(self.call(dict(action='analysis', run=RUN)), old)
        with storage.connect() as db:
            rows = db.execute("SELECT action FROM platform_audit WHERE action LIKE 'sft.%' ORDER BY rowid")
            self.assertEqual(
                [r[0] for r in rows][-5:],
                ['sft.serve', 'sft.promote', 'sft.rollback', 'sft.stop', 'sft.serve'],
            )

    def test_late_service_response_is_discarded_and_never_retried(self):
        from maintenance import sft_jobs

        self.completed()
        pending = self.change('serve')
        worker = sft.claim_service(RUN, IMAGE, pending['revision'])
        sft.ready_service(worker)
        self.change('promote')

        def late(*args):
            self.change('rollback')
            self.change('promote')
            return dict(role='adapted', tokens=1, text='private-raw')

        stream = Mock(stdin=io.BytesIO())
        with patch.object(sft_jobs, '_line', side_effect=late):
            self.assertEqual(sft_jobs._reply(stream, worker, dict(message='probe')), dict(status='discarded'))
        self.assertEqual(json.loads(stream.stdin.getvalue()), dict(role='adapted', message='probe'))
        for wrong in (dict(role='base', message='private-raw'), dict(message='x' * 4097), dict(message=3)):
            self.assertRaises(ValueError, sft_jobs._reply, stream, worker, wrong)
        self.change('stop')
        self.assertIsNone(sft_jobs._reply(stream, worker, dict(message='private-raw')))
        self.assertNotIn(b'private-raw', stream.stdin.getvalue())
        self.assertNotIn('probe', json.dumps(self.state()))

    def test_unclaimed_expired_session_cannot_block_other_work(self):
        self.completed()
        pending = self.change('serve')
        other = 'f' * 64
        staged = stage(run=other)
        self.call(dict(action='train', run=other, revision=staged['revision'], confirmed=True))
        self.assertRaises(ValueError, sft.claim, other, IMAGE, 'train')
        with patch.object(sft.time, 'time', return_value=pending['service']['until']):
            job = sft.claim(other, IMAGE, 'train')
            self.assertRaises(ValueError, sft.claim_service, RUN, IMAGE, pending['revision'])
        self.assertEqual(job['status'], 'running')

    def test_service_approval_and_active_route_expire(self):
        self.completed()
        pending = self.change('serve')
        with patch.object(sft.time, 'time', return_value=pending['service']['until']):
            self.assertRaises(ValueError, sft.claim_service, RUN, IMAGE, pending['revision'])
        self.change('stop')
        pending = self.change('serve')
        worker = sft.claim_service(RUN, IMAGE, pending['revision'])
        sft.ready_service(worker)
        self.change('promote')
        with patch.object(sft.time, 'time', return_value=pending['service']['until']):
            self.assertIsNone(sft.service_route(worker))
            self.change('promote', 400)
            self.change('stop')
        sft.close_service(worker)

    def test_read_only_report_center(self):
        def index():
            return json.loads(self.request('/api/reports/index', cookie=self.cookie)[0]).get('sft', [])

        query = dict(action='analysis', run=RUN)
        self.train()
        self.call(query, 400)
        self.assertEqual(index(), [])
        self.approve('compare')
        result = compared()
        result['trials'][1]['prompt'] = 'private-raw'
        sft.finish(sft.claim(RUN, IMAGE, 'compare'), result)
        (entry,) = index()
        self.assertEqual(entry['id'], RUN)
        self.assertEqual(set(entry), {'id', 'adapter', 'changed', 'count', 'base', 'adapted'})
        with patch.object(self.accounts, 'principal', return_value=('member', False)):
            self.call(query, 403)
            self.request('/api/reports/index', cookie=self.cookie, status=403)
        self.call(dict(query, command='bad'), 400)
        report = self.call(query)
        self.assertEqual(report['sft']['adapter'], ADAPTER)
        (group,) = report['groups']
        self.assertTrue(group['complete'])
        (pair,) = group['pairs']
        self.assertEqual([pair[k] for k in ('wins', 'losses', 'ties')], [1, 1, 2])
        base, adapted = group['models']
        self.assertEqual(base['avg_seconds'], 0.005)
        self.assertIsNone(base['cost'])
        self.assertEqual(adapted['questions'][0]['latency_ms'], 6)
        self.assertEqual(adapted['questions'][1]['scores'], [0])
        self.assertEqual(self.state()['status'], 'completed')
        with storage.connect() as db:
            db.execute("UPDATE sft_runs SET trials=json_set(trials,'$[0].id',3)")
        self.call(query, 400)

    def test_pages_and_audited_approvals(self):
        with storage.connect() as db:
            db.execute('DELETE FROM sft_runs')
        stage(26)
        body = self.approve()
        self.call(body, 409)
        sft.finish(sft.claim(RUN, IMAGE, 'train'), trained(), ADAPTER)
        self.approve('compare')
        sft.finish(sft.claim(RUN, IMAGE, 'compare'), compared(26))
        first = self.call(dict(action='report', run=RUN, offset=0))
        self.assertEqual(len(first['trials']), 25)
        last = self.call(dict(action='report', run=RUN, offset=first['next_offset']))
        self.assertEqual(last['previous_offset'], 0)
        self.assertIsNone(last['next_offset'])
        self.assertEqual([row['id'] for row in last['trials']], [26])
        with storage.connect() as db:
            events = db.execute(
                "SELECT actor,action,target FROM platform_audit WHERE action LIKE 'sft.%' ORDER BY rowid"
            )
            self.assertEqual(
                [tuple(row) for row in events],
                [('test-user', 'sft.train', RUN), ('test-user', 'sft.compare', RUN)],
            )

    def test_lost_process_requires_cancellation_and_absent_container(self):
        from maintenance import sft_jobs

        self.approve()
        job = sft.claim(RUN, IMAGE, 'train')
        with self.assertRaises(ValueError):
            sft_jobs.reconcile(RUN, IMAGE)
        self.call(dict(action='cancel', run=RUN, revision=self.state()['revision'], confirmed=True))
        with patch.object(sft_jobs, 'docker', return_value='existing-container'):
            with self.assertRaises(ValueError):
                sft_jobs.reconcile(RUN, IMAGE)
        self.assertEqual(self.state()['status'], 'cancelling')
        with patch.object(sft_jobs, 'docker', return_value='') as inspect:
            self.assertEqual(sft_jobs.reconcile(RUN, IMAGE)['status'], 'cancelled')
            self.assertIn(job['token'], str(inspect.call_args))
        self.approve()
        new = sft.claim(RUN, IMAGE, 'train')
        self.assertRaises(ValueError, sft.finish, job, trained(), ADAPTER)
        self.assertFalse(sft.stopping(new))

    def test_report_rejects_non_finite_and_reordered_metrics(self):
        self.approve()
        sft.finish(sft.claim(RUN, IMAGE, 'train'), trained(), ADAPTER)
        self.approve('compare')
        job = sft.claim(RUN, IMAGE, 'compare')
        for field, bad in (('id', 2), ('base', 1), ('adapted_ms', float('inf')), ('base_ms', float('nan'))):
            result = compared()
            result['trials'][0][field] = bad
            self.assertRaises(ValueError, sft.finish, job, result)
        self.assertEqual(self.state()['status'], 'running')
        self.assertEqual(sft.finish(job, compared())['status'], 'completed')

    def test_expired_approval_and_revoked_session(self):
        from dataforge.platform.access import ProjectContext

        ctx = ProjectContext('admin', True, False)
        body = dict(action='train', run=RUN, revision=self.state()['revision'], confirmed=True)
        with self.assertRaises(Denied):
            sft.request(ctx, body, current=lambda: False)
        with patch.object(sft, 'today', return_value='2100-01-01'):
            self.call(body, 400)
        self.assertEqual(self.state()['status'], 'ready')
        self.approve()
        with patch.object(sft, 'today', return_value='2100-01-01'):
            self.assertRaises(ValueError, sft.claim, RUN, IMAGE, 'train')
