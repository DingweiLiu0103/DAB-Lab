"""Session-authorized requests. Model deserialization stays in a one-shot CPU worker."""

import json
import time

from dataforge.platform import audit, projects
from dataforge.training import checks, recipes
from dataforge.training.catalog import CATALOG
from dataforge.web.auth import Denied

from . import controls, files, incidents, models, monitor, releases, transforms

SCHEMA = """CREATE TABLE IF NOT EXISTS project_endpoints(
project TEXT PRIMARY KEY,generation INTEGER NOT NULL,active TEXT,previous TEXT)"""


def _wait(queue, owner, key):
    deadline = time.monotonic() + checks.TIMEOUT
    while time.monotonic() < deadline:
        item = checks.get(queue, key, owner)
        state = item.pop('status')
        if state == 'done':
            return item
        if state == 'failed':
            raise ValueError(item['error'])
        time.sleep(0.15)
    raise ValueError('预测超时，请检查训练进程。')


def _target(ctx, jobs, scope, key):
    if not isinstance(key, str) or len(key) != 64:
        raise ValueError('未选择保留版本，或项目预测服务已停止。')
    row = jobs.execute(
        'SELECT * FROM retained_models WHERE project=? AND id=?', (scope['id'], key)
    ).fetchone()
    if not row or scope['personal'] and row['owner'] != ctx.training_scope:
        raise ValueError('版本不再可用。')
    models._verified(row['artifact'], row)
    spec = CATALOG[json.loads(row['config'])['algorithm']]
    if spec['sample'] != spec['task'] or spec['task'] not in ('classification', 'regression'):
        raise ValueError('仅支持表格分类和回归模型。')
    return json.loads(row['proof'])['artifact']


def _resolve(ctx, jobs, scope, body):
    pid = scope['id']
    if type(body['revision']) is not int or body['revision'] != scope['revision']:
        projects._deny()
    jobs.execute(SCHEMA)
    slot = jobs.execute('SELECT * FROM project_endpoints WHERE project=?', (pid,)).fetchone()
    state = dict(slot) if slot else dict(project=pid, generation=0, active=None, previous=None)
    if 'generation' in body and (
        type(body['generation']) is not int or body['generation'] != state['generation']
    ):
        raise Denied(409, '部署版本已变化，请重新核对。')
    return releases.attach(jobs, state)


def _features(db, scope):
    if not transforms.installed(db):
        return []
    pid = scope['id']
    available = {r['version_id'] for r in files.listing(db, scope) if r['kind'] == 'derived'}
    result = []
    for row in db.execute(
        """SELECT version,name,revision,plan FROM project_recipes
                    WHERE project=? AND processor LIKE 'graph-%' ORDER BY rowid DESC""",
        (pid,),
    ):
        if row['version'] not in available:
            continue
        if not any(n['op'] == 'asof' for n in json.loads(row['plan'])['nodes']):
            continue
        try:
            controls.allow(db, pid, row['version'], 'test')
        except Denied:
            continue
        result.append(dict(id=row['version'], name=row['name'], revision=row['revision']))
    return result


def feature_rows(db, scope, version, columns):
    if not isinstance(version, str) or not any(x['id'] == version for x in _features(db, scope)):
        raise Denied(403, '时点特征表不可用。')
    raw, digest = db.execute(
        'SELECT normalized,content FROM project_recipes WHERE project=? AND version=?', (scope['id'], version)
    ).fetchone()
    if files._digest(raw) != digest:
        raise ValueError('时点特征表内容不匹配。')
    header, rows = recipes.read_csv(raw)
    if (
        not isinstance(columns, list)
        or not 1 <= len(columns) <= len(header)
        or not all(c in header for c in columns)
        or len(set(columns)) != len(columns)
        or len(rows) > 500
    ):
        raise ValueError('请核对模型列名和时点特征表，最多 500 行。')
    positions = [header.index(c) for c in columns]
    return [[r[j] for j in positions] for r in rows]


