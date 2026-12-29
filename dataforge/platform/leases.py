"""Project-scoped short leases for bounded, side-effect-free CPU computations."""

import argparse
import json
import re
import secrets
import time
from contextlib import contextmanager
from pathlib import Path

from dataforge import storage
from dataforge.assets import controls, files
from dataforge.training import cpu_node, recipes
from dataforge.web.auth import Denied

from . import audit, nodes, projects
from .access import ProjectContext

_SCHEMA = (
    nodes._SCHEMA,
    'CREATE TABLE IF NOT EXISTS cpu_limits(project TEXT PRIMARY KEY, slots INTEGER)',
    'CREATE TABLE IF NOT EXISTS cpu_hosts(id TEXT PRIMARY KEY, stamp INTEGER DEFAULT 0, draining INTEGER DEFAULT 0)',
    """CREATE TABLE IF NOT EXISTS cpu_jobs(
    id TEXT PRIMARY KEY,project TEXT,owner TEXT,created TEXT,source TEXT,field TEXT,
    status TEXT,attempt INTEGER DEFAULT 0,node TEXT,result TEXT)""",
    """CREATE TABLE IF NOT EXISTS cpu_attempts(
    job TEXT,attempt INTEGER,node TEXT,instance TEXT,lease TEXT UNIQUE,created TEXT,
    expires REAL,status TEXT,cpu REAL,PRIMARY KEY(job,attempt))""",
    "CREATE UNIQUE INDEX IF NOT EXISTS cpu_reservation ON cpu_attempts(node) WHERE status='running'",
)


@contextmanager
def _write(ctx, pid):
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        scope = nodes._scope(ctx, pid, db)
        if not {'data', 'export'} <= set(scope['permissions']):
            projects._deny()
        for sql in _SCHEMA:
            db.execute(sql)
        yield db


def _values(db, pid, source, field):
    policies, expiry = controls.allow(db, pid, source, 'egress', [field])
    for action in ('derive', 'download'):
        controls.allow(db, pid, source, action, [field])
    if expiry or policies.get(field, {}).get('mask') or not files._installed(db):
        projects._deny()
    row = db.execute(
        'SELECT normalized,content_hash FROM project_files WHERE project=? AND version=?', (pid, source)
    ).fetchone()
    if not row or files._digest(row[0]) != row[1]:
        projects._deny()
    columns, rows = recipes.read_csv(row[0])
    try:
        i = columns.index(field)
        values = [float(r[i]) for r in rows]
        if 2 <= len(values) <= 10000 and all(map(cpu_node.numeric, values)):
            return values
    except ValueError:
        pass
    raise ValueError('请指定含 2–10000 个数值的列，绝对值不超过一万亿。')


def submit(ctx, pid, source, field):
    key = secrets.token_hex(16)
    with _write(ctx, pid) as db:
        _values(db, pid, source, field)
        if (
            db.execute(
                "SELECT count(*) FROM cpu_jobs WHERE project=? AND status IN ('queued','running')", (pid,)
            ).fetchone()[0]
            >= 32
        ):
            raise ValueError('项目 CPU 队列已满。')
        db.execute(
            """INSERT INTO cpu_jobs(id,project,owner,created,source,field,status)
                     VALUES(?,?,?,?,?,?,'queued')""",
            (key, pid, ctx.username, storage.now(), source, field),
        )
        audit.record(ctx, 'deployment.change', project=pid, target=key, version='queue', db=db)
    return key


def _end(db, job, state, cpu=None, result=None):
    db.execute(
        "UPDATE cpu_attempts SET status=?,cpu=? WHERE job=? AND status='running'", (state, cpu, job['id'])
    )
    target = ('queued' if job['attempt'] < 3 else 'failed') if state == 'expired' else state
    db.execute(
        "UPDATE cpu_jobs SET status=?,result=? WHERE id=?",
        (target, json.dumps(result) if result else None, job['id']),
    )


