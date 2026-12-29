"""Opt-in, offline identity migration. Only additive metadata crosses the two databases."""

import hashlib
import json
import re
import sqlite3
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

from . import legacy

VERSION = 1
TARGETS = {'upgrade': ('preparing', 'complete'), 'rollback': ('reverting', 'inactive')}


class Refused(ValueError):
    """A fixed reason code, safe for the operator's terminal."""


@dataclass(frozen=True)
class Marker:
    version: int
    batch: str
    phase: str
    training_digest: str | None


def _marker(db, *, workspace=False):
    if db is None:
        return None
    tables = {row[1] for row in db.execute('PRAGMA main.table_list') if row[2] == 'table'}
    if 'platform_migration' not in tables:
        if 'platform_subjects' in tables:
            raise Refused('invalid_marker')
        return None
    if workspace != ('platform_subjects' in tables):
        raise Refused('different_volumes')
    legacy.require_tables(db, legacy.WORKSPACE if workspace else legacy.TRAINING)
    rows = db.execute('SELECT version,batch,phase,training_digest FROM platform_migration').fetchall()
    if len(rows) != 1:
        raise Refused('invalid_marker')
    marker = Marker(*rows[0])
    if marker.version != VERSION:
        raise Refused('unsupported_version')
    if not re.fullmatch('[0-9a-f]{32}', str(marker.batch)) or (
        marker.training_digest is not None and not re.fullmatch('[0-9a-f]{64}', str(marker.training_digest))
    ):
        raise Refused('invalid_marker')
    return marker


def _write_marker(db, marker):
    db.execute("""CREATE TABLE IF NOT EXISTS platform_migration(
        id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL, batch TEXT NOT NULL,
        phase TEXT NOT NULL, training_digest TEXT)""")
    db.execute(
        'INSERT OR REPLACE INTO platform_migration VALUES(1,?,?,?,?)',
        (marker.version, marker.batch, marker.phase, marker.training_digest),
    )


def _owners(db):
    # The administrator's identity is the single local_admin slot, even after a password reset.
    return {''} | {row[0] for row in db.execute('SELECT username FROM training_members')}


def _check_subjects(db):
    current = dict(db.execute('SELECT owner,subject_id FROM platform_subjects'))
    if set(current) != _owners(db) or len(set(current.values())) != len(current):
        raise Refused('inconsistent_subjects')
    if any(not re.fullmatch('[0-9a-f]{32}', str(value)) for value in current.values()):
        raise Refused('inconsistent_subjects')
    if not db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='trigger' AND name='platform_member_added'"
    ).fetchone():
        raise Refused('inconsistent_subjects')
    return len(current)


def _prepare_subjects(db, first):
    if first:
        db.execute("""CREATE TABLE platform_subjects(
            owner TEXT PRIMARY KEY NOT NULL, subject_id TEXT NOT NULL UNIQUE)""")
    known = {row[0] for row in db.execute('SELECT owner FROM platform_subjects')}
    db.executemany(
        'INSERT INTO platform_subjects VALUES(?,?)',
        ((owner, uuid4().hex) for owner in sorted(_owners(db) - known)),
    )
    # New legacy accounts and their IDs must commit or fail together.
    db.execute("""CREATE TRIGGER platform_member_added AFTER INSERT ON training_members
        BEGIN INSERT INTO platform_subjects VALUES(NEW.username,lower(hex(randomblob(16)))); END""")
    _check_subjects(db)


def _read(path, *, workspace=False):
    if path is None or not path.exists():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=rw', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        marker = _marker(db, workspace=workspace)
        if workspace and marker and marker.phase == 'complete':
            _check_subjects(db)
        return marker


def ensure_ready(workspace: Path, training: Path | None):
    """Check the pair before seed or queue initialization can modify a restored volume."""
    state, jobs = _read(workspace, workspace=True), _read(training)
    if state is None and jobs is None:
        return
    if state is None or state.phase not in ('complete', 'inactive'):
        raise Refused('unfinished_migration')
    if (state.training_digest is not None) != (training is not None) or (training and state != jobs):
        raise Refused('different_volumes')


