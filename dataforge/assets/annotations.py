"""Blind annotation rounds and immutable adjudicated project tables."""

import json
from uuid import uuid4

from dataforge import storage
from dataforge.platform import audit, projects
from dataforge.training import recipes
from dataforge.web.auth import Denied

from . import controls, files, quality, transforms

VERSION = 'labels-v1'
SCHEMA = """CREATE TABLE IF NOT EXISTS annotation_tasks(
    id TEXT PRIMARY KEY,project TEXT NOT NULL,source TEXT NOT NULL,version TEXT,
    revision INTEGER NOT NULL,config TEXT NOT NULL,rounds TEXT NOT NULL,created TEXT NOT NULL)"""


def _require(ok):
    if not ok:
        raise ValueError('请核对标注配置、样本轮次和复核状态。')


def _access(ok):
    if not ok:
        raise Denied(403, '标注任务不可用或授权已变更。')


def _members(db, pid):
    return {
        name: ident
        for name, ident, permissions in db.execute(
            """SELECT p.owner,p.subject_id,m.permissions FROM team_members m JOIN platform_subjects p
            ON p.subject_id=m.subject JOIN training_members t ON t.username=p.owner
            WHERE m.project=? AND t.active=1""",
            (pid,),
        )
        if {'data', 'export'} <= set(json.loads(permissions))
    }


def _data(db, scope, spec):
    pid = scope['id']
    source = spec['source']
    _access(
        any(item['version_id'] == source and item['kind'] == 'table' for item in files.listing(db, scope))
    )
    selected = [spec['key'], spec['text']]
    controls.allow(db, pid, source, 'download', selected)
    policies, expires = controls.allow(db, pid, source, 'derive', selected)
    header, rows = recipes.read_csv(transforms._source(db, pid, source).encode())
    _require(set(selected) <= set(header) and 1 <= len(rows) <= 200)
    key, text = map(header.index, selected)
    samples = {}
    for row in rows:
        _require(row[key] and row[text])
        ident = storage.digest([source, selected[0], row[key]])
        _require(ident not in samples)
        samples[ident] = [row[key], row[text]]
    return samples, policies, expires


