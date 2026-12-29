"""One confirmed step per request. Write intent before admission, then only read its receipt."""

import json
from uuid import uuid4

from dataforge import storage
from dataforge.assets import controls, files, quality
from dataforge.training import assessments, recipes
from dataforge.web.auth import Denied

from . import audit, commands, projects

SCHEMA = """CREATE TABLE IF NOT EXISTS project_pipelines(
 id TEXT PRIMARY KEY, project TEXT NOT NULL, subject TEXT NOT NULL,
 epoch INTEGER NOT NULL, payload TEXT NOT NULL)"""
_STEPS = ('check', 'train_set', 'test_set', 'train', 'test', 'evaluate')
_ACTIONS = dict(train_set='dataset', test_set='dataset', train='train', evaluate='batch')
_ALGORITHMS = {'ridge_classifier': 'classification', 'random_forest': 'classification', 'ridge': 'regression'}
_FIELDS = {'train', 'test', 'features', 'target', 'group', 'algorithm', 'dataset', 'model', 'calls'}


def _authorize(ctx, body, db):
    if not ctx.full_access:
        raise Denied(403, '流程需要完整管理员登录。')
    scope = files._authorize(ctx, body, db=db)
    if not scope['personal'] or not {'data', 'train', 'export', 'evaluate'} <= set(scope['permissions']):
        projects._deny()
    return scope, projects._subject(ctx, db)


def _inputs(
    ctx,
    pid,
    p,
):
    if (
        not isinstance(p, dict)
        or set(p) != _FIELDS
        or any(
            not isinstance(p[k], str) or not p[k] or len(p[k]) > 128
            for k in _FIELDS - {'calls', 'features', 'group'}
        )
        or p['algorithm'] not in _ALGORITHMS
        or p['train'] == p['test']
        or type(p['calls']) is not int
        or not isinstance(p['group'], str)
        or len(p['group']) > 80
    ):
        raise ValueError('请指定不同训练和测试版本、受支持的 CPU 算法、题集与模型。')
    task = _ALGORITHMS[p['algorithm']]
    keys = recipes.names(p['features'])
    if not keys or keys != p['features']:
        raise ValueError('请选择特征列。')
    used = keys + [p['target']] + ([p['group']] if p['group'] else [])
    recipes.names(used)
    # Recipes replace group keys with dataset-local codes. Compare authorized source
    # values before that transformation, never the codes or just the feature vectors.
    entities = {}
    for role in ('train', 'test'):
        version = p[role]
        controls.check_delivery(pid, version, role, used)
        cols, rows = recipes.read_csv(files.read(ctx, pid, version))
        if not set(used) <= set(cols):
            raise ValueError('所选字段在训练和测试版本中必须同时存在。')
        if p['group']:
            index = cols.index(p['group'])
            entities[role] = {row[index] for row in rows}
        del rows
    if entities:
        if any('' in keys for keys in entities.values()):
            raise ValueError('训练表或测试表的实体列为空，请补齐后重新选择版本。')
        if not entities['train'].isdisjoint(entities['test']):
            raise ValueError('训练表与测试表存在实体重叠，请按实体分开两份数据。')
    data = storage.get('datasets', p['dataset'])
    source = data.get('project_source') or {}
    if (
        source.get('project_id') != pid
        or source.get('version') != p['train']
        or data['source'] != 'scenario-table'
    ):
        raise ValueError('请选择从该训练源版本发布的项目表格题集。')
    controls.check_delivery(pid, p['train'], 'questions', source['columns'])
    model = storage.get('models', p['model'])
    total = len(data['tasks'])
    if not 1 <= total <= p['calls'] <= 10000:
        raise ValueError('调用预算不足或超过上限。')
    return dict(
        models={model['id']: storage.digest(model)}, datasets={data['id']: storage.digest(data)}
    ), dict(model=model['name'], dataset=data['name'], questions=total, columns=source['columns'], task=task)


