"""Container credentials and minimal probes, without requiring Docker for unit tests."""

import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dataforge import credentials
from tests import test_auth


class CredentialsTests(unittest.TestCase):
    def test_separate_key_required_and_unavailable_keys_not_replaced(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = root / 'keys'
        values = ['fixture-one', 'fixture-two', 'fixture-three']
        with ThreadPoolExecutor(max_workers=3) as pool:
            saved = list(pool.map(lambda v: credentials.protect(v, False, folder), values))
        self.assertEqual([credentials.protect(v, True, folder) for v in saved], values)
        self.assertTrue(all('fixture-' not in v for v in saved))
        if os.name != 'nt':
            self.assertEqual((folder / 'models.key').stat().st_mode & 0o077, 0)
        for value in ('', values[0], saved[0][:-6]):
            with self.assertRaises(ValueError):
                credentials.protect(value, True, folder)
        missing = root / 'missing'
        with self.assertRaises(ValueError):
            credentials.protect(saved[0], True, missing)
        self.assertFalse(missing.exists())
        credentials.protect('different', False, missing)
        with self.assertRaises(ValueError):
            credentials.protect(saved[0], True, missing)
        self.assertEqual(credentials.protect(saved[0], True, folder), values[0])


class ContainerTests(unittest.TestCase):
    setUp = test_auth.LoginTests.setUp
    request = test_auth.LoginTests.request

    def test_probe_only_and_host_validation(self):
        self.assertEqual(json.loads(self.request('/healthz')[0]), {'status': 'ok'})
        self.request('/healthz', headers={'Host': 'server.local'}, status=403)
        self.request('/healthz', headers={'Origin': 'https://other.test'}, status=403)
        self.request('/api/state', status=401)
        self.assertNotIn('container', json.loads(self.request('/api/auth/status')[0]))