def request(ctx, queue, body):
    action = body.get('action')
    pid = body.get('project_id')
    options = {
        **releases.FIELDS,
        **monitor.FIELDS,
        **incidents.FIELDS,
        'status': set(),
        'features': set(),
        'feature_batch': {'id', 'columns', 'source'},
        'activate': {'id', 'generation', 'confirmed'},
        'rollback': {'generation', 'confirmed'},
        'stop': {'generation', 'confirmed'},
        'onnx': {'id'},
        'schema': {'id'},
        'batch': {'id', 'columns', 'rows'},
        'predict': {'generation', 'columns', 'rows'},
    }
    if (
        not isinstance(action, str)
        or action not in options
        or set(body) != options[action] | {'project_id', 'revision', 'action'}
    ):
        raise ValueError('请核对模型版本、操作和参数。')
    if action in incidents.FIELDS:
        return incidents.handle(ctx, queue, body)
    if action in releases.FIELDS:
        return releases.handle(ctx, queue, body)
    tracked = action == 'track'
    if tracked:
        if body['confirmed'] is not True or not isinstance(body['rows'], list) or len(body['rows']) != 1:
            raise ValueError('请确认仅跟踪一行预测。')
        action = 'predict'
    owner = 'serving:' + ctx.username
    with models._scope(ctx, queue, pid, write=True, export=True) as (db, jobs, scope):
        state = _resolve(ctx, jobs, scope, body)
        if (tracked or action == 'feedback') and not scope['personal']:
            projects._deny()
        if action in ('monitor', 'feedback'):
            key = body['id']
            _target(ctx, jobs, scope, key)
            if action == 'feedback':
                return monitor.feedback(ctx, db, jobs, pid, key, body)
            return monitor.summary(jobs, pid, key)
        if action == 'features':
            return dict(sources=_features(db, scope))
        if action == 'status':
            return state
        if action in ('activate', 'rollback', 'stop'):
            if not (ctx.full_access or scope['personal']):
                projects._deny()
            if body.get('confirmed') is not True:
                raise ValueError('请明确确认服务变更。')
            if action != 'stop' and state.get('release'):
                raise ValueError('请先完成或撤销发布。')
            if action == 'activate' and state.get('controlled') and (state['active'] or state['previous']):
                raise ValueError('受控服务请使用影子验证，停服后可回滚。')
            key = (
                body.get('id')
                if action == 'activate'
                else state['previous']
                if action == 'rollback'
                else None
            )
            if action != 'stop':
                _target(ctx, jobs, scope, key)
            if key == state['active']:
                raise ValueError('部署目标未变化。')
            state.pop('release', None)
            state.update(previous=state['active'], active=key, generation=state['generation'] + 1)
            jobs.execute(
                'INSERT OR REPLACE INTO project_endpoints VALUES(:project,:generation,:active,:previous)',
                state,
            )
            audit.record(
                ctx,
                'deployment.change',
                project=pid,
                target=key or 'stopped',
                version=str(state['generation']),
                db=db,
            )
            return state
        key = releases.route(jobs, state) if action == 'predict' else body['id']
        sha = _target(ctx, jobs, scope, key)
        if not (queue.online(jobs) or {}).get('serving'):
            raise ValueError('请检查或升级训练进程。')
        payload = {k: body[k] for k in ('columns', 'rows') if k in body}
        if action == 'feature_batch':
            payload['rows'] = feature_rows(db, scope, body['source'], body['columns'])
            if len(json.dumps(payload).encode()) > 1_000_000:
                raise ValueError('时点特征表过大，请减少行数。')
        config = dict(serving=action, project=pid, version=key, artifact=sha)
        ident = checks.enqueue(jobs, owner, config, json.dumps(payload, allow_nan=False).encode())['id']
    started = time.monotonic()
    cpu = None
    success = False
    try:
        result = _wait(queue, owner, ident)
        cpu = result.pop('cpu_seconds', None)
        with models._scope(ctx, queue, pid, write=True, export=True) as (db, jobs, scope):
            latest = _resolve(ctx, jobs, scope, body)
            if action == 'predict' and key != state['active']:
                releases.validate_candidate(jobs, latest)
            if action == 'feature_batch':
                if feature_rows(db, scope, body['source'], body['columns']) != payload['rows']:
                    projects._deny()
                audit.record(ctx, 'data.export', project=pid, target=body['source'], version=action, db=db)
            if _target(ctx, jobs, scope, key) != sha:
                projects._deny()
            if tracked:
                monitor.issue(jobs, pid, key, payload, result)
            audit.record(
                ctx,
                'model.export' if action == 'onnx' else 'data.export',
                project=pid,
                target=key,
                version=action,
                db=db,
            )
        success = not any('error' in r for r in result.get('rows', []))
        return dict(result, version=key)
    finally:
        with queue.open(True) as jobs:
            jobs.execute('DELETE FROM previews WHERE id=? AND owner=?', (ident, owner))
            if action == 'predict' and key != state['active']:
                releases.observe(jobs, state, key, started, success)
            if (
                action == 'predict'
                and jobs.execute(
                    'SELECT 1 FROM retained_models WHERE project=? AND id=?', (pid, key)
                ).fetchone()
            ):
                monitor.observe(
                    jobs, pid, key, payload['rows'], success, round(1000 * (time.monotonic() - started)), cpu
                )
