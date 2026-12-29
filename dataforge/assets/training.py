"""Freeze one project table or an explicit partition for supervised learning."""

import hashlib
import json
import time
from uuid import uuid4

from dataforge import storage
from dataforge.platform import audit
from dataforge.training import recipes
from dataforge.training.queue import capacity, clean_name
from dataforge.web.auth import Denied

from . import controls, files


def columns(ctx, pid, version):
    header, rows = recipes.read_csv(files.read(ctx, pid, version))
    return dict(columns=header, rows=len(rows))


def _partition(header, rows, plan, body):
    key = body.get('partition')
    value = body.get('value')
    if key in (None, '') and value in (None, ''):
        return rows, dict(method='all')
    if (
        key not in header
        or key in [*plan['features'], plan['target'], plan['group']]
        or not isinstance(value, str)
        or not value.strip()
    ):
        raise ValueError('分区需要独立列和非空匹配值。')
    index = header.index(key)
    selected = [row for row in rows if row[index] == value.strip()]
    if not selected:
        raise ValueError('所选分区没有样本。')
    return selected, dict(method='equals', column=key, value=value.strip())


def _evidence(header, rows, plan):
    # Compare stable source identities before local group recoding. Neither
    # the names of the entities nor the sample data go into the index.
    evidence = set()
    if plan['group']:
        index = header.index(plan['group'])
        for row in rows:
            if not row[index]:
                raise ValueError('实体列存在空值。')
            evidence.add(storage.digest(['entity', row[index]]))
    indices = [header.index(key) for key in sorted(plan['features'] + [plan['target']])]
    for row in rows:
        evidence.add(storage.digest(['sample', *[row[i] for i in indices]]))
    return evidence


def _register(db, pid, purpose, evidence):
    db.execute("""CREATE TABLE IF NOT EXISTS asset_cohorts(
        project TEXT NOT NULL, purpose TEXT NOT NULL, fingerprint TEXT NOT NULL,
        PRIMARY KEY(project,purpose,fingerprint)) WITHOUT ROWID""")
    other = 'train' if purpose == 'test' else 'test'
    known = db.execute('SELECT fingerprint FROM asset_cohorts WHERE project=? AND purpose=?', (pid, other))
    if any(row[0] in evidence for row in known):
        raise ValueError('训练与独立测试之间存在相同实体或样本，请重新划分。')
    db.executemany(
        'INSERT OR IGNORE INTO asset_cohorts VALUES(?,?,?)', ((pid, purpose, key) for key in evidence)
    )


def create(ctx, queue, body, binding, *, current=None):
    scope = files._authorize(ctx, body)
    if not scope['personal'] or 'train' not in scope['permissions']:
        raise Denied(403, '仅允许从个人项目创建训练与测试数据集。')
    if not queue:
        raise ValueError('请先启用训练服务。')
    purpose = body.get('purpose')
    fields = {
        'project_id',
        'revision',
        'submission_id',
        'source',
        'name',
        'purpose',
        'partition',
        'value',
        'features',
        'bins',
        'target',
        'group',
        'task',
    }
    if (
        set(body) - fields
        or purpose not in ('train', 'test')
        or body.get('task') not in ('classification', 'regression')
    ):
        raise ValueError('请明确选择用途和监督学习任务。')
    name = clean_name(body.get('name'))
    pid = scope['id']
    version = body.get('source')
    if not isinstance(version, str):
        raise ValueError('请选择项目表版本。')
    raw = files.read(ctx, pid, version)
    header, rows = recipes.read_csv(raw)
    plan = recipes.recipe({k: body[k] for k in ('features', 'target', 'group', 'task', 'bins') if k in body})
    used = [*plan['features'], plan['target'], plan['group'], body.get('partition')]
    controls.check_delivery(pid, version, purpose, [k for k in used if isinstance(k, str)])
    selected, sampling = _partition(header, rows, plan, body)
    if plan['group'] and plan['group'] not in header:
        raise ValueError('缺少实体列。')
    columns, output, removed = recipes.project(header, selected, plan, external=purpose == 'test')
    data = recipes.csv_bytes(columns, output)
    evidence = _evidence(header, selected, plan)
    digest = hashlib.sha256(data).hexdigest()
    lineage = dict(
        plan=plan,
        source_columns=header,
        source_sha256=hashlib.sha256(raw).hexdigest(),
        source_rows_sha256=recipes.source_rows_hash(selected),
        version=storage.digest([version, sampling, purpose, plan]),
        source_id=None,
        source_name=name,
        source='project',
        sample=None,
        original_rows=len(rows),
        rows=len(output),
        removed=removed,
        sha256=digest,
        csv_export=False,
        asset_version=version,
        project_id=pid,
        purpose=purpose,
        sampling=sampling,
    )
    owner = ctx.training_scope
    ident = uuid4().hex
    kind = 'csv' if purpose == 'train' else 'test_csv'
    # Use the same workspace -> queue lock order as removal, including across processes.
    with storage.connect() as workspace:
        workspace.execute('BEGIN IMMEDIATE')
        files._authorize(ctx, body, workspace)
        controls.allow(workspace, pid, version, purpose, [k for k in used if isinstance(k, str)])
        with queue.open(True) as jobs:
            _save(jobs, owner, ident, name, kind, digest, data, lineage, evidence, binding)
            audit.record(ctx, 'data.import', project=pid, target=ident, version=version, db=workspace)
            files.check_copy(workspace, ctx, body, current)
    return dict(id=ident)


def _save(db, owner, ident, name, kind, digest, data, lineage, evidence, binding):
    pid, purpose = lineage['project_id'], lineage['purpose']
    capacity(db, owner, 'datasets')
    _register(db, pid, purpose, evidence)
    if db.execute(
        'SELECT 1 FROM datasets WHERE owner=? AND (name=? OR sha256=?)', (owner, name, digest)
    ).fetchone():
        raise ValueError('已保存同名或相同内容的数据集，请检查数据集列表。')
    db.execute(
        'INSERT INTO datasets VALUES(?,?,?,?,?,?,?)',
        (ident, owner, name, kind, time.time(), digest, data),
    )
    db.execute('INSERT INTO dataset_plans VALUES(?,?)', (ident, json.dumps(lineage)))
    db.execute('INSERT INTO dataset_receipts VALUES(?,?,?,?)', (owner, *binding, ident))
