"""Read-only association of independently enrolled reporters, queue leases and management targets."""

import argparse
import hmac
import json
import math
import os
import re
import secrets
import time
from pathlib import Path

from dataforge import env as runtime_env
from dataforge import storage
from dataforge.training import node_report

from . import audit, projects
from .access import ProjectContext

_SCHEMA = """CREATE TABLE IF NOT EXISTS compute_nodes(
 id TEXT PRIMARY KEY,project TEXT NOT NULL,name TEXT NOT NULL,expires INTEGER NOT NULL,
 target TEXT,fingerprint TEXT,secret TEXT,stamp INTEGER NOT NULL DEFAULT 0,digest TEXT)"""


def _scope(ctx, pid, db):
    if not ctx or not ctx.full_access:
        projects._deny()
    return projects.require(ctx, pid, 'train', db=db)


def issue(ctx, pid, name, out, *, ttl=900, target=None, fingerprint=None):
    if not (
        isinstance(name, str)
        and name.strip()
        and name.isprintable()
        and len(name) <= 64
        and type(ttl) is int
        and 60 <= ttl <= 3600
        and (
            target is None
            and fingerprint is None
            or isinstance(target, str)
            and re.fullmatch('[a-z][a-z0-9_-]{0,31}', target)
            and isinstance(fingerprint, str)
            and re.fullmatch('SHA256:[A-Za-z0-9+/]{43}', fingerprint)
        )
    ):
        raise ValueError('请核对节点名称、时限和管理目标指纹。')
    key = secrets.token_hex(16)
    expires = int(time.time()) + ttl
    secret = secrets.token_hex(32)
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        _scope(ctx, pid, db)
        db.execute(_SCHEMA)
        db.execute('DELETE FROM compute_nodes WHERE expires<?', (time.time() - 86400,))
        if db.execute('SELECT count(*) FROM compute_nodes WHERE project=?', (pid,)).fetchone()[0] >= 128:
            raise ValueError('当前项目的节点登记已满。')
        db.execute(
            'INSERT INTO compute_nodes(id,project,name,expires,target,fingerprint,secret) VALUES(?,?,?,?,?,?,?)',
            (key, pid, name.strip(), expires, target, fingerprint, storage.protect(secret)),
        )
        audit.record(None, 'deployment.change', project=pid, target=key, version='enroll', db=db)
        fd = os.open(out, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, 'w', encoding='utf8') as stream:
            json.dump(dict(id=key, expires=expires, secret=secret), stream)
    return key


def revoke(ctx, pid, key):
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        _scope(ctx, pid, db)
        db.execute(_SCHEMA)
        if not db.execute(
            'UPDATE compute_nodes SET secret=NULL WHERE id=? AND project=?', (key, pid)
        ).rowcount:
            projects._deny()
        audit.record(None, 'deployment.change', project=pid, target=key, version='revoke', db=db)


def _queue(queue, scope, ctx):
    if not queue:
        return None, []
    with queue.open() as db:
        db.execute('BEGIN')
        if not queue.online(db):
            return None, []
        token = db.execute('SELECT token FROM worker WHERE id=1').fetchone()[0]
        if scope['personal']:
            rows = db.execute("SELECT id FROM jobs WHERE owner=? AND status='running'", (ctx.training_scope,))
        else:
            rows = db.execute(
                "SELECT id FROM project_jobs WHERE project=? AND status='running'", (scope['id'],)
            )
        return token, [row[0] for row in rows]


def _valid(report):
    if not isinstance(report, dict) or set(report) != {
        'id',
        'runtime',
        'instance',
        'resources',
        'stamp',
        'worker',
    }:
        return False
    if any(
        not isinstance(report[k], str) or not re.fullmatch('[A-Za-z0-9._:-]{1,128}', report[k])
        for k in ('id', 'runtime', 'instance', 'worker')
    ):
        return False
    resources = report['resources']
    if not isinstance(resources, dict) or set(resources) != set(node_report.FIELDS):
        return False
    for key, value in resources.items():
        if value is None:
            continue
        if key in ('gpu', 'gpu_uuid', 'torch'):
            if not isinstance(value, str) or len(value) > 128 or not value.isprintable():
                return False
        elif type(value) not in (int, float) or not 0 <= value <= 1e18 or not math.isfinite(value):
            return False
    return type(report['stamp']) is int


