"""Small, typed evidence records. Never accept a request, response, exception or log line."""

import hashlib
import json
import logging
import re
import sqlite3
import threading
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

from dataforge import storage
from dataforge.web.auth import Denied

from . import alerts

RETENTION_DAYS = 90
PAGE_SIZE = 50
ACTIONS = {
    'project.create',
    'project.grant',
    'project.revoke',
    'project.share',
    'project.remove',
    'project.train',
    'project.cancel',
    'pipeline.change',
    'sft.train',
    'sft.compare',
    'sft.cancel',
    'sft.archive',
    'sft.restore',
    'sft.serve',
    'sft.promote',
    'sft.rollback',
    'sft.stop',
    'project.export',
    'member.create',
    'member.enable',
    'member.disable',
    'prompt.save',
    'blind.open',
    'blind.remove',
    'blind.reveal',
    'model.egress',
    'model.update',
    'experiment.run',
    'experiment.cancel',
    'experiment.delete',
    'etl.design',
    'etl.publish',
    'etl.withdraw',
    'etl.start',
    'etl.retry',
    'etl.refresh',
    'etl.preview',
    'etl.cancel',
    'etl.gateway',
    'source.probe',
    'source.preview',
    'source.query',
    'source.rotate',
    'annotation.create',
    'annotation.label',
    'annotation.review',
    'data.import',
    'data.transform',
    'writeback.request',
    'writeback.approve',
    'writeback.reject',
    'writeback.result',
    'writeback.reconcile',
    'data.export',
    'model.export',
    'report.export',
    'data.delete',
    'model.delete',
    'report.delete',
    'agent.approve',
    'agent.reject',
    'agent.grant',
    'agent.revoke',
    'operations.connect',
    'operations.change',
    'deployment.change',
}
RESULTS = {'success', 'denied', 'failed', 'pending', 'approved', 'rejected', 'unknown'}
GRANTS = {
    'data',
    'train',
    'model',
    'evaluate',
    'export',
    'audit',
    'source_view',
    'source_use',
    'source_rotate',
    'etl_design',
    'etl_publish',
    'etl_run',
    'etl_read',
}
FEATURES = {'training', 'training_only', 'platform', 'etl', 'operations', 'dolphin', 'container'}
TARGETS = {'default', 'workspace', 'admin'} | FEATURES
_POLL = threading.Lock()


def _prepare(db):
    # executescript would implicitly commit the caller's grant or revocation.
    db.execute("""CREATE TABLE IF NOT EXISTS platform_audit(
        id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL,
        actor TEXT NOT NULL, subject_id TEXT NOT NULL, project TEXT NOT NULL, position INTEGER,
        action TEXT NOT NULL, target TEXT NOT NULL, version TEXT NOT NULL,
        before TEXT NOT NULL, after TEXT NOT NULL, result TEXT NOT NULL)""")
    db.execute('CREATE UNIQUE INDEX IF NOT EXISTS audit_project ON platform_audit(project,position)')
    db.execute('CREATE INDEX IF NOT EXISTS audit_time ON platform_audit(at)')
    now = datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=RETENTION_DAYS)).isoformat()
    db.execute('DELETE FROM platform_audit WHERE at < ?', (cutoff,))
    return now.isoformat()


def _subject(db, owner):
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='platform_subjects'").fetchone():
        row = db.execute('SELECT subject_id FROM platform_subjects WHERE owner=?', (owner,)).fetchone()
        if row:
            return row[0]
    return ''


def _identifier(value):
    if type(value) not in (str, int):
        raise ValueError('审计只接受对象编号或版本。')
    value = str(value)
    if (
        value in TARGETS
        or not value
        or re.fullmatch('[0-9]{1,19}|[a-f0-9]{16}|[a-f0-9]{32}|[a-f0-9]{64}', value)
    ):
        return value
    # Imported legacy identifiers may be derived from a file name or label.
    return 'sha256:' + hashlib.sha256(value.encode()).hexdigest()[:16]


def _flags(items, allowed):
    if not isinstance(items, (list, tuple, set, frozenset)) or any(
        not isinstance(i, str) or i not in allowed for i in items
    ):
        raise ValueError('无效的权限或部署标记。')
    return json.dumps(sorted(set(items)))


def _insert(db, at, actor, subject, project, action, target, version, before, after, result):
    # Returning a global row number would disclose how much activity occurred
    # in other projects between two events. Number each project independently.
    position = None
    if project:
        position = db.execute(
            'SELECT coalesce(max(position),0)+1 FROM platform_audit WHERE project=?', (project,)
        ).fetchone()[0]
    return db.execute(
        'INSERT INTO platform_audit(at,actor,subject_id,project,position,action,target,version,before,after,result) '
        'VALUES(?,?,?,?,?,?,?,?,?,?,?)',
        (at, actor, subject, project, position, action, target, version, before, after, result),
    ).lastrowid


