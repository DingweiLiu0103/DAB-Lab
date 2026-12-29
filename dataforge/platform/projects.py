"""Private namespaces and explicit, revocable team grants. No team data in legacy APIs."""

import json
import re
from contextlib import nullcontext
from uuid import uuid4

from dataforge import storage
from dataforge.training import project_jobs
from dataforge.web.auth import Denied

from . import audit, project_items

PERMISSIONS = (
    'data',
    'train',
    'model',
    'evaluate',
    'export',
    'source_view',
    'source_use',
    'source_rotate',
    'etl_design',
    'etl_publish',
    'etl_run',
    'etl_read',
    'audit',
)
ADMIN = frozenset(('create', 'grant', 'revoke', 'remove'))
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS team_spaces(
        id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, revision INTEGER NOT NULL DEFAULT 1)""",
    """CREATE TABLE IF NOT EXISTS team_members(
        project TEXT NOT NULL, subject TEXT NOT NULL, permissions TEXT NOT NULL,
        PRIMARY KEY(project,subject))""",
    """CREATE TABLE IF NOT EXISTS team_items(
        id TEXT PRIMARY KEY, project TEXT NOT NULL, subject TEXT NOT NULL, kind TEXT NOT NULL,
        source TEXT NOT NULL, UNIQUE(project,subject,kind,source))""",
)


def _deny():
    raise Denied(403, '项目不可用或权限已变更，请重新读取。')


def _enabled(db):
    return bool(
        db.execute("SELECT 1 FROM sqlite_schema WHERE name='platform_migration'").fetchone()
        and db.execute("SELECT 1 FROM platform_migration WHERE version=1 AND phase='complete'").fetchone()
    )


def _subject(ctx, db):
    if not ctx or ctx.training_only or not _enabled(db):
        _deny()
    if ctx.admin:
        row = db.execute(
            """SELECT subject_id FROM platform_subjects,local_admin
                          WHERE owner='' AND local_admin.id=1 AND username=?""",
            (ctx.username,),
        ).fetchone()
    else:
        row = db.execute(
            """SELECT subject_id FROM platform_subjects JOIN training_members ON owner=username
                          WHERE owner=? AND active=1""",
            (ctx.username,),
        ).fetchone()
    if not row:
        _deny()
    return row[0]


def _private(ctx, subject):
    return dict(
        id=storage.digest(['personal', subject])[:32],
        name=ctx.username,
        personal=True,
        permissions=[
            p
            for p in PERMISSIONS[:-1]
            if ctx.full_access or (p != 'source_rotate' and not p.startswith('etl_'))
        ],
        revision=1,
    )


def _team(row, permissions):
    return dict(
        id=row['id'], name=row['name'], revision=row['revision'], personal=False, permissions=permissions
    )


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_schema WHERE name='team_spaces'").fetchone() is not None


def require(ctx, project, permission=None, *, db=None):
    with storage.connect() if db is None else nullcontext(db) as conn:
        subject = _subject(ctx, conn)
        scope = _private(ctx, subject)
        if project != scope['id']:
            if not _installed(conn):
                _deny()
            row = conn.execute(
                """SELECT s.*,m.permissions FROM team_spaces s LEFT JOIN team_members m
                                ON s.id=m.project AND m.subject=? WHERE s.id=?""",
                (subject, project),
            ).fetchone()
            if not row or not (ctx.full_access or row['permissions']):
                _deny()
            scope = _team(row, list(PERMISSIONS) if ctx.full_access else json.loads(row['permissions']))
        if permission and permission not in scope['permissions']:
            _deny()
        return scope


def index(ctx):
    if not ctx or ctx.training_only:
        _deny()
    result = dict(enabled=False, admin=ctx.full_access, username=ctx.username, projects=[], accounts=[])
    with storage.connect() as db:
        db.execute('BEGIN')
        if not _enabled(db):
            return result
        subject = _subject(ctx, db)
        result.update(enabled=True, projects=[_private(ctx, subject)])
        if ctx.full_access:
            result['accounts'] = [
                r[0]
                for r in db.execute('SELECT username FROM training_members WHERE active=1 ORDER BY username')
            ]
        if _installed(db):
            for row in db.execute(
                """SELECT s.*,m.permissions FROM team_spaces s LEFT JOIN team_members m
                                     ON s.id=m.project AND m.subject=? WHERE ? OR m.subject IS NOT NULL ORDER BY s.rowid""",
                (subject, ctx.full_access),
            ):
                result['projects'].append(
                    _team(row, list(PERMISSIONS) if ctx.full_access else json.loads(row['permissions']))
                )
        from dataforge.assets import controls

        controls.invalidate(db, result['projects'])
    return result


def _visible(ctx, queue, scope, db):
    if not queue:
        return []
    if scope['personal']:
        return project_items.private(queue, ctx.training_scope)
    sources = db.execute(
        """SELECT i.id,i.kind,i.source,p.owner FROM team_items i JOIN platform_subjects p
        ON p.subject_id=i.subject LEFT JOIN training_members m ON p.owner=m.username
        WHERE i.project=? AND (p.owner='' OR m.active=1)""",
        (scope['id'],),
    )
    return project_items.team(queue, scope, sources)


def view(ctx, queue, project):
    with storage.connect() as db:
        db.execute('BEGIN')
        scope = require(ctx, project, db=db)
        members = []
        if ctx.full_access and not scope['personal']:
            members = [
                dict(username=r[0], permissions=json.loads(r[1]))
                for r in db.execute(
                    """SELECT p.owner,m.permissions FROM team_members m JOIN platform_subjects p
                   ON p.subject_id=m.subject WHERE m.project=? ORDER BY p.owner""",
                    (project,),
                )
            ]
        items = [i.public() for i in _visible(ctx, queue, scope, db)]
    if require(ctx, project) != scope:
        _deny()
    return dict(project=scope, members=members, items=items)


def _find(ctx, queue, scope, key, db):
    for entry in _visible(ctx, queue, scope, db):
        if entry.id == key:
            return entry
    _deny()


def item(ctx, queue, project, key, *, download=False):
    with storage.connect() as db:
        db.execute('BEGIN')
        scope = require(ctx, project, 'export' if download else None, db=db)
        entry = _find(ctx, queue, scope, key, db)
        result = entry.read(queue, ctx, download)
        if (
            not download
            and queue
            and entry.kind == 'data'
            and not scope['personal']
            and 'train' in scope['permissions']
        ):
            with queue.open() as jobs:
                worker = queue.online(jobs)
                if worker and worker.get('resource_limits'):
                    result['resource_limits'] = worker['resource_limits']
    # Re-read outside the old SQLite snapshot before handing any content to the browser.
    if scope != require(ctx, project):
        _deny()
    if download:
        audit.record(ctx, entry.kind + '.export', project=project, target=key, version=scope['revision'])
    return result


def _revoke(db, queue, pid, subject, permissions):
    if (
        'evaluate' not in permissions
        and db.execute("SELECT 1 FROM sqlite_schema WHERE name='blind_votes'").fetchone()
    ):
        db.execute(
            "UPDATE blind_votes SET revoked=1 WHERE subject=? AND round IN (SELECT id FROM blind_rounds WHERE project=?)",
            (subject, pid),
        )
    # Cancel in the worker's database first. A crash here can only stop work early.
    removed = [
        r[0]
        for r in db.execute('SELECT id,kind FROM team_items WHERE project=? AND subject=?', (pid, subject))
        if r[1] not in permissions
    ]
    if queue:
        with queue.open(True) as jobs:
            if not {'data', 'train'} <= set(permissions):
                project_jobs.stop(jobs, project=pid, actor=subject)
            for source in removed:
                project_jobs.stop(jobs, source=source)
    for source in removed:
        db.execute('DELETE FROM team_items WHERE id=?', (source,))


def _change_member(ctx, queue, db, action, scope, body):
    name = body.get('username')
    if not isinstance(name, str):
        _deny()
    pid = scope['id']
    member = db.execute(
        """SELECT subject_id FROM platform_subjects JOIN training_members ON username=owner
                         WHERE username=? AND (active=1 OR ?)""",
        (name, action == 'revoke'),
    ).fetchone()
    if not member:
        _deny()
    subject = member[0]
    previous = db.execute(
        'SELECT permissions FROM team_members WHERE project=? AND subject=?', (pid, subject)
    ).fetchone()
    before = json.loads(previous[0]) if previous else []
    after = []
    if action == 'grant':
        flags = body.get('permissions')
        if not isinstance(flags, list) or not flags or any(flag not in PERMISSIONS for flag in flags):
            raise ValueError('请选择有效的项目权限。')
        after = sorted(set(flags))
    elif not previous:
        _deny()
    if set(before) - set(after):
        _revoke(db, queue, pid, subject, after)
    if after:
        db.execute('INSERT OR REPLACE INTO team_members VALUES(?,?,?)', (pid, subject, json.dumps(after)))
    else:
        db.execute('DELETE FROM team_members WHERE project=? AND subject=?', (pid, subject))
    audit.record(
        ctx,
        'project.' + action,
        db=db,
        project=pid,
        target=subject,
        version=scope['revision'] + 1,
        before=before,
        after=after,
    )


def disable_member(ctx, queue, name, db):
    """Called under the account write transaction, before disabling a member."""
    if not _installed(db):
        return
    for row in db.execute(
        """SELECT project FROM team_members JOIN platform_subjects
                             ON subject=subject_id WHERE owner=?""",
        (name,),
    ).fetchall():
        scope = require(ctx, row[0], db=db)
        _change_member(ctx, queue, db, 'revoke', scope, {'username': name})
        db.execute('UPDATE team_spaces SET revision=revision+1 WHERE id=?', (row[0],))


def write(ctx, queue, action, body):
    if not ctx or ctx.training_only or (action in ADMIN and not ctx.full_access):
        _deny()
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        subject = _subject(ctx, db)
        if action == 'create':
            name = body.get('name')
            if not isinstance(name, str) or not name.isprintable() or not 1 <= len(name.strip()) <= 60:
                raise ValueError('请输入 1–60 个字符的项目名称。')
            for sql in SCHEMA:
                db.execute(sql)
            if db.execute('SELECT 1 FROM team_spaces WHERE name=?', (name.strip(),)).fetchone():
                raise ValueError('项目名称已存在。')
            pid = uuid4().hex
            db.execute('INSERT INTO team_spaces(id,name) VALUES(?,?)', (pid, name.strip()))
            audit.record(ctx, 'project.create', db=db, project=pid, version=1)
        else:
            pid = body.get('project_id')
            if not isinstance(pid, str):
                _deny()
            scope = require(ctx, pid, db=db)
            if scope['personal']:
                _deny()
            if type(body.get('revision')) is not int or scope['revision'] != body['revision']:
                raise Denied(409, '项目已更新，请重新读取。')
            key = body.get('item_id')
            if action in ('grant', 'revoke'):
                _change_member(ctx, queue, db, action, scope, body)
            elif action == 'share':
                entry = _find(ctx, queue, _private(ctx, subject), key, db)
                if entry.kind not in scope['permissions']:
                    _deny()
                link = uuid4().hex
                if db.execute(
                    'INSERT OR IGNORE INTO team_items VALUES(?,?,?,?,?)',
                    (link, pid, subject, entry.kind, entry.source),
                ).rowcount:
                    audit.record(
                        ctx, 'project.share', db=db, project=pid, target=link, version=scope['revision'] + 1
                    )
            elif action == 'remove':
                entry = _find(ctx, queue, scope, key, db)
                with queue.open(True) as jobs:
                    if entry.shared:
                        db.execute('DELETE FROM team_items WHERE project=? AND id=?', (pid, key))
                        project_jobs.stop(jobs, source=key)
                    elif (
                        entry.kind != 'train'
                        or not jobs.execute(
                            """UPDATE project_jobs SET status='removed', artifact=NULL, validation=NULL,
                           metrics='[]', message='' WHERE project=? AND id=? AND finished IS NOT NULL""",
                            (pid, entry.source),
                        ).rowcount
                    ):
                        _deny()
                audit.record(
                    ctx, 'project.remove', db=db, project=pid, target=key, version=scope['revision'] + 1
                )
            elif action in ('train', 'cancel'):
                entry = _find(ctx, queue, scope, key, db)
                if 'train' not in scope['permissions']:
                    _deny()
                if action == 'train':
                    receipt = body.get('submission_id')
                    if (
                        entry.kind != 'data'
                        or not isinstance(receipt, str)
                        or not re.fullmatch('[0-9a-f]{32}', receipt)
                    ):
                        _deny()
                    project_jobs.enqueue(
                        queue,
                        pid,
                        subject,
                        ctx.training_scope,
                        key,
                        entry.source,
                        entry.owner,
                        body.get('algorithm'),
                        receipt,
                        body.get('resources'),
                    )
                else:
                    if not entry.can_cancel(ctx):
                        _deny()
                    with queue.open(True) as jobs:
                        project_jobs.stop(jobs, project=pid, ident=entry.source)
                audit.record(
                    ctx, 'project.' + action, db=db, project=pid, target=key, version=scope['revision']
                )
            else:
                raise ValueError('未知项目操作。')
            if action not in ('train', 'cancel'):
                db.execute('UPDATE team_spaces SET revision=revision+1 WHERE id=?', (pid,))
    return dict(ok=True, project_id=pid)