def _verify(db, row, folder, lease, now):
    if not row['secret']:
        return dict(status='revoked')
    if now >= row['expires']:
        return dict(status='expired')
    if not folder:
        return dict(status='offline')
    path = Path(folder) / (row['id'] + '.json')
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 16384:
            return dict(status='offline')
        with path.open('rb') as stream:
            data = json.loads(stream.read(16385))
        report = data['report']
        secret = storage.protect(row['secret'], decrypt=True)
        if (
            not _valid(report)
            or report['id'] != row['id']
            or not hmac.compare_digest(node_report.signature(secret, report), data['signature'])
        ):
            raise ValueError()
        stamp = report['stamp']
        digest = storage.digest(report)
        if (
            stamp < row['stamp']
            or (stamp == row['stamp'] and digest != row['digest'])
            or stamp / 1e9 > now + 2
        ):
            raise ValueError()
        if now - stamp / 1e9 > 15:
            return dict(status='offline')
        if stamp > row['stamp']:
            db.execute('UPDATE compute_nodes SET stamp=?,digest=? WHERE id=?', (stamp, digest, row['id']))
        verified = bool(
            lease and hmac.compare_digest(report['worker'], node_report.signature(secret, ['worker', lease]))
        )
        return dict(
            status='online',
            instance=report['instance'],
            runtime=report['runtime'],
            resources=report['resources'],
            seen=stamp / 1e9,
            worker=verified,
        )
    except (OSError, ValueError, KeyError, TypeError, RecursionError, OverflowError):
        return dict(status='unverified')


def listing(ctx, queue, pid, targets):
    folder = runtime_env.get('DATAFORGE_NODE_REPORT_DIR')
    items = []
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        scope = _scope(ctx, pid, db)
        lease, jobs = _queue(queue, scope, ctx)
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='compute_nodes'").fetchone():
            return dict(nodes=[], revision=scope['revision'])
        now = time.time()
        for row in db.execute('SELECT * FROM compute_nodes WHERE project=? ORDER BY rowid DESC', (pid,)):
            item = dict(
                id=row['id'],
                name=row['name'],
                expires=row['expires'],
                jobs=[],
                worker=False,
                target=row['target'],
                management='unbound' if not row['target'] else 'unverified',
            )
            item.update(_verify(db, row, folder, lease, now))
            if item['status'] == 'online' and row['target']:
                matches = [
                    t
                    for t in targets
                    if t.get('id') == row['target'] and t.get('fingerprint') == row['fingerprint']
                ]
                if len(matches) == 1:
                    item['management'] = 'sftp' if matches[0]['sftp_only'] else 'verified'
            items.append(item)
    owners = [item for item in items if item['worker']]
    if len(owners) == 1:
        owners[0]['jobs'] = jobs
    elif owners:
        for owner in owners:
            owner.update(worker=False, status='conflict')
    if projects.require(ctx, pid, 'train') != scope:
        projects._deny()
    return dict(nodes=items, revision=scope['revision'])


def main():
    parser = argparse.ArgumentParser(description='登记或撤销本地计算节点的短期身份')
    parser.add_argument('--project', required=True)
    commands = parser.add_subparsers(dest='action', required=True)
    register = commands.add_parser('issue')
    register.add_argument('--name', required=True)
    register.add_argument('--out', required=True, type=Path)
    register.add_argument('--ttl', type=int, default=900)
    register.add_argument('--target')
    register.add_argument('--fingerprint')
    commands.add_parser('revoke').add_argument('--id', required=True)
    args = parser.parse_args()
    with storage.connect() as db:
        admin = db.execute('SELECT username FROM local_admin WHERE id=1').fetchone()
    if not admin:
        raise SystemExit('请先配置管理员并完成迁移。')
    ctx = ProjectContext(admin[0], True, False)
    if args.action == 'issue':
        print(
            issue(
                ctx,
                args.project,
                args.name,
                args.out,
                ttl=args.ttl,
                target=args.target,
                fingerprint=args.fingerprint,
            )
        )
    else:
        revoke(ctx, args.project, args.id)


if __name__ == '__main__':
    main()
