"""Rebuild the task view on demand. No dispatcher, materialized status or retry path."""

import json
from datetime import datetime, timezone

from dataforge import storage
from dataforge.assets import files
from dataforge.etl import ACTIVE, TERMINAL, scoped
from dataforge.ingestion import isolation
from dataforge.web.auth import Denied

from . import commands, projects


def _date(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc).isoformat()
    return value or ''


def _seconds(start, end):
    if not start or not end:
        return None
    try:
        delta = datetime.fromisoformat(_date(end)) - datetime.fromisoformat(_date(start))
        return round(delta.total_seconds(), 3) if delta.days >= 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _delivery(run, read):
    status = run['state']
    remote = run.get('remote_state')
    if remote not in ACTIVE | {'SUCCESS', 'STOP', 'FAILURE', 'READY_STOP'}:
        remote = 'UNKNOWN'
    reason = {
        'failed': 'remote_failure' if remote == 'FAILURE' else 'not_submitted',
        'discarded': 'late_success',
        'conflict': 'conflict',
        'unknown': 'unconfirmed',
        'invalid': 'validation' if run.get('task_instance') else 'node_unverified',
    }.get(status)
    if status == 'invalid' and read:
        reason = {
            'CSV 列名或顺序与批准的流程不符': 'columns',
            '结果行数超出允许范围': 'row_count',
            '主键有空值或重复值': 'key',
            '海豚输出与预览不一致，已隔离。': 'mismatch',
            '未能读取本批次的 result.csv，请检查结果目录和共享权限': 'missing',
        }.get(run.get('message'), reason)
    nodes = (
        run.get('receipts')
        or run.get('contract', {}).get('definition', {}).get('nodes')
        or [dict(code=run.get('task'), version=run.get('task_version'), instance=run.get('task_instance'))]
    )
    item = dict(
        kind='etl',
        id=run['id'],
        name=run.get('workflow'),
        date=run.get('date'),
        legacy=not run.get('workspace_project'),
        created=run.get('created_at', ''),
        attempt=run.get('attempt', 1),
        instance=run.get('instance'),
        remote=remote,
        status=status,
        reason=reason,
        checks=run.get('checks', 0),
        receipt=run['id'],
        updated=run.get('updated_at'),
        seconds=_seconds(
            run.get('created_at'), run.get('updated_at') if status in TERMINAL else storage.now()
        ),
        children=[],
    )
    for node in nodes:
        code = str(node.get('code') or '')
        child = dict(
            code=code,
            version=node.get('version'),
            instance=node.get('instance'),
            seconds=run.get('node_seconds', {}).get(code),
        )
        if read and status == 'ready' and str(run.get('task')) == code:
            item.update(rows=run.get('rows'), bytes=run.get('size'))
            child.update(rows=item['rows'], bytes=item['bytes'])
        item['children'].append(child)
    return item


def _stages(db, ident):
    # New results live in trials. Imported sweeps can still have inline rows.
    runs = {}
    for stage, loads in db.execute(
        """
        SELECT k.key,json_extract(k.value,'$.loads') FROM objects o,json_each(o.payload,'$.calibration') k
        WHERE o.kind='experiments' AND o.id=?""",
        (ident,),
    ):
        if str(stage).isdigit():
            runs[int(stage)] = dict(stage=int(stage), attempts=loads, status='unknown', seconds=None)
    for stage, status, seconds in db.execute(
        """
        SELECT json_extract(r,'$.stage'),json_extract(r,'$.status'),json_extract(r,'$.seconds')
        FROM (SELECT k.value AS r FROM objects o,json_each(o.payload,'$.results') k
              WHERE o.kind='experiments' AND o.id=?
              UNION ALL SELECT payload FROM trials WHERE experiment=?)""",
        (ident, ident),
    ):
        if type(stage) is int:
            runs.setdefault(stage, dict(stage=stage, attempts=None)).update(
                status=status or 'unknown', seconds=seconds
            )
    return [runs[i] for i in sorted(runs)]


def _experiments(db):
    for row in db.execute("""
        SELECT id,json_extract(payload,'$.name','$.grading_kind','$.created_at','$.status',
          '$.batch_id','$.batch_name','$.stats.completed','$.total','$.started_at',
          '$.finished_at','$.cancel_requested') FROM objects
        WHERE kind='experiments' AND json_type(payload,'$.models')='array' ORDER BY rowid"""):
        name, grading, created, status, batch, label, completed, total, start, end, cancel = json.loads(
            row[1]
        )
        yield dict(
            kind='benchmark' if grading == 'benchmark' else 'experiment',
            id=row[0],
            name=name or row[0],
            created=created or '',
            status=status or 'unknown',
            batch=batch,
            group_name=label,
            completed=completed,
            total=total,
            seconds=_seconds(start, end),
            stopping=bool(cancel and status == 'running'),
            stages=_stages(db, row[0]) if grading == 'benchmark' else [],
        )


