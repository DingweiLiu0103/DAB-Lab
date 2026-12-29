"""An immutable output recipe stores only its ancestors. Publish all branches together."""

import json
from uuid import uuid4

from dataforge import storage
from dataforge.ingestion import graph_v2, isolation
from dataforge.platform import audit, projects
from dataforge.training import recipes
from dataforge.web.auth import Denied

from . import controls, files, quality, receipts, transforms

CURRENT = graph_v2.VERSION


def options(ctx, pid):
    choices = transforms.options(ctx, pid)
    flows = {}
    with storage.connect() as db:
        db.execute('BEGIN')
        scope = projects.require(ctx, pid, 'data', db=db)
        hidden = controls.unavailable(db, pid) | receipts.hidden(db, scope)
        if transforms.installed(db):
            for row in db.execute(
                """SELECT source,version,plan,name,processor,revision FROM project_recipes
                WHERE project=? AND subject=? AND processor LIKE 'graph-%' ORDER BY rowid DESC""",
                (pid, projects._subject(ctx, db)),
            ):
                if row['source'] in hidden or row['version'] in hidden:
                    continue
                plan = json.loads(row['plan'])
                group = flows.setdefault(plan['flow'], dict(processor=row['processor'], names=[], nodes={}))
                group['names'].append(row['name'] + ' v' + str(row['revision']))
                group['nodes'].update({x['id']: x for x in plan['nodes']})
    if projects.require(ctx, pid, 'data') != scope:
        projects._deny()
    return dict(
        sources=choices['sources'],
        processor=CURRENT,
        revision=scope['revision'],
        flows=[dict(g, nodes=list(g['nodes'].values())) for g in flows.values()],
    )


def _inputs(ctx, db, body):
    scope = files._authorize(ctx, body, db)
    pid = scope['id']
    hidden = receipts.hidden(db, scope)
    sources = {}
    nodes = body['nodes']
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= 24:
        raise ValueError('流程需要 1–24 个节点。')
    for n in nodes:
        if not isinstance(n, dict):
            raise ValueError('节点格式无效。')
        if n.get('op') == 'input':
            version = n.get('version')
            if not isinstance(version, str) or version in hidden:
                projects._deny()
            if version not in sources:
                if len(sources) >= 4:
                    raise ValueError('最多使用四个项目版本。')
                sources[version] = transforms._source(db, pid, version)
    return sources


def _run(ctx, pid, processor, sources, nodes, step=None):
    with isolation.claim(ctx, pid, 'graph') as job:
        return job.run(processor, sources, nodes, step)


def _bind(db, pid, nodes, result):
    # Follow each edge for field policy propagation, including filters and aliases.
    paths = {}
    graph = {node['id']: node for node in nodes}
    for row in result['steps']:
        key = row['id']
        node = graph[key]
        if node['op'] == 'input':
            version = node['version']
            rules, expires = controls._read(db, pid, version)
            paths[key] = dict(
                source=version,
                nodes=[node],
                rules=rules,
                expires=expires,
                mapping={c: c for c in row['columns']},
                trace={},
            )
            continue
        parent = paths[node['edge']['node']]
        path = dict(parent, nodes=parent['nodes'] + [node])
        if node['op'] in ('join', 'union', 'asof'):
            other = paths[node['other']['node']]
            path['nodes'] = list({n['id']: n for n in parent['nodes'] + other['nodes'] + [node]}.values())
            path['expires'] = min(
                (p['expires'] for p in (parent, other) if p['expires'] is not None), default=None
            )
            # Both sides can affect membership or multiplicity. Inherit the strictest restriction.
            rules = [r for p in (parent, other) for r in p['rules'].values()]
            if any(r.get('derive') is False for r in rules):
                raise Denied(403, '输入含有禁止处理的列。')
            flags = {flag: False for flag in controls.FLAGS if any(r.get(flag) is False for r in rules)}
            if any(r.get('mask') for r in rules):
                flags['mask'] = True
            path['rules'] = {c: flags for c in row['columns']} if flags else {}
        elif 'lineage' in row.get('metrics', {}):
            lineage = row['metrics']['lineage']
            path['mapping'] = {
                old: current
                for old, current in parent['mapping'].items()
                if lineage.get(current) == [current]
            }
            rules = {}
            for name, columns in lineage.items():
                policies = [parent['rules'].get(c, {}) for c in columns]
                if any(r.get('derive') is False for r in policies):
                    raise Denied(403, '输入含有禁止处理的列。')
                flags = {
                    flag: False for flag in controls.FLAGS if any(r.get(flag) is False for r in policies)
                }
                if any(r.get('mask') for r in policies):
                    flags['mask'] = True
                if flags:
                    rules[name] = flags
            path['rules'] = rules
        elif row['operation']:
            op = row['operation']
            path['rules'] = controls.project_rules(parent['rules'], **op)
            path['mapping'] = {
                original: op['mapping'].get(c, c)
                for original, c in parent['mapping'].items()
                if c in op['plan']['features']
            }
        elif any(r.get('derive') is False for r in parent['rules'].values()):
            raise Denied(403, '输出中存在禁止处理的列。')
        path['trace'] = {
            **parent['trace'],
            **(other['trace'] if node['op'] in ('join', 'union', 'asof') else {}),
        }
        if 'lineage' in row.get('metrics', {}):
            path['trace'][key] = dict(row['metrics'], rows=row['rows'])
        paths[key] = path
    return paths


