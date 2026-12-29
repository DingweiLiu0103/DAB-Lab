"""Enforce table policies at the point of use and retire source data atomically."""

import json
import time

from dataforge import storage
from dataforge.platform import audit, projects
from dataforge.web.auth import Denied

FLAGS = ('derive', 'train', 'test', 'questions', 'download', 'egress')
_SCHEMA = """CREATE TABLE IF NOT EXISTS asset_controls(
    project TEXT NOT NULL,version TEXT PRIMARY KEY,expires INTEGER,policies TEXT NOT NULL,
    removed INTEGER,receipt TEXT)"""


def now():
    return int(time.time())


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_schema WHERE name='asset_controls'").fetchone())


def parse(body, columns):
    days = body.get('retain_days')
    values = body.get('policies', {})
    if days is not None and (type(days) is not int or not 1 <= days <= 3650):
        raise ValueError('保留期限为 1–3650 天。')
    if not isinstance(values, dict) or set(values) - set(columns):
        raise ValueError('请核对字段策略。')
    for rule in values.values():
        if (
            not isinstance(rule, dict)
            or set(rule) - {*FLAGS, 'mask'}
            or any(type(value) is not bool for value in rule.values())
        ):
            raise ValueError('字段策略无效。')
    return values, days


def mask(body, columns, rows):
    policies, _ = parse(body, columns)
    for i, key in enumerate(columns):
        if policies.get(key, {}).get('mask'):
            for row in rows:
                row[i] = '•••'


def save(db, pid, version, policies, expires):
    db.execute(_SCHEMA)
    db.execute(
        'INSERT INTO asset_controls VALUES(?,?,?,?,NULL,NULL)', (pid, version, expires, json.dumps(policies))
    )


def publish(db, pid, version, body, columns):
    policies, days = parse(body, columns)
    save(db, pid, version, policies, now() + days * 86400 if days else None)


def unavailable(db, pid):
    if not installed(db):
        return set()
    return {
        r[0]
        for r in db.execute(
            """SELECT version FROM asset_controls WHERE project=?
            AND (removed IS NOT NULL OR expires<=?)""",
            (pid, now()),
        )
    }


def invalidate(db, projects):
    if not installed(db):
        return
    for item in projects:
        if 'data' not in item['permissions']:
            continue
        retired, pending = db.execute(
            """SELECT count(removed),
            coalesce(sum(removed IS NULL AND expires<=?),0)
            FROM asset_controls WHERE project=?""",
            (now(), item['id']),
        ).fetchone()
        if retired or pending:
            item.update(retired=retired, expired=pending)


def _read(db, pid, version):
    if installed(db):
        row = db.execute(
            'SELECT expires,policies,removed FROM asset_controls WHERE project=? AND version=?',
            (pid, version),
        ).fetchone()
        if row:
            if row[2] is not None or row[0] is not None and row[0] <= now():
                raise Denied(403, '项目版本已失效。')
            return json.loads(row[1]), row[0]
    # Legacy tables predate field controls.
    return {}, None


def allow(db, pid, version, action, columns=None):
    policies, expires = _read(db, pid, version)
    keys = policies if columns is None else columns
    needs = {action}
    if action in ('train', 'test', 'questions'):
        # The separate training and scenario stores support durable, exportable
        # copies. Never give them a time-limited or non-exportable field.
        if expires is not None:
            raise Denied(403, '限期版本不能复制到长期保留的数据集或草稿。')
        needs.add('download')
        if action == 'questions':
            needs.add('egress')
    if any(policies.get(k, {}).get(flag) is False for k in keys for flag in needs):
        raise Denied(403, '所选字段不允许此用途。')
    return policies, expires


def check_delivery(pid, version, purpose, columns):
    with storage.connect() as db:
        allow(db, pid, version, purpose, columns)


def inherit(db, pid, source, plan, mapping, version=None):
    policies, expires = _read(db, pid, source)
    output = project_rules(policies, plan, mapping)
    if version:
        save(db, pid, version, output, expires)


