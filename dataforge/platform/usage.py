"""Read-only resource rollups. Group after deduplicating physical versions, attempts and trials."""

import json
import math
from collections import defaultdict
from datetime import date, datetime, timezone

from dataforge import storage
from dataforge.models import benchmark
from dataforge.web.auth import Denied

from . import projects
from .tasks import _date


def _tables(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}


def _number(value):
    return type(value) in (int, float) and 0 <= value <= 1e100


def _entry(kind, key, member, created, status, **extra):
    return dict(kind=kind, id=key, member=member, created=_date(created), status=status, **extra)


def _calls(row, count, price):
    if not isinstance(count, int) or count < 0:
        row['incomplete'] = True
        return
    row['calls'] = row.get('calls', 0) + count
    if not _number(price):
        row['unknown_cost_calls'] = row.get('unknown_cost_calls', 0) + count
    elif count:
        row['known_cost'] = row.get('known_cost', 0) + price


def _trial(row, trial, models):
    intervals = trial.get('request_intervals')
    count = (
        len(intervals)
        if isinstance(intervals, list)
        else sum(event.get('event') == 'model' for event in trial.get('trace') or [])
    )
    if not count and (trial.get('tokens') or trial.get('cost') or trial.get('status') == 'failed'):
        count = 1
    known = (
        trial.get('usage_known', True)
        and models.get(trial.get('model_id'), {}).get('price_configured')
        and not (trial.get('status') == 'failed' and not trial.get('tokens'))
        and not any(len(i) < 3 or not i[2] for i in intervals or [])
    )
    _calls(row, count, trial.get('cost') if known else None)


def _load_test(row, exp):
    model = next(iter(exp.get('models') or []), {})
    for stage in benchmark.request_usage(exp):
        for key in ('probe', 'request'):
            n = stage[key + 's']
            a, b = stage[key + '_input'], stage[key + '_output']
            cost = None
            if model.get('price_configured') and _number(a) and _number(b):
                cost = (a * model['input_price'] + b * model['output_price']) / 1e6
            _calls(row, n, cost)


def _evaluations(db, admin, tables):
    batches = defaultdict(list)
    for key, raw in db.execute("SELECT id,payload FROM objects WHERE kind='experiments'"):
        exp = json.loads(raw)
        models = {m['id']: m for m in (exp.get('models') or []) if isinstance(m, dict) and 'id' in m}
        if not models:
            continue
        batch = exp.get('batch_id') or key
        load = exp.get('grading_kind') == 'benchmark'
        row = _entry(
            'benchmark' if load else 'evaluation',
            key,
            admin,
            exp.get('created_at'),
            exp.get('status'),
            batch=batch,
        )
        inline = exp.pop('results', []) or []
        if load:
            exp['results'] = inline + [
                json.loads(r[0]) for r in db.execute('SELECT payload FROM trials WHERE experiment=?', (key,))
            ]
            _load_test(row, exp)
        else:
            seen = set()
            for (payload,) in db.execute('SELECT payload FROM trials WHERE experiment=?', (key,)):
                trial = json.loads(payload)
                seen.add(tuple(trial.get(k) for k in ('dataset_id', 'task_id', 'model_id', 'repeat')))
                _trial(row, trial, models)
            for trial in inline:
                ident = tuple(trial.get(k) for k in ('dataset_id', 'task_id', 'model_id', 'repeat'))
                if ident not in seen:
                    seen.add(ident)
                    _trial(row, trial, models)
            batches[batch].append(row)
        yield row
    for batch, reserved in db.execute('SELECT batch,calls FROM call_budgets'):
        group = batches.get(batch)
        if group:
            missing = reserved - sum(r.get('calls', 0) for r in group)
            if missing > 0:
                row = _entry('reservation', batch, admin, group[0]['created'], 'unknown', batch=batch)
                _calls(row, missing, None)
                yield row
    for table, column, kind in [
        ('dialogue_runs', 'payload', 'dialogue'),
        ('judge_reviews', 'result', 'judge'),
        ('failure_advice', 'payload', 'diagnosis'),
    ]:
        if table in tables:
            for key, created, encoded in db.execute(
                f'SELECT id,created,{column} FROM {table} WHERE owner=?', (admin,)
            ):
                record = json.loads(encoded)
                if kind == 'diagnosis' and record.get('status') != 'preview':
                    record['calls'] = [dict(cost=record.get('cost'))]
                if not record.get('calls'):
                    continue
                row = _entry(kind, key, admin, created, record['status'])
                for call in record['calls']:
                    _calls(row, 1, call.get('cost'))
                yield row
    if 'private_calls' in tables:
        for key, created, raw in db.execute('SELECT id,created,result FROM private_calls'):
            result = json.loads(raw) if raw else {}
            status = ('done' if result['ok'] else 'failed') if result else 'unknown'
            row = _entry('rollout', key, admin, created, status)
            _calls(row, 1, result.get('cost'))
            yield row
    if 'endpoint_probes' in tables:
        for token, created, result in db.execute('SELECT token,created,result FROM endpoint_probes'):
            row = _entry('probe', storage.digest(token)[:16], admin, created, 'done' if result else 'unknown')
            _calls(row, 1, json.loads(result)['cost'] if result else None)
            yield row


