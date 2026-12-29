"""Versioned project recipes. Run deterministic row operations on a fixed input in a separate process."""

import json
from uuid import uuid4

from dataforge import storage
from dataforge.ingestion import isolation
from dataforge.platform import audit, projects
from dataforge.training import recipes
from dataforge.web.auth import Denied

from . import catalog, controls, files, quality, receipts

PROCESSOR = 'project-rows-v1'
_SCHEMA = """CREATE TABLE IF NOT EXISTS project_recipes(
    id TEXT PRIMARY KEY,project TEXT NOT NULL,subject TEXT NOT NULL,source TEXT NOT NULL,
    name TEXT NOT NULL,plan TEXT NOT NULL,mapping TEXT NOT NULL,processor TEXT NOT NULL,
    review TEXT NOT NULL,recipe TEXT NOT NULL,content TEXT NOT NULL,created TEXT NOT NULL,
    version TEXT UNIQUE,revision INTEGER,published TEXT,normalized BLOB,
    UNIQUE(project,subject,review))"""


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_schema WHERE name='project_recipes'").fetchone())


def _source(db, pid, source):
    if not isinstance(source, str) or not files._installed(db):
        raise Denied(403, '数据版本不可用。')
    controls.allow(db, pid, source, 'read')
    row = db.execute(
        """SELECT native,name,revision,normalized,content_hash,original_hash
                      FROM project_files WHERE project=? AND version=?""",
        (pid, source),
    ).fetchone()
    if not row or files._digest(row['normalized']) != row['content_hash']:
        raise Denied(403, '源版本不可用或校验失败。')
    ref = catalog._asset(
        pid,
        'table',
        row['native'],
        row['name'],
        row['content_hash'],
        original=row['original_hash'],
        revision=row['revision'],
    )
    if ref['version_id'] != source:
        raise Denied(403, '源版本不匹配。')
    return row['normalized'].decode()


def _project(ctx, pid, data, plan, mapping):
    with isolation.claim(ctx, pid, 'transform') as job:
        return job.run('project', data, plan, mapping)


def options(ctx, pid):
    sources = []
    plans = []
    with storage.connect() as db:
        db.execute('BEGIN')
        scope = projects.require(ctx, pid, 'data', db=db)
        subject = projects._subject(ctx, db)
        hidden = controls.unavailable(db, pid) | receipts.hidden(db, scope)
        if files._installed(db):
            for key, name, rev, header in db.execute(
                """SELECT version,name,revision,substr(normalized,1,65536)
                    FROM project_files WHERE project=? ORDER BY rowid DESC""",
                (pid,),
            ):
                if key in hidden:
                    continue
                # Canonical column names are bounded and contain no embedded line breaks.
                columns = _header(header)
                sources.append(dict(id=key, name=name, revision=rev, columns=columns))
        if installed(db):
            for row in db.execute(
                """SELECT id,name,source,processor,plan,mapping,version FROM project_recipes
                WHERE project=? AND subject=? AND processor NOT LIKE 'graph-%' AND processor!='labels-v1' ORDER BY rowid DESC LIMIT 100""",
                (pid, subject),
            ):
                if row['source'] in hidden or row['version'] in hidden:
                    continue
                plans.append(dict(row, plan=json.loads(row['plan']), mapping=json.loads(row['mapping'])))
    if projects.require(ctx, pid, 'data') != scope:
        raise Denied(403, '项目权限已变化。')
    return dict(sources=sources, plans=plans, processor=PROCESSOR)


def _header(prefix):
    import csv

    return next(csv.reader([prefix.split(b'\n', 1)[0].decode('utf8')], strict=True))