def manage(ctx, pid, action, value):
    with _write(ctx, pid) as db:
        if action == 'quota' and type(value) is int and 1 <= value <= 16:
            db.execute('INSERT OR REPLACE INTO cpu_limits VALUES(?,?)', (pid, value))
        elif action == 'cancel':
            job = db.execute('SELECT * FROM cpu_jobs WHERE project=? AND id=?', (pid, value)).fetchone()
            if not job:
                projects._deny()
            if job['status'] in ('queued', 'running'):
                _end(db, job, 'cancelled')
        elif action in ('drain', 'resume'):
            if not db.execute(
                'SELECT 1 FROM compute_nodes WHERE id=? AND project=?', (value, pid)
            ).fetchone():
                projects._deny()
            db.execute(
                """INSERT INTO cpu_hosts(id,draining) VALUES(?,?)
                ON CONFLICT(id) DO UPDATE SET draining=excluded.draining""",
                (value, action == 'drain'),
            )
        else:
            raise ValueError('请核对操作和项目并发上限（1–16）。')
        audit.record(ctx, 'deployment.change', project=pid, target=str(value), version=action, db=db)


def status(ctx, pid, key):
    with storage.connect() as db:
        db.execute('BEGIN')
        nodes._scope(ctx, pid, db)
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='cpu_jobs'").fetchone():
            projects._deny()
        row = db.execute('SELECT * FROM cpu_jobs WHERE project=? AND id=?', (pid, key)).fetchone()
        if not row:
            projects._deny()
        if row['result']:
            _values(db, pid, row['source'], row['field'])
        return dict(dict(row), result=json.loads(row['result']) if row['result'] else None)


def _reports(db, pid, root, now):
    for row in db.execute(
        """SELECT n.*,h.stamp AS last,h.draining FROM compute_nodes n
                           LEFT JOIN cpu_hosts h ON h.id=n.id
                           WHERE n.project=? AND n.expires>? AND n.secret IS NOT NULL""",
        (pid, now),
    ):
        key = row['id']
        folder = root / key
        if not folder.is_dir() or folder.resolve() != root.resolve() / key:
            continue
        report = cpu_node.receive(folder, 'heartbeat.json', storage.protect(row['secret'], decrypt=True))
        stamp = report.get('stamp')
        instance = report.get('instance')
        if (
            report.get('id') != key
            or report.get('capability') != cpu_node.CAPABILITY
            or not isinstance(instance, str)
            or not re.fullmatch('[a-f0-9]{32}', instance)
            or type(stamp) is not int
            or not (now - 15) * 1e6 < stamp <= (now + 2) * 1e6
            or stamp < (row['last'] or 0)
            or type(report.get('memory')) is not int
            or not 64 <= report['memory'] <= 2**30
        ):
            continue
        db.execute(
            """INSERT INTO cpu_hosts(id,stamp) VALUES(?,?)
                   ON CONFLICT(id) DO UPDATE SET stamp=excluded.stamp""",
            (key, stamp),
        )
        yield key, dict(report, draining=bool(row['draining']), until=min(stamp / 1e6 + 15, row['expires']))


def _running(db, pid):
    return db.execute(
        """SELECT j.*,a.lease,a.expires,a.instance FROM cpu_jobs j
            JOIN cpu_attempts a ON j.id=a.job AND j.attempt=a.attempt
            WHERE j.project=? AND j.status='running'""",
        (pid,),
    ).fetchall()


def _settle(db, job, host, now):
    if not host or host['instance'] != job['instance'] or job['expires'] <= now:
        _end(db, job, 'expired')
        return
    answer = host.get('answer')
    if not isinstance(answer, dict) or answer.get('lease') != job['lease']:
        return
    result, cpu = answer.get('result'), answer.get('cpu')
    if (
        not isinstance(result, dict)
        or set(result) != {'mean', 'low', 'high'}
        or not all(map(cpu_node.numeric, result.values()))
        or result['low'] > result['high']
        or not cpu_node.numeric(cpu)
        or not 0 <= cpu <= 15
    ):
        _end(db, job, 'failed')
        return
    try:
        _values(db, job['project'], job['source'], job['field'])
    except (Denied, ValueError):
        _end(db, job, 'failed')
        return
    _end(db, job, 'done', cpu, result)


