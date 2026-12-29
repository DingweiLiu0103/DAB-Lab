"""Deployment-host CLI for one approved local Docker trainer. Never imported by the web app."""

import argparse
import json
import re
import sqlite3
import subprocess
import time
from contextlib import closing
from pathlib import Path

from . import review

FORMAT = '\n'.join(
    '{{json ' + field + '}}'
    for field in (
        '.Id',
        '.Image',
        '(index .Config.Labels "com.docker.compose.project")',
        '(index .Config.Labels "com.docker.compose.service")',
        '.State.Status',
        '.State.StartedAt',
        '.RestartCount',
        '.Mounts',
    )
)
MARKER = """
import hashlib, pathlib, tempfile
token=(pathlib.Path(tempfile.gettempdir())/'dab-trainer.lease').read_bytes()
print(hashlib.sha256(token).hexdigest())
"""
SHELL = (
    MARKER.replace('print(hashlib.sha256(token).hexdigest())', '')
    + """
import os, sqlite3, sys, time
db=sqlite3.connect('file:/var/lib/dab-training/jobs.sqlite?mode=ro',uri=True)
table='project_jobs' if sys.argv[1].startswith('team-') else 'jobs'
try:
    if not db.execute(f"SELECT 1 FROM {table},worker WHERE {table}.id=? AND status='running' AND token=? AND seen>?",
        (sys.argv[1],token.decode('ascii'),time.time()-20)).fetchone():
        sys.exit('Task lease expired')
finally:
    db.close()
os.execv('/bin/sh',['sh'])
"""
)


class Trainer:
    def __init__(self, path, runner=None):
        self.path = path.resolve(strict=True)
        self.config = json.loads(self.path.read_text(encoding='utf8'))
        self.docker = runner or self.command
        self.cid = self.config['container']
        if not re.fullmatch('[a-f0-9]{64}', self.cid) or not re.fullmatch(
            'sha256:[a-f0-9]{64}', self.config['image']
        ):
            raise ValueError('请登记完整容器和镜像 ID')

    def command(self, *args, interactive=False):
        cmd = ['docker', '--context', self.config['context'], *args]
        if interactive:
            subprocess.run(cmd, check=True)
            return 'closed'
        try:
            return subprocess.check_output(
                cmd, timeout=45, stderr=subprocess.STDOUT, encoding='utf8', errors='replace'
            ).strip()
        except (OSError, subprocess.SubprocessError):
            raise ValueError('容器命令未完成，请检查实例现状，勿自动重试') from None

    def inspect(self):
        cfg = self.config
        if self.docker('info', '--format', '{{.ID}}') != cfg['engine']:
            raise ValueError('Docker 引擎身份不同')
        raw = self.docker('inspect', '--type', 'container', '--format', FORMAT, self.cid)
        cid, image, project, service, status, started, restarts, mounts = map(json.loads, raw.splitlines())
        if (cid, image, project, service) != (self.cid, cfg['image'], cfg['project'], 'trainer'):
            raise ValueError('容器、镜像或项目已改变')
        volumes = [v for v in mounts if v['Destination'] == '/var/lib/dab-training']
        if len(volumes) != 1 or volumes[0]['Type'] != 'volume' or volumes[0]['Name'] != cfg['volume']:
            raise ValueError('训练卷与登记不一致')
        root = Path(volumes[0]['Source'])
        if not root.is_absolute():
            raise ValueError('只允许在引擎所在主机读取训练队列')
        queue = (root / 'jobs.sqlite').as_uri() + '?mode=ro'
        with closing(sqlite3.connect(queue, uri=True)) as db:
            db.execute('BEGIN')
            tasks = [
                dict(kind=table, id=job, status=phase)
                for table in ('jobs', 'project_jobs', 'previews')
                for job, phase in db.execute(
                    f"SELECT id,status FROM {table} WHERE status IN ('queued','running') ORDER BY id"
                )
            ]
            worker = db.execute('SELECT token,seen FROM worker').fetchone()
        lease = None
        if worker and worker[1] > time.time() - 20:
            lease = review.fingerprint(worker[0])
        return dict(
            engine=cfg['engine'],
            context=cfg['context'],
            container=cid,
            project=project,
            image=image,
            volume=cfg['volume'],
            status=status,
            started=started,
            restarts=restarts,
            tasks=tasks,
            lease=lease,
        )

    def status(self):
        state = self.inspect()
        if state['status'] == 'running':
            stats = json.loads(self.docker('stats', '--no-stream', '--format', '{{json .}}', self.cid))
            state['resources'] = {k: stats.get(k) for k in ('CPUPerc', 'MemUsage', 'PIDs', 'BlockIO')}
        lines = self.docker('logs', '--timestamps', '--tail', '60', self.cid)
        # Never return tracebacks, arguments or application output.
        state['logs'] = []
        for line in lines.splitlines():
            ts, _, body = line.partition(' ')
            if re.fullmatch('[0-9T:.Z+-]{20,40}', ts):
                category = body.split(':', 1)[0]
                state['logs'].append(
                    dict(
                        time=ts,
                        event=category
                        if category
                        in (
                            'TypeError',
                            'MemoryError',
                            'OSError',
                            'ValueError',
                            'RuntimeError',
                            'ImportError',
                            'ModuleNotFoundError',
                        )
                        else 'output',
                    )
                )
        state.pop('lease')
        return state

    def plan(self, action, job):
        state = self.inspect()
        if action not in ('start', 'stop', 'restart', 'remove', 'shell'):
            raise ValueError('未开放的容器操作')
        if action in ('start', 'remove'):
            if state['status'] not in ('exited', 'created') or state['lease']:
                raise ValueError('请先确认容器已停止且队列租约已过期')
            if action == 'remove' and state['tasks']:
                raise ValueError('请先清空待处理任务')
        elif state['status'] != 'running':
            raise ValueError('容器未运行')
        if action == 'shell':
            if not any(
                t['id'] == job and t['kind'] != 'previews' and t['status'] == 'running'
                for t in state['tasks']
            ):
                raise ValueError('任务不在运行')
            if self.docker('exec', self.cid, 'python', '-I', '-c', MARKER) != state['lease']:
                raise ValueError('任务租约与容器不匹配')
        return dict(state, action=action, job=job)

    def preview(self, action, job=None):
        return review.issue(self.path, self.plan(action, job))

    def execute(self, action, job, confirm):
        with review.reviewed(self.path, self.plan(action, job), confirm):
            if action == 'shell':
                return self.docker(
                    'exec', '-it', self.cid, 'python', '-I', '-c', SHELL, job, interactive=True
                )
            return self.docker('rm' if action == 'remove' else action, self.cid)


def main():
    parser = argparse.ArgumentParser(description='登记的训练容器')
    parser.add_argument('registry', type=Path)
    parser.add_argument('action', choices=['status', 'start', 'stop', 'restart', 'remove', 'shell'])
    parser.add_argument('--job')
    parser.add_argument('--confirm')
    args = parser.parse_args()
    trainer = Trainer(args.registry)
    if args.action == 'status':
        result = trainer.status()
    elif args.confirm:
        result = trainer.execute(args.action, args.job, args.confirm)
    else:
        result = trainer.preview(args.action, args.job)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
