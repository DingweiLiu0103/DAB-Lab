"""Bounded training events. Never store command arguments, files, messages or exception text."""

import json
import os
import re
import time
from pathlib import Path
from uuid import uuid4

from dataforge import env as runtime_env

from . import node_report, project_jobs

ROTATE = 128 * 1024
EVENTS = {'started', 'running', 'done', 'cancelled', 'failed', 'interrupted', 'removed'}
METRICS = ('epoch', 'loss', 'val_loss', 'accuracy', 'val_accuracy', 'learning_rate')


def clean(values):
    if not isinstance(values, dict):
        return {}
    return {
        key: values[key]
        for key in METRICS
        if type(values.get(key)) in (int, float) and abs(values[key]) < 1e30
    }


def append(folder, identity, instance, token, job, event, metrics):
    key = identity['id']
    if not re.fullmatch('[0-9a-f]{32}', key) or time.time() >= identity['expires'] or event not in EVENTS:
        raise ValueError('节点不可用')
    secret = identity['secret']
    data = dict(
        sequence=uuid4().hex,
        node=key,
        instance=instance,
        job=job,
        event=event,
        stamp=time.time_ns(),
        metrics=clean(metrics),
        worker=node_report.signature(secret, ['worker', token]),
    )
    sig = node_report.signature(secret, ['log', data])
    line = json.dumps([data, sig], separators=(',', ':')).encode() + b'\n'
    path = Path(folder) / (key + '.log')
    if len(line) > 2048 or path.is_symlink():
        raise ValueError('日志不可用')
    if path.exists() and path.stat().st_size + len(line) > ROTATE:
        path.replace(path.with_suffix('.log.1'))
    fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    with os.fdopen(fd, 'ab') as stream:
        stream.write(line)


def record(queue, token, job, event=None):
    identity = runtime_env.get('DATAFORGE_NODE_IDENTITY')
    if not identity:
        return
    try:
        with queue.open() as db:
            row = db.execute(
                f'SELECT status,metrics FROM {project_jobs.table(job)} WHERE id=?', (job,)
            ).fetchone()
        if row:
            metrics = json.loads(row['metrics'] or '[]')
            latest = metrics[-1] if isinstance(metrics, list) and metrics else {}
            append(
                runtime_env.required('DATAFORGE_NODE_REPORT_DIR'),
                json.loads(Path(identity).read_text(encoding='utf8')),
                runtime_env.required('DATAFORGE_NODE_INSTANCE'),
                token,
                job,
                event or row['status'],
                latest,
            )
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        # Losing the optional report volume must not replay or abort a training job.
        return
