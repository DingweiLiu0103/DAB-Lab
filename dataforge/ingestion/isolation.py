"""One bounded, cancellable request per project. Only trusted server code selects operations."""

import base64
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from dataforge import storage
from dataforge.platform import projects
from dataforge.web.auth import Denied

MAX_BYTES = 32 * 1024**2
TIMEOUT = 30
SLOTS = 2
_OPERATIONS = {
    'upload': {'sqlite-upload'},
    'transform': {'project'},
    'forecast': {'forecast'},
    'knowledge': {'knowledge-build', 'knowledge-search', 'knowledge-evaluate'},
    'selection': {
        'read_csv',
        'extract',
        'combine',
        'sync-merge',
        'http-page',
        'object-list',
        'object-get',
        'object-parquet',
    },
    'probe': {'metadata', 'csv_columns', 'http-page', 'object-list'},
    'graph': {'graph-v1', 'graph-v2'},
}
_LOCK = threading.Lock()
_ACTIVE = {}


def _exchange(job, process, data):
    # Windows communicate() can block writing stdin before it starts its timeout.
    def expire():
        if process.poll() is None:
            job.expired = True
            process.kill()

    timer = threading.Timer(max(0, job.deadline - time.monotonic()), expire)
    timer.daemon = True
    timer.start()
    try:
        return process.communicate(data)[0]
    finally:
        timer.cancel()
        timer.join()


class _Job:
    def __init__(self, ctx, pid, role):
        self.id = uuid4().hex
        self.ctx = ctx
        self.project = pid
        self.role = role
        self.created = storage.now()
        self.deadline = time.monotonic() + TIMEOUT
        self.child = None
        self.cancelled = False
        self.expired = False

    def check(self):
        if self.cancelled:
            raise ValueError('已取消本次计算。')
        if self.expired or time.monotonic() >= self.deadline:
            raise ValueError('计算超时，请缩小范围。')

    def run(self, name, *args):
        self.check()
        if name not in _OPERATIONS[self.role]:
            raise ValueError('计算类型不可用。')
        data = json.dumps([MAX_BYTES, args], ensure_ascii=False, allow_nan=False).encode()
        if len(data) > MAX_BYTES:
            raise ValueError('计算输入超限，请减少行或列。')
        script = Path(__file__).with_name('worker.py').resolve()
        env = {k: os.environ[k] for k in ('SystemRoot', 'WINDIR') if k in os.environ}
        with tempfile.TemporaryDirectory(prefix='dab-compute-') as work:
            env.update(TMP=work, TEMP=work, TMPDIR=work)
            if name == 'object-parquet':
                path = Path(work) / 'part.parquet'
                path.write_bytes(base64.b64decode(args[0], validate=True))
                data = json.dumps([MAX_BYTES, [str(path)]]).encode()
            with subprocess.Popen(
                [sys.executable, '-I', '-B', '-X', 'utf8', str(script), name],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=env,
                cwd=work,
                close_fds=True,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            ) as child:
                try:
                    with _LOCK:
                        self.child = child
                        self.check()
                    output = _exchange(self, child, data)
                finally:
                    with _LOCK:
                        self.child = None
                        if child.poll() is None:
                            child.kill()
                    child.wait()
                    self.check()
        if child.returncode or not output or len(output) > MAX_BYTES:
            raise ValueError('计算中断或资源超限，请核对输入并缩小范围。')
        ok, result = json.loads(output)
        if not ok:
            raise ValueError(result)
        return result


@contextmanager
def claim(ctx, pid, role):
    job = _Job(ctx, pid, role)
    with _LOCK:
        if pid in _ACTIVE or len(_ACTIVE) >= SLOTS:
            raise ValueError('项目或计算服务忙，请稍后再试。')
        _ACTIVE[pid] = job
    try:
        yield job
    finally:
        with _LOCK:
            del _ACTIVE[pid]
            if job.cancelled:
                job.check()


def active(ctx, pid):
    with _LOCK:
        job = _ACTIVE.get(pid)
        if not job or job.ctx != ctx or job.cancelled:
            return []
        return [dict(kind='compute', id=job.id, operation=job.role, created=job.created, status='running')]


def cancel(ctx, body):
    pid = body.get('project_id')
    if not isinstance(pid, str) or set(body) != {'project_id', 'id'}:
        raise ValueError('请选择正在运行的计算。')
    projects.require(ctx, pid)
    with _LOCK:
        job = _ACTIVE.get(pid)
        if not job or job.ctx != ctx or job.id != body['id'] or job.cancelled:
            raise Denied(403, '本次计算已结束或不可用。')
        job.cancelled = True
        if job.child and job.child.poll() is None:
            job.child.kill()
    return dict(cancelled=True)
