"""Publish a verified scheduler receipt once. Keep export and data grants separate."""

import json
from uuid import uuid4

from dataforge import storage
from dataforge.platform import audit, projects
from dataforge.training import recipes
from dataforge.web.auth import Denied

from . import catalog, controls, files, quality

_SCHEMA = """CREATE TABLE IF NOT EXISTS asset_receipts(
    project TEXT NOT NULL,run TEXT PRIMARY KEY,version TEXT NOT NULL UNIQUE,
    evidence TEXT NOT NULL)"""
READ = {'data', 'etl_read', 'source_view', 'source_use'}


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_schema WHERE name='asset_receipts'").fetchone())


def hidden(db, scope):
    if not installed(db):
        return set()
    pid = scope['id']
    rows = dict(db.execute('SELECT version,evidence FROM asset_receipts WHERE project=?', (pid,)))
    if not rows:
        return set()
    from dataforge.ingestion import sources

    try:
        configured = sources._configured(pid) if READ - {'etl_read'} <= set(scope['permissions']) else {}
    except ValueError:
        configured = {}
    blocked = controls.unavailable(db, pid)
    legacy_versions = {}

    def same_endpoint(info, source, spec):
        if source['connector'] == 'project_csv':
            return True
        if info.get('kind') in ('postgres', 'http', 'gcs'):
            return info['endpoint_hash'] == storage.digest(spec['target'])
        if 'endpoint_hashes' in info:
            return info['endpoint_hashes'].get(source['source']) == storage.digest(spec['target'])
        # Legacy scheduler receipts only pinned the full connection version.
        # A matching version with any still-approved credential proves the original target.
        key = source['source']
        if key not in legacy_versions:
            legacy_versions[key] = {sources.connection_version(spec, ref) for ref in spec['credentials']}
        return source['version'] in legacy_versions[key]

    # A rotated credential doesn't change a saved snapshot. Removed sources or
    # narrower column grants must also hide receipts that used the old grants.
    for version, raw in rows.items():
        info = json.loads(raw)
        native = info.get('kind') in ('postgres', 'http', 'gcs')
        if not native and 'etl_read' not in scope['permissions']:
            blocked.add(version)
        for source in info['inputs']:
            spec = configured.get(source['source'])
            if (
                not spec
                or spec['connector'] != source['connector']
                or not same_endpoint(info, source, spec)
                or spec.get('version') != source.get('asset_version')
                or not set(source['types']) <= set(spec['tables'].get(source['table'], []))
            ):
                blocked.add(version)
    dependencies = {
        v: {s['asset_version'] for s in json.loads(raw)['inputs'] if s.get('asset_version')}
        for v, raw in rows.items()
    }
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='project_recipes'").fetchone():
        for key, parent, plan in db.execute(
            "SELECT version,source,plan FROM project_recipes WHERE project=? AND version IS NOT NULL", (pid,)
        ):
            dependencies[key] = set(json.loads(plan).get('parents', [parent]))
    while extra := {v for v, refs in dependencies.items() if refs & blocked} - blocked:
        blocked.update(extra)
    return blocked


def attach(db, scope, items):
    if not installed(db):
        return items
    blocked = hidden(db, scope)
    items = [a for a in items if a['version_id'] not in blocked and blocked.isdisjoint(a['parents'])]
    records = dict(db.execute('SELECT version,evidence FROM asset_receipts WHERE project=?', (scope['id'],)))
    for item in items:
        if raw := records.get(item['version_id']):
            info = json.loads(raw)
            info.pop('endpoint_hash', None)
            info.pop('endpoint_hashes', None)
            info.pop('request', None)
            item['delivery'] = info
            item['parents'] = [s['asset_version'] for s in info['inputs'] if s.get('asset_version')]
    return items


def _evidence(run):
    review = run['selection']
    return dict(
        run_id=run['id'],
        date=run['date'],
        workflow=run['workflow'],
        workflow_version=run['version'],
        workflow_code=str(run['code']),
        instance=run['instance'],
        task=str(run['task']),
        task_version=run['task_version'],
        task_instance=run['task_instance'],
        binding=run['binding'],
        template=review['template'],
        inputs=review['inputs'],
        output=review['output'],
        order=review['order'],
        types=review['types'],
        duplicates=review['duplicates'],
        unmatched=review['unmatched'],
        sha256=run['sha256'],
        rows=run['rows'],
        received_at=run['updated_at'],
    )


