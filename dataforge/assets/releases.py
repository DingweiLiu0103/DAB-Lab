"""Workspace-only staged deployments. Every approval refers to immutable versions and reports."""

import json
import time
from uuid import uuid4

from dataforge import storage
from dataforge.platform import audit, projects
from dataforge.training import assessment_comparison, checks

from . import incidents, models

SCHEMA = """CREATE TABLE IF NOT EXISTS project_releases(
 project TEXT NOT NULL,generation INTEGER NOT NULL,payload TEXT NOT NULL,
 PRIMARY KEY(project,generation))"""
FIELDS = {
    'shadow': {'id', 'generation', 'columns', 'rows'},
    **dict.fromkeys(('approve', 'abort', 'promote'), {'generation', 'confirmed'}),
}
INTERVAL = 20


def attach(jobs, state):
    jobs.execute(SCHEMA)
    row = jobs.execute(
        """SELECT generation,payload FROM project_releases
                       WHERE project=? ORDER BY generation DESC LIMIT 1""",
        (state['project'],),
    ).fetchone()
    if row or incidents.controlled(jobs, state['project']):
        state['controlled'] = True
    if row:
        if row[0] == state['generation']:
            state['release'] = json.loads(row[1])
    return state


def withdraw(jobs, pid, key):
    if jobs.execute("SELECT 1 FROM sqlite_schema WHERE name='project_releases'").fetchone():
        jobs.execute(
            """UPDATE project_endpoints SET generation=generation+1 WHERE project=? AND EXISTS(
             SELECT 1 FROM project_releases r WHERE r.project=project_endpoints.project
             AND r.generation=project_endpoints.generation AND json_extract(r.payload,'$.candidate')=?)""",
            (pid, key),
        )


def _proof(jobs, pid, key):
    row = jobs.execute(
        "SELECT job,owner,proof FROM retained_models WHERE project=? AND id=?", (pid, key)
    ).fetchone()
    if not row:
        raise ValueError('模型版本已撤销。')
    proof = json.loads(row['proof'])
    # Both versions must have their own saved independent assessment.
    assessment = jobs.execute(
        """SELECT id,report,summary FROM assessments
             WHERE owner=? AND json_extract(summary,'$.job_id')=? ORDER BY created DESC,id LIMIT 1""",
        (row['owner'], row['job']),
    ).fetchone()
    if not assessment:
        raise ValueError('请先分别保存当前和候选模型的独立测试报告。')
    summary = json.loads(assessment['summary'])
    report = dict(json.loads(assessment['report']), target_sha256=summary.get('target_sha256'))
    if report['model_sha256'] != proof['artifact'] or report['training_sha256'] != proof['data']:
        raise ValueError('独立报告与模型不一致。')
    return proof, assessment['id'], report


def binding(jobs, pid, base, candidate, *, check_retest=True):
    left, a, r1 = _proof(jobs, pid, base)
    right, b, r2 = _proof(jobs, pid, candidate)
    metric = left['metric']
    if (
        base == candidate
        or left['schema'] != right['schema']
        or metric != right['metric']
        or metric not in ('accuracy', 'rmse')
    ):
        raise ValueError('请核对特征契约、任务和候选版本。')
    pair = assessment_comparison.compare(r1, r2)
    if metric not in pair['delta'] or r1['samples'] < 10:
        raise ValueError('需要同一独立测试集上至少 10 行、无重叠且指标可比的报告。')
    scores = [r1['metrics'][metric], r2['metrics'][metric]]
    if scores[1] < scores[0] if metric == 'accuracy' else scores[1] > scores[0]:
        raise ValueError('候选版本的主指标低于当前版本。')
    evidence = dict(
        environment='workspace',
        baseline=base,
        candidate=candidate,
        contract=left['schema'],
        artifacts=[left['artifact'], right['artifact']],
        reports=[a, b],
        test=r1['data_sha256'],
        metric=metric,
        scores=scores,
        evidence=storage.digest([r1, r2]),
    )
    if check_retest:
        incidents.validate(jobs, pid, base, candidate, evidence)
    return evidence


def validate_candidate(jobs, state):
    item = state['release']
    if (
        state['active'] != item['baseline']
        or binding(jobs, state['project'], state['active'], item['candidate']) != item['binding']
    ):
        raise ValueError('发布依据已变化，请撤销后重新核验。')


