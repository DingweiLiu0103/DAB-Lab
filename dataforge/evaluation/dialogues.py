"""Turn-at-a-time evaluations. Reserve before egress, never retry an uncertain turn."""

import json
import time
from uuid import uuid4

from dataforge import storage as s
from dataforge.models import client, endpoints
from dataforge.platform import audit
from dataforge.scenarios.questions import field
from dataforge.web.auth import Denied

from . import prompts, tool_tasks

MAX_OUTPUT = 256
PROTOCOL = 'dialogue-v1'


def _require(ok):
    if not ok:
        raise ValueError('请核对对话、模型版本、价格、预算和当前轮次。')


def _tokens(message):
    return len(message['content'].encode()) + 48


def _estimate(inputs, prices):
    return (inputs * prices[0] + MAX_OUTPUT * prices[1]) / 1e6


def _fingerprint():
    from . import engine

    if engine.source_fingerprints() != engine.LOADED_SOURCE_FINGERPRINTS:
        raise ValueError('服务端代码已变化，请重启并重新核对。')
    return s.digest(engine.LOADED_SOURCE_FINGERPRINTS)


def _preview(body, simulate=False):
    keys = {'model', 'case', 'budget'} if simulate else {'model', 'prompt', 'budget', 'turns'}
    _require(set(body) == keys and isinstance(body['model'], str))
    model = s.get('models', body['model'])
    prices = [model.get('input_price'), model.get('output_price')]
    _require(
        model.get('version')
        and model.get('price_configured')
        and s.public_model(model)['has_key']
        and all(type(v) in (int, float) and 0 <= v <= 1e9 for v in prices)
    )
    if simulate:
        case = body['case']
        _require(isinstance(case, str) and case in tool_tasks.CASES)
        messages = [
            dict(role='system', content=tool_tasks.SYSTEM),
            dict(role='user', content=tool_tasks.QUESTIONS[case]),
        ]
        checks = list(tool_tasks.CASES[case])
        estimate = 0
        for i in range(len(checks)):
            inputs = _tool_tokens(messages) + i * 512
            endpoints.check(model, limit=MAX_OUTPUT, tools=True, usage=True, inputs=inputs)
            estimate += _estimate(inputs, prices)
        return _plan(
            body,
            model,
            prices,
            messages,
            checks,
            estimate,
            protocol=tool_tasks.PROTOCOL,
            prompt=s.digest([tool_tasks.PROTOCOL, case, tool_tasks.TOOLS]),
            case=case,
            tools=tool_tasks.TOOLS,
        )
    template = prompts._load(body['prompt'])
    turns = body['turns']
    _require(isinstance(turns, list) and 2 <= len(turns) <= 10)
    messages = []
    checks = []
    estimate = 0
    for i, row in enumerate(turns):
        _require(isinstance(row, dict) and set(row) == {'question', 'prefix', 'memory', 'goal'})
        q = field(row['question'], '输入', 1000)
        prefix = field(row['prefix'], '回答前缀', 64)
        memory = field(row['memory'], '记忆关键词', 100, optional=True)
        goal = field(row['goal'], '任务目标', 512)
        if memory and (not i or memory not in ' '.join(t['question'] for t in turns[:i])):
            raise ValueError('记忆关键词须来自之前轮次的用户输入。')
        _require(goal.startswith(prefix) and memory in goal)
        system, user = prompts.render(
            template,
            dict(question=q, format='Start the response with ' + json.dumps(prefix, ensure_ascii=False)),
        )
        if not i:
            messages.append(system)
        if memory and (memory in system['content'] or memory in user['content']):
            raise ValueError('当前轮输入不能直接给出记忆关键词。')
        messages.append(user)
        checks.append(dict(prefix=prefix, memory=memory, goal=goal))
        inputs = sum(map(_tokens, messages)) + i * (MAX_OUTPUT * 4 + 48)
        endpoints.check(model, limit=MAX_OUTPUT, usage=True, inputs=inputs)
        estimate += _estimate(inputs, prices)
    _require(any(c['memory'] for c in checks))
    return _plan(body, model, prices, messages, checks, estimate, protocol=PROTOCOL, prompt=body['prompt'])


