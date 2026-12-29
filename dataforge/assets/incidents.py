"""Opt-in personal anomaly sets. An offline retest never runs a training job or deploys."""

import json
from uuid import uuid4

from dataforge import storage
from dataforge.platform import audit, projects

from . import models, monitor

FIELDS = {
    'cases': {'id'},
    'collect': {'id', 'receipt', 'columns', 'rows', 'label', 'confirmed'},
    'correct': {'id', 'case', 'expected', 'label', 'confirmed'},
    'retest': {'id', 'candidate', 'snapshot', 'generation', 'confirmed'},
}


def _init(jobs):
    jobs.execute("""CREATE TABLE IF NOT EXISTS serving_cases(
      project TEXT,version TEXT,id TEXT,payload TEXT,PRIMARY KEY(project,version,id))""")
    jobs.execute("""CREATE TABLE IF NOT EXISTS serving_retests(
      project TEXT,version TEXT,payload TEXT,PRIMARY KEY(project,version))""")


def forget(jobs, pid, key):
    _init(jobs)
    jobs.execute('DELETE FROM serving_cases WHERE project=? AND version=?', (pid, key))
    jobs.execute(
        "DELETE FROM serving_retests WHERE project=? AND (version=? OR json_extract(payload,'$.candidate')=?)",
        (pid, key, key),
    )


def controlled(jobs, pid):
    _init(jobs)
    return bool(jobs.execute('SELECT 1 FROM serving_cases WHERE project=?', (pid,)).fetchone())


def _snapshot(jobs, pid, key):
    rows = jobs.execute(
        'SELECT id,payload FROM serving_cases WHERE project=? AND version=? ORDER BY id', (pid, key)
    )
    return storage.digest([list(r) for r in rows])


def _plan(jobs, pid, key):
    row = jobs.execute(
        'SELECT payload FROM serving_retests WHERE project=? AND version=?', (pid, key)
    ).fetchone()
    return json.loads(row[0]) if row else None


def validate(jobs, pid, base, candidate, evidence):
    _init(jobs)
    plan = _plan(jobs, pid, base)
    if not jobs.execute('SELECT 1 FROM serving_cases WHERE project=? AND version=?', (pid, base)).fetchone():
        return
    if not plan or plan['candidate'] != candidate:
        raise ValueError('请先用当前版本的复核集复测该候选版本。')
    if (
        plan['snapshot'] != _snapshot(jobs, pid, base)
        or plan['evidence'] != storage.digest(evidence)
        or plan['errors'][1] > plan['errors'][0]
    ):
        raise ValueError('复核集、独立报告已变化或候选误差上升，请重新复测。')
    evidence['retest'] = plan['id']


def _cases(jobs, pid, key):
    cases = []
    for row in jobs.execute(
        'SELECT payload FROM serving_cases WHERE project=? AND version=? ORDER BY id', (pid, key)
    ):
        cases.append(json.loads(storage.protect(row[0], decrypt=True)))
    snapshot = _snapshot(jobs, pid, key)
    plan = _plan(jobs, pid, key)
    stale = bool(plan and plan['snapshot'] != snapshot)
    if plan and not stale:
        from . import releases

        try:
            evidence = releases.binding(jobs, pid, key, plan['candidate'], check_retest=False)
        except ValueError:
            stale = True
        else:
            stale = plan['evidence'] != storage.digest(evidence)
    return dict(cases=cases, plan=plan, snapshot=snapshot, stale=stale)


def _matches(plan, body, evidence):
    return (
        plan is not None
        and plan['snapshot'] == body['snapshot']
        and plan['candidate'] == body['candidate']
        and plan['evidence'] == storage.digest(evidence)
    )


def _loss(task, prediction, label):
    if task == 'classification':
        return int(str(prediction) != label)
    return abs(prediction - label)


def _review_row(row):
    # Serving writes cells to CSV. Keep textual identifiers such as "020" distinct.
    return tuple(str(cell).strip() for cell in row)


