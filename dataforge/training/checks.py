"""Short-lived, CPU-only previews in the same isolated trainer as real jobs."""

import json
import os
import subprocess
import sys
import time
import uuid

from . import environments

SCHEMA = """
CREATE TABLE IF NOT EXISTS previews (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, created REAL NOT NULL,
    status TEXT NOT NULL, config TEXT NOT NULL, input BLOB, result TEXT);
"""
TIMEOUT = 90
RETENTION = 600


def enqueue(db, owner, config, data, *, ident=None):
    now = time.time()
    db.execute('DELETE FROM previews WHERE created < ?', (now - RETENTION,))
    if db.execute(
        "SELECT 1 FROM previews WHERE owner=? AND status IN ('queued','running')", (owner,)
    ).fetchone():
        raise ValueError('已有数据检查进行中，请稍后再试')
    if db.execute("SELECT count(*) FROM previews WHERE status IN ('queued','running')").fetchone()[0] >= 5:
        raise ValueError('检查队列已满，请稍后再试')
    ident = ident or uuid.uuid4().hex
    db.execute(
        "INSERT INTO previews VALUES(?,?,?,'queued',?,?,NULL)", (ident, owner, now, json.dumps(config), data)
    )
    return {'id': ident}


def get(queue, ident, owner):
    with queue.open() as db:
        row = db.execute(
            'SELECT status,result FROM previews WHERE id=? AND owner=? AND created>?',
            (ident, owner, time.time() - RETENTION),
        ).fetchone()
        if not row:
            raise ValueError('数据检查不存在或已过期，请重新检查')
        result = json.loads(row[1]) if row[1] else {}
        result.pop('sample_rows', None)
        return dict(status=row[0], **result)


def finish(queue, ident, result, prepared=None):
    with queue.open(True) as db:
        db.execute(
            "UPDATE previews SET input=?,result=?,status=? WHERE id=? AND status='running'",
            (prepared, json.dumps(result, allow_nan=False), 'failed' if 'error' in result else 'done', ident),
        )


def inspect(queue, ident):
    from .data import prepare, profile

    with queue.open() as db:
        row = db.execute(
            "SELECT config,input,owner FROM previews WHERE id=? AND status='running'", (ident,)
        ).fetchone()
    if not row:
        return
    try:
        config = json.loads(row[0])
        if 'serving' in config:
            import hashlib

            from . import serving

            with queue.open() as db:
                artifact = db.execute(
                    'SELECT artifact FROM retained_models WHERE project=? AND id=?',
                    (config['project'], config['version']),
                ).fetchone()
            if not artifact or hashlib.sha256(artifact[0]).hexdigest() != config['artifact']:
                raise ValueError('保留版本不存在或内容已变化。')
            cpu_start = time.process_time()
            if config['serving'] == 'schema':
                result = serving.schema(artifact[0])
            elif config['serving'] == 'onnx':
                result = serving.export(artifact[0])
            else:
                result = serving.batch(artifact[0], json.loads(row[1]))
            if config['serving'] == 'predict':
                result['cpu_seconds'] = time.process_time() - cpu_start
            finish(queue, ident, result)
            return
        if config.get('workbench_check'):
            from .workbench import inspect_table

            # Only the transformed version survives for review, until explicit save or expiry.
            result, prepared = inspect_table(config, row[1])
            finish(queue, ident, result, prepared)
            return
        if 'automl' in config:
            from .search import preview

            result = preview(config, row[1])
        elif 'evaluate' in config:
            import hashlib

            from .inference import OverlapWarning, run

            raw = queue.artifact(config['evaluate'], row[2])
            model_hash = hashlib.sha256(raw).hexdigest()
            try:
                rows = {}
                report = run(
                    raw,
                    row[1],
                    evaluate=True,
                    rows=rows,
                    threshold=config.get('threshold'),
                    algorithm=config['algorithm'],
                    confirm_overlap=config.get('confirmed_model') == model_hash,
                )
                report.update(job_id=config['evaluate'], dataset_id=config.get('dataset_id'))
                result = dict(evaluation=report, sample_rows=rows)
            except OverlapWarning as warning:
                result = dict(
                    warning=warning.summary,
                    job_id=config['evaluate'],
                    data_sha256=hashlib.sha256(row[1]).hexdigest(),
                    model_sha256=model_hash,
                )
        else:
            meta = prepare(config, row[1])[-1]
            result = {'profile': profile(meta)}
            alternatives = config.get('alternatives', [])
            if alternatives:
                from .catalog import CATALOG

                checked = []
                for candidate in alternatives:
                    name = CATALOG[candidate['algorithm']]['name']
                    try:
                        other = prepare(candidate, row[1])[-1]
                    except ValueError as exc:
                        raise ValueError(f'{name} · {exc}') from None
                    if any(meta[key] != other[key] for key in ('data_sha256', 'split_sha256', 'classes')):
                        raise ValueError(f'{name} 的原始数据、划分或类别顺序不一致')
                    checked.append(name)
                result['profile']['alternatives'] = checked
    except ValueError as exc:
        result = {'error': str(exc)[:160]}
    except Exception:
        result = {'error': '无法解析文件，请检查编码、格式及内容'}
    finish(queue, ident, result)


class PreviewRunner:
    """Tick alongside the main heartbeat. Never block queue monitoring on a decoder."""

    def __init__(self, queue):
        self.queue = queue
        self.child = None
        self.cleanup_at = 0

    def tick(self):
        if self.child is not None:
            if self.child.poll() is None:
                if time.monotonic() < self.deadline:
                    return
                self.child.kill()
                self.child.wait()
            finish(self.queue, self.ident, {'error': '检查进程中断或超时，请缩小文件后重试'})
            self.child = None
        now = time.time()
        with self.queue.open(True) as db:
            if now >= self.cleanup_at:
                db.execute('DELETE FROM previews WHERE created < ?', (now - RETENTION,))
                self.cleanup_at = now + 30
            row = db.execute(
                "SELECT id,config FROM previews WHERE status='queued' ORDER BY rowid LIMIT 1"
            ).fetchone()
            if not row:
                return
            self.ident = row[0]
            db.execute("UPDATE previews SET status='running' WHERE id=?", (self.ident,))
        self.deadline = time.monotonic() + TIMEOUT
        try:
            config = json.loads(row[1])
            self.child = subprocess.Popen(
                [environments.executable(config), '-m', 'dataforge.training.checks', self.ident],
                env=dict(
                    environments.isolated() if 'environment' in config else os.environ,
                    CUDA_VISIBLE_DEVICES='',
                    OPENBLAS_NUM_THREADS='1',
                    OMP_NUM_THREADS='1',
                    MKL_NUM_THREADS='1',
                ),
                stderr=subprocess.DEVNULL,
            )
        except (OSError, ValueError, KeyError, TypeError):
            finish(self.queue, self.ident, {'error': '无法启动数据检查，请稍后再试'})


if __name__ == '__main__':
    from .queue import configured

    inspect(configured(), sys.argv[1])