def _tool_tokens(messages):
    return sum(map(_tokens, messages)) + len(json.dumps(tool_tasks.TOOLS).encode()) + 128


def _plan(body, model, prices, messages, checks, estimate, **protocol):
    budget = body['budget']
    if type(budget) not in (int, float) or not estimate <= budget <= 1e9:
        raise ValueError(f'整段预算不足，预计需要 ${estimate:.8f}，请核对后重新预览。')
    spec = dict(
        **protocol,
        fingerprint=_fingerprint(),
        model=model['id'],
        name=model['name'],
        version=model['version'],
        model_snapshot=s.digest(model),
        messages=messages,
        checks=checks,
        estimate=estimate,
        budget=budget,
        prices=prices,
        max_tokens=MAX_OUTPUT,
    )
    return dict(
        spec, id=uuid4().hex, snapshot=s.digest(spec), created=s.now(), status='preview', calls=[], cost=0
    )


def _save(db, record):
    db.execute('UPDATE dialogue_runs SET payload=? WHERE id=?', (json.dumps(record), record['id']))


def _reserve(ctx, db, row, record, body):
    _require(
        set(body) == {'id', 'snapshot', 'turn', 'confirm'}
        and body['confirm'] is True
        and body['snapshot'] == record['snapshot']
        and type(body['turn']) is int
    )
    i = len(record['calls'])
    if body['turn'] != i or record['status'] not in ('preview', 'ready'):
        return
    _require(
        record['protocol'] in (PROTOCOL, tool_tasks.PROTOCOL) and (i or time.time() - row['created'] <= 600)
    )
    if record.get('fingerprint') != _fingerprint():
        raise ValueError('评测代码已改变，请保留原记录并新建对话。')
    model = s.get('models', record['model'])
    if record['model_snapshot'] != s.digest(model):
        raise ValueError('连接已变更，请重新核对。')
    simulate = record['protocol'] == tool_tasks.PROTOCOL
    if simulate:
        _require(
            record['tools'] == tool_tasks.TOOLS and record['checks'] == list(tool_tasks.CASES[record['case']])
        )
        messages = tool_tasks.messages(record)
        inputs = _tool_tokens(messages)
    else:
        messages = [record['messages'][0]]
        for j, call in enumerate(record['calls']):
            messages.extend([record['messages'][j + 1], dict(role='assistant', content=call['answer'])])
        messages.append(record['messages'][i + 1])
        inputs = sum(map(_tokens, messages))
    endpoints.check(model, limit=MAX_OUTPUT, usage=True, inputs=inputs, tools=simulate)
    if record['cost'] + _estimate(inputs, record['prices']) > record['budget']:
        record['status'] = 'budget'
        _save(db, record)
        return
    record['status'] = 'unknown'
    record['calls'].append(dict(status='unknown', cost=None))
    record['cost'] = None
    _save(db, record)
    audit.record(ctx, 'model.egress', target=model['id'], version=record['id'], result='pending', db=db)
    return model, messages