def _training(ctx, queue, scope, db):
    if not queue:
        return
    if not scope['personal']:
        for item in projects._visible(ctx, queue, scope, db):
            if item.kind not in ('data', 'train', 'evaluate'):
                continue
            yield dict(
                id=item.id,
                kind={'data': 'import', 'train': 'train', 'evaluate': 'assessment'}[item.kind],
                name=item.name,
                status=item.status or 'done',
                team=True,
                created='',
            )
        return
    owner = (ctx.training_scope,)
    with queue.open() as q:
        q.execute('PRAGMA query_only=ON')
        q.execute('BEGIN')
        for ident, name, created, size in q.execute(
            'SELECT id,name,created,length(data) FROM datasets WHERE owner=?', owner
        ):
            yield dict(id=ident, kind='import', name=name, created=_date(created), status='done', bytes=size)
        for ident, name, created in q.execute(
            "SELECT id,json_extract(summary,'$.name'),created FROM assessments WHERE owner=?", owner
        ):
            yield dict(id=ident, kind='assessment', name=name or ident, created=_date(created), status='done')
        for ident, created, start, end, status, name, batch in q.execute(
            """
            SELECT id,created,started,finished,status,json_extract(config,'$.name'),json_extract(config,'$.batch_id')
            FROM jobs WHERE owner=? ORDER BY rowid""",
            owner,
        ):
            yield dict(
                id=ident,
                kind='train',
                name=name or ident,
                created=_date(created),
                status=status,
                batch=batch,
                seconds=_seconds(start, end),
            )


def _receipts(ctx, queue, scope, db, items):
    # Command IDs are safe to show. Never expose submission tokens, inputs or config digests.
    mapping = {(x['kind'], x['id']): x for x in items}
    for row in db.execute(
        'SELECT * FROM project_commands WHERE project=? AND subject=?',
        (scope['id'], projects._subject(ctx, db)),
    ):
        action = row['purpose']
        if action in commands.DRAFTS:
            continue
        try:
            commands._check(ctx, db, scope['id'], action)
        except Denied:
            continue
        ids = commands._domain(ctx, queue, row)
        kind = {'team_train': 'train', 'dataset': 'import', 'batch': 'experiment'}.get(action, action)
        if not ids:
            items.append(
                dict(
                    kind=kind,
                    id=row['id'],
                    receipt=row['id'],
                    created=row['created'],
                    status='unknown' if ids is None else 'deleted',
                    unlinked=True,
                )
            )
        for ident in ids or []:
            if link := mapping.get((kind, ident)):
                link['receipt'] = row['id']


def _batches(items):
    groups = {}
    for item in items:
        if not item.get('batch'):
            yield item
            continue
        groups.setdefault((item['kind'], item['batch']), []).append(item)
    for (_, ident), children in groups.items():
        states = {x['status'] for x in children}
        yield dict(
            kind='batch',
            id=ident,
            name=children[0].get('group_name') or children[0]['name'],
            created=min(x['created'] for x in children),
            status=states.pop() if len(states) == 1 else 'mixed',
            children=children,
            receipt=next((x['receipt'] for x in children if 'receipt' in x), None),
        )


def listing(ctx, queue, pid):
    with storage.connect() as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        scope = projects.require(ctx, pid, db=db)
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        items = list(_training(ctx, queue, scope, db)) + isolation.active(ctx, pid)
        if ctx.full_access and 'cpu_jobs' in tables:
            for row in db.execute('SELECT id,created,status,attempt FROM cpu_jobs WHERE project=?', (pid,)):
                items.append(dict(row, kind='cpu', name='CPU · bootstrap', unlinked=True))
        for asset in files.listing(db, scope):
            version = asset['version_id']
            items.append(
                dict(
                    kind='file' if asset['kind'] == 'table' else 'transform',
                    name=asset['name'],
                    created=_date(asset['created']),
                    id=version,
                    receipt=version,
                    status='done',
                )
            )
        if ctx.full_access and scope['personal']:
            items.extend(_experiments(db))
            if 'etl_runs' in tables:
                items.extend(
                    _delivery(json.loads(r[0]), True)
                    for r in db.execute(
                        "SELECT record FROM etl_runs WHERE json_extract(record,'$.workspace_project') IS NULL"
                    )
                )
        if 'project_commands' in tables:
            _receipts(ctx, queue, scope, db, items)
    rights = set(scope['permissions'])
    unavailable = False
    if 'etl_runs' in tables and ('etl_run' in rights or {'data', 'etl_read'} <= rights):
        try:
            items.extend(scoped.listing(ctx, pid, history=_delivery)['runs'])
        except ValueError:
            unavailable = True
    if projects.require(ctx, pid) != scope:
        projects._deny()
    return dict(
        revision=scope['revision'],
        etl_unavailable=unavailable,
        tasks=sorted(_batches(items), key=lambda x: (x['created'], x['id']), reverse=True),
    )