def _save(db, ctx, pid, subject, processor, proof, key, path, data):
    source = path['source']
    plan = dict(
        nodes=path['nodes'],
        flow=proof,
        parents=list(dict.fromkeys(n['version'] for n in path['nodes'] if n['op'] == 'input')),
    )
    if path['trace']:
        plan['trace'] = path['trace']
    name = path['nodes'][-1]['name']
    review = storage.digest([proof, key])
    prior = db.execute(
        "SELECT version FROM project_recipes WHERE project=? AND subject=? AND review=?",
        (pid, subject, review),
    ).fetchone()
    if prior:
        controls.allow(db, pid, prior[0], 'read')
        return prior[0]
    files._reserve(db, pid, len(data))
    row = db.execute(
        """SELECT version,revision FROM project_recipes
       WHERE project=? AND name=? AND version IS NOT NULL ORDER BY revision DESC LIMIT 1""",
        (pid, name),
    ).fetchone()
    base, rev = row if row else (None, 0)
    report = quality.check(db, pid, *recipes.read_csv(data), base, source=source, mapping=path['mapping'])
    now = storage.now()
    recipe = storage.digest([processor, plan, source])
    content = files._digest(data)
    entry = transforms._entry(
        dict(project=pid, name=name, source=source, recipe=recipe, content=content, published=now), rev + 1
    )
    version = entry['version_id']
    db.execute(
        """INSERT INTO project_recipes
        (id,project,subject,source,name,plan,mapping,processor,review,recipe,content,created,version,revision,published,normalized)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            uuid4().hex,
            pid,
            subject,
            source,
            name,
            json.dumps(plan),
            '{}',
            processor,
            review,
            recipe,
            content,
            now,
            version,
            rev + 1,
            now,
            data,
        ),
    )
    controls.save(db, pid, version, path['rules'], path['expires'])
    quality.record(db, pid, version, report)
    audit.record(ctx, 'data.transform', project=pid, target=entry['native_id'], version=version, db=db)
    return version


def _evaluate(ctx, body, publishing):
    fields = {'project_id', 'revision', 'nodes', 'processor'}
    if publishing:
        fields |= {'proof', 'confirmed'}
        if body.get('confirmed') is not True:
            raise ValueError('请先确认所有输出。')
    elif 'step' in body:
        fields.add('step')
        if not isinstance(body['step'], str):
            raise ValueError('请选择预览节点。')
    if set(body) != fields or body['processor'] != CURRENT:
        raise ValueError('请核对当前算子版本和流程。')
    pid = body['project_id']
    with storage.connect() as db:
        db.execute('BEGIN')
        sources = _inputs(ctx, db, body)
    result = _run(ctx, pid, CURRENT, sources, body['nodes'], body.get('step'))
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE' if publishing else 'BEGIN')
        if sources != _inputs(ctx, db, body):
            raise Denied(403, '输入版本已变化。')
        paths = _bind(db, pid, body['nodes'], result)
        subject = projects._subject(ctx, db)
        summary = dict(
            steps=[{k: v for k, v in step.items() if k != 'operation'} for step in result['steps']]
        )
        if 'step' in body:
            return summary
        outputs = {k: v.encode() for k, v in result['outputs'].items()}
        proof = storage.digest(
            [
                subject,
                pid,
                body['revision'],
                CURRENT,
                body['nodes'],
                {k: files._digest(v) for k, v in outputs.items()},
            ]
        )
        if not publishing:
            return dict(summary, proof=proof)
        if body['proof'] != proof:
            raise ValueError('流程已变化，请重新预览。')
        db.execute(transforms._SCHEMA)
        saved = {
            k: _save(db, ctx, pid, subject, CURRENT, proof, k, paths[k], raw) for k, raw in outputs.items()
        }
    return dict(project_id=pid, outputs=saved)


def review(ctx, body):
    return _evaluate(ctx, body, False)


def publish(ctx, body):
    return _evaluate(ctx, body, True)


def replay(ctx, db, row):
    plan = json.loads(row['plan'])
    source = row['source']
    if storage.digest([row['processor'], plan, source]) != row['recipe']:
        raise ValueError('已保存的流程与版本不匹配。')
    inputs = {v: transforms._source(db, row['project'], v) for v in plan.get('parents', [source])}
    result = _run(ctx, row['project'], row['processor'], inputs, plan['nodes'])
    _bind(db, row['project'], plan['nodes'], result)
    data = result['outputs'][plan['nodes'][-1]['id']].encode()
    if files._digest(data) != row['content']:
        raise ValueError('复算结果不匹配。')
    return data