def record(ctx, action, *, project='', target='', version='', before=(), after=(), result='success', db=None):
    """Use the authenticated principal and server-resolved identifiers. Join an existing write if supplied."""
    if action not in ACTIONS or result not in RESULTS or (ctx is None and action != 'deployment.change'):
        raise ValueError('无效的审计事件。')
    if project != '' and not re.fullmatch('[0-9a-f]{32}', project):
        raise ValueError('项目编号无效。')
    flags = FEATURES if action == 'deployment.change' else GRANTS
    changes = _flags(before, flags), _flags(after, flags)
    with storage.connect() if db is None else nullcontext(db) as conn:
        at = _prepare(conn)
        actor, subject = 'system', ''
        if ctx is not None:
            actor = ctx.username
            subject = _subject(conn, '' if ctx.admin else actor)
        if action.startswith('member.') and isinstance(target, str):
            row = conn.execute('SELECT revision FROM training_members WHERE username=?', (target,)).fetchone()
            if row:
                version = version or row[0]
                target = _subject(conn, target) or target
            else:
                target = _identifier(target)
        else:
            target = _identifier(target)
        return _insert(
            conn, at, actor, subject, project, action, target, _identifier(version), *changes, result
        )


def deployment(features):
    """Record feature changes across restarts, without serializing the startup environment."""
    current = _flags(features, FEATURES)
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        at = _prepare(db)
        db.execute("""CREATE TABLE IF NOT EXISTS platform_deployment(
            id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL, features TEXT NOT NULL)""")
        row = db.execute('SELECT version,features FROM platform_deployment').fetchone()
        version, previous = row or (0, '[]')
        if row and current == previous:
            return
        db.execute('INSERT OR REPLACE INTO platform_deployment VALUES(1,?,?)', (version + 1, current))
        _insert(
            db,
            at,
            'system',
            '',
            '',
            'deployment.change',
            'workspace',
            str(version + 1),
            previous,
            current,
            'success',
        )


def check(training=None):
    """Poll without holding a workspace transaction across filesystem or training I/O."""
    with _POLL:
        issues, jobs = alerts.sample(training)
        with storage.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            at = _prepare(db)
            for action, code in alerts.transitions(db, at, issues, jobs):
                _insert(db, at, 'system', '', '', action, code, '', '[]', '[]', 'success')


def start(training=None):
    stop = threading.Event()

    def poll():
        while not stop.wait(30):
            try:
                check(training)
            except (sqlite3.Error, OSError, ValueError):
                logging.warning('系统告警检查暂时不可用，稍后继续。')

    thread = threading.Thread(target=poll, daemon=True, name='audit-alerts')
    thread.start()

    def close():
        stop.set()
        thread.join(3)

    return close


def dashboard(ctx, *, project='', before=None, training=None):
    """Only full administrators see workspace notifications or records outside a granted project."""
    if not ctx or ctx.training_only or (not ctx.full_access and not project):
        raise Denied(403, '无权查看操作审计。')
    if before is not None:
        if not re.fullmatch('[1-9][0-9]{0,18}', str(before)) or int(before) >= 2**63:
            raise ValueError('审计记录位置无效。')
        before = int(before)
    if not project:
        check(training)
    with storage.connect() as db:
        db.execute('BEGIN')
        if project:
            from . import projects

            scope = projects.require(ctx, project, 'audit', db=db)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)).isoformat()
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='platform_audit'").fetchone():
            return dict(events=[], alerts=[], retention_days=RETENTION_DAYS, next_before=None)
        key = 'position' if project else 'id'
        query = (
            f'SELECT {key} AS id, at, actor, subject_id, project, action, target, version, before, after, result '
            'FROM platform_audit WHERE at>=?'
        )
        args = [cutoff]
        if project:
            query += ' AND project=?'
            args.append(project)
        if before:
            query += f' AND {key}<?'
            args.append(before)
        rows = db.execute(query + f' ORDER BY {key} DESC LIMIT ?', (*args, PAGE_SIZE + 1)).fetchall()
        events = [dict(row) for row in rows[:PAGE_SIZE]]
        for event in events:
            event['before'] = json.loads(event['before'])
            event['after'] = json.loads(event['after'])
        if project:
            # A concurrent revocation is invisible inside our previous WAL snapshot.
            db.commit()
            db.execute('BEGIN')
            if scope != projects.require(ctx, project, 'audit', db=db):
                raise Denied(403, '项目权限已变化，请重新读取。')
            active = []
        else:
            active = [dict(r) for r in db.execute('SELECT code,since FROM platform_alerts ORDER BY code')]
        return dict(
            events=events,
            alerts=active,
            retention_days=RETENTION_DAYS,
            next_before=events[-1]['id'] if len(rows) > PAGE_SIZE else None,
        )