def _options(db, scope):
    sources = [
        dict(id=r['version_id'], name=r['name'], revision=r['revision'])
        for r in files.listing(db, scope)
        if r['kind'] in ('table', 'derived')
    ]
    versions = {s['id'] for s in sources}
    datasets = [
        dict(id=d['id'], name=d['name'], source=d['project_source']['version'], count=len(d['tasks']))
        for d in storage.all_of('datasets')
        if d.get('source') == 'scenario-table'
        and d.get('project_source', {}).get('project_id') == scope['id']
        and d['project_source']['version'] in versions
    ]
    models = [dict(id=m['id'], name=m['name']) for m in storage.all_of('models')]
    return dict(sources=sources, datasets=datasets, models=models)


def _save(ctx, body, run, *, new=False):
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        scope, subject = _authorize(ctx, body, db)
        pid = scope['id']
        previous = run['epoch']
        run['epoch'] += 1
        raw = json.dumps(run)
        if new:
            if (
                db.execute('SELECT count(*) FROM project_pipelines WHERE project=?', (pid,)).fetchone()[0]
                >= 200
            ):
                raise ValueError('流程数量达到上限。')
            db.execute(
                'INSERT INTO project_pipelines VALUES(?,?,?,?,?)',
                (run['id'], pid, subject, run['epoch'], raw),
            )
        elif (
            db.execute(
                """UPDATE project_pipelines SET epoch=?,payload=?
                 WHERE id=? AND project=? AND subject=? AND epoch=?""",
                (run['epoch'], raw, run['id'], pid, subject, previous),
            ).rowcount
            != 1
        ):
            raise Denied(409, '步骤已变化，请刷新。')
        audit.record(
            ctx,
            'pipeline.change',
            project=pid,
            target=run['id'],
            version=f"{run['epoch']}-{run['step']}-{run['state']}",
            db=db,
        )
    return run


def _check_assessment(ctx, q, ids):
    with q.open() as db:
        saved = db.execute(
            'SELECT report FROM assessments WHERE id=? AND owner=?',
            (ids['test'], ctx.training_scope),
        ).fetchone()
    report = json.loads(saved[0]) if saved else {}
    if report.get('job_id') != ids['train'] or report.get('dataset_id') != ids['test_set']:
        raise ValueError('独立测试报告已删除或与流程不符，请重新核对后新建流程。')


def _check_admission(ctx, db, body, run):
    scope, subject = _authorize(ctx, body, db)
    pending = db.execute(
        'SELECT 1 FROM project_pipelines WHERE id=? AND project=? AND subject=? AND epoch=?',
        (run['id'], scope['id'], subject, run['epoch']),
    ).fetchone()
    if not pending:
        raise Denied(409, '步骤已变化，请刷新。')
    plan = run['plan']
    versions = {item['version_id'] for item in files.listing(db, scope)}
    if not {plan['train'], plan['test']} <= versions:
        projects._deny()
    used = [*plan['features'], plan['target']]
    if plan['group']:
        used.append(plan['group'])
    for role in ('train', 'test'):
        controls.allow(db, scope['id'], plan[role], role, used)
    controls.allow(db, scope['id'], plan['train'], 'questions', run['selection']['columns'])
    for kind, snapshots in run['snapshots'].items():
        for ident, expected in snapshots.items():
            row = db.execute('SELECT payload FROM objects WHERE kind=? AND id=?', (kind, ident)).fetchone()
            if not row or storage.digest(json.loads(row[0])) != expected:
                raise ValueError('题集或模型已变化，请新建流程重新确认。')


def _still_current(ctx, body, run, current):
    # The queue holds a write lock. Only read the workspace, never take its write lock here.
    with storage.connect() as db:
        db.execute('BEGIN')
        _check_admission(ctx, db, body, run)
    return current()