def review(ctx, body):
    scope = files._authorize(ctx, body)
    pid = scope['id']
    name = recipes.field(body.get('name'))
    plan = recipes.recipe(body.get('plan'))
    mapping = body.get('mapping', {})
    source = body.get('source')
    with storage.connect() as db:
        db.execute('BEGIN')
        files._authorize(ctx, body, db)
        if not isinstance(source, str) or source in receipts.hidden(db, scope):
            raise Denied(403, '源版本不可用。')
        raw = _source(db, pid, source)
        controls.inherit(db, pid, source, plan, mapping)
    header, original, columns, count, removed, preview, text = _project(ctx, pid, raw, plan, mapping)
    data = text.encode()
    recipe = storage.digest([PROCESSOR, source, plan, mapping])
    content = files._digest(data)
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        files._authorize(ctx, body, db)
        subject = projects._subject(ctx, db)
        proof = storage.digest([pid, subject, scope['revision'], recipe, content, name])
        controls.inherit(db, pid, source, plan, mapping)
        db.execute(_SCHEMA)
        report = quality.derived(db, pid, source, name, mapping, data, plan)
        db.execute(
            """INSERT OR IGNORE INTO project_recipes
                 (id,project,subject,source,name,plan,mapping,processor,review,recipe,content,created)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                uuid4().hex,
                pid,
                subject,
                source,
                name,
                json.dumps(plan),
                json.dumps(mapping),
                PROCESSOR,
                proof,
                recipe,
                content,
                storage.now(),
            ),
        )
        key = db.execute(
            "SELECT id FROM project_recipes WHERE project=? AND subject=? AND review=?", (pid, subject, proof)
        ).fetchone()[0]
        db.execute(
            """DELETE FROM project_recipes WHERE id IN (
            SELECT id FROM project_recipes WHERE project=? AND subject=? AND version IS NULL
            ORDER BY rowid DESC LIMIT -1 OFFSET 50)""",
            (pid, subject),
        )
    return dict(
        id=key,
        quality=report,
        source=source,
        review=proof,
        columns=columns,
        count=count,
        original_count=original,
        dropped=[x for x in header if x not in columns],
        added=[x for x in columns if x not in header],
        removed=removed,
        processor=PROCESSOR,
        content=content,
        rows=preview,
    )


def _render(ctx, db, row):
    if row['processor'] == 'labels-v1':
        from . import annotations

        return annotations.replay(db, row)
    if row['processor'].startswith('graph-'):
        from . import graphs

        return graphs.replay(ctx, db, row)
    if row['processor'] != PROCESSOR:
        raise ValueError('处理器已变化，请重新预览。')
    plan = json.loads(row['plan'])
    mapping = json.loads(row['mapping'])
    recipe = storage.digest([PROCESSOR, row['source'], plan, mapping])
    raw = _source(db, row['project'], row['source'])
    data = _project(ctx, row['project'], raw, plan, mapping)[-1].encode()
    if recipe != row['recipe'] or files._digest(data) != row['content']:
        raise ValueError('方案或结果已变化，请重新预览。')
    return data


def _entry(row, revision):
    native = storage.digest([row['project'], row['name']])[:32]
    return catalog._asset(
        row['project'],
        'derived',
        native,
        row['name'],
        row['content'],
        recipe=row['recipe'],
        revision=revision,
        parents=json.loads(row['plan']).get('parents', [row['source']])
        if 'plan' in row.keys()
        else [row['source']],
        created=row['published'],
    )


def _reviewed(db, ctx, body):
    scope = files._authorize(ctx, body, db)
    pid = scope['id']
    subject = projects._subject(ctx, db)
    if not installed(db):
        raise ValueError('请先保存处理草稿。')
    row = db.execute(
        """SELECT * FROM project_recipes WHERE project=? AND subject=? AND id=?""",
        (pid, subject, body['draft_id']),
    ).fetchone()
    if (
        not row
        or row['source'] in receipts.hidden(db, scope)
        or row['source'] != body['source']
        or row['review'] != body['review']
    ):
        raise ValueError('输入版本或草稿已更换，请重新预览。')
    proof = storage.digest([pid, subject, scope['revision'], row['recipe'], row['content'], row['name']])
    if proof != row['review']:
        raise ValueError('项目版本已变化，请重新核对。')
    return pid, row


def publish(ctx, body):
    if body.get('reviewed') is not True or set(body) != {
        'project_id',
        'revision',
        'draft_id',
        'source',
        'review',
        'reviewed',
    }:
        raise ValueError('请核对并确认当前预览。')
    # An isolated render must not block a competing withdrawal or cancellation.
    with storage.connect() as db:
        db.execute('BEGIN')
        pid, row = _reviewed(db, ctx, body)
        if row['version']:
            controls.allow(db, pid, row['version'], 'read')
            return dict(project_id=pid, version_id=row['version'])
        data = _render(ctx, db, row)
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        pid, latest = _reviewed(db, ctx, body)
        if latest['version']:
            controls.allow(db, pid, latest['version'], 'read')
            return dict(project_id=pid, version_id=latest['version'])
        if dict(latest) != dict(row) or files._digest(data) != latest['content']:
            raise ValueError('处理方案已更换，请重新预览。')
        _source(db, pid, row['source'])
        files._reserve(db, pid, len(data))
        revision = db.execute(
            """SELECT coalesce(max(revision),0)+1 FROM project_recipes
                            WHERE project=? AND name=?""",
            (pid, row['name']),
        ).fetchone()[0]
        entry = _entry(row, revision)
        report = quality.derived(
            db, pid, row['source'], row['name'], json.loads(row['mapping']), data, json.loads(row['plan'])
        )
        controls.inherit(
            db, pid, row['source'], json.loads(row['plan']), json.loads(row['mapping']), entry['version_id']
        )
        quality.record(db, pid, entry['version_id'], report)
        db.execute(
            """UPDATE project_recipes SET version=?,revision=?,published=?,normalized=? WHERE id=?""",
            (entry['version_id'], revision, storage.now(), data, row['id']),
        )
        audit.record(ctx, 'data.transform', project=pid, target=row['id'], version=entry['version_id'], db=db)
    return dict(project_id=pid, version_id=entry['version_id'])


def listing(db, scope):
    if 'data' not in scope['permissions'] or not installed(db):
        return []
    entries = []
    for row in db.execute(
        """SELECT project,source,name,recipe,content,revision,version,published,plan
                 FROM project_recipes WHERE project=? AND version IS NOT NULL ORDER BY published DESC""",
        (scope['id'],),
    ):
        entry = _entry(row, row['revision'])
        if entry['version_id'] != row['version']:
            raise ValueError('派生表版本不匹配。')
        entries.append(entry)
    return entries


def replay(ctx, pid, version):
    with storage.connect() as db:
        db.execute('BEGIN')
        scope = projects.require(ctx, pid, 'data', db=db)
        if not installed(db):
            raise Denied(403, '未找到可用的发布版本。')
        row = db.execute(
            "SELECT * FROM project_recipes WHERE project=? AND version=?", (pid, version)
        ).fetchone()
        if (
            not row
            or row['source'] in receipts.hidden(db, scope)
            or _entry(row, row['revision'])['version_id'] != version
        ):
            raise Denied(403, '未找到可用的发布版本。')
        controls.allow(db, pid, version, 'read')
        data = _render(ctx, db, row)
        if row['normalized'] != data:
            raise ValueError('已保存内容与复算结果不一致。')
    if projects.require(ctx, pid, 'data') != scope:
        raise Denied(403, '项目权限已变化。')
    return data
