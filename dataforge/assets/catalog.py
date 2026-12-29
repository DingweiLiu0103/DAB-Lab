"""Build a read-only, project-scoped index. No copy of credentials, rows or predictions."""

import hashlib
import json
import re
from collections import Counter

from dataforge import storage
from dataforge.platform import projects
from dataforge.web.auth import Denied


def _hash(value):
    return value if isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) else None


def _asset(
    project,
    kind,
    native,
    name,
    content,
    *,
    original=None,
    recipe=None,
    split=None,
    protocol=None,
    revision=None,
    parents=(),
    created=None,
    report=None,
):
    asset_id = storage.digest([project, kind, native])
    # Mutable visibility of parent links never changes the version of a frozen result.
    version_id = storage.digest([asset_id, content, revision, original, recipe, split, protocol])
    return dict(
        asset_id=asset_id,
        version_id=version_id,
        kind=kind,
        native_id=native,
        name=name or native,
        created=created,
        revision=revision,
        content=content,
        original=original,
        recipe=recipe,
        split=split,
        protocol=protocol,
        parents=list(parents),
        **({'report': report} if report else {}),
    )


def _snapshot(pid, kind, record):
    # engine.manifest drops created_at for datasets and can freeze a subset of tasks.
    if kind == 'question_set':
        payload = {k: v for k, v in record.items() if k != 'created_at'}
        original = _hash(record.get('table_sha256'))
    else:
        payload = record
        original = None
    return _asset(
        pid,
        kind,
        record['id'],
        record.get('name'),
        storage.digest(payload),
        original=original,
        revision=record.get('revision') or record.get('version') or None,
        created=record.get('created_at'),
        parents=[record['project_source']['version']]
        if kind == 'question_set'
        and record.get('project_source', {}).get('project_id') == pid
        and _hash(record['project_source'].get('version'))
        else [],
    )


def _evaluation(db, pid):
    for kind, ident, raw in db.execute("""SELECT kind,id,payload FROM objects
        WHERE kind IN ('datasets','models','experiments') ORDER BY kind,id"""):
        obj = json.loads(raw)
        if kind != 'experiments':
            yield _snapshot(pid, 'question_set' if kind == 'datasets' else 'connection', obj)
            continue
        if obj.get('status') in ('queued', 'running'):
            continue
        manifest = obj.get('manifest') or {}
        protocol = (
            storage.digest(manifest)
            if manifest and storage.digest(manifest) == obj.get('protocol_hash')
            else None
        )
        parents = []
        evidence_rows = {'question_set': [], 'connection': []}
        kind = 'benchmark' if obj.get('grading_kind') == 'benchmark' else 'evaluation'
        for category, records in (
            ('question_set', manifest.get('datasets', [])),
            ('connection', obj.get('models', [])),
        ):
            for record in records:
                if isinstance(record, dict) and record.get('id'):
                    frozen = _snapshot(pid, category, record)
                    parents.append(frozen['version_id'])
                    evidence_rows[category].append(dict(name=frozen['name'], version=frozen['version_id']))
                    if category == 'question_set' and protocol:
                        # A selected subset may have no exact counterpart in the current catalog.
                        parents.extend(frozen['parents'])
                        if kind == 'evaluation' and record.get('retest_source'):
                            kind = 'retest'
        # Include persisted trials, streamed without reading protected fields into the response.
        evidence = hashlib.sha256(storage.digest(obj).encode())
        for row in db.execute('SELECT payload FROM trials WHERE experiment=? ORDER BY rowid', (ident,)):
            evidence.update(hashlib.sha256(row[0].encode()).digest())
        yield _asset(
            pid,
            'experiment',
            ident,
            obj.get('name'),
            evidence.hexdigest(),
            protocol=protocol,
            report=dict(
                kind=kind,
                batch_id=obj.get('batch_id'),
                inputs=evidence_rows['question_set'],
                models=evidence_rows['connection'],
            ),
            parents=list(dict.fromkeys(parents)),
            created=obj.get('created_at'),
        )


def _blob(db, table, rowid):
    column = 'data' if table == 'datasets' else 'artifact'
    with db.blobopen(table, column, rowid, readonly=True) as blob:
        h = hashlib.sha256()
        while chunk := blob.read(1024 * 1024):
            h.update(chunk)
        return h.hexdigest()