def register(ctx, scope, run, release, *, current=None):
    from dataforge.etl import delivery, ledger

    if not run.get('selection') or run['state'] != 'ready':
        raise ValueError('请先同步并核对选源批次。')
    pid = scope['id']
    raw = ledger.read(run)
    header, rows = recipes.read_csv(raw)
    info = _evidence(run)
    if (
        not recipes.safe_csv(header, rows)
        or header != run['selection']['columns']
        or run['sha256'] != run['selection']['sha256']
        or len(rows) != run['selection']['rows']
        or info['duplicates']
        or info['unmatched']
        or any(not any(r[i] for r in rows) for i in range(len(header)))
    ):
        raise ValueError('快照不符合选源要求，不能登记。')
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if projects.require(ctx, pid, 'etl_read', db=db) != scope or not READ <= set(scope['permissions']):
            raise Denied(403, '项目权限已变化。')
        stored = db.execute(
            "SELECT revision FROM etl_runs WHERE id=? AND json_extract(record,'$.workspace_project')=?",
            (run['id'], pid),
        ).fetchone()
        active = db.execute(
            "SELECT proof FROM etl_releases WHERE project=? AND workflow=? AND state='published'",
            (pid, run['workflow']),
        ).fetchone()
        if not stored or stored[0] != run['revision'] or not active or active[0] != release:
            raise Denied(403, '流程或批次已变化。')
        info['endpoint_hashes'] = delivery.check(ctx, db, scope, run['selection'])
        result = store(
            db,
            ctx,
            pid,
            raw,
            header,
            rows,
            info,
            kind='etl',
            ident=run['id'],
            key='\0etl/' + run['workflow'],
            name='ETL · ' + run['name'],
            original=run['source_sha256'],
            content=run['sha256'],
        )
        # The source catalog is external to SQLite and may change during quality checks.
        delivery.check(ctx, db, scope, run['selection'])
        files.check_session(current)
        return result


def store(db, ctx, pid, raw, header, rows, info, *, kind, ident, key, name, original, content):
    # Both delivery paths use an internal NUL-prefixed name, outside the upload namespace.
    db.execute(files.SCHEMA)
    db.execute(_SCHEMA)
    prior = db.execute(
        'SELECT version FROM asset_receipts WHERE run=? AND project=?', (ident, pid)
    ).fetchone()
    if prior:
        controls.allow(db, pid, prior[0], 'read')
        return dict(project_id=pid, version_id=prior[0])
    files._reserve(db, pid, len(raw))
    latest = files._latest(db, pid, key)
    base = latest['version'] if latest else None
    revision = latest['revision'] + 1 if latest else 1
    native = latest['native'] if latest else uuid4().hex
    if latest:
        previous = json.loads(
            db.execute('SELECT evidence FROM asset_receipts WHERE version=?', (base,)).fetchone()[0]
        )
        if previous['types'] != info['types'] or [o['name'] for o in previous['output']] != header:
            raise ValueError('检测到输出字段或类型漂移，请隔离检查后使用新的工作流编号。')
    report = quality.check(db, pid, header, rows, base)
    version = catalog._asset(pid, 'table', native, name, content, original=original, revision=revision)[
        'version_id'
    ]
    db.execute(
        'INSERT INTO project_files VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (
            pid,
            projects._subject(ctx, db),
            native,
            version,
            revision,
            name,
            key,
            storage.now(),
            kind,
            kind + '-v1',
            original,
            content,
            b'',
            raw,
            kind + '-' + ident,
            storage.digest(info),
            base,
        ),
    )
    controls.publish(db, pid, version, {}, header)
    quality.record(db, pid, version, report)
    db.execute('INSERT INTO asset_receipts VALUES(?,?,?,?)', (pid, ident, version, json.dumps(info)))
    audit.record(ctx, 'data.import', project=pid, target=ident, version=version, db=db)
    return dict(project_id=pid, version_id=version)


def retire(db, pid, version):
    if not installed(db):
        return
    row = db.execute(
        "SELECT run FROM asset_receipts WHERE project=? AND version=? AND json_extract(evidence,'$.run_id')=run",
        (pid, version),
    ).fetchone()
    if not row:
        return
    raw, revision = db.execute('SELECT record,revision FROM etl_runs WHERE id=?', (row[0],)).fetchone()
    run = json.loads(raw)
    digest = run.pop('sha256')
    run.update(state='discarded', revision=revision + 1, updated_at=storage.now())
    db.execute('UPDATE etl_runs SET revision=?,record=? WHERE id=?', (revision + 1, json.dumps(run), row[0]))
    db.execute(
        """DELETE FROM etl_snapshots WHERE sha256=? AND NOT EXISTS(
        SELECT 1 FROM etl_runs WHERE json_extract(record,'$.sha256')=?)""",
        (digest, digest),
    )