def _change(ctx, db, jobs, state, stage):
    pid = state['project']
    item = state.pop('release')
    state['generation'] += 1
    state['controlled'] = True
    item.update(stage=stage, changed=storage.now(), actor=projects._subject(ctx, db))
    if stage == 'promoted':
        state.update(previous=state['active'], active=item['candidate'])
    if stage in ('review', 'canary'):
        jobs.execute(
            'INSERT INTO project_releases VALUES(?,?,?)', (pid, state['generation'], json.dumps(item))
        )
        state['release'] = item
    else:
        # Keep the last approval and its final counters after returning to stable traffic.
        jobs.execute(
            'UPDATE project_releases SET payload=? WHERE project=? AND generation=?',
            (json.dumps(item), pid, state['generation'] - 1),
        )
    jobs.execute(
        'UPDATE project_endpoints SET active=?,previous=?,generation=? WHERE project=?',
        (state['active'], state['previous'], state['generation'], pid),
    )
    audit.record(ctx, 'deployment.change', project=pid, target=item['id'], version=stage, db=db)
    return state


def handle(ctx, queue, body):
    from . import serving

    action = body['action']
    pid = body['project_id']
    with models._scope(ctx, queue, pid, write=True, export=True) as (db, jobs, scope):
        if not scope['personal']:
            projects._deny()
        state = serving._resolve(ctx, jobs, scope, body)
        item = state.get('release')
        if action != 'shadow':
            if not item or body.get('confirmed') is not True:
                raise ValueError('请先核对待发布版本并明确确认。')
            if action == 'abort':
                return _change(ctx, db, jobs, state, 'aborted')
            validate_candidate(jobs, state)
            serving._target(ctx, jobs, scope, item['candidate'])
            if not (queue.online(jobs) or {}).get('serving'):
                raise ValueError('推理进程离线。')
            if action == 'approve' and item['stage'] == 'review':
                item['approved_by'] = projects._subject(ctx, db)
                return _change(ctx, db, jobs, state, 'canary')
            if (
                action == 'promote'
                and item['stage'] == 'canary'
                and item['completed'] >= 1
                and item['completed'] == item['requests'] // INTERVAL
                and not item['errors']
                and item['max_ms'] < checks.TIMEOUT * 1000
            ):
                return _change(ctx, db, jobs, state, 'promoted')
            raise ValueError('请核对灰度阶段、请求量、错误和延迟。')
        if item or not isinstance(body['rows'], list) or not 10 <= len(body['rows']) <= 500:
            raise ValueError('请结束原发布，使用 10–500 行输入验证候选版本。')
        for key in (state['active'], body['id']):
            serving._target(ctx, jobs, scope, key)
        evidence = binding(jobs, pid, state['active'], body['id'])
    outputs = []
    elapsed = []
    for key in (state['active'], body['id']):
        start = time.monotonic()
        response = serving.request(
            ctx,
            queue,
            dict(
                action='batch',
                project_id=pid,
                revision=body['revision'],
                id=key,
                columns=body['columns'],
                rows=body['rows'],
            ),
        )
        elapsed.append(round((time.monotonic() - start) * 1000))
        if any('error' in row for row in response['rows']) or elapsed[-1] >= checks.TIMEOUT * 1000:
            raise ValueError('影子验证存在错误或超时。')
        outputs.append([r['prediction'] for r in response['rows']])
    with models._scope(ctx, queue, pid, write=True, export=True) as (db, jobs, scope):
        state = serving._resolve(ctx, jobs, scope, body)
        state['release'] = dict(
            id=uuid4().hex,
            baseline=state['active'],
            candidate=body['id'],
            binding=evidence,
            shadow=dict(
                samples=len(body['rows']),
                latency_ms=elapsed,
                different=sum(a != b for a, b in zip(*outputs, strict=True)),
            ),
            requests=0,
            completed=0,
            errors=0,
            max_ms=0,
        )
        validate_candidate(jobs, state)
        return _change(ctx, db, jobs, state, 'review')


def _update(jobs, state, item):
    jobs.execute(
        'UPDATE project_releases SET payload=? WHERE project=? AND generation=?',
        (json.dumps(item), state['project'], state['generation']),
    )


def route(jobs, state):
    item = state.get('release')
    if not item or item['stage'] != 'canary' or item['errors']:
        return state['active']
    item['requests'] += 1
    _update(jobs, state, item)
    if item['requests'] % INTERVAL:
        return state['active']
    try:
        validate_candidate(jobs, state)
    except ValueError:
        item['errors'] += 1
        _update(jobs, state, item)
        return state['active']
    return item['candidate']


def observe(jobs, state, key, started, success):
    latest = attach(jobs, dict(project=state['project'], generation=state['generation'])).get('release')
    if latest and latest['stage'] == 'canary' and key == latest['candidate']:
        latest['completed'] += 1
        latest['errors'] += int(not success)
        latest['max_ms'] = max(latest['max_ms'], round(1000 * (time.monotonic() - started)))
        _update(jobs, state, latest)