def project_rules(policies, plan, mapping):
    dependencies = {k: {k} for k in (*plan['features'], plan.get('target'), plan.get('group')) if k}
    for op in plan['derived']:
        dependencies[op['name']] = {op[k] for k in ('left', 'right') if k in op}
    filters = {f['column'] for f in plan['filters']}
    used = filters.union(*dependencies.values())
    if any(policies.get(k, {}).get('derive') is False for k in used):
        raise Denied(403, '所选字段不允许此用途。')
    if plan['deduplicate'] or plan['drop_missing'] or plan['drop_target']:
        filters = used
    output = {}
    for key, inputs in dependencies.items():
        rules = [policies.get(k, {}) for k in inputs | filters]
        rule = {flag: False for flag in FLAGS if any(r.get(flag) is False for r in rules)}
        if any(policies.get(k, {}).get('mask') for k in inputs):
            rule['mask'] = True
        if rule:
            output[mapping.get(key, key)] = rule
    return output


def visible(db, scope, items):
    result = []
    for item in items:
        try:
            policies, expires = _read(db, scope['id'], item['version_id'])
        except Denied:
            continue
        if expires:
            item['expires'] = expires
        if any(rule.get('download') is False for rule in policies.values()):
            item['restricted_download'] = True
        result.append(item)
    return result


def _admin(ctx, scope):
    if not scope['personal'] and not ctx.full_access:
        raise Denied(403, '仅个人项目所有者或团队管理员可回收数据。')


def _dependencies(db, queue, pid, key):
    from . import transforms

    child = []
    drafts = []
    if transforms.installed(db):
        hidden = unavailable(db, pid)
        for row in db.execute(
            """SELECT version,id FROM project_recipes WHERE project=? AND
                (source=? OR EXISTS(SELECT 1 FROM json_each(plan,'$.parents') WHERE value=?)) ORDER BY id""",
            (pid, key, key),
        ):
            if not row[0]:
                drafts.append(row[1])
            elif row[0] not in hidden:
                child.append(row[0])
    versions = {key, *child}
    locks = []
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='etl_runs'").fetchone():
        for ident, source in db.execute(
            """
            SELECT r.id,json_extract(i.value,'$.asset_version')
            FROM etl_runs r,json_each(r.record,'$.selection.inputs') i
            WHERE json_extract(r.record,'$.workspace_project')=?
            AND json_extract(r.record,'$.state') NOT IN ('discarded','failed','cancelled')
        """,
            (pid,),
        ):
            if source in versions:
                locks.append(['etl', ident])
    for kind, ident, source in db.execute(
        """SELECT kind,id,json_extract(payload,'$.project_source.version')
            FROM objects WHERE kind IN ('scenarios','datasets') AND json_extract(payload,'$.project_source.project_id')=?""",
        (pid,),
    ):
        if source in versions:
            locks.append([kind, ident])
    for ident, source in db.execute(
        """SELECT o.id,json_extract(d.value,'$.project_source.version')
           FROM objects o, json_each(o.payload,'$.manifest.datasets') d
           WHERE o.kind='experiments' AND json_extract(d.value,'$.project_source.project_id')=?""",
        (pid,),
    ):
        if source in versions:
            locks.append(['experiments', ident])
    if queue:
        with queue.open() as jobs:
            for table, column, source in (
                ('dataset_plans', 'dataset_id', 'lineage'),
                ('jobs', 'id', 'config'),
                ('retained_models', 'id', 'config'),
            ):
                path = '$' if table == 'dataset_plans' else '$.workbench'
                for ident, parent in jobs.execute(
                    f"""SELECT {column},json_extract({source},'{path}.asset_version')
                        FROM {table} WHERE json_extract({source},'{path}.project_id')=?""",
                    (pid,),
                ):
                    if parent in versions:
                        locks.append([table, ident])
    elif (
        db.execute("SELECT 1 FROM sqlite_schema WHERE name='project_commands'").fetchone()
        and db.execute(
            "SELECT 1 FROM project_commands WHERE project=? AND purpose='dataset' LIMIT 1", (pid,)
        ).fetchone()
    ):
        locks.append(['training_unavailable', ''])
    return dict(derived=child, drafts=drafts, locks=sorted(locks))


