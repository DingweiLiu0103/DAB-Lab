"""Team runs share the CPU lease, never the user-facing legacy job namespace."""

import json
import time
from uuid import uuid4

SCHEMA = """
CREATE TABLE IF NOT EXISTS project_jobs(
    id TEXT PRIMARY KEY, project TEXT NOT NULL, actor TEXT NOT NULL, owner TEXT NOT NULL, source TEXT NOT NULL,
    dataset TEXT NOT NULL, submission TEXT NOT NULL, created REAL NOT NULL, started REAL, finished REAL,
    config TEXT NOT NULL, status TEXT NOT NULL, input BLOB, artifact BLOB, message TEXT DEFAULT '',
    metrics TEXT DEFAULT '[]', validation TEXT, UNIQUE(project,actor,submission));
"""


def table(ident):
    # Only used for the worker lifecycle, never for user reads or downloads.
    return 'project_jobs' if ident.startswith('team-') else 'jobs'


def stop(db, *, project=None, actor=None, source=None, ident=None, dataset=None):
    params = {
        k: v
        for k, v in (
            ('project', project),
            ('actor', actor),
            ('source', source),
            ('id', ident),
            ('dataset', dataset),
        )
        if v is not None
    }
    if not params:
        raise ValueError('请选择项目任务')
    where = ' AND '.join(f'{name}=?' for name in params)
    changed = db.execute(
        "UPDATE project_jobs SET status='cancelled',finished=?,input=NULL "
        f"WHERE status IN ('queued','running') AND {where}",
        (time.time(), *params.values()),
    )
    return changed.rowcount


def enqueue(
    queue, project, actor, owner, source, dataset, dataset_owner, algorithm, submission, resources=None
):
    from . import environments
    from .queue import capacity, check_worker, validate

    if algorithm not in ('ridge_classifier', 'random_forest'):
        raise ValueError('请选择项目支持的分类算法')
    with queue.open(True) as db:
        receipt = db.execute(
            'SELECT source,config,status FROM project_jobs WHERE project=? AND actor=? AND submission=?',
            (project, actor, submission),
        ).fetchone()
        if receipt:
            if receipt[2] == 'removed':
                raise ValueError('该次提交已被移除，请重新提交。')
            saved = json.loads(receipt[1])
            if receipt[0] != source or saved['algorithm'] != algorithm or saved.get('resources') != resources:
                raise ValueError('提交编号已用于其他配置')
            return
        worker = queue.online(db)
        if not worker or not worker.get('project_jobs'):
            raise ValueError('请先启动支持项目任务的训练服务')
        row = db.execute(
            "SELECT name FROM datasets WHERE id=? AND owner=? AND kind='csv'", (dataset, dataset_owner)
        ).fetchone()
        if not row:
            raise ValueError('数据已不可用')
        capacity(db, owner, 'jobs', 'active')
        config, _ = validate(
            dict(name=row[0], source='dataset', dataset_id=dataset, algorithm=algorithm, device='cpu')
        )
        if resources is not None:
            config['resources'] = resources
        # Owner and id have already been matched exactly, including the empty admin key.
        data = queue._resolve(db, config, None, dataset_owner)
        environments.pin(config, worker)
        check_worker(worker, config)
        db.execute(
            """INSERT INTO project_jobs(id, project, actor, owner, source, dataset, submission,
                       created, config, status, input) VALUES(?,?,?,?,?,?,?,?,?,'queued',?)""",
            (
                'team-' + uuid4().hex,
                project,
                actor,
                owner,
                source,
                dataset,
                submission,
                time.time(),
                json.dumps(config),
                data,
            ),
        )
