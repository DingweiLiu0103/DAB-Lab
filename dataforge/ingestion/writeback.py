"""Separate requester and approver. A lost acknowledgement leads only to receipt inspection."""

import json
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from dataforge import env as runtime_env
from dataforge import storage
from dataforge.assets import controls, files
from dataforge.platform import audit, projects
from dataforge.platform.access import ProjectContext
from dataforge.training import recipes
from dataforge.web.auth import Denied

SCHEMA = """CREATE TABLE IF NOT EXISTS write_requests(
    id TEXT PRIMARY KEY,project TEXT NOT NULL,actor TEXT NOT NULL,subject TEXT NOT NULL,
    revision INTEGER NOT NULL,plan TEXT NOT NULL,proof TEXT NOT NULL,state TEXT NOT NULL,created TEXT NOT NULL)"""


def require(ok):
    if not ok:
        raise ValueError('目标、审批或冲突情况已变化，请重新核对。')


def access(ok):
    if not ok:
        raise Denied(403, '项目或写回授权不可用。')


def create(path, columns, key):
    """Offline provisioning only. Never called by a web route."""
    require(recipes.names(columns) == columns and key in columns)
    ident = uuid4().hex
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE destination(id TEXT PRIMARY KEY,fields TEXT NOT NULL,key_name TEXT NOT NULL)"
        )
        db.execute("INSERT INTO destination VALUES(?,?,?)", (ident, json.dumps(columns), key))
        db.execute(
            "CREATE TABLE published(key TEXT PRIMARY KEY,payload TEXT NOT NULL,delivery TEXT NOT NULL)"
        )
        db.execute(
            "CREATE TABLE deliveries(id TEXT PRIMARY KEY,proof TEXT NOT NULL,signature TEXT NOT NULL,count INTEGER NOT NULL)"
        )
        db.execute("CREATE INDEX receipt_items ON published(delivery)")
    return ident


def configured(pid):
    if not runtime_env.get('DATAFORGE_WRITEBACK_FILE'):
        return {}
    try:
        raw = Path(runtime_env.required('DATAFORGE_WRITEBACK_FILE')).read_bytes()
        require(len(raw) <= 65536)
        specs = {}
        for s in json.loads(raw.decode('utf-8-sig')):
            if s['project'] != pid:
                continue
            path = Path(s['path'])
            require(
                set(s) == {'project', 'id', 'name', 'path', 'writers'}
                and re.fullmatch('[a-f0-9]{32}', s['id'])
                and s['id'] not in specs
                and 1 <= len(s['name']) <= 80
                and s['name'].isprintable()
                and path.is_absolute()
                and not path.is_symlink()
                and not path.resolve().is_relative_to(storage.DATA.resolve())
                and isinstance(s['writers'], list)
                and all(isinstance(n, str) for n in s['writers'])
            )
            specs[s['id']] = s
        return specs
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RecursionError):
        raise ValueError('请检查写回目标登记。') from None


@contextmanager
def target(spec, write=False):
    uri = Path(spec['path']).as_uri() + ('?mode=rw' if write else '?mode=ro')
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db, db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA temp_store=MEMORY')
        db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        require(not db.execute("SELECT 1 FROM sqlite_schema WHERE type IN ('trigger','view')").fetchone())
        ident, fields, key = db.execute("SELECT * FROM destination").fetchone() or (None, None, None)
        require(ident == spec['id'])
        yield db, json.loads(fields), key


def material(db, ctx, scope, version):
    pid = scope['id']
    access('export' in scope['permissions'] and 'data' in scope['permissions'])
    item = next((x for x in files.listing(db, scope) if x['version_id'] == version), None)
    access(item)
    for action in ('egress', 'download'):
        _, expiry = controls.allow(db, pid, version, action)
        access(expiry is None)
    raw = files.read(ctx, pid, version)
    return recipes.read_csv(raw)


def stage(db, columns, key, data):
    header, rows = data
    require(header == columns and key in columns)
    pos = header.index(key)
    require(len({r[pos] for r in rows if r[pos]}) == len(rows))
    db.execute('CREATE TEMP TABLE stage(key TEXT PRIMARY KEY,payload TEXT NOT NULL)')
    db.executemany(
        'INSERT INTO stage VALUES(?,?)',
        [(r[pos], json.dumps(dict(zip(header, r)), ensure_ascii=False)) for r in rows],
    )
    collisions = db.execute(
        "SELECT p.key,p.payload FROM published p JOIN stage s ON s.key=p.key ORDER BY p.key"
    ).fetchall()
    return dict(
        columns=columns,
        key=key,
        rows=len(rows),
        conflicts=len(collisions),
        existing=storage.digest(collisions),
    )


def preview(spec, version, policy, data, revision, subject):
    require(policy in ('reject', 'skip'))
    with target(spec) as (db, columns, key):
        plan = stage(db, columns, key, data)
    plan.update(
        version=version, target=spec['id'], name=spec['name'], policy=policy, binding=storage.digest(spec)
    )
    return plan, storage.digest([plan, revision, subject])


def signature(db, ident):
    return storage.digest(
        db.execute('SELECT key,payload FROM published WHERE delivery=? ORDER BY key', (ident,)).fetchall()
    )