def _deliver(ctx, q, body, r, current):
    pid = body['project_id']
    p = r['plan']
    step = r['step']
    token = r['attempts'][-1]['token']
    ids = r['results']

    def still_current():
        return _still_current(ctx, body, r, current)

    def queue_guard(_jobs):
        files.check_session(still_current)

    if step in ('train_set', 'test_set'):
        purpose = step.split('_')[0]
        payload = dict(
            project_id=pid,
            revision=body['revision'],
            purpose=purpose,
            source=p[purpose],
            name=purpose + '-' + r['id'][:10],
            task=r['selection']['task'],
            target=p['target'],
            features=p['features'],
        )
        if p['group']:
            payload['group'] = p['group']
    elif step == 'train':
        payload = dict(
            name='CPU-' + r['id'][:10],
            source='dataset',
            dataset_id=ids['train_set'],
            algorithm=p['algorithm'],
            device='cpu',
        )
    elif step == 'test':
        q.evaluate(
            dict(id=ids['train'], dataset_id=ids['test_set']),
            ctx.training_scope,
            preview_id=token,
            before_commit=queue_guard,
        )
        return
    else:
        from dataforge.web import audit_events

        payload = dict(
            name='Pipeline-' + r['id'][:10],
            model_ids=[p['model']],
            dataset_ids=[p['dataset']],
            architectures=['single'],
            repeats=1,
            max_batch_calls=p['calls'],
            project_egress=True,
            snapshots=r['snapshots'],
            submission_id=token,
        )

        def guard(db):
            try:
                _check_admission(ctx, db, body, r)
                _check_assessment(ctx, q, ids)
                files.check_session(current)
            except (ValueError, Denied):
                # Propagating out of save_trials_batch rolls back the receipt, budget and experiment.
                r['attempts'][-1]['rejected'] = True
                raise

        commands.submit(
            ctx,
            q,
            'batch',
            payload,
            on_accept=lambda receipt: audit_events.experiment(ctx, receipt),
            before_commit=guard,
        )
        return
    commands.submit(
        ctx,
        q,
        _ACTIONS[step],
        dict(payload, submission_id=token),
        current=still_current,
        before_commit=queue_guard if step == 'train' else None,
    )


def _complete(r):
    index = _STEPS.index(r['step'])
    if index + 1 == len(_STEPS):
        r['state'] = 'done'
    else:
        r.update(step=_STEPS[index + 1], state='ready')


def _poll(ctx, q, body, r, current):
    pid = body['project_id']
    step = r['step']
    attempt = r['attempts'][-1]
    token = attempt['token']
    owner = ctx.training_scope
    if step == 'test':
        ident = token
        status = assessments.reconcile(
            q,
            ident,
            owner,
            job_id=r['results']['train'],
            dataset_id=r['results']['test_set'],
            before_commit=lambda: files.check_session(lambda: _still_current(ctx, body, r, current)),
        )
        if status == 'missing' and attempt.get('id') != token:
            # A second tab can poll while the first request is still preparing the test.
            return
        attempt['id'] = ident
        if status == 'pending':
            return
        if status != 'saved':
            attempt['reason'] = status
            r['state'] = 'failed'
            return
    else:
        receipt = commands.reconcile(ctx, q, pid, _ACTIONS[step], token)
        if receipt['state'] == 'unknown':
            return
        if receipt['state'] != 'accepted' or len(receipt['ids']) != 1:
            r['state'] = 'removed'
            return
        ident = receipt['ids'][0]
        attempt['id'] = ident
        if step == 'train':
            with q.open() as db:
                job = db.execute('SELECT status FROM jobs WHERE id=? AND owner=?', (ident, owner)).fetchone()
            if not job or job[0] == 'failed':
                r['state'] = 'failed'
                return
            if job[0] == 'cancelled':
                r['state'] = 'cancelled'
                return
            if job[0] != 'done':
                return
        if step == 'evaluate':
            exp = storage.get('experiments', ident, detail=False, missing_ok=True)
            if not exp:
                r['state'] = 'removed'
                return
            if exp['status'] != 'completed':
                # Only the experiment page may resume an interrupted evaluation.
                r['state'] = {
                    'failed': 'halted',
                    'cancelled': 'halted',
                    'stopped': 'halted',
                    'interrupted': 'interrupted',
                }.get(exp['status'], 'pending')
                return
    attempt['id'] = ident
    r['results'][step] = ident
    _complete(r)


def _public(run):
    return dict(run, attempts=[{k: v for k, v in a.items() if k != 'token'} for a in run['attempts']])


