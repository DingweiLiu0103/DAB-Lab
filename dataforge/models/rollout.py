"""Opt-in workspace text route. Never substitute models in experiments or assistant sessions."""

import json
import time
from uuid import uuid4

from dataforge import storage
from dataforge.platform import audit
from dataforge.reports import analysis_report, check_report, endpoint_gate
from dataforge.web.auth import Denied

from . import client, endpoints

INTERVAL = 20
ROLES = ('baseline', 'candidate')
FIELDS = {
    'shadow': {'params', 'evidence'},
    'send': {'message'},
    'approve': set(),
    'promote': set(),
    'rollback': set(),
}


def _load(db):
    db.execute('CREATE TABLE IF NOT EXISTS private_rollout(id INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
    row = db.execute('SELECT payload FROM private_rollout WHERE id=1').fetchone()
    if not row:
        initial = dict(revision=uuid4().hex, stage='empty', busy=False)
        db.execute('INSERT OR IGNORE INTO private_rollout VALUES(1,?)', (json.dumps(initial),))
        row = db.execute('SELECT payload FROM private_rollout WHERE id=1').fetchone()
    return json.loads(row[0])


def _public(state):
    return {k: v for k, v in state.items() if k not in ('params', 'connections')}


def _guard(db, revision, current):
    if not current():
        raise Denied(403, '管理员会话已失效。')
    state = _load(db)
    if state['revision'] != revision:
        raise Denied(409, '发布状态已变化，请重新核对，切勿重复提交。')
    return state


def _commit(ctx, state, current):
    # Consume the displayed revision before any network call. No transaction spans I/O.
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        prior = _guard(db, state['revision'], current)
        state.update(revision=uuid4().hex, changed=storage.now(), actor=ctx.username)
        db.execute(
            'INSERT OR REPLACE INTO private_rollout VALUES(1,?)', (json.dumps(state, allow_nan=False),)
        )
        if state['stage'] != prior['stage']:
            if not state['busy']:
                db.execute("""CREATE TABLE IF NOT EXISTS private_approvals(
                    release TEXT NOT NULL, revision TEXT PRIMARY KEY, proof TEXT NOT NULL)""")
                proof = dict(
                    _public(state),
                    experiment_ids=state['params']['experiment_ids'],
                    rules_hash=storage.digest(state['params']['rules']),
                    output_tokens=256,
                )
                db.execute(
                    'INSERT INTO private_approvals VALUES(?,?,?)',
                    (state['id'], state['revision'], json.dumps(proof, allow_nan=False)),
                )
            audit.record(ctx, 'deployment.change', target=state['id'], version=state['stage'], db=db)


def _verify(params, evidence):
    from dataforge.evaluation.experiments import public_experiment, unique_ids

    if not isinstance(params, dict) or set(params) != {'experiment_ids', 'baseline_id', 'rules'}:
        raise ValueError('请从已核对的报告选择发布对象。')
    runs = [storage.get('experiments', key) for key in unique_ids(params['experiment_ids'], '实验')]
    report = analysis_report.build_report(
        [public_experiment(exp, True) for exp in runs], params['baseline_id']
    )
    result = check_report.check(report, params['rules'])
    binding = endpoint_gate.compare(result, report, runs, rules=params['rules']).get('rollout')
    if not binding or binding['evidence'] != evidence:
        raise ValueError('请重新核对两条私有连接、实验版本和回归判定。')
    pair = binding['pair']
    group_id = result['findings'][0]['group_id']
    group = next(g for g in report['groups'] if g['group_id'] == group_id)
    ids = {(m['model_id'], m['experiment_id']) for m in group['models']}
    models = {m['id']: m for exp in runs for m in exp['models'] if (m['id'], exp['id']) in ids}
    return pair, {role: storage.digest(models[pair[role]['id']]) for role in ROLES}


def _connection(state, role):
    model = storage.get('models', state['pair'][role]['id'], missing_ok=True)
    if not model or not model.get('private_endpoint') or storage.digest(model) != state['connections'][role]:
        raise ValueError('私有端点已变更或移除，请重新核对。')
    return model


def _stats():
    return dict(completed=0, errors=0, max_ms=0, tokens=0, cost=0)


def _invoke(ctx, state, role, message, current, *, shadow=False):
    model = _connection(state, role)
    endpoints.check(model, limit=256, inputs=len(message.encode()) + 32)
    key = uuid4().hex
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        _guard(db, state['revision'], current)
        db.execute("""CREATE TABLE IF NOT EXISTS private_calls(
            id TEXT PRIMARY KEY, release TEXT NOT NULL, role TEXT NOT NULL, created REAL NOT NULL, result TEXT)""")
        db.execute('INSERT INTO private_calls VALUES(?,?,?,?,NULL)', (key, state['id'], role, time.time()))
        audit.record(ctx, 'model.egress', target=model['id'], version=key, result='pending', db=db)
    start = time.monotonic()
    content = None
    tokens = cost = None
    try:
        reply, usage = client.api_call(
            model, [dict(role='user', content=message)], max_tokens=256, timeout=30
        )
        a, b = usage.get('prompt_tokens'), usage.get('completion_tokens')
        if all(type(n) is int and 0 <= n <= 100_000_000 for n in (a, b)):
            tokens = a + b
            if model.get('price_configured'):
                cost = (a * model['input_price'] + b * model['output_price']) / 1e6
        value = reply.get('content')
        if (
            isinstance(value, str)
            and value.strip()
            and len(value) <= 16384
            and usage.get('finish_reason') in (None, 'stop')
            and not reply.get('tool_calls')
            and (not shadow or value.strip() == 'OK')
        ):
            content = value
    except Exception:
        # Upstream failures may include private response bodies. Never echo or retry them.
        pass
    metric = dict(ok=bool(content), ms=round((time.monotonic() - start) * 1000), tokens=tokens, cost=cost)
    with storage.connect() as db:
        db.execute('UPDATE private_calls SET result=? WHERE id=?', (json.dumps(metric, allow_nan=False), key))
        audit.record(
            ctx,
            'model.egress',
            target=model['id'],
            version=key,
            result='success' if content else 'failed',
            db=db,
        )
    return content, metric


def request(ctx, body, *, current):
    if not ctx.full_access:
        raise Denied(403, '需要管理员同源浏览器会话。')
    with storage.connect() as db:
        state = _load(db)
    if body == {'action': 'status'}:
        return _public(state)
    action = body.get('action')
    if (
        action not in FIELDS
        or set(body) != {'action', 'confirmed', 'revision'} | FIELDS[action]
        or body['confirmed'] is not True
    ):
        raise ValueError('请核对发布操作并明确确认。')
    if state['revision'] != body['revision'] or state['busy'] and action != 'rollback':
        raise Denied(409, '正在处理或版本已变更，请只读取当前状态。')
    stage = state['stage']
    if action == 'rollback' and stage != 'empty' and (stage != 'rolled_back' or state['busy']):
        state.update(stage='rolled_back', busy=False)
    elif action == 'shadow' and stage in ('empty', 'rolled_back', 'failed'):
        pair, connections = _verify(body['params'], body['evidence'])
        state = dict(
            id=uuid4().hex,
            revision=state['revision'],
            pair=pair,
            connections=connections,
            stage='checking',
            busy=True,
            params=body['params'],
            evidence=body['evidence'],
            environment='workspace-text-v1',
            interval=INTERVAL,
            requests=0,
            shadow={},
            stats={r: _stats() for r in ROLES},
        )
        _commit(ctx, state, current)
        for role in ROLES:
            _, metric = _invoke(ctx, state, role, 'Reply exactly OK.', current, shadow=True)
            state['shadow'][role] = metric
            if not metric['ok']:
                break
        state.update(stage='review' if metric['ok'] else 'failed', busy=False)
    elif (action, stage) in (('approve', 'review'), ('promote', 'canary')):
        _verify(state['params'], state['evidence'])
        stats = state['stats']['candidate']
        if action == 'promote' and (not stats['completed'] or stats['errors']):
            raise ValueError('请先核对候选流量并确认没有失败。')
        state['stage'] = 'canary' if action == 'approve' else 'promoted'
    elif action == 'send' and stage in ('canary', 'promoted', 'rolled_back'):
        message = body['message']
        if not isinstance(message, str) or not message.strip() or len(message) > 2000:
            raise ValueError('请输入 1–2000 字的文本。')
        if stage != 'rolled_back':
            _verify(state['params'], state['evidence'])
        state['requests'] += 1
        role = (
            'candidate'
            if stage == 'promoted' or stage == 'canary' and state['requests'] % INTERVAL == 0
            else 'baseline'
        )
        model = _connection(state, role)
        endpoints.check(model, limit=256, inputs=len(message.encode()) + 32)
        state['busy'] = True
        _commit(ctx, state, current)
        reply, metric = _invoke(ctx, state, role, message, current)
        stats = state['stats'][role]
        stats['completed'] += 1
        stats['errors'] += int(not metric['ok'])
        stats['max_ms'] = max(stats['max_ms'], metric['ms'])
        for field in ('tokens', 'cost'):
            stats[field] = None if None in (stats[field], metric[field]) else stats[field] + metric[field]
        if role == 'candidate' and not metric['ok']:
            state['stage'] = 'rolled_back'
        state['busy'] = False
        _commit(ctx, state, current)
        result = dict(_public(state), served=model['id'])
        if reply:
            result['reply'] = reply
        return result
    else:
        raise ValueError('当前状态不支持该发布操作。')
    _commit(ctx, state, current)
    return _public(state)
