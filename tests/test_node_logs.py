"""Read only signed training events from a bounded local rotation."""

import json
import unittest
from unittest.mock import patch

from dataforge.platform import logs, nodes
from dataforge.training import node_logs
from dataforge.web.auth import Denied
from tests import test_nodes


class Logs(unittest.TestCase):
    send = test_nodes.Nodes.send

    def setUp(self):
        test_nodes.Nodes.setUp(self)
        self.send(0, 'first', 'worker-one')
        self.identity = self.identities[0]
        self.key = self.identity['id']

    def emit(self, job='mine', event='running', instance='first'):
        node_logs.append(
            self.root,
            self.identity,
            instance,
            'worker-one',
            job,
            event,
            dict(
                epoch=4,
                loss=1.5,
                password='sensitive',
                token='hidden',
                args='--private',
                message='Bearer secret',
            ),
        )

    def read(self, **filters):
        return logs.read(self.ctx, self.q, self.pid, self.targets, dict(node=self.key, **filters))

    def test_rotation_paging_resume_and_lost_cursor(self):
        with patch.object(node_logs, 'ROTATE', 1600):
            self.emit(event='started')
            first = self.read()
            self.assertEqual(len(first['items']), 1)
            for _ in range(4):
                self.emit()
            rest = self.read(cursor=first['cursor'])
            self.assertEqual(len(rest['items']), 4)
            self.assertFalse(rest['gap'])
            self.assertEqual(self.read(cursor=rest['cursor'])['items'], [])
            for _ in range(10):
                self.emit()
            self.assertTrue(self.read(cursor=first['cursor'])['gap'])
        for _ in range(65):
            self.emit()
        page = self.read()
        self.assertEqual(len(page['items']), 50)
        self.assertTrue(page['more'])
        self.assertFalse(self.read(cursor=page['cursor'])['more'])

    def test_filters_redaction_and_separate_scope(self):
        self.emit('other')
        self.emit('mine', 'started')
        self.emit('mine', 'failed')
        self.emit('mine', 'running', 'past')
        rows = self.read(host='linux-a', instance='first', job='mine', keyword='fail')
        self.assertEqual(len(rows['items']), 1)
        self.assertEqual(rows['items'][0]['event'], 'failed')
        self.assertEqual(rows['items'][0]['metrics']['epoch'], 4)
        for secret in (
            'sensitive',
            'hidden',
            '--private',
            'Bearer',
            'password',
            'args',
            'other',
            'worker-one',
        ):
            self.assertNotIn(secret, json.dumps(self.read()))
        self.assertEqual(self.read(host='linux-b')['items'], [])
        self.assertEqual(self.read(start=1, end=2)['items'], [])
        self.assertEqual(self.read(keyword='sensitive')['items'], [])
        self.assertEqual(len(self.read(instance='past')['items']), 1)
        with self.assertRaises(Denied):
            logs.read(self.member, self.q, self.pid, self.targets, dict(node=self.key))

    def test_tampering_and_revocation(self):
        self.emit()
        path = self.root / (self.key + '.log')
        path.write_bytes(path.read_bytes().replace(b'running', b'started'))
        with self.assertRaises(ValueError):
            self.read()
        nodes.revoke(self.ctx, self.pid, self.key)
        with self.assertRaises(Denied):
            self.read()
