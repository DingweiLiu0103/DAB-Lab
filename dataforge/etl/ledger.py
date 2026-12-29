"""Workspace receipts, idempotency keys and content-addressed CSV snapshots."""

import hashlib
import json
from datetime import date

from dataforge import storage as s

GROUPS = {
    'active': ('pending', 'running', 'stopping'),
    'attention': ('unknown', 'paused', 'invalid', 'failed', 'conflict'),
    'ready': ('ready',),
    'closed': ('cancelled', 'discarded'),
}


def init():
    with s.connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS etl_bindings(
            origin TEXT, code INTEGER, ident TEXT UNIQUE, record TEXT NOT NULL, PRIMARY KEY(origin,code));
        CREATE TABLE IF NOT EXISTS etl_runs(
            id TEXT PRIMARY KEY, batch TEXT NOT NULL, attempt INTEGER NOT NULL,
            revision INTEGER NOT NULL, record TEXT NOT NULL, UNIQUE(batch,attempt));
        CREATE INDEX IF NOT EXISTS etl_runs_by_binding ON etl_runs(json_extract(record, '$.binding'));
        CREATE TABLE IF NOT EXISTS etl_checks(
            binding TEXT, day TEXT, actor TEXT, proof TEXT, attempt INTEGER, result TEXT, created TEXT);
        CREATE INDEX IF NOT EXISTS etl_checks_by_day ON etl_checks(binding,day);
        CREATE INDEX IF NOT EXISTS etl_runs_by_day ON etl_runs(
            json_extract(record,'$.project'),json_extract(record,'$.code'),json_extract(record,'$.date'));
        CREATE TABLE IF NOT EXISTS etl_snapshots(sha256 TEXT PRIMARY KEY, data BLOB NOT NULL);
        """)


def public(run, workflows=None):
    result = {
        key: value for key, value in run.items() if key not in ('batch', 'binding', 'revision', 'contract')
    }
    if workflows is not None and run['binding'] not in workflows:
        result['historical'] = True
    return result


def _summary(db, binding):
    row = db.execute(
        """SELECT id, json_extract(record, '$.date') AS date, json_extract(record, '$.state') AS state,
                  json_extract(record, '$.instance') AS instance
           FROM etl_runs WHERE json_extract(record, '$.binding') = ? ORDER BY rowid DESC LIMIT 1""",
        (binding,),
    ).fetchone()
    return dict(row) if row else None


def _workflow(flow, latest):
    fields = (
        'id',
        'version',
        'name',
        'columns',
        'header',
        'key',
        'min_rows',
        'max_rows',
        'definition',
        'native',
        'format',
    )
    data = {k: flow[k] for k in fields if k in flow}
    return dict(data, code=str(flow['code']), latest=latest)


def check_search(day=None, group=None):
    if day is not None:
        try:
            if date.fromisoformat(day).isoformat() != day:
                raise ValueError
        except (ValueError, TypeError):
            raise ValueError('无效的业务日期') from None
    if group is not None and (not isinstance(group, str) or group not in GROUPS):
        raise ValueError('无效的批次状态')


def listing(offset, binding=None, *, workflows=None, day=None, group=None):
    if type(offset) is not int or not 0 <= offset < 2**31:
        raise ValueError('无效页码')
    check_search(day, group)
    query = 'SELECT record FROM etl_runs'
    terms, params = ["json_extract(record,'$.workspace_project') IS NULL"], []
    # Keep the binding expression identical to the index and bind all input values.
    for key, value in (('binding', binding), ('date', day)):
        if value is not None:
            terms.append(f"json_extract(record, '$.{key}') = ?")
            params.append(value)
    if group is not None:
        states = GROUPS[group]
        terms.append("json_extract(record, '$.state') IN (" + ','.join('?' for _ in states) + ')')
        params.extend(states)
    if terms:
        query += ' WHERE ' + ' AND '.join(terms)
    with s.connect() as db:
        db.execute('BEGIN')
        records = db.execute(query + ' ORDER BY rowid DESC LIMIT 21 OFFSET ?', [*params, offset]).fetchall()
        result = dict(
            runs=[public(json.loads(r[0]), workflows) for r in records[:20]],
            more=len(records) > 20,
            offset=offset,
        )
        if workflows is not None:
            result['workflows'] = [_workflow(flow, _summary(db, key)) for key, flow in workflows.items()]
    return result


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


def reserve(run, *, guard=None):
    with s.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if guard:
            guard(db, run)
        if (
            run.get('contract')
            and not db.execute('SELECT 1 FROM etl_bindings WHERE ident=?', (run['workflow'],)).fetchone()
        ):
            raise ValueError('绑定已变化，请刷新后重新核对')
        return (
            db.execute(
                'INSERT OR IGNORE INTO etl_runs VALUES(?,?,?,?,?)',
                (run['id'], run['batch'], run['attempt'], run['revision'], json.dumps(run)),
            ).rowcount
            == 1
        )


class Changed(ValueError):
    pass


def claim_native(run):
    # Serialize a native arrival against the browser's UNIQUE(batch,attempt) reservation.
    with s.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT 1 FROM etl_bindings WHERE ident=?', (run['workflow'],)).fetchone():
            return
        if db.execute('SELECT 1 FROM etl_runs WHERE id=?', (run['id'],)).fetchone():
            return
        other = db.execute(
            'SELECT id FROM etl_runs WHERE batch=? ORDER BY attempt DESC LIMIT 1', (run['batch'],)
        ).fetchone()
        if other:
            run.update(
                state='conflict',
                batch='conflict-' + run['id'],
                conflict=other[0],
                message='同版本、同业务日期已有批次，本次保留实例记录，不重复接收',
            )
        db.execute('INSERT INTO etl_runs VALUES(?,?,?,?,?)', (run['id'], run['batch'], 1, 1, json.dumps(run)))


def pending():
    with s.connect() as db:
        return [
            json.loads(row[0])
            for row in db.execute('''
            SELECT record FROM etl_runs
            WHERE json_extract(record,'$.workspace_project') IS NULL
              AND json_extract(record,'$.state') IN ('pending','running','stopping','unknown','paused','invalid')
              AND COALESCE(json_extract(record,'$.suspended'),0)=0
              AND COALESCE(json_extract(record,'$.retry_at'),0)<=unixepoch()
              AND (json_extract(record,'$.state')<>'unknown' OR
                   julianday('now')-julianday(json_extract(record,'$.created_at'))>10.0/86400)
            ORDER BY json_extract(record,'$.updated_at'),rowid LIMIT 12''')
        ]


def update(run, *, snapshot=None, draft=None, stream=None):
    revision = run['revision']
    run.update(revision=revision + 1, updated_at=s.now())
    with s.connect() as db:
        if not db.execute(
            'UPDATE etl_runs SET revision=?,record=? WHERE id=? AND revision=?',
            (revision + 1, json.dumps(run), run['id'], revision),
        ).rowcount:
            raise Changed('批次已更新，请重新查看原记录')
        if stream is not None:
            from . import parts

            parts.publish(db, run, stream)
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


def bindings(origin):
    with s.connect() as db:
        return [
            json.loads(r[0])
            for r in db.execute('SELECT record FROM etl_bindings WHERE origin=? ORDER BY rowid', (origin,))
        ]


def bind(origin, flow, previous):
    with s.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        old = db.execute(
            'SELECT ident FROM etl_bindings WHERE origin=? AND code=?', (origin, flow['code'])
        ).fetchone()
        if (old[0] if old else '') != previous:
            raise ValueError('绑定已更新，请刷新后再确认')
        if (
            not old
            and db.execute('SELECT COUNT(*) FROM etl_bindings WHERE origin=?', (origin,)).fetchone()[0] >= 32
        ):
            raise ValueError('最多新增 32 个流程绑定')
        db.execute(
            'INSERT OR REPLACE INTO etl_bindings VALUES(?,?,?,?)',
            (origin, flow['code'], flow['id'], json.dumps(flow)),
        )


def unbind(origin, ident):
    with s.connect() as db:
        if not db.execute('DELETE FROM etl_bindings WHERE origin=? AND ident=?', (origin, ident)).rowcount:
            raise ValueError('绑定已停用或已更新，请刷新')
