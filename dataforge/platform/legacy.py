"""Read-only ownership preflight for stationary, checkpointed backups."""

import re
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path

from .legacy_etl import inspect_etl
from .legacy_schema import require_tables

KINDS = {'models', 'datasets', 'experiments', 'scenarios', 'submissions', 'benchmarks', 'imported-benchmarks'}
OWNED = ('datasets', 'jobs', 'assessments', 'thresholds', 'submissions')

# Only identity and ownership metadata is needed. Do not load credentials or asset contents.
WORKSPACE = {
    'local_admin': {'id', 'username'},
    'training_members': {'username', 'active'},
    'objects': {'kind', 'id'},
    'trials': {'experiment', 'dataset', 'task', 'model', 'iteration'},
    'call_budgets': {'batch', 'calls', 'cap'},
}
TRAINING = {
    'datasets': {'id', 'owner', 'kind', 'sha256'},
    'jobs': {'id', 'owner'},
    'assessments': {'id', 'owner'},
    'thresholds': {'job', 'owner'},
    'submissions': {'submission_id', 'job_id', 'owner'},
    'dataset_plans': {'dataset_id'},
}


@contextmanager
def snapshot(path: Path):
    file = path.resolve(strict=True)
    if not file.is_file() or any(
        Path(str(file) + suffix).exists() for suffix in ('-wal', '-shm', '-journal')
    ):
        raise ValueError('snapshot_required')
    with closing(sqlite3.connect(file.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        yield db


def _valid_name(name):
    # Match the legacy account format without importing the web service.
    return isinstance(name, str) and re.fullmatch(r'[\w.@-]{2,32}', name) is not None


def _workspace(db, blocked):
    require_tables(db, WORKSPACE)
    admin = db.execute('SELECT username FROM local_admin WHERE id=1').fetchone()
    members = dict(db.execute('SELECT username,active FROM training_members'))
    if not admin or not _valid_name(admin[0]) or admin[0] in members:
        blocked.add('admin_unresolved')
    scopes = {}
    for name, active in members.items():
        if not _valid_name(name) or active not in (0, 1):
            blocked.add('invalid_member')
        elif not admin or name != admin[0]:
            scopes[name] = 'member' if active else 'inactive'
    if 'admin_unresolved' not in blocked:
        scopes[''] = 'admin'

    kinds = Counter()
    for (kind,) in db.execute('SELECT kind FROM objects'):
        kinds[kind if kind in KINDS else 'unknown'] += 1
    if kinds['unknown']:
        blocked.add('unknown_kind')
    state = {t: db.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in ('trials', 'call_budgets')}
    state.update(objects=dict(kinds), members=len(members), inactive=sum(v == 0 for v in members.values()))
    return state, scopes


def _training(jobs, scopes, blocked):
    require_tables(jobs, TRAINING)

    def counts(query):
        result = Counter(scopes.get(owner, 'unknown') for (owner,) in jobs.execute(query))
        blocked.update(result.keys() & {'inactive', 'unknown'})
        return dict(result)

    rows = {t: counts(f'SELECT owner FROM {t}') for t in OWNED}
    rows['dataset_plans'] = counts(
        'SELECT d.owner FROM dataset_plans p LEFT JOIN datasets d ON d.id=p.dataset_id'
    )
    return rows


def preflight(workspace: Path, training: Path | None) -> dict:
    if training is not None and workspace.samefile(training):
        raise ValueError('different_files_required')
    training_db = snapshot(training) if training is not None else nullcontext()
    with snapshot(workspace) as db, training_db as jobs:
        return inventory(db, jobs)


def inventory(db, jobs):
    """Run the same checks on immutable backups or inside the migration's write locks."""
    blocked = set()
    state, scopes = _workspace(db, blocked)
    rows = _training(jobs, scopes, blocked) if jobs is not None else None
    state['etl'] = inspect_etl(db, jobs, blocked)
    return dict(workspace=state, training=rows, blocked=sorted(blocked))


def backup_parser(prog, description, epilog):
    import argparse

    class Parser(argparse.ArgumentParser):
        def error(self, message):
            # argparse's default error can include private paths or other supplied values.
            self.exit(2, 'invalid_arguments\n')

    class BackupPath(argparse.Action):
        def __call__(self, parser, namespace, values, option_string=None):
            if getattr(namespace, self.dest) is not None:
                parser.error('duplicate_path')
            setattr(namespace, self.dest, Path(values))

    parser = Parser(
        prog=prog,
        allow_abbrev=False,
        description=description,
        epilog=epilog,
    )
    parser.add_argument(
        '--workspace-db', required=True, action=BackupPath, metavar='FILE', help='工作区数据库备份'
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--training-db', action=BackupPath, metavar='FILE', help='训练数据库备份')
    mode.add_argument('--without-training', action='store_true', help='仅在备份清单确认未启用训练时使用')
    return parser


def main(argv: list[str] | None = None) -> int:
    import json

    args = backup_parser(
        'python -m dataforge.platform.legacy',
        '只读核对旧工作区资源归属。请使用同批次、已停写、已完成 WAL 检查点且无日志旁文件的备份。',
        '退出码 0 表示未发现归属阻断，1 表示需人工核对，2 表示参数或备份无效。预检不授予迁移或共享权限。',
    ).parse_args(argv)
    try:
        result = preflight(args.workspace_db, args.training_db)
    except (OSError, ValueError, sqlite3.Error, RuntimeError):
        print('{"blocked":["invalid_snapshot"]}')
        return 2
    print(json.dumps(result, sort_keys=True))
    return int(bool(result['blocked']))


if __name__ == '__main__':
    raise SystemExit(main())