def _details(db, queue, scope, key):
    from . import files

    pid = scope['id']
    if not any(item['version_id'] == key for item in files.listing(db, scope)):
        raise Denied(403, '项目版本不可用。')
    policies, expires = _read(db, pid, key)
    refs = _dependencies(db, queue, pid, key)
    refs['rag'] = []
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='rag_reports'").fetchone():
        refs['rag'] = [
            r[0]
            for r in db.execute(
                'SELECT id FROM rag_reports WHERE project=? AND source=? ORDER BY id', (pid, key)
            )
        ]
    refs['indexes'] = []
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='knowledge_indexes'").fetchone():
        refs['indexes'] = [
            r[0]
            for r in db.execute(
                'SELECT id FROM knowledge_indexes WHERE project=? AND source=? ORDER BY id', (pid, key)
            )
        ]
    return dict(
        version=key,
        policies=policies,
        expires=expires,
        **refs,
        proof=storage.digest([pid, scope['revision'], key, refs]),
    )


def inspect(ctx, queue, pid, version):
    with storage.connect() as db:
        db.execute('BEGIN')
        scope = projects.require(ctx, pid, 'data', db=db)
        _admin(ctx, scope)
        info = _details(db, queue, scope, version)
        info['drafts'] = len(info['drafts'])
        return info


def _purge(ctx, db, pid, versions, proof):
    from . import receipts, transforms

    db.execute(_SCHEMA)
    receipt = dict(project_id=pid, removed=len(versions), proof=proof)
    for version in versions:
        receipts.retire(db, pid, version)
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='annotation_tasks'").fetchone():
            db.execute(
                'DELETE FROM annotation_tasks WHERE project=? AND (source=? OR version=?)',
                (pid, version, version),
            )
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='rag_reports'").fetchone():
            db.execute('DELETE FROM rag_reports WHERE project=? AND source=?', (pid, version))
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='knowledge_indexes'").fetchone():
            db.execute('DELETE FROM knowledge_indexes WHERE project=? AND source=?', (pid, version))
        db.execute(
            "UPDATE project_files SET original=X'',normalized=X'' WHERE project=? AND version=?",
            (pid, version),
        )
        if transforms.installed(db):
            db.execute(
                """UPDATE project_recipes SET normalized=X'',plan='{}',mapping='{}'
                           WHERE project=? AND version=?""",
                (pid, version),
            )
            db.execute(
                'DELETE FROM project_recipes WHERE project=? AND source=? AND version IS NULL', (pid, version)
            )
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='asset_quality'").fetchone():
            db.execute('DELETE FROM asset_quality WHERE project=? AND version=?', (pid, version))
        db.execute(
            """INSERT OR REPLACE INTO asset_controls VALUES(?,?,NULL,'{}',?,?)""",
            (pid, version, now(), json.dumps(receipt)),
        )
        audit.record(ctx, 'data.delete', project=pid, target=version, version=version, db=db)
    return receipt


def remove(ctx, queue, body):
    from . import files

    key = body.get('version')
    if body.get('confirmed') is not True or not isinstance(key, str):
        raise ValueError('请先核对依赖并确认回收。')
    with storage.LOCK, storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        scope = files._authorize(ctx, body, db)
        _admin(ctx, scope)
        pid = scope['id']
        if installed(db):
            row = db.execute(
                'SELECT receipt FROM asset_controls WHERE project=? AND version=?', (pid, key)
            ).fetchone()
            if row and row[0]:
                receipt = json.loads(row[0])
                if receipt['proof'] and receipt['proof'] == body.get('proof'):
                    return receipt
                raise Denied(403, '项目版本不可用。')
        detail = _details(db, queue, scope, key)
        if detail['proof'] != body.get('proof') or detail['locks']:
            raise ValueError('下游依赖已变化或仍占用版本，请重新核对。')
        return _purge(ctx, db, pid, [key, *detail['derived']], detail['proof'])


def cleanup(ctx, queue, body):
    from . import files

    if body.get('confirmed') is not True:
        raise ValueError('请确认回收到期版本。')
    with storage.LOCK, storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        scope = files._authorize(ctx, body, db)
        _admin(ctx, scope)
        pid = scope['id']
        versions = (
            [
                row[0]
                for row in db.execute(
                    """SELECT version FROM asset_controls
            WHERE project=? AND expires<=? AND removed IS NULL""",
                    (pid, now()),
                )
            ]
            if installed(db)
            else []
        )
        return _purge(ctx, db, pid, versions, None)
