"""An administrator may review a fixed, redacted failure fragment before one advice-only call."""

import json
import time
from uuid import uuid4

from dataforge import storage
from dataforge.models import client, endpoints
from dataforge.web.auth import Denied

from . import audit, logs, nodes, projects

_SCHEMA = """CREATE TABLE IF NOT EXISTS failure_advice(
 id TEXT PRIMARY KEY,owner TEXT NOT NULL,job TEXT NOT NULL,created REAL NOT NULL,payload TEXT NOT NULL)"""
SYSTEM = 'Review this training failure summary. Give brief troubleshooting suggestions only. Do not provide commands or code.'
LIMIT = 512


def _check(ok):
    if not ok:
        raise ValueError('请重新核对失败任务、诊断片段、连接与预算。')


def _detail(ctx, queue, targets, job):
    if not queue or not isinstance(job, str):
        projects._deny()
    with queue.open() as q:
        row = q.execute(
            """SELECT message,config FROM jobs WHERE id=? AND owner=? AND status='failed'""",
            (job, ctx.training_scope),
        ).fetchone()
        if not row:
            projects._deny()
        config = json.loads(row['config'])
        online = queue.online(q)
    message = row['message'] or ''
    reason = next(
        (
            k
            for k, words in [
                ('memory', ('内存', '显存')),
                ('timeout', ('分钟', '超时')),
                ('interrupted', ('中断', '异常退出')),
                ('device', ('设备', 'CUDA')),
                ('data', ('数据', '文件', '样本')),
            ]
            if any(w in message for w in words)
        ),
        'unknown',
    )
    result = dict(
        reason=reason,
        logs=[],
        target=None,
        node=None,
        instance=None,
        online=bool(online),
        device='cuda' if config.get('device') == 'cuda' else 'cpu',
        retry=config.get('source') in ('dataset', 'sample'),
    )
    index = projects.index(ctx)
    if index['enabled']:
        pid = index['projects'][0]['id']
        for n in nodes.listing(ctx, queue, pid, targets)['nodes']:
            if not n['worker'] or n['management'] not in ('verified', 'unbound'):
                continue
            try:
                page = logs.read(
                    ctx, queue, pid, targets, dict(node=n['id'], instance=n['instance'], job=job)
                )
            except (Denied, ValueError):
                continue
            if page['items']:
                result.update(
                    logs=page['items'],
                    node=n['id'],
                    instance=n['instance'],
                    target=n['target'] if n['management'] == 'verified' else None,
                )
    return result


def _plan(panel, model, job):
    prices = [model.get('input_price'), model.get('output_price')]
    _check(
        model.get('version')
        and model.get('price_configured')
        and storage.public_model(model)['has_key']
        and all(type(v) in (int, float) and 0 <= v <= 1e9 for v in prices)
    )
    fragment = dict(
        reason=panel['reason'],
        device=panel['device'],
        events=[dict(event=e['event'], metrics=e['metrics']) for e in panel['logs'][-5:]],
    )
    messages = [
        dict(role='system', content=SYSTEM),
        dict(role='user', content=json.dumps(fragment, sort_keys=True)),
    ]
    inputs = sum(len(m['content'].encode()) + 48 for m in messages)
    endpoints.check(model, limit=LIMIT, usage=True, inputs=inputs)
    return dict(
        snapshot=storage.digest([job, model, messages, LIMIT]),
        messages=messages,
        model=model['id'],
        estimate=(prices[0] * inputs + prices[1] * LIMIT) / 1e6,
        prices=prices,
    )


def _save(db, r):
    db.execute('UPDATE failure_advice SET payload=? WHERE id=?', (json.dumps(r), r['id']))


def handle(ctx, queue, targets, action, body, *, current):
    if not ctx or not ctx.full_access or not current():
        projects._deny()
    job = body.get('job')
    panel = _detail(ctx, queue, targets, job)
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute(_SCHEMA)
        if action == 'detail':
            rows = db.execute(
                """SELECT payload FROM failure_advice WHERE owner=? AND job=?
                AND json_extract(payload,'$.status')!='preview' ORDER BY rowid DESC LIMIT 5""",
                (ctx.username, job),
            )
            return dict(panel, history=[json.loads(r[0]) for r in rows])
        if action == 'preview':
            _check(set(body) == {'job', 'model'} and isinstance(body['model'], str))
            record = dict(
                _plan(panel, storage.get('models', body['model']), job), id=uuid4().hex, status='preview'
            )
            db.execute(
                "DELETE FROM failure_advice WHERE created<? AND json_extract(payload,'$.status')='preview'",
                (time.time() - 600,),
            )
            db.execute(
                'INSERT INTO failure_advice VALUES(?,?,?,?,?)',
                (record['id'], ctx.username, job, time.time(), json.dumps(record)),
            )
            return record
        _check(
            action == 'confirm'
            and set(body) == {'job', 'id', 'snapshot', 'budget', 'confirm'}
            and body['confirm'] is True
            and isinstance(body['id'], str)
        )
        row = db.execute(
            'SELECT created,payload FROM failure_advice WHERE owner=? AND job=? AND id=?',
            (ctx.username, job, body['id']),
        ).fetchone()
        _check(row)
        record = json.loads(row[1])
        _check(
            record['snapshot'] == body['snapshot']
            and type(body['budget']) in (float, int)
            and record['estimate'] <= body['budget'] <= 1e9
        )
        if record['status'] != 'preview':
            return record
        model = storage.get('models', record['model'])
        _check(
            time.time() - row[0] <= 600
            and record['snapshot'] == _plan(panel, model, job)['snapshot']
            and current()
        )
        record.update(status='unknown', cost=None)
        _save(db, record)
        audit.record(ctx, 'model.egress', target=model['id'], version=record['id'], result='pending', db=db)
    try:
        reply, usage = client.api_call(model, record['messages'], max_tokens=LIMIT, temperature=0, timeout=45)
        counts = [usage.get(k) for k in ('prompt_tokens', 'completion_tokens')]
        if all(type(n) is int and 0 <= n <= 100000000 for n in counts):
            record['cost'] = sum(n * p for n, p in zip(counts, record['prices'], strict=True)) / 1e6
        text = reply.get('content')
        if (
            isinstance(text, str)
            and 1 <= len(text) <= 8000
            and not reply.get('tool_calls')
            and usage.get('finish_reason') in (None, 'stop')
        ):
            record.update(status='done', advice=text)
        else:
            record.update(status='error')
    except Exception:
        return record
    with storage.connect() as db:
        _save(db, record)
        audit.record(
            ctx,
            'model.egress',
            target=model['id'],
            version=record['id'],
            result='success' if record['status'] == 'done' else 'failed',
            db=db,
        )
    return record
