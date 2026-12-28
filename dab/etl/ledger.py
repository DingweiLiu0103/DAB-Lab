"""Workspace receipts, idempotency keys and content-addressed CSV snapshots."""

import hashlib
import json

from dab import storage as s


def init():
    with s.connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS etl_runs(
            id TEXT PRIMARY KEY, batch TEXT NOT NULL, attempt INTEGER NOT NULL,
            revision INTEGER NOT NULL, record TEXT NOT NULL, UNIQUE(batch,attempt));
        CREATE TABLE IF NOT EXISTS etl_snapshots(sha256 TEXT PRIMARY KEY, data BLOB NOT NULL);
        """)


def public(run):
    return {key: value for key, value in run.items() if key not in ('batch', 'binding', 'revision')}


def listing(offset):
    if type(offset) is not int or not 0 <= offset < 2**31:
        raise ValueError('无效页码')
    with s.connect() as db:
        records = db.execute(
            'SELECT record FROM etl_runs ORDER BY rowid DESC LIMIT 21 OFFSET ?', (offset,)
        ).fetchall()
    return dict(runs=[public(json.loads(r[0])) for r in records[:20]], more=len(records) > 20, offset=offset)


def load(ident):
    with s.connect() as db:
        row = db.execute('SELECT record FROM etl_runs WHERE id=?', (ident,)).fetchone()
    if not row:
        raise ValueError('批次不存在')
    return json.loads(row[0])


def latest(batch):
    with s.connect() as db:
        row = db.execute(
            'SELECT record FROM etl_runs WHERE batch=? ORDER BY attempt DESC LIMIT 1', (batch,)
        ).fetchone()
    return json.loads(row[0]) if row else None


def reserve(run):
    with s.connect() as db:
        return (
            db.execute(
                'INSERT OR IGNORE INTO etl_runs VALUES(?,?,?,?,?)',
                (run['id'], run['batch'], run['attempt'], run['revision'], json.dumps(run)),
            ).rowcount
            == 1
        )


def update(run, *, snapshot=None, draft=None):
    revision = run['revision']
    run.update(revision=revision + 1, updated_at=s.now())
    with s.connect() as db:
        if not db.execute(
            'UPDATE etl_runs SET revision=?,record=? WHERE id=? AND revision=?',
            (revision + 1, json.dumps(run), run['id'], revision),
        ).rowcount:
            raise ValueError('批次已更新，请重新查看原记录')
        if snapshot is not None:
            db.execute('INSERT OR IGNORE INTO etl_snapshots VALUES(?,?)', (run['sha256'], snapshot))
        if draft is not None:
            db.execute(
                'INSERT INTO objects VALUES(?,?,?)',
                ('scenarios', draft['id'], json.dumps(draft, ensure_ascii=False)),
            )
    return public(run)


def read(run):
    with s.connect() as db:
        row = db.execute('SELECT data FROM etl_snapshots WHERE sha256=?', (run['sha256'],)).fetchone()
    if not row or hashlib.sha256(row[0]).hexdigest() != run['sha256']:
        raise ValueError('已保存的快照不存在或校验失败')
    return row[0]
