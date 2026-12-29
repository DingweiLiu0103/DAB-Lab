"""Project-scoped archive of worker-verified model artifacts, independent of job history."""

import hashlib
import json
import re
from contextlib import contextmanager

from dataforge import storage
from dataforge.platform import audit, projects
from dataforge.platform.project_items import _id
from dataforge.training.catalog import CATALOG
from dataforge.training.provenance import digest
from dataforge.web.auth import Denied


@contextmanager
def _scope(ctx, queue, pid, *, write=False, export=False):
    if not queue or not isinstance(pid, str):
        raise ValueError('训练服务未启用')
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE' if write or export else 'BEGIN')
        scope = projects.require(ctx, pid, 'model', db=db)
        required = {'data', 'train'} | ({'export'} if export else set())
        if not required.issubset(scope['permissions']):
            raise Denied(403, '需要项目数据、训练、模型和相应导出权限')
        with queue.open(write) as jobs:
            if not write:
                jobs.execute('BEGIN')
            yield db, jobs, scope


def _records(ctx, jobs, scope):
    pid, private = scope['id'], scope['personal']
    # Personal models shared with the team cannot be converted into durable copies.
    if private:
        query = 'SELECT id,owner,created,config,validation,NULL FROM jobs WHERE owner=?'
        args = (ctx.training_scope,)
    else:
        query = 'SELECT id,owner,created,config,validation,source FROM project_jobs WHERE project=?'
        args = (pid,)
    retained = {
        row['job']: row
        for row in jobs.execute(
            'SELECT job,id,owner,created,config,proof,source FROM retained_models WHERE project=?', (pid,)
        )
    }
    current = set()
    for job, owner, created, raw, validation, source in jobs.execute(
        query + " AND status='done' AND length(artifact)>0", args
    ):
        current.add(job)
        if job in retained:
            continue
        proof = (json.loads(validation or 'null') or {}).get('provenance')
        if not proof or proof['recipe'] != digest(json.loads(raw)):
            continue
        key = storage.digest([pid, job, proof['artifact'], proof['recipe']])
        yield dict(
            job=job,
            id=key,
            owner=owner,
            created=created,
            config=raw,
            proof=json.dumps(proof),
            source=source,
            retained=False,
            active=True,
        )
    for row in retained.values():
        if private and row['owner'] != ctx.training_scope:
            continue
        yield dict(row, retained=True, active=row['job'] in current)


def _can_manage(ctx, record):
    return ctx.full_access or ctx.training_scope == record['owner']


def index(ctx, queue, pid):
    with _scope(ctx, queue, pid) as (_, jobs, scope):
        groups = {}
        for record in _records(ctx, jobs, scope):
            proof = json.loads(record['proof'])
            config = json.loads(record['config'])
            metric = proof['metric']
            group = storage.digest([pid, proof['task'], proof['data'], proof['split'], metric])
            rows = groups.setdefault(group, dict(id=group, metric=metric, rows=[]))['rows']
            personal = scope['personal']
            key = record['job'] if personal else _id('train', record['owner'], record['job'])
            settings = {
                k: config[k]
                for k in (
                    'algorithm',
                    'device',
                    'lr',
                    'epochs',
                    'control',
                    'layers',
                    'params',
                    'split',
                    'preprocessing',
                )
                if k in config
            }
            rows.append(
                dict(
                    id=record['id'],
                    job=key,
                    created=record['created'],
                    name=config['name'],
                    active=record['active'],
                    retained=record['retained'],
                    score=proof['score'],
                    proof=proof,
                    settings=settings,
                    manage=_can_manage(ctx, record),
                    reproduce=personal and record['retained'] and config['source'] != 'upload',
                    source=record['source'],
                )
            )
        for group in groups.values():
            group['rows'].sort(
                key=lambda r: (r['score'] * (-1 if group['metric'] == 'accuracy' else 1), r['id'])
            )
        return dict(groups=list(groups.values()))


def _find(ctx, jobs, scope, key):
    for record in _records(ctx, jobs, scope):
        if record['id'] == key:
            return record
    raise ValueError('模型版本不存在或尚未通过 CPU 重载')


def _verified(raw, record):
    proof = json.loads(record['proof'])
    if (
        not raw
        or hashlib.sha256(raw).hexdigest() != proof['artifact']
        or digest(json.loads(record['config'])) != proof['recipe']
    ):
        raise ValueError('模型或配置指纹不匹配')
    return raw


def write(ctx, queue, body):
    pid, key, action = body.get('project_id'), body.get('id'), body.get('action')
    if (
        set(body) != {'project_id', 'id', 'revision', 'action'}
        or action not in ('keep', 'forget')
        or not isinstance(key, str)
        or not re.fullmatch('[a-f0-9]{64}', key)
    ):
        raise ValueError('请选择模型版本')
    with _scope(ctx, queue, pid, write=True) as (db, jobs, scope):
        if type(body['revision']) is not int or scope['revision'] != body['revision']:
            raise Denied(409, '项目已更新，请刷新')
        record = _find(ctx, jobs, scope, key)
        if not _can_manage(ctx, record):
            raise Denied(403, '需要模型所有者或管理员权限')
        if action == 'keep':
            if record['retained']:
                return dict(id=key)
            table = 'jobs' if scope['personal'] else 'project_jobs'
            raw = jobs.execute(f"SELECT artifact FROM {table} WHERE id=?", (record['job'],)).fetchone()[0]
            _verified(raw, record)
            n, size = jobs.execute(
                'SELECT count(*),coalesce(sum(length(artifact)),0) FROM retained_models WHERE project=?',
                (pid,),
            ).fetchone()
            if n >= 20 or size + len(raw) > 256 * 1024**2:
                raise ValueError('每项目最多保留 20 个模型版本，共 256 MiB')
            jobs.execute(
                'INSERT INTO retained_models VALUES(?,?,?,?,?,?,?,?,?)',
                (
                    key,
                    pid,
                    record['job'],
                    record['owner'],
                    record['source'],
                    record['created'],
                    record['config'],
                    record['proof'],
                    raw,
                ),
            )
        else:
            if jobs.execute("SELECT 1 FROM sqlite_schema WHERE name='project_endpoints'").fetchone():
                from . import incidents, monitor, releases

                incidents.forget(jobs, pid, key)

                monitor.forget(jobs, pid, key)

                releases.withdraw(jobs, pid, key)
                jobs.execute(
                    """UPDATE project_endpoints SET generation=generation+1,
                       active=nullif(active,?),previous=nullif(previous,?)
                       WHERE project=? AND (active=? OR previous=?)""",
                    (key, key, pid, key, key),
                )
            jobs.execute('DELETE FROM retained_models WHERE project=? AND id=?', (pid, key))
        audit.record(
            ctx, 'model.update' if action == 'keep' else 'model.delete', db=db, project=pid, target=key
        )
        return dict(id=key)


def download(ctx, queue, pid, key):
    with _scope(ctx, queue, pid, export=True) as (db, jobs, scope):
        row = jobs.execute('SELECT * FROM retained_models WHERE project=? AND id=?', (pid, key)).fetchone()
        if not row or (scope['personal'] and row['owner'] != ctx.training_scope):
            raise ValueError('未保留此版本')
        data = _verified(row['artifact'], row)
        algorithm = json.loads(row['config'])['algorithm']
        suffix = 'pt' if CATALOG[algorithm]['engine'] == 'torch' else 'zip'
        audit.record(ctx, 'model.export', project=pid, target=key, db=db)
        return data, f'dab-{key}.{suffix}'