def tick(ctx, pid, root):
    if not root.is_dir():
        raise ValueError('请检查独立的节点交换目录。')
    with _write(ctx, pid) as db:
        now = time.time()
        hosts = dict(_reports(db, pid, root, now))
        for job in _running(db, pid):
            _settle(db, job, hosts.get(job['node']), now)
        busy = {j['node'] for j in _running(db, pid)}
        limit = db.execute('SELECT slots FROM cpu_limits WHERE project=?', (pid,)).fetchone()
        free = (limit[0] if limit else 1) - len(busy)
        idle = sorted(
            (r['memory'], k)
            for k, r in hosts.items()
            if k not in busy and not r['draining'] and not r.get('answer') and r['until'] > now + 2
        )
        pending = db.execute(
            "SELECT * FROM cpu_jobs WHERE project=? AND status='queued' ORDER BY rowid", (pid,)
        ).fetchall()
        for job in pending:
            if free <= 0 or not idle:
                break
            _, key = idle.pop()
            host = hosts[key]
            db.execute(
                "UPDATE cpu_jobs SET status='running',node=?,attempt=attempt+1 WHERE id=?", (key, job['id'])
            )
            db.execute(
                "INSERT INTO cpu_attempts VALUES(?,?,?,?,?,?,?,'running',NULL)",
                (
                    job['id'],
                    job['attempt'] + 1,
                    key,
                    host['instance'],
                    secrets.token_hex(16),
                    storage.now(),
                    host['until'],
                ),
            )
            free -= 1
    # Commit fencing tokens before delivery. A crash can only re-offer the same attempt.
    with _write(ctx, pid) as db:
        active = {j['node']: j for j in _running(db, pid)}
        for key, secret in db.execute('SELECT id,secret FROM compute_nodes WHERE project=?', (pid,)):
            folder = root / key
            if not folder.is_dir() or folder.resolve() != root.resolve() / key:
                continue
            job = active.get(key)
            if job and secret and job['expires'] > time.time():
                try:
                    values = _values(db, pid, job['source'], job['field'])
                except (ValueError, Denied):
                    _end(db, job, 'failed')
                else:
                    token = storage.protect(secret, decrypt=True)
                    previous = cpu_node.receive(folder, 'offer.json', token)
                    if previous.get('lease') == job['lease']:
                        continue
                    cpu_node.send(
                        folder,
                        'offer.json',
                        token,
                        dict(
                            lease=job['lease'],
                            expires=job['expires'],
                            instance=job['instance'],
                            capability=cpu_node.CAPABILITY,
                            values=values,
                        ),
                    )
                    audit.record(ctx, 'data.export', project=pid, target=key, version=job['source'], db=db)
                    continue
            (folder / 'offer.json').unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description='调度项目单列均值估计')
    parser.add_argument('--project', required=True)
    sub = parser.add_subparsers(dest='action', required=True)
    plan = sub.add_parser('submit')
    plan.add_argument('--version', required=True)
    plan.add_argument('--column', required=True)
    plan.add_argument('--confirm-export', action='store_true', required=True)
    for name in ('status', 'drain', 'resume', 'cancel', 'quota'):
        sub.add_parser(name).add_argument('value', type=int if name == 'quota' else str)
    sub.add_parser('serve').add_argument('--root', type=Path, required=True)
    args = parser.parse_args()
    with storage.connect() as db:
        admin = db.execute('SELECT username FROM local_admin WHERE id=1').fetchone()
    if not admin:
        raise SystemExit('请先初始化工作区。')
    ctx = ProjectContext(admin[0], True, False)
    if args.action == 'submit':
        print(submit(ctx, args.project, args.version, args.column))
    elif args.action == 'status':
        print(json.dumps(status(ctx, args.project, args.value), ensure_ascii=False))
    elif args.action == 'serve':
        while True:
            tick(ctx, args.project, args.root)
            time.sleep(1)
    else:
        manage(ctx, args.project, args.action, args.value)


if __name__ == '__main__':
    main()
