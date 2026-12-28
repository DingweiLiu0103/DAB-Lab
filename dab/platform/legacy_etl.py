"""Inventory private administrator receipts without loading CSVs or binding configuration."""

import re
import sqlite3
from collections import Counter

from .legacy_schema import require_tables

DIGEST = re.compile('[0-9a-f]{64}')


def inspect_etl(db: sqlite3.Connection, jobs: sqlite3.Connection | None, blocked: set[str]) -> dict | None:
    tables = {row[1].lower() for row in db.execute('PRAGMA main.table_list')}
    tables &= {'etl_runs', 'etl_snapshots', 'etl_bindings'}
    if not tables:
        return None
    required = {'etl_runs': {'id', 'record'}, 'etl_snapshots': {'sha256', 'data'}}
    if 'etl_bindings' in tables:
        required['etl_bindings'] = {'ident', 'record'}
    require_tables(db, required)
    bindings = None
    if 'etl_bindings' in tables:
        bindings = db.execute('SELECT count(*) FROM etl_bindings').fetchone()[0]
    issues = Counter()
    snapshots = 0
    for (key,) in db.execute('SELECT sha256 FROM etl_snapshots'):
        snapshots += 1
        if not isinstance(key, str) or not DIGEST.fullmatch(key):
            issues['invalid_snapshot_key'] += 1
    runs = 0
    # Count broken links per receipt. Multiple attempts can legitimately share one snapshot.
    for state, digest, dataset, scenario in db.execute("""
        SELECT json_extract(record,'$.state'), json_extract(record,'$.sha256'),
               json_extract(record,'$.dataset_id'), json_extract(record,'$.scenario_id')
        FROM etl_runs
    """):
        runs += 1
        if not isinstance(state, str) or not state:
            raise sqlite3.DatabaseError('invalid_receipt')
        if state != 'ready' and digest is None and dataset is None and scenario is None:
            continue
        if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            issues['invalid_digest'] += 1
        elif not db.execute('SELECT 1 FROM etl_snapshots WHERE sha256=?', (digest,)).fetchone():
            issues['missing_snapshot'] += 1
        if scenario is not None:
            if (
                not isinstance(scenario, str)
                or not scenario
                or not db.execute(
                    "SELECT 1 FROM objects WHERE kind='scenarios' AND id=?", (scenario,)
                ).fetchone()
            ):
                issues['missing_scenario'] += 1
        if dataset is None:
            continue
        if jobs is None:
            issues['unchecked_dataset'] += 1
        elif not isinstance(dataset, str) or not dataset:
            issues['missing_dataset'] += 1
        else:
            row = jobs.execute('SELECT owner,kind,sha256 FROM datasets WHERE id=?', (dataset,)).fetchone()
            if row is None:
                issues['missing_dataset'] += 1
            elif tuple(row) != ('', 'csv', digest):
                issues['dataset_mismatch'] += 1
    if issues:
        blocked.add('etl_references')
    return dict(runs=runs, snapshots=snapshots, bindings=bindings, issues=dict(issues))
