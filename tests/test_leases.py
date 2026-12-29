"""Two independent CPU agents, each with only a ticket and its own exchange directory."""

import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from dataforge import storage
from dataforge.assets import files
from dataforge.platform import leases, nodes, tasks, usage
from dataforge.training import cpu_node
from dataforge.web.auth import Denied
from tests import test_project_files


class Leases(unittest.TestCase):
    request = test_project_files.ProjectFiles.request
    reviewed = test_project_files.ProjectFiles.reviewed

    def setUp(self):
        test_project_files.ProjectFiles.setUp(self)
        self.root = storage.DATA / 'exchange'
        self.tickets = []
        self.workers = []
        for i in range(2):
            path = storage.DATA / f'ticket{i}'
            key = nodes.issue(self.ctx, self.pid, 'cpu', path)
            ticket = json.loads(path.read_text())
            self.tickets.append(ticket)
            folder = self.root / key
            folder.mkdir(parents=True)
            self.workers.append(cpu_node.Agent(folder, ticket, 128 + i))
        self.a, self.b = self.workers
        self.version = self.save()

    def save(self, **kw):
        body = self.reviewed(
            data=b'order,amount\nprivate-order-A,10\nprivate-order-B,20\nprivate-order-C,30\n'
        )
        if kw:
            body.update(kw)
            body['review'] = files.preview(self.ctx, body)['review']
        return files.save(self.ctx, body)['version_id']

    def submit(self):
        return leases.submit(self.ctx, self.pid, self.version, 'amount')

    def tick(self):
        leases.tick(self.ctx, self.pid, self.root)

    def job(self, key):
        return leases.status(self.ctx, self.pid, key)

    def test_two_real_agents_with_no_control_database(self):
        leases.manage(self.ctx, self.pid, 'quota', 2)
        keys = [self.submit() for _ in range(2)]
        procs = []
        try:
            for i, ticket in enumerate(self.tickets):
                folder = self.root / ticket['id']
                procs.append(
                    subprocess.Popen(
                        [
                            sys.executable,
                            '-I',
                            str(Path(cpu_node.__file__).resolve()),
                            '--identity',
                            str(storage.DATA / f'ticket{i}'),
                            '--folder',
                            str(folder),
                            '--memory-mib',
                            '128',
                            '--once',
                        ],
                        cwd=folder,
                        env={
                            k: v
                            for k, v in os.environ.items()
                            if k.upper() in ('SYSTEMROOT', 'TEMP', 'TMP', 'PATH')
                        },
                    )
                )
            end = time.monotonic() + 14
            offers = set()
            while time.monotonic() < end:
                self.tick()
                for path in self.root.rglob('*.json'):
                    raw = path.read_bytes()
                    self.assertNotIn(b'private-order-', raw)
                    if path.name == 'offer.json':
                        offers.add(path.parent.name)
                        self.assertEqual(json.loads(raw)[0]['values'], [10, 20, 30])
                if all(self.job(k)['status'] == 'done' for k in keys):
                    break
                time.sleep(0.1)
            self.assertEqual({self.job(k)['node'] for k in keys}, {t['id'] for t in self.tickets})
            for k in keys:
                self.assertEqual(self.job(k)['result']['mean'], 20)
            self.assertFalse(list(self.root.rglob('*.sqlite')))
            self.assertEqual(offers, {t['id'] for t in self.tickets})
            self.assertEqual([p.wait(3) for p in procs], [0, 0])
        finally:
            for p in procs:
                if p.poll() is None:
                    p.kill()
                    p.wait()
        rows = tasks.listing(self.ctx, None, self.pid)['tasks']
        self.assertEqual({r['id'] for r in rows if r['kind'] == 'cpu'}, set(keys))
        self.assertEqual(usage.report(self.ctx, None, self.pid)['totals']['attempts'], 2)

    def test_timeout_takeover_duplicate_completion_and_stale_answer(self):
        key = self.submit()
        self.b.step()
        self.tick()
        self.b.step()
        self.assertEqual(self.job(key)['attempt'], 1)
        with patch('time.time', return_value=time.time() + 17):
            self.a.step()
            self.tick()
            self.assertEqual(self.job(key)['attempt'], 2)
            late = dict(self.b.answer, result=dict(mean=999, low=999, high=999))
            cpu_node.send(
                self.b.folder,
                'heartbeat.json',
                self.b.ticket['secret'],
                dict(
                    id=self.b.ticket['id'],
                    instance=self.b.instance,
                    stamp=int(time.time() * 1e6),
                    capability=self.b.capability,
                    memory=128,
                    answer=late,
                ),
            )
            self.tick()
            self.assertEqual(self.job(key)['status'], 'running')
            self.a.step()
            self.tick()
            result = self.job(key)
            self.assertEqual(result['status'], 'done')
            self.assertEqual(result['result']['mean'], 20)
            self.assertEqual(result['node'], self.tickets[0]['id'])
            self.tick()
            self.assertEqual(result, self.job(key))
        self.assertEqual(usage.report(self.ctx, None, self.pid)['totals']['attempts'], 2)

    def test_capacity_quota_drain_and_cancel_fence(self):
        x, y = self.submit(), self.submit()
        self.a.step()
        self.b.step()
        self.tick()
        self.assertEqual(self.job(x)['node'], self.tickets[1]['id'])
        self.assertEqual(self.job(y)['status'], 'queued')
        leases.manage(self.ctx, self.pid, 'drain', self.tickets[1]['id'])
        self.b.step()
        self.tick()
        self.assertEqual(self.job(x)['status'], 'done')
        self.assertEqual(self.job(y)['node'], self.tickets[0]['id'])
        self.a.step()
        leases.manage(self.ctx, self.pid, 'cancel', y)
        self.tick()
        self.assertEqual(self.job(y)['status'], 'cancelled')
        self.assertIsNone(self.job(y)['result'])
        self.assertFalse(list(self.root.rglob('offer.json')))

    def test_wrong_capability_low_memory_and_revoked_identity(self):
        x = self.submit()
        self.a.memory = 1
        self.a.step()
        self.b.capability = 'other'
        self.b.step()
        self.tick()
        self.assertEqual(self.job(x)['status'], 'queued')
        self.a.memory = 100
        self.a.step()
        self.tick()
        self.assertEqual(self.job(x)['status'], 'running')
        nodes.revoke(self.ctx, self.pid, self.tickets[0]['id'])
        self.a.step()
        self.tick()
        self.assertEqual(self.job(x)['status'], 'queued')

    def test_crash_after_commit_reuses_same_attempt_and_ignores_unrelated_answer(self):
        key = self.submit()
        self.a.step()
        with patch.object(cpu_node, 'send', side_effect=OSError):
            with self.assertRaises(OSError):
                self.tick()
        self.tick()
        self.assertEqual(self.job(key)['attempt'], 1)
        self.a.step()
        path = self.a.folder / 'heartbeat.json'
        report = cpu_node.receive(self.a.folder, path.name, self.a.ticket['secret'])
        report['answer']['lease'] = 'wrong'
        cpu_node.send(self.a.folder, path.name, self.a.ticket['secret'], report)
        self.tick()
        self.assertEqual(self.job(key)['status'], 'running')
        self.a.step()
        self.tick()
        self.assertEqual(self.job(key)['status'], 'done')
        self.assertEqual(self.job(key)['attempt'], 1)

    def test_no_egress_expiry_or_member_dispatch(self):
        with self.assertRaises(Denied):
            leases.tick(self.member, self.pid, self.root)
        for kw in [dict(retain_days=1), dict(policies=dict(amount=dict(egress=False)))]:
            self.version = self.save(**kw)
            with self.assertRaises(Denied):
                self.submit()
