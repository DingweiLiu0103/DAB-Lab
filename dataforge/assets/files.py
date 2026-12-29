"""Bounded, in-memory review. Publish both blobs, the receipt and audit in one SQLite transaction."""

import hashlib
import json
import re
import unicodedata
from uuid import uuid4

from dataforge import storage
from dataforge.datasets import invoice_labels
from dataforge.platform import audit, projects
from dataforge.training import recipes
from dataforge.web.auth import Denied

from . import catalog, controls, quality

COUNT_LIMIT = 20
BYTE_LIMIT = 128 * 1024**2
MAX_UPLOAD = 4 * 1024**2
READER = 'project-sheet-v1'
SCHEMA = """CREATE TABLE IF NOT EXISTS project_files(
    project TEXT NOT NULL, subject TEXT NOT NULL, native TEXT NOT NULL,
    version TEXT PRIMARY KEY, revision INTEGER NOT NULL, name TEXT NOT NULL, name_key TEXT NOT NULL,
    created TEXT NOT NULL, format TEXT NOT NULL, reader TEXT NOT NULL, original_hash TEXT NOT NULL,
    content_hash TEXT NOT NULL, original BLOB NOT NULL, normalized BLOB NOT NULL,
    submission TEXT NOT NULL, review TEXT NOT NULL, base TEXT,
    UNIQUE(project,subject,submission), UNIQUE(project,name_key,revision))"""


def _installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_schema WHERE name='project_files'").fetchone())


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _sqlite(ctx, body):
    from dataforge.ingestion import isolation

    with isolation.claim(ctx, body['project_id'], 'upload') as job:
        return job.run('sqlite-upload', body['content'], body.get('sqlite_table'))


def _parse(ctx, body):
    name = body.get('name')
    if not isinstance(name, str) or not name.isprintable() or not 1 <= len(name.strip()) <= 60:
        raise ValueError('请填写 1–60 个字符的表名。')
    fmt = body.get('format')
    if fmt not in ('csv', 'xlsx', 'sqlite'):
        raise ValueError('仅支持 UTF-8 CSV、XLSX 首表或 SQLite。')
    raw = invoice_labels.decode(body.get('content'), MAX_UPLOAD)
    metadata = None
    if fmt == 'sqlite':
        if not body.get('sqlite_table'):
            raise ValueError('请先选择 SQLite 表。')
        metadata = _sqlite(ctx, body)
        sheet = metadata.pop('csv').encode()
    else:
        sheet = recipes.spreadsheet_csv(body['content']) if fmt == 'xlsx' else raw
    columns, rows = recipes.read_csv(sheet)
    if not recipes.safe_csv(columns, rows):
        raise ValueError('请将公式或公式前缀文本转换为实际值。')
    if any(not any(row[i] for row in rows) for i in range(len(columns))):
        raise ValueError('数据包含整列空值，请先移除空列。')
    controls.mask(body, columns, rows)
    normalized = recipes.csv_bytes(columns, rows)
    name = name.strip()
    key = unicodedata.normalize('NFKC', name).casefold()
    return name, key, raw, normalized, columns, rows, metadata


def _authorize(ctx, body, db=None):
    pid = body.get('project_id')
    if not isinstance(pid, str):
        raise ValueError('请选择项目。')
    scope = projects.require(ctx, pid, 'data', db=db)
    if type(body.get('revision')) is not int or scope['revision'] != body['revision']:
        raise Denied(409, '项目已更新，请重新读取。')
    return scope


def _review(body, subject, name, original, content, base):
    binding = [
        READER,
        body['project_id'],
        body['revision'],
        subject,
        name,
        body['format'],
        original,
        content,
        base,
    ]
    if body['format'] == 'sqlite':
        binding.append(['sqlite-v1', body['sqlite_table']])
    if body.get('dictionary'):
        binding.append(body['dictionary'])
    if body.get('policies') or body.get('retain_days') is not None:
        binding.append(['policies', body.get('policies'), body.get('retain_days')])
    return storage.digest(binding)


def _latest(db, pid, key):
    return db.execute(
        """SELECT native,name,version,revision FROM project_files
        WHERE project=? AND name_key=? ORDER BY revision DESC LIMIT 1""",
        (pid, key),
    ).fetchone()


def preview(ctx, body):
    scope = _authorize(ctx, body)
    if body.get('format') == 'sqlite' and body.get('sqlite_table') is None:
        invoice_labels.decode(body.get('content'), MAX_UPLOAD)
        tables = _sqlite(ctx, body)
        if _authorize(ctx, body) != scope:
            raise Denied(403, '项目权限已变化。')
        return dict(sqlite_tables=tables)
    name, key, raw, normalized, columns, rows, metadata = _parse(ctx, body)
    original, content = _digest(raw), _digest(normalized)
    with storage.connect() as db:
        db.execute('BEGIN')
        scope = _authorize(ctx, body, db)
        subject = projects._subject(ctx, db)
        latest = _latest(db, scope['id'], key) if _installed(db) else None
        base = latest['version'] if latest else None
        report = quality.check(db, scope['id'], columns, rows, base, body.get('dictionary'))
    return dict(
        quality=report,
        sqlite=metadata,
        review=_review(body, subject, name, original, content, base),
        base_version=base,
        revision=latest['revision'] + 1 if latest else 1,
        original=original,
        content=content,
        columns=columns,
        count=len(rows),
        size=len(raw) + len(normalized),
        rows=[['•••' if v else '' for v in row] for row in rows[:5]],
    )