def _training(db, scope, owner, entries, tables):
    pid = scope['id']
    personal = scope['personal']
    # Only join native identities for which this project and reader have a grant.
    aliases = {} if personal else {(i.kind, i.owner, i.source): i.id for i in entries}

    def visible(kind, who, key):
        if personal:
            return key if who == owner and not key.startswith('team-') else None
        return aliases.get((kind, who, key))

    by_version = {}
    rows = []
    links = []

    def add(row, key, refs):
        rows.append(row)
        if row['content']:
            by_version[(*key, row['content'])] = row['version_id']
        links.append((row, refs))

    for data in db.execute("""SELECT d.rowid,d.id,d.owner,d.name,d.sha256,d.created,p.lineage,d.kind
                FROM datasets d LEFT JOIN dataset_plans p ON p.dataset_id=d.id ORDER BY d.id"""):
        num, key, who, name, recorded, created, raw, kind = data
        native = visible('data', who, key)
        if not native:
            continue
        digest = _blob(db, 'datasets', num)
        plan = json.loads(raw) if raw else {}
        if digest != recorded or plan.get('sha256', digest) != digest:
            plan = {}
        source = _hash(plan.get('source_sha256'))
        parent = ('data', who, plan.get('source_id'), source)
        original = (source if personal else None) if raw else (_hash(digest) if digest == recorded else None)
        add(
            _asset(
                pid,
                'test_data' if kind == 'test_csv' else 'training_data',
                native,
                name,
                _hash(digest),
                original=original,
                recipe=_hash(plan.get('version')),
                parents=[plan['asset_version']]
                if personal and plan.get('project_id') == pid and plan.get('asset_version') in tables
                else [],
                created=created,
            ),
            ('data', who, key),
            [parent],
        )
    for table in ('jobs', 'project_jobs'):
        if table == 'project_jobs' and personal:
            continue
        where, parameters = ('AND owner=?', (owner,)) if personal else ('', ())
        if table == 'project_jobs':
            where, parameters = 'AND project=?', (pid,)
        source = 'source' if table == 'project_jobs' else 'NULL'
        for row in db.execute(
            f"""SELECT rowid,id,owner,created,config,validation,{source} FROM {table}
            WHERE status='done' AND length(artifact)>0 {where} ORDER BY id""",
            parameters,
        ):
            num, key, who, created, raw, validation, link = row
            native = visible('model', who, key)
            if not native:
                continue
            config = json.loads(raw)
            split = _hash((json.loads(validation or 'null') or {}).get('split_sha256'))
            dataset = config.get('dataset_id')
            digest = _hash(config.get('sha256'))
            # A deleted training dataset cannot be reconstructed. A verified plan can
            # still identify the originating project table without exposing any rows.
            plan = config.get('workbench') or {}
            origin = plan.get('asset_version')
            upstream = []
            if (
                personal
                and digest
                and plan.get('sha256') == digest
                and plan.get('project_id') == pid
                and origin in tables
                and ('data', who, dataset, digest) not in by_version
            ):
                upstream.append(origin)
            if link:
                # Team actor and shared input owner need not be the same person.
                refs = [
                    ('data', i.owner, dataset, digest)
                    for i in entries
                    if i.kind == 'data' and i.id == link and i.source == dataset
                ]
            else:
                refs = [('data', who, dataset, digest)]
            add(
                _asset(
                    pid,
                    'weights',
                    native,
                    config.get('name'),
                    _blob(db, table, num),
                    recipe=_hash(plan.get('version')),
                    parents=upstream,
                    split=split,
                    report=dict(kind='validation', input=digest) if personal else dict(kind='shared'),
                    created=created,
                ),
                ('model', who, key),
                refs,
            )
    for key, who, created in db.execute('SELECT id,owner,created FROM assessments ORDER BY id'):
        native = visible('evaluate', who, key)
        if not native:
            continue
        raw, report = db.execute(
            'SELECT summary,report FROM assessments WHERE id=? AND owner=?', (key, who)
        ).fetchone()
        summary = json.loads(raw)
        protocol = json.loads(report).get('comparison', {}).get('protocol')
        refs = [
            ('model', who, summary.get('job_id'), _hash(summary.get('model_sha256'))),
            ('data', who, summary.get('dataset_id'), _hash(summary.get('data_sha256'))),
        ]
        add(
            _asset(
                pid,
                'assessment',
                native,
                summary.get('name'),
                hashlib.sha256(report.encode()).hexdigest(),
                protocol=storage.digest(protocol) if protocol else None,
                report=dict(
                    kind='assessment',
                    input=_hash(summary.get('data_sha256')),
                    model=_hash(summary.get('model_sha256')),
                )
                if personal
                else dict(kind='shared'),
                created=created,
            ),
            ('evaluate', who, key),
            refs,
        )
    for row, refs in links:
        row['parents'] += [by_version[k] for k in refs if k in by_version]
    return rows


def build(ctx, queue, pid):
    from dataforge.reports import rag

    from . import files

    with storage.connect() as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        scope = projects.require(ctx, pid, db=db)
        assets = list(_evaluation(db, pid)) if scope['personal'] and ctx.full_access else []
        if (
            scope['personal']
            and ctx.full_access
            and db.execute("SELECT 1 FROM sqlite_schema WHERE name='dialogue_runs'").fetchone()
        ):
            for (encoded,) in db.execute(
                """SELECT payload FROM dialogue_runs
                WHERE owner=? AND json_extract(payload,'$.status') IN ('done','error','budget')""",
                (ctx.username,),
            ):
                record = json.loads(encoded)
                conn = _asset(
                    pid,
                    'connection',
                    record['model'],
                    record['name'],
                    record['model_snapshot'],
                    revision=record['version'],
                )
                assets.append(
                    _asset(
                        pid,
                        'dialogue',
                        record['id'],
                        record['name'],
                        storage.digest(record),
                        protocol=storage.digest(
                            [record['protocol'], record['prompt'], record['messages'], record['checks']]
                        ),
                        parents=[conn['version_id']],
                        created=record['created'],
                        report=dict(
                            kind='dialogue',
                            models=[dict(name=record['name'], version=record['model_snapshot'])],
                            input=record['prompt'],
                        ),
                    )
                )
        tables = files.listing(db, scope)
        assets.extend(tables)
        assets.extend(rag.assets(db, scope, tables))
        if queue:
            entries = [] if scope['personal'] else projects._visible(ctx, queue, scope, db)
            with queue.open() as jobs:
                jobs.execute('PRAGMA query_only=ON')
                jobs.execute('BEGIN')
                assets.extend(
                    _training(jobs, scope, ctx.training_scope, entries, {t['version_id'] for t in tables})
                )
    if projects.require(ctx, pid) != scope:
        raise Denied(403, '项目已更新，请重新读取。')
    return dict(
        project_id=pid,
        revision=scope['revision'],
        assets=assets,
        counts=dict(Counter(a['kind'] for a in assets)),
    )