def _create(db, scope, body):
    pid = scope['id']
    people = _members(db, pid)
    labels = recipes.names(body.get('choices'))
    names = recipes.names(body.get('assignees'))
    _require(
        2 <= len(labels) <= 12
        and recipes.safe_csv(labels, [])
        and 1 <= len(names) <= 4
        and set(names) <= people.keys()
    )
    percent = body.get('percent')
    _require(type(percent) is int and 1 <= percent <= 100)
    spec = dict(
        name=recipes.field(body.get('name')),
        source=body.get('source'),
        choices=labels,
        assignees=[people[n] for n in names],
        percent=percent,
        key=recipes.field(body.get('key')),
        text=recipes.field(body.get('text')),
    )
    _require(len({spec['key'].casefold(), spec['text'].casefold(), 'label'}) == 3)
    rows, _, _ = _data(db, scope, spec)
    ident = uuid4().hex
    ids = sorted(rows, key=lambda k: storage.digest([ident, k]))
    sample = set(ids[: (len(ids) * percent + 99) // 100])
    rounds = {key: dict(round=1, votes={}, check=key in sample, decision=None) for key in rows}
    _require(db.execute('SELECT COUNT(*) FROM annotation_tasks WHERE project=?', (pid,)).fetchone()[0] < 100)
    db.execute(
        'INSERT INTO annotation_tasks VALUES(?,?,?,NULL,?,?,?,?)',
        (ident, pid, spec['source'], scope['revision'], json.dumps(spec), json.dumps(rounds), storage.now()),
    )
    return ident


def _status(item, spec):
    if len(item['votes']) < len(spec['assignees']):
        return 'pending', None
    if item['decision'] is not None:
        return 'reviewed', item['decision']
    choices = set(item['votes'].values())
    if len(choices) != 1:
        return 'conflict', None
    if item['check']:
        return 'sampled', None
    return 'accepted', next(iter(choices))


def _output(samples, spec, rounds):
    header = [spec['key'], spec['text'], 'label']
    output = []
    for ident, values in samples.items():
        decision = _status(rounds[ident], spec)[1]
        _require(decision in spec['choices'])
        output.append([*values, decision])
    _require(recipes.safe_csv(header, output))
    return recipes.csv_bytes(header, output)


def _publish(ctx, db, scope, task, spec, rounds, inputs, proof):
    pid = scope['id']
    samples, policies, expires = inputs
    raw = _output(samples, spec, rounds)
    content = files._digest(raw)
    key = task['id']
    files._reserve(db, pid, len(raw))
    name = spec['name']
    db.execute(transforms._SCHEMA)
    revision = db.execute(
        "SELECT coalesce(max(revision),0)+1 FROM project_recipes WHERE project=? AND name=?", (pid, name)
    ).fetchone()[0]
    recipe = storage.digest([VERSION, proof])
    now = storage.now()
    db.execute(
        'INSERT INTO project_recipes VALUES(?,?,?,?,?,?,?,?,?,?,?,?,NULL,?,?,?)',
        (
            key,
            pid,
            projects._subject(ctx, db),
            task['source'],
            name,
            json.dumps(dict(task=key)),
            '{}',
            VERSION,
            proof,
            recipe,
            content,
            task['created'],
            revision,
            now,
            raw,
        ),
    )
    row = db.execute('SELECT * FROM project_recipes WHERE id=?', (key,)).fetchone()
    version = transforms._entry(row, revision)['version_id']
    header, values = recipes.read_csv(raw)
    inherited = {k: policies.get(k, {}) for k in header[:2]}
    inherited['label'] = {f: all(p.get(f, True) for p in inherited.values()) for f in controls.FLAGS}
    controls.save(db, pid, version, inherited, expires)
    quality.record(db, pid, version, quality.check(db, pid, header, values, None, None))
    db.execute('UPDATE project_recipes SET version=? WHERE id=?', (version, key))
    db.execute('UPDATE annotation_tasks SET version=? WHERE id=?', (version, key))
    audit.record(ctx, 'data.transform', project=pid, target=key, version=version, db=db)
    return dict(project_id=pid, version_id=version)


def replay(db, row):
    task = db.execute(
        "SELECT * FROM annotation_tasks WHERE id=? AND project=? AND version=?",
        (row['id'], row['project'], row['version']),
    ).fetchone()
    _access(task is not None)
    spec, rounds = json.loads(task['config']), json.loads(task['rounds'])
    _require(row['recipe'] == storage.digest([VERSION, storage.digest([task['id'], spec, rounds])]))
    header, rows = recipes.read_csv(transforms._source(db, row['project'], task['source']).encode())
    selected = [spec['key'], spec['text']]
    samples = {
        storage.digest([task['source'], spec['key'], r[header.index(spec['key'])]]): [
            r[header.index(n)] for n in selected
        ]
        for r in rows
    }
    return _output(samples, spec, rounds)


def _detail(ctx, task, spec, rounds, samples, actor, proof):
    items = []
    for key, values in samples.items():
        entry = rounds[key]
        status, decision = _status(entry, spec)
        item = dict(id=key, key=values[0], text=values[1], round=entry['round'])
        if ctx.full_access:
            item.update(status=status, votes=list(entry['votes'].values()), decision=decision)
        else:
            item.update(choice=entry['votes'].get(actor))
        items.append(item)
    result = dict(
        id=task['id'], name=spec['name'], choices=spec['choices'], samples=items, version=task['version']
    )
    if ctx.full_access:
        result.update(proof=proof, ready=all(s['decision'] is not None for s in items))
    return result


def handle(ctx, body):
    action = body.get('action')
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        scope = files._authorize(ctx, body, db)
        pid = scope['id']
        _access(not scope['personal'] and 'export' in scope['permissions'])
        actor = projects._subject(ctx, db)
        db.execute(SCHEMA)
        if action == 'list':
            members = _members(db, pid)
            items = []
            visible = {v['version_id'] for v in files.listing(db, scope)}
            for task in db.execute(
                'SELECT * FROM annotation_tasks WHERE project=? ORDER BY created DESC', (pid,)
            ):
                spec = json.loads(task['config'])
                if task['source'] not in visible or (task['version'] and task['version'] not in visible):
                    continue
                if task['revision'] != scope['revision'] or not set(spec['assignees']) <= set(
                    members.values()
                ):
                    continue
                if ctx.full_access or actor in spec['assignees']:
                    items.append(
                        dict(
                            id=task['id'], name=spec['name'], created=task['created'], version=task['version']
                        )
                    )
            return dict(
                items=items, members=list(members) if ctx.full_access else [], manager=ctx.full_access
            )
        if action in ('create', 'review', 'publish'):
            _access(ctx.full_access)
        if action == 'create':
            ident = _create(db, scope, body)
            audit.record(ctx, 'annotation.create', project=pid, target=ident, db=db)
            return dict(id=ident)
        _require(isinstance(body.get('id'), str))
        task = db.execute(
            'SELECT * FROM annotation_tasks WHERE project=? AND id=?', (pid, body['id'])
        ).fetchone()
        _access(task and task['revision'] == scope['revision'])
        spec, rounds = json.loads(task['config']), json.loads(task['rounds'])
        _access(ctx.full_access or actor in spec['assignees'])
        _access(set(spec['assignees']) <= set(_members(db, pid).values()))
        inputs = _data(db, scope, spec)
        proof = storage.digest([task['id'], spec, rounds])
        if action == 'read':
            return _detail(ctx, task, spec, rounds, inputs[0], actor, proof)
        if action == 'publish':
            _require(body.get('proof') == proof)
            if task['version']:
                controls.allow(db, pid, task['version'], 'read')
                return dict(project_id=pid, version_id=task['version'])
            return _publish(ctx, db, scope, task, spec, rounds, inputs, proof)
        _require(not task['version'] and action in ('label', 'review') and 'choice' in body)
        key = body.get('sample')
        _require(isinstance(key, str) and key in rounds)
        item = rounds[key]
        choice = body['choice']
        _require(type(body.get('round')) is int and item['round'] == body['round'])
        if action == 'label':
            _access(actor in spec['assignees'])
            _require(choice in spec['choices'] and actor not in item['votes'])
            item['votes'][actor] = choice
        else:
            _require(len(item['votes']) == len(spec['assignees']))
            if choice is None:
                item.update(round=item['round'] + 1, check=True, votes={}, decision=None)
            else:
                _require(item['decision'] is None and choice in spec['choices'])
                item['decision'] = choice
        db.execute('UPDATE annotation_tasks SET rounds=? WHERE id=?', (json.dumps(rounds), task['id']))
        audit.record(ctx, 'annotation.' + action, project=pid, target=task['id'], version=key, db=db)
        return dict(id=task['id'])
