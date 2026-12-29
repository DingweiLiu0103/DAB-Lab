"""Run the synthetic phase-one suite. A skipped path must not turn the CI gate green."""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

SUITES = (
    'test_project_files',
    'test_audit_web.AuditWebTests.test_logout_before_upload_commit_leaves_no_version_or_success_event',
    'test_audit_web.AuditWebTests.test_logout_during_order_copy_rolls_back_data_receipt_and_audit',
    'test_postgres_snapshot',
    'test_asset_questions',
    'test_asset_training',
    'test_order_paths',
    'test_selection',
    'test_selected_etl',
    'test_dolphin_ui',
    'test_etl_projects',
    'test_etl_parts',
    'test_etl',
    'test_pipelines',
)


def main():
    missing = [pkg for pkg in ('skops', 'sklearn', 'torch', 'psycopg') if not importlib.util.find_spec(pkg)]
    if missing:
        raise SystemExit('Missing CPU test dependencies: ' + ', '.join(missing))
    binary = os.getenv('DATAFORGE_TEST_PG_BIN')
    suffix = '.exe' if os.name == 'nt' else ''
    if not binary or not all(
        (Path(binary) / (name + suffix)).is_file() for name in ('initdb', 'pg_ctl', 'postgres')
    ):
        raise SystemExit('Set DATAFORGE_TEST_PG_BIN to an isolated PostgreSQL binary directory.')
    with tempfile.TemporaryDirectory() as temp:
        for key in tuple(os.environ):
            if key.startswith(('DATAFORGE_', 'DAB_', 'PG')):
                del os.environ[key]
        os.environ.update(DATAFORGE_TEST_PG_BIN=binary, DATAFORGE_DATA_DIR=temp, CUDA_VISIBLE_DEVICES='')
        loader = unittest.defaultTestLoader
        suite = unittest.TestSuite()
        for name in SUITES:
            cases = loader.loadTestsFromName('tests.' + name)
            if not cases.countTestCases():
                raise SystemExit('No tests in ' + name)
            suite.addTests(cases)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        if result.skipped or not result.wasSuccessful():
            raise SystemExit('Every order-path regression must execute and pass.')


if __name__ == '__main__':
    main()
