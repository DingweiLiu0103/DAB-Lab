"""Migration checks use disposable paths and never read the user's workspace."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dataforge import env
from dataforge.paths import ROOT, runtime_dir
from provision import managed


class DataForgeMigration(unittest.TestCase):
    def test_external_store_survives_rename(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(Path, 'is_dir', return_value=False) as exists:
            self.assertEqual(env.database_home(), Path(r'F:\data-forge\bf0751f801da'))
            exists.return_value = True
            self.assertEqual(env.database_home(), Path(r'F:\DAB-Lab\bf0751f801da'))
            os.environ['DAB_LAB_HOME'] = 'original'
            self.assertEqual(env.database_home(), Path('original'))
            os.environ['DATAFORGE_HOME'] = 'chosen'
            self.assertEqual(env.database_home(), Path('chosen'))

    def test_repository_links(self):
        for name in ('README.md', 'README_en.md', 'static/index.html', 'static/login.html'):
            source = (ROOT / name).read_text(encoding='utf-8')
            self.assertIn('github.com/DingweiLiu0103/data-forge', source)
            self.assertNotIn('github.com/DingweiLiu0103/DAB-Lab', source)

    def test_provisioning_child_does_not_inherit_either_set_of_secrets(self):
        secrets = {
            prefix + suffix: 'synthetic'
            for prefix in ('DAB_', 'DATAFORGE_')
            for suffix in ('API_KEY', 'MONGO_URI', 'POSTGRES_DSN')
        }
        with patch.dict(os.environ, secrets), patch.object(managed.subprocess, 'run') as run:
            managed.command('postgres', 'start')
            self.assertTrue(secrets.keys().isdisjoint(run.call_args.kwargs['env']))
            self.assertEqual(os.environ['DAB_API_KEY'], 'synthetic')

    def test_existing_environment_and_explicit_overrides(self):
        with patch.dict(os.environ, {}, clear=True):
            os.environ.update(DAB_API_KEY='mock', DAB_LAB_HOME='legacy', DAB_POSTGRES_DSN='local')
            self.assertEqual(env.get('DATAFORGE_HOME'), 'legacy')
            self.assertEqual(env.required('DATAFORGE_API_KEY'), 'mock')
            self.assertNotIn('DATAFORGE_API_KEY', os.environ)
            os.environ.update(DATAFORGE_API_KEY='', DATAFORGE_POSTGRES_DSN='updated')
            self.assertEqual(env.get('DATAFORGE_API_KEY'), '')
            self.assertEqual(env.get('DAB_POSTGRES_DSN'), 'updated')
            self.assertIsNone(env.get('DATAFORGE_ETL_CONFIG'))
            with self.assertRaises(KeyError):
                env.required('DATAFORGE_ETL_CONFIG')

    def test_container_defaults_never_mask_an_existing_workspace(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True):
            root = Path(folder).resolve()
            os.environ['DATAFORGE_DEFAULT_DATA_DIR'] = str(root / 'default')
            self.assertEqual(runtime_dir(), root / 'default')
            os.environ['DAB_DATA_DIR'] = str(root / 'existing')
            self.assertEqual(runtime_dir(), root / 'existing')
            os.environ['DATAFORGE_DATA_DIR'] = str(root / 'chosen')
            self.assertEqual(runtime_dir(), root / 'chosen')
            self.assertFalse(list(root.iterdir()))

    def test_old_and_new_imports_share_state(self):
        for first, second in (('dab', 'dataforge'), ('dataforge', 'dab')):
            with self.subTest(first=first), tempfile.TemporaryDirectory() as folder:
                variables = {k: v for k, v in os.environ.items() if not k.startswith(('DAB_', 'DATAFORGE_'))}
                variables['DAB_DATA_DIR'] = folder
                code = f"""
import {first}.storage, {second}.storage
import {first}.evaluation.engine, {second}.evaluation.engine
from pathlib import Path
import os
assert dab.storage is dataforge.storage
assert dab.evaluation.engine is dataforge.evaluation.engine
assert dataforge.storage.DATA == Path(os.environ['DAB_DATA_DIR']).resolve()
"""
                subprocess.run([sys.executable, '-c', code], cwd=ROOT, env=variables, check=True, timeout=30)
                subprocess.run(
                    [sys.executable, '-m', first + '.reports.demo', '--help'],
                    cwd=ROOT,
                    env=variables,
                    stdout=subprocess.DEVNULL,
                    check=True,
                    timeout=30,
                )