def request(ctx, q, body, *, current=lambda: True):
    if not q:
        raise ValueError('请先启用训练服务。')
    action = body.get('action')
    base = {'action', 'project_id', 'revision'}
    pid = body.get('project_id')
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        scope, subject = _authorize(ctx, body, db)
        db.execute(SCHEMA)
        if action == 'list' and set(body) == base:
            runs = [
                _public(json.loads(row[0]))
                for row in db.execute(
                    'SELECT payload FROM project_pipelines WHERE project=? AND subject=? ORDER BY rowid DESC',
                    (pid, subject),
                )
            ]
            return dict(runs=runs, **_options(db, scope))
        if action == 'create' and set(body) == base | {'plan'}:
            plan = body['plan']
        else:
            if (
                action not in ('advance', 'cancel', 'retry', 'refresh')
                or set(body) - {'egress', 'billing'} != base | {'id', 'epoch'}
                or not isinstance(body['id'], str)
            ):
                raise ValueError('流程操作无效。')
            row = db.execute(
                'SELECT payload FROM project_pipelines WHERE id=? AND project=? AND subject=?',
                (body['id'], pid, subject),
            ).fetchone()
            if not row:
                projects._deny()
            r = json.loads(row[0])
            if (
                type(body['epoch']) is not int
                or r['epoch'] != body['epoch']
                or r['revision'] != body['revision']
            ):
                raise Denied(409, '项目或流程已变化，请刷新。')
    if action == 'create':
        snapshots, selection = _inputs(ctx, pid, plan)
        run = dict(
            id=uuid4().hex,
            epoch=0,
            revision=body['revision'],
            plan=plan,
            snapshots=snapshots,
            selection=selection,
            state='ready',
            step='check',
            attempts=[],
            results={},
        )
        return _public(_save(ctx, body, run, new=True))
    state = r['state']
    step = r['step']
    if action == 'refresh' and (
        state == 'pending' or step == 'evaluate' and state in ('interrupted', 'halted')
    ):
        _poll(ctx, q, body, r, current)
        # A read before admission must not invalidate the submitter's pending epoch.
        if r == json.loads(row[0]):
            return _public(r)
        return _public(_save(ctx, body, r))
    if action == 'cancel' and (state in ('ready', 'failed') or state == 'pending' and step != 'evaluate'):
        r['state'] = 'cancelled'
        return _public(_save(ctx, body, r))
    if not (
        action == 'advance'
        and state == 'ready'
        or action == 'retry'
        and state == 'failed'
        and step != 'evaluate'
    ):
        raise ValueError('请核对当前步骤，已提交的操作只能对账。')
    if step == 'evaluate':
        if body.get('egress') is not True or body.get('billing') is not True:
            raise ValueError('请单独确认本次题集外发和计费上限。')
    elif 'egress' in body or 'billing' in body:
        raise ValueError('当前步骤不接受外发或计费授权。')
    if len(r['attempts']) >= 32:
        raise ValueError('流程重试次数已达上限。')
    if _inputs(ctx, pid, r['plan'])[0] != r['snapshots']:
        raise ValueError('题集或模型已变化，请新建流程重新确认。')
    if step == 'check':
        for key in ('train', 'test'):
            if quality.report(ctx, q, pid, r['plan'][key])['blocked']:
                raise ValueError('质量检查未通过，已拦截下游。')
        _complete(r)
        return _public(_save(ctx, body, r))
    if step == 'evaluate':
        _check_assessment(ctx, q, r['results'])
    if not current():
        projects._deny()
    r['attempts'].append(dict(step=step, token=uuid4().hex, at=storage.now()))
    r['state'] = 'pending'
    _save(ctx, body, r)
    from dataforge.evaluation.experiments import BatchValidationError

    try:
        _deliver(ctx, q, body, r, current)
    except (ValueError, Denied) as exc:
        # Only an explicit rejection before commit allows a fresh paid confirmation.
        # Missing receipts and post-commit errors remain inconclusive.
        if step == 'evaluate' and (
            isinstance(exc, BatchValidationError) or r['attempts'][-1].get('rejected')
        ):
            r['attempts'][-1]['rejected'] = True
            r['state'] = 'ready'
            _save(ctx, body, r)
        elif step != 'evaluate':
            _poll(ctx, q, body, r, current)
            if r['state'] == 'pending' and 'id' not in r['attempts'][-1]:
                r['state'] = 'failed'
            _save(ctx, body, r)
        raise
    _poll(ctx, q, body, r, current)
    return _public(_save(ctx, body, r))