def deliver(spec, request, plan, data):
    with target(spec, True) as (db, columns, key):
        observed = stage(db, columns, key, data)
        if any(plan[k] != value for k, value in observed.items()):
            return 'changed'
        require(not plan['conflicts'] or plan['policy'] == 'skip')
        count = db.execute(
            """INSERT INTO published(key,payload,delivery)
            SELECT s.key,s.payload,? FROM stage s WHERE NOT EXISTS(SELECT 1 FROM published p WHERE p.key=s.key)""",
            (request['id'],),
        ).rowcount
        require(count == plan['rows'] - plan['conflicts'])
        db.execute(
            'INSERT INTO deliveries VALUES(?,?,?,?)',
            (request['id'], request['proof'], signature(db, request['id']), count),
        )
    return 'completed'


def reconcile(spec, request, plan):
    with target(spec) as (db, _, _):
        ident = request['id']
        row = db.execute('SELECT proof,signature,count FROM deliveries WHERE id=?', (ident,)).fetchone()
        if row is None:
            return (
                'changed'
                if db.execute('SELECT 1 FROM published WHERE delivery=?', (ident,)).fetchone()
                else 'absent'
            )
        if row != (request['proof'], signature(db, ident), plan['rows'] - plan['conflicts']):
            return 'changed'
        return 'completed'


def public(row):
    plan = json.loads(row['plan'])
    return dict(
        id=row['id'],
        actor=row['actor'],
        created=row['created'],
        state=row['state'],
        proof=row['proof'],
        **{k: v for k, v in plan.items() if k not in ('binding', 'existing')},
    )


def finish(db, ctx, row, status, action):
    db.execute('UPDATE write_requests SET state=? WHERE id=?', (status, row['id']))
    audit.record(
        ctx,
        'writeback.' + action,
        project=row['project'],
        target=row['id'],
        version=json.loads(row['plan'])['version'],
        db=db,
        result='success' if status in ('completed', 'rejected', 'started') else 'failed',
    )
    return dict(id=row['id'], state=status)


def source(db, row, scope, plan, spec):
    access(scope['revision'] == row['revision'] and row['actor'] in spec['writers'])
    actor = ProjectContext(row['actor'], False, False)
    member = projects.require(actor, row['project'], 'data', db=db)
    access(projects._subject(actor, db) == row['subject'])
    return material(db, actor, member, plan['version'])


def handle(ctx, body, *, current=None):
    action = body.get('action')
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        scope = files._authorize(ctx, body, db)
        pid = scope['id']
        access(not scope['personal'] and 'export' in scope['permissions'])
        subject = projects._subject(ctx, db)
        targets = configured(pid)
        db.execute(SCHEMA)
        if action == 'list':
            options = [
                dict(id=s['id'], name=s['name'])
                for s in targets.values()
                if ctx.username in s['writers'] and not ctx.full_access
            ]
            requests = [
                public(r)
                for r in db.execute(
                    """SELECT * FROM write_requests
                WHERE project=? AND (? OR subject=?) ORDER BY rowid DESC LIMIT 100""",
                    (pid, ctx.full_access, subject),
                )
            ]
            return dict(targets=options, items=requests, manager=ctx.full_access)
        if action in ('preview', 'request'):
            spec = targets.get(body.get('target'))
            access(spec and not ctx.full_access and ctx.username in spec['writers'])
            version = body.get('version')
            data = material(db, ctx, scope, version)
            plan, proof = preview(spec, version, body.get('policy'), data, scope['revision'], subject)
            if action == 'preview':
                return dict(
                    proof=proof, **{k: v for k, v in plan.items() if k not in ('binding', 'existing')}
                )
            require(proof == body.get('proof') and (not plan['conflicts'] or plan['policy'] == 'skip'))
            old = db.execute(
                "SELECT * FROM write_requests WHERE project=? AND proof=? AND state NOT IN ('absent','rejected','changed')",
                (pid, proof),
            ).fetchone()
            if old:
                return public(old)
            ident = uuid4().hex
            db.execute(
                'INSERT INTO write_requests VALUES(?,?,?,?,?,?,?,?,?)',
                (
                    ident,
                    pid,
                    ctx.username,
                    subject,
                    scope['revision'],
                    json.dumps(plan),
                    proof,
                    'pending',
                    storage.now(),
                ),
            )
            audit.record(ctx, 'writeback.request', project=pid, target=ident, version=version, db=db)
            return dict(id=ident, state='pending')
        access(ctx.full_access)
        require(isinstance(body.get('id'), str))
        row = db.execute(
            'SELECT * FROM write_requests WHERE project=? AND id=?', (pid, body['id'])
        ).fetchone()
        require(row and row['proof'] == body.get('proof'))
        if action == 'reject':
            require(row['state'] == 'pending')
            return finish(db, ctx, row, 'rejected', action)
        plan = json.loads(row['plan'])
        spec = targets.get(plan['target'])
        access(spec and storage.digest(spec) == plan['binding'])
        if action == 'reconcile':
            require(row['state'] in ('unknown', 'started'))
            return finish(db, ctx, row, reconcile(spec, row, plan), action)
        require(action == 'approve' and row['state'] == 'pending')
        source(db, row, scope, plan, spec)
        finish(db, ctx, row, 'started', 'approve')

    # A durable approved intent precedes the external transaction. Serialize against
    # withdrawal and reconciliation. Never repeat an ambiguous submission.
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        require(
            db.execute('SELECT state FROM write_requests WHERE id=?', (row['id'],)).fetchone()[0] == 'started'
        )
        scope = files._authorize(ctx, body, db)
        access((not current or current()) and configured(pid).get(plan['target']) == spec)
        data = source(db, row, scope, plan, spec)
        try:
            status = deliver(spec, row, plan, data)
        except (OSError, sqlite3.Error, ValueError):
            status = 'unknown'
        return finish(db, ctx, row, status, 'result')