@contextmanager
def _locked(path):
    with closing(sqlite3.connect(path.resolve(strict=True).as_uri() + '?mode=rw', uri=True, timeout=0)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN IMMEDIATE')
        yield db


def _write_training(jobs, final):
    _write_marker(jobs, final)
    jobs.commit()


def _finish(db, final):
    if not db.in_transaction:
        db.execute('BEGIN IMMEDIATE')
    if _marker(db, workspace=True) != replace(
        final, phase='preparing' if final.phase == 'complete' else 'reverting'
    ):
        raise Refused('batch_changed')
    _write_marker(db, final)
    db.commit()


def change(action: str, workspace: Path, training: Path | None) -> dict:
    pending, target = TARGETS[action]
    if training is not None and workspace.samefile(training):
        raise ValueError('different_files_required')
    # Bind the initially unmarked training file to the intent before the first commit.
    digest = None
    if training and _read(training) is None:
        with training.open('rb') as f:
            digest = hashlib.file_digest(f, 'sha256').hexdigest()

    with _locked(workspace) as db, _locked(training) if training else nullcontext() as jobs:
        state, other = _marker(db, workspace=True), _marker(jobs)
        if (
            action == 'rollback'
            and db.execute("SELECT 1 FROM sqlite_schema WHERE name='team_spaces'").fetchone()
            and db.execute('SELECT 1 FROM team_spaces LIMIT 1').fetchone()
        ):
            raise Refused('shared_projects')
        if action == 'upgrade' and legacy.inventory(db, jobs)['blocked']:
            raise Refused('ownership_blocked')
        if state is None:
            if other is not None or action != 'upgrade':
                raise Refused('unpaired_migration')
            intent = Marker(VERSION, uuid4().hex, pending, digest)
        else:
            if (state.training_digest is not None) != (jobs is not None):
                raise Refused('different_volumes')
            if state.phase not in (pending, 'complete', 'inactive'):
                raise Refused('unfinished_migration')
            intent = replace(state, phase=pending)
            if jobs is not None:
                if other is None:
                    if state.phase != 'preparing' or state.training_digest != digest:
                        raise Refused('different_volumes')
                elif other != state and not (
                    state.phase == pending
                    and other in (replace(state, phase='complete'), replace(state, phase='inactive'))
                ):
                    raise Refused('different_volumes')
            if state.phase == 'complete' or state.phase == 'preparing':
                _check_subjects(db)

        final = replace(intent, phase=target)
        if state != final:
            if state != intent:
                if action == 'upgrade':
                    _prepare_subjects(db, state is None)
                else:
                    # Keep dormant IDs for re-upgrade. No old rows or owner keys are rewritten.
                    db.execute('DROP TRIGGER platform_member_added')
                _write_marker(db, intent if jobs else final)
                db.commit()
            if jobs is not None:
                if other != final:
                    _write_training(jobs, final)
                _finish(db, final)
        subjects = db.execute('SELECT COUNT(*) FROM platform_subjects').fetchone()[0]
        return dict(
            version=VERSION, batch=final.batch, phase=target, subjects=subjects, training=jobs is not None
        )


def main(argv=None):
    parser = legacy.backup_parser(
        'python -m dataforge.platform.migrate',
        '在停写的隔离恢复副本上启用或停用账号映射。命令会修改指定副本，请先保留原始备份。',
        '退出码 0 表示完成，1 表示需要核对归属或批次，2 表示参数或数据库不可用。',
    )
    parser.add_argument('action', choices=list(TARGETS))
    args = parser.parse_args(argv)
    try:
        print(json.dumps(change(args.action, args.workspace_db, args.training_db), sort_keys=True))
    except Refused as err:
        print(json.dumps({'blocked': [str(err)]}))
        return 1
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        print('{"blocked":["invalid_snapshot"]}')
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