def _write(ctx, db, jobs, pid, key, body, draft):
    actor = projects._subject(ctx, db)
    if body['action'] == 'collect':
        item = monitor.receipt(jobs, pid, key, body['receipt'])
        data = dict(columns=body['columns'], rows=body['rows'])
        if (
            storage.digest(data) != item['digest']
            or len(draft['cases']) >= 100
            or len(json.dumps(data).encode()) > 8192
        ):
            raise ValueError('请核对原始预测行与列名。每个版本最多 100 行，每行含列名最多 8 KiB。')
        values = _review_row(data['rows'][0])
        if any(
            case['columns'] == data['columns'] and _review_row(case['row']) == values
            for case in draft['cases']
        ):
            raise ValueError('该样本已入集，请修订原标签。')
        label = monitor.parse_label(item['task'], body['label'])
        loss = _loss(item['task'], item['prediction'], label)
        if not loss or (item['task'] == 'regression' and loss <= 0.2 * abs(label)):
            raise ValueError('仅收集分类错误或绝对误差超过标签绝对值 20% 的样本。')
        monitor.feedback(ctx, db, jobs, pid, key, body)
        case = dict(
            item, id=uuid4().hex, version=key, columns=data['columns'], row=data['rows'][0], history=[]
        )
    else:
        case = next((x for x in draft['cases'] if x['id'] == body['case']), None)
        if (
            not case
            or type(body['expected']) is not int
            or case['revision'] != body['expected']
            or case['revision'] >= 20
        ):
            raise ValueError('请刷新复核集。每行最多 20 版标签。')
        label = monitor.parse_label(case['task'], body['label'])
        if case['history'][-1]['label'] == label:
            raise ValueError('标签没有变化。')
    case['history'].append(dict(label=label, actor=actor, at=storage.now()))
    case['revision'] = len(case['history'])
    jobs.execute(
        'INSERT OR REPLACE INTO serving_cases VALUES(?,?,?,?)',
        (pid, key, case['id'], storage.protect(json.dumps(case))),
    )
    audit.record(
        ctx, 'annotation.review', project=pid, target=case['id'], version=str(case['revision']), db=db
    )
    return case


def _check(ctx, jobs, scope, body):
    from . import releases, serving

    state = serving._resolve(ctx, jobs, scope, body)
    key = body['id']
    candidate = body['candidate']
    if (
        state['active'] != key
        or state.get('release')
        or _snapshot(jobs, scope['id'], key) != body['snapshot']
    ):
        raise ValueError('请刷新当前服务和复核集，并先完成或撤销已有发布。')
    for target in (key, candidate):
        serving._target(ctx, jobs, scope, target)
    return releases.binding(jobs, scope['id'], key, candidate, check_retest=False)


def handle(ctx, queue, body):
    from . import serving

    pid = body['project_id']
    key = body['id']
    action = body['action']
    with models._scope(ctx, queue, pid, write=True, export=True) as (db, jobs, scope):
        if not scope['personal']:
            projects._deny()
        serving._resolve(ctx, jobs, scope, body)
        serving._target(ctx, jobs, scope, key)
        _init(jobs)
        draft = _cases(jobs, pid, key)
        if action == 'cases':
            audit.record(ctx, 'data.export', project=pid, target=key, version='cases', db=db)
            return draft
        if body['confirmed'] is not True:
            raise ValueError('请明确确认样本授权、标签或复测申请。')
        if action != 'retest':
            return _write(ctx, db, jobs, pid, key, body, draft)
        cases = draft['cases']
        if not cases:
            raise ValueError('请先授权至少一行带标签的异常样本。')
        evidence = _check(ctx, jobs, scope, body)
        if _matches(draft['plan'], body, evidence):
            return draft['plan']
    errors = []
    for version in (key, body['candidate']):
        result = serving.request(
            ctx,
            queue,
            dict(
                action='batch',
                project_id=pid,
                revision=body['revision'],
                id=version,
                columns=cases[0]['columns'],
                rows=[x['row'] for x in cases],
            ),
        )
        if any('error' in r for r in result['rows']):
            raise ValueError('复测失败，请核对样本。')
        errors.append(
            sum(
                _loss(c['task'], r['prediction'], c['history'][-1]['label'])
                for c, r in zip(cases, result['rows'], strict=True)
            )
            / len(cases)
        )
    with models._scope(ctx, queue, pid, write=True, export=True) as (db, jobs, scope):
        if not scope['personal'] or _check(ctx, jobs, scope, body) != evidence:
            raise ValueError('复测依据已变化。')
        # A concurrent completion must not replace the same result or invalidate its approval.
        previous = _plan(jobs, pid, key)
        if _matches(previous, body, evidence):
            return previous
        plan = dict(
            id=uuid4().hex,
            created=storage.now(),
            actor=projects._subject(ctx, db),
            baseline=key,
            candidate=body['candidate'],
            snapshot=body['snapshot'],
            evidence=storage.digest(evidence),
            count=len(cases),
            metric='mae' if cases[0]['task'] == 'regression' else 'error_rate',
            errors=errors,
            reports=evidence['reports'],
        )
        jobs.execute('INSERT OR REPLACE INTO serving_retests VALUES(?,?,?)', (pid, key, json.dumps(plan)))
        audit.record(ctx, 'annotation.review', project=pid, target=plan['id'], version='retest', db=db)
        return plan