def _evaluate(record, model, messages):
    i = len(record['calls']) - 1
    try:
        options = dict(tools=tool_tasks.TOOLS) if record['protocol'] == tool_tasks.PROTOCOL else {}
        reply, usage = client.api_call(
            model, messages, temperature=0, max_tokens=MAX_OUTPUT, timeout=45, **options
        )
    except Exception:
        return
    if not isinstance(usage, dict) or not isinstance(reply, dict):
        return
    counts = [usage.get(k) for k in ('prompt_tokens', 'completion_tokens')]
    if not all(type(n) is int and 0 <= n <= 100_000_000 for n in counts):
        return
    cost = sum(a * b for a, b in zip(counts, record['prices'], strict=True)) / 1e6
    call = record['calls'][i]
    call.update(cost=cost, inputs=counts[0], outputs=counts[1])
    record['cost'] = sum(c['cost'] for c in record['calls'])
    if record['protocol'] == tool_tasks.PROTOCOL:
        if usage.get('finish_reason') not in (None, 'tool_calls', 'stop'):
            call['status'] = record['status'] = 'error'
            return
        tool_tasks.record_event(record, reply)
        if record['cost'] > record['budget']:
            record['status'] = 'budget'
        return
    answer = reply.get('content')
    if (
        not isinstance(answer, str)
        or not answer.strip()
        or len(answer) > 8192
        or reply.get('tool_calls')
        or usage.get('finish_reason') not in (None, 'stop')
    ):
        call['status'] = record['status'] = 'error'
        return
    check = record['checks'][i]
    call.update(
        status='done',
        answer=answer,
        instruction=answer.startswith(check['prefix']),
        memory=check['memory'] in answer if check['memory'] else None,
        completion=answer.strip() == check['goal'],
    )
    record['status'] = 'ready'
    if i + 1 == len(record['checks']):
        record['status'] = 'done'
        record['scores'] = {}
        for key in ('memory', 'instruction', 'completion'):
            values = [c[key] for c in record['calls'] if c[key] is not None]
            record['scores'][key] = sum(values) / len(values)
    if record['cost'] > record['budget']:
        record['status'] = 'budget'


def handle(ctx, action, body, *, current):
    if not ctx or not ctx.full_access or not current():
        raise Denied(403, '需要完整管理员会话')
    with s.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("""CREATE TABLE IF NOT EXISTS dialogue_runs(
            id TEXT PRIMARY KEY,owner TEXT NOT NULL,created REAL NOT NULL,payload TEXT NOT NULL)""")
        if action in ('preview', 'simulate'):
            record = _preview(body, simulate=action == 'simulate')
            db.execute(
                "DELETE FROM dialogue_runs WHERE created<? AND json_extract(payload,'$.status')='preview'",
                (time.time() - 600,),
            )
            db.execute(
                'INSERT INTO dialogue_runs VALUES(?,?,?,?)',
                (record['id'], ctx.username, time.time(), json.dumps(record)),
            )
            return record
        if action == 'history':
            items = []
            for row in db.execute(
                """SELECT payload FROM dialogue_runs WHERE owner=?
                AND json_extract(payload,'$.status')!='preview' ORDER BY rowid DESC LIMIT 100""",
                (ctx.username,),
            ):
                data = json.loads(row[0])
                items.append(
                    {k: data[k] for k in ('id', 'name', 'created', 'status', 'cost', 'case') if k in data}
                )
            return dict(items=items)
        _require(action in ('next', 'read', 'replay') and isinstance(body.get('id'), str))
        row = db.execute(
            'SELECT * FROM dialogue_runs WHERE id=? AND owner=?', (body['id'], ctx.username)
        ).fetchone()
        _require(row)
        record = json.loads(row['payload'])
        if action == 'replay':
            _require(
                set(body) == {'id'}
                and record['protocol'] == tool_tasks.PROTOCOL
                and record['status'] == 'done'
            )
            grades, scores = tool_tasks.replay(record['case'], [c['event'] for c in record['calls']])
            _require(scores == record['scores'] and grades == [c['grade'] for c in record['calls']])
            return scores
        if action == 'read':
            return record
        request = _reserve(ctx, db, row, record, body)
    if request and current():
        _evaluate(record, *request)
        with s.connect() as db:
            _save(db, record)
            audit.record(
                ctx,
                'model.egress',
                target=record['model'],
                version=record['id'],
                result={'done': 'success', 'error': 'failed'}.get(record['calls'][-1]['status'], 'unknown'),
                db=db,
            )
    return record