def _storage(db, scope, tables, admin):
    pid = scope['id']
    subjects = {
        key: (name or admin) for key, name in db.execute('SELECT subject_id,owner FROM platform_subjects')
    }
    if 'project_files' in tables:
        for key, actor, created, size in db.execute(
            """SELECT version,subject,created,length(original)+length(normalized)
            FROM project_files WHERE project=? AND length(normalized)>0""",
            (pid,),
        ):
            yield _entry('file', key, subjects.get(actor, '—'), created, 'stored', bytes=size)
    if 'project_recipes' in tables:
        for key, actor, created, size in db.execute(
            """SELECT version,subject,published,length(normalized)
            FROM project_recipes WHERE project=? AND version IS NOT NULL AND length(normalized)>0""",
            (pid,),
        ):
            yield _entry('derived', key, subjects.get(actor, '—'), created, 'stored', bytes=size)


def _training(q, ctx, scope, admin):
    tables = _tables(q)
    pid = scope['id']
    if scope['personal']:
        for key, created, size in q.execute(
            'SELECT id,created,length(data) FROM datasets WHERE owner=?', (ctx.training_scope,)
        ):
            yield _entry('dataset', key, ctx.username, created, 'stored', bytes=size)
        source, clause, param = 'jobs', 'owner', ctx.training_scope
    else:
        source, clause, param = 'project_jobs', 'project', pid
    for key, owner, created, started, status, raw, size in q.execute(
        f"""SELECT id,owner,created,started,status,config,
        coalesce(length(input),0)+coalesce(length(artifact),0) FROM {source} WHERE {clause}=?""",
        (param,),
    ):
        cfg = json.loads(raw or '{}')
        cpu = gpu = None
        if started is not None and 'training_usage' in tables:
            measured = q.execute(
                'SELECT cpu_seconds,gpu_seconds FROM training_usage WHERE job=? AND started=?', (key, started)
            ).fetchone()
            if measured:
                cpu, gpu = measured
        if 'training_checkpoints' in tables:
            size += q.execute(
                'SELECT coalesce(sum(length(state)),0) FROM training_checkpoints WHERE job=?', (key,)
            ).fetchone()[0]
        yield _entry(
            'training',
            key,
            owner or admin,
            created,
            status,
            bytes=size,
            attempts=int(started is not None),
            batch=cfg.get('batch_id'),
            cpu_seconds=cpu,
            gpu_seconds=gpu,
        )
    if 'retained_models' in tables:
        for key, owner, created, size in q.execute(
            'SELECT id,owner,created,length(artifact) FROM retained_models WHERE project=?', (pid,)
        ):
            yield _entry('model', key, owner or admin, created, 'stored', bytes=size)


def totals(entries):
    result = {
        k: sum(r.get(k, 0) for r in entries) for k in ('bytes', 'attempts', 'calls', 'unknown_cost_calls')
    }
    result['incomplete'] = any(r.get('incomplete') for r in entries)
    result['known_cost'] = math.fsum(r.get('known_cost', 0) for r in entries)
    result['cost'] = None if result['incomplete'] or result['unknown_cost_calls'] else result['known_cost']
    for metric in ('cpu', 'gpu'):
        key = metric + '_seconds'
        observed = [r[key] for r in entries if r.get('attempts') and _number(r.get(key))]
        result['known_' + metric] = math.fsum(observed)
        result[key] = result['known_' + metric] if len(observed) == result['attempts'] else None
    return result


def report(ctx, queue, pid, *, start='', end='', member=''):
    try:
        lo = date.fromisoformat(start) if start else date.min
        hi = date.fromisoformat(end) if end else date.max
        if lo > hi:
            raise ValueError()
    except (ValueError, TypeError):
        raise ValueError('请核对起止日期。') from None
    with storage.connect() as db:
        db.execute('BEGIN')
        scope = projects.require(ctx, pid, db=db)
        if not scope['personal'] and not ctx.full_access:
            projects._deny()
        admin = db.execute('SELECT username FROM local_admin WHERE id=1').fetchone()[0]
        tables = _tables(db)
        rows = list(_storage(db, scope, tables, admin))
        if ctx.full_access and 'cpu_attempts' in tables:
            for row in db.execute(
                """SELECT j.id,j.owner,a.created,a.status,a.cpu,a.attempt FROM cpu_jobs j
                   JOIN cpu_attempts a ON a.job=j.id WHERE j.project=?""",
                (pid,),
            ):
                rows.append(
                    _entry(
                        'cpu',
                        f'{row[0]}-{row[5]}',
                        row[1],
                        row[2],
                        row[3],
                        attempts=1,
                        cpu_seconds=row[4],
                        gpu_seconds=0,
                    )
                )
        if scope['personal'] and ctx.full_access:
            rows.extend(_evaluations(db, admin, tables))
        if queue:
            with queue.open() as q:
                q.execute('BEGIN')
                rows.extend(_training(q, ctx, scope, admin))
    if projects.require(ctx, pid) != scope:
        raise Denied(403, '项目已更新，请重新读取。')
    entries = []
    for row in rows:
        if member and row['member'] != member:
            continue
        if start or end:
            try:
                day = datetime.fromisoformat(row['created']).astimezone(timezone.utc).date()
            except (ValueError, TypeError, OverflowError):
                continue
            if not lo <= day <= hi:
                continue
        entries.append(row)
    entries.sort(key=lambda r: r['created'], reverse=True)
    return dict(
        revision=scope['revision'],
        members=sorted({r['member'] for r in rows}),
        totals=totals(entries),
        entries=entries,
        training=bool(queue),
    )
