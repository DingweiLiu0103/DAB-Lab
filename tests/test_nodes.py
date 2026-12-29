"""Two synthetic reporters and a real temporary queue. Never contact an SSH server."""

import json
import os
import unittest
from unittest.mock import patch

from dataforge import storage
from dataforge.platform import nodes
from dataforge.training import node_report
from dataforge.web.auth import Denied
from tests import test_project_files


class Nodes(unittest.TestCase):
    def setUp(self):
        test_project_files.ProjectFiles.setUp(self, training=True)
        self.root = storage.DATA / 'reports'
        self.root.mkdir()
        self.enterContext(patch.dict(os.environ, DATAFORGE_NODE_REPORT_DIR=str(self.root)))
        self.identities = []
        self.targets = [dict(id='linux-a', fingerprint='SHA256:' + 'A' * 43, sftp_only=False)]
        self.info = dict(cpus=2, memory=1024, gpu='synthetic', gpu_uuid='device-1', torch='1.0')
        for i in range(2):
            out = storage.DATA / f'ticket-{i}'
            nodes.issue(
                self.ctx,
                self.pid,
                'same',
                out,
                ttl=300,
                target='linux-a' if not i else None,
                fingerprint=self.targets[0]['fingerprint'] if not i else None,
            )
            self.identities.append(json.loads(out.read_text()))
        self.q.heartbeat('worker-one', self.info)
        with self.q.open(True) as db:
            for key, owner, status in [
                ('mine', '', 'queued'),
                ('other', 'alice', 'queued'),
                ('done', '', 'done'),
            ]:
                db.execute(
                    "INSERT INTO jobs(id,owner,status,config) VALUES(?,?,?,'{}')", (key, owner, status)
                )
        self.assertEqual(self.q.claim('worker-one'), 'mine')

    def send(self, n, instance, token):
        node_report.publish(self.root, self.identities[n], instance, token, self.info)

    def listing(self, targets=None):
        items = nodes.listing(self.ctx, self.q, self.pid, self.targets if targets is None else targets)[
            'nodes'
        ]
        return {n['id']: n for n in items}

    def test_same_name_separate_leases_reconnect_and_identity_expiry(self):
        a, b = [i['id'] for i in self.identities]
        self.send(0, 'first', 'worker-one')
        self.send(1, 'second', 'unrelated')
        items = self.listing()
        self.assertEqual(len(items), 2)
        self.assertEqual(items[a]['jobs'], ['mine'])
        self.assertTrue(items[a]['worker'])
        self.assertEqual(items[b]['jobs'], [])
        self.assertEqual(items[a]['management'], 'verified')
        self.assertEqual(items[b]['management'], 'unbound')
        self.assertEqual(items[a]['resources']['memory'], 1024)
        self.assertNotIn('worker-one', str(items))
        self.assertNotIn(self.identities[0]['secret'], str(items))
        self.send(0, 'restart', 'worker-one')
        self.assertEqual(self.listing()[a]['instance'], 'restart')
        with patch('time.time', return_value=self.identities[0]['expires'] + 1):
            item = self.listing()[a]
            self.assertEqual(item['status'], 'expired')
            self.assertFalse(item['jobs'])
            with self.assertRaises(ValueError):
                self.send(0, 'restart', 'worker-one')

    def test_management_unknown_or_sftp_and_untrusted_assignment(self):
        a, b = [i['id'] for i in self.identities]
        self.send(0, 'first', 'worker-one')
        for targets in (
            [],
            [dict(self.targets[0], id='linux-b')],
            [dict(self.targets[0], fingerprint='changed')],
        ):
            self.assertEqual(self.listing(targets)[a]['management'], 'unverified')
        self.assertEqual(self.listing([dict(self.targets[0], sftp_only=True)])[a]['management'], 'sftp')
        self.send(1, 'second', 'worker-one')
        self.assertFalse(any(r['jobs'] for r in self.listing().values()))
        with self.assertRaises(Denied):
            nodes.listing(self.member, self.q, self.pid, [])
        nodes.revoke(self.ctx, self.pid, b)
        self.assertEqual(self.listing()[a]['jobs'], ['mine'])
        self.assertEqual(self.listing()[b]['status'], 'revoked')

    def test_tampering_old_report_and_replay_rejected(self):
        a = self.identities[0]['id']
        path = self.root / (a + '.json')
        self.send(0, 'original', 'worker-one')
        original = path.read_bytes()
        self.send(0, 'new', 'worker-one')
        self.assertEqual(self.listing()[a]['instance'], 'new')
        path.write_bytes(original)
        self.assertEqual(self.listing()[a]['status'], 'unverified')
        self.send(0, 'new', 'worker-one')
        data = json.loads(path.read_bytes())
        data['report']['instance'] = 'spoofed'
        path.write_text(json.dumps(data))
        self.assertEqual(self.listing()[a]['status'], 'unverified')
        self.assertNotIn('spoofed', str(self.listing()))
        self.send(0, 'new', 'worker-one')
        with patch('time.time', return_value=self.identities[0]['expires'] - 10):
            self.assertEqual(self.listing()[a]['status'], 'offline')