def _reserve(db, pid, size):
    count, used = db.execute(
        """SELECT count(*),coalesce(sum(length(original)+length(normalized)),0)
                            FROM project_files WHERE project=? AND length(normalized)>0""",
        (pid,),
    ).fetchone()
    from . import transforms

    if transforms.installed(db):
        n, total = db.execute(
            """SELECT count(*),coalesce(sum(length(normalized)),0)
            FROM project_recipes WHERE project=? AND version IS NOT NULL AND length(normalized)>0""",
            (pid,),
        ).fetchone()
        count += n
        used += total
    if count >= COUNT_LIMIT or used + size > BYTE_LIMIT:
        raise ValueError('项目文件版本或字节配额不足。')


def check_session(current):
    if current is not None and not current():
        raise Denied(403, '会话已变更，请重新登录。')


def check_copy(db, ctx, body, current):
    """Recheck visibility, including all upstream connections, before retaining a copy."""
    scope = _authorize(ctx, body, db)
    if not any(item['version_id'] == body['source'] for item in listing(db, scope)):
        raise Denied(403, '来源已变化或无权访问，请重新核对。')
    check_session(current)


def save(ctx, body, *, current=None):
    _authorize(ctx, body)
    token = body.get('submission_id')
    if not isinstance(token, str) or not re.fullmatch('[a-f0-9]{32}', token):
        raise ValueError('提交编号无效。')
    name, key, raw, normalized, columns, rows, metadata = _parse(ctx, body)
    original, content = _digest(raw), _digest(normalized)
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        pid = _authorize(ctx, body, db)['id']
        subject = projects._subject(ctx, db)
        base = body.get('base_version')
        review = _review(body, subject, name, original, content, base)
        if review != body.get('review'):
            raise ValueError('文件或保存目标已变化，请重新预览。')
        db.execute(SCHEMA)
        receipt = db.execute(
            """SELECT version,review FROM project_files
                              WHERE project=? AND subject=? AND submission=?""",
            (pid, subject, token),
        ).fetchone()
        if receipt:
            check_session(current)
            controls.allow(db, pid, receipt['version'], 'read')
            if receipt['review'] != review:
                raise ValueError('提交编号已用于不同的文件或版本。')
            return dict(project_id=pid, version_id=receipt['version'])
        latest = _latest(db, pid, key)
        if (latest['version'] if latest else None) != base:
            raise Denied(409, '同名表已更新，请刷新并核对版本。')
        _reserve(db, pid, len(raw) + len(normalized))
        native = latest['native'] if latest else uuid4().hex
        revision = latest['revision'] + 1 if latest else 1
        if latest:
            name = latest['name']
        version = catalog._asset(pid, 'table', native, name, content, original=original, revision=revision)[
            'version_id'
        ]
        db.execute(
            """INSERT INTO project_files VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                pid,
                subject,
                native,
                version,
                revision,
                name,
                key,
                storage.now(),
                body['format'],
                'sqlite-v1:' + json.dumps(metadata) if metadata else READER,
                original,
                content,
                raw,
                normalized,
                token,
                review,
                base,
            ),
        )
        controls.publish(db, pid, version, body, columns)
        quality.record(db, pid, version, quality.check(db, pid, columns, rows, base, body.get('dictionary')))
        audit.record(ctx, 'data.import', project=pid, target=native, version=version, db=db)
        check_session(current)
    return dict(project_id=pid, version_id=version)


def listing(db, scope):
    if 'data' not in scope['permissions'] or not _installed(db):
        return []
    result = []
    for row in db.execute(
        """SELECT native,version,name,revision,created,original_hash,content_hash,base,reader
                             FROM project_files WHERE project=? ORDER BY rowid DESC""",
        (scope['id'],),
    ):
        entry = catalog._asset(
            scope['id'],
            'table',
            row['native'],
            row['name'],
            row['content_hash'],
            original=row['original_hash'],
            revision=row['revision'],
            created=row['created'],
        )
        if entry['version_id'] != row['version']:
            raise ValueError('文件版本不匹配。')
        if row['reader'].startswith('sqlite-v1:'):
            entry['sqlite'] = json.loads(row['reader'].split(':', 1)[1])
        result.append(entry)
    from . import receipts, transforms

    return receipts.attach(db, scope, controls.visible(db, scope, result + transforms.listing(db, scope)))


def read(ctx, pid, version, *, download=False):
    with storage.connect() as db:
        db.execute('BEGIN')
        scope = projects.require(ctx, pid, 'data', db=db)
        if not _installed(db) or (download and 'export' not in scope['permissions']):
            raise Denied(403, '文件不可用或无权访问。')
        row = db.execute(
            """SELECT native,normalized,content_hash FROM project_files WHERE project=? AND version=?""",
            (pid, version),
        ).fetchone()
        item = next((a for a in listing(db, scope) if a['version_id'] == version), None)
        if item and item['kind'] == 'derived':
            row = db.execute(
                """SELECT id AS native,normalized,content AS content_hash FROM project_recipes
                           WHERE project=? AND version=?""",
                (pid, version),
            ).fetchone()
        if not row or not item or _digest(row['normalized']) != row['content_hash']:
            raise Denied(403, '文件不可用或无权访问。')
        controls.allow(db, pid, version, 'download' if download else 'read')
    if projects.require(ctx, pid, 'data') != scope:
        raise Denied(403, '项目权限已变化，请重新读取。')
    if download:
        audit.record(ctx, 'data.export', project=pid, target=row['native'], version=version)
    return row['normalized']
