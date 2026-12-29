"""Opt-in, bounded, manifest-sealed SeaTunnel batches for the administrator landing area."""

import base64
import csv
import hashlib
import json
import os
import re
import sqlite3
import stat
import tempfile
from contextlib import ExitStack

from dataforge import storage
from dataforge.ingestion import isolation
from dataforge.ingestion.http_source import unique
from dataforge.training import recipes

from . import ledger

MAX_ROWS = 200_000
MAX_SIZE = 64 * 1024**2
CHUNK = 256 * 1024


def require(ok):
    if not ok:
        raise ValueError('分片清单、版本、字段、主键或配额校验失败。')


def validate(manifest, ident, flow):
    require(isinstance(manifest, dict) and set(manifest) == {'run', 'columns', 'parts'})
    require(manifest['run'] == ident and manifest['columns'] == flow['columns'])
    entries = manifest['parts']
    require(isinstance(entries, list) and 1 <= len(entries) <= 32)
    seen = set()
    for index, item in enumerate(entries):
        require(isinstance(item, dict) and set(item) == {'name', 'version', 'size', 'rows', 'sha256'})
        require(isinstance(item['version'], str) and re.fullmatch('[1-9][0-9]{0,18}', item['version']))
        require(
            item['name'] in [f"part-{index:05d}-v{item['version']}.{kind}" for kind in ('csv', 'parquet')]
        )
        require(type(item['size']) is int and 0 < item['size'] <= recipes.MAX_BYTES)
        require(type(item['rows']) is int and 0 < item['rows'] <= recipes.MAX_ROWS)
        require(
            isinstance(item['sha256'], str)
            and re.fullmatch('[0-9a-f]{64}', item['sha256'])
            and item['sha256'] not in seen
        )
        seen.add(item['sha256'])
    require(len({p['name'].split('.')[-1] for p in entries}) == 1)
    require(sum(p['size'] for p in entries) <= MAX_SIZE)
    require(flow['min_rows'] <= sum(p['rows'] for p in entries) <= flow['max_rows'])
    return entries


class Landing:
    def __init__(self, stack, path):
        self.path = path
        self.directory = path.lstat()
        require(stat.S_ISDIR(self.directory.st_mode) and not path.is_junction())
        self.fd = None
        if os.name == 'posix':
            self.fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            stack.callback(os.close, self.fd)
            require(os.path.samestat(self.directory, os.fstat(self.fd)))
        self.seen = {}

    def info(self, name):
        if self.fd is not None:
            return os.stat(name, dir_fd=self.fd, follow_symlinks=False)
        require(os.path.samestat(self.directory, self.path.lstat()) and not self.path.is_junction())
        return (self.path / name).lstat()

    @staticmethod
    def stamp(info):
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        # Windows lstat and fstat may disagree on whether ctime means creation or change.
        changed = info.st_ctime_ns if os.name == 'posix' else None
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, changed

    def read(self, name, limit):
        before = self.stamp(self.info(name))
        require(0 < before[2] <= limit)
        if self.fd is None:
            stream = (self.path / name).open('rb')
        else:
            stream = os.fdopen(
                os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.fd), 'rb'
            )
        with stream:
            require(before == self.stamp(os.fstat(stream.fileno())))
            raw = stream.read(limit + 1)
            require(len(raw) == before[2] and before == self.stamp(os.fstat(stream.fileno())))
        self.seen[name] = before
        return raw

    def recheck(self):
        require(os.path.samestat(self.directory, self.path.lstat()) and not self.path.is_junction())
        with os.scandir(self.fd if self.fd is not None else self.path) as entries:
            found = set()
            for entry in entries:
                require(
                    entry.name in self.seen and self.seen[entry.name] == self.stamp(self.info(entry.name))
                )
                found.add(entry.name)
            require(found == self.seen.keys())


def combine(landing, stream, entries, flow, authorize):
    header = recipes.csv_bytes(flow['columns'], [])
    stream.write(header)
    digest = hashlib.sha256(header)
    pos = flow['columns'].index(flow['key'])
    keys = set()
    schema = None
    with isolation.claim(None, 'etl-parts', 'selection') as job:
        for item in entries:
            authorize()
            job.check()
            raw = landing.read(item['name'], item['size'])
            require(len(raw) == item['size'] and hashlib.sha256(raw).hexdigest() == item['sha256'])
            types = ['VARCHAR'] * len(flow['columns'])
            if item['name'].endswith('.parquet'):
                types, text = job.run('object-parquet', base64.b64encode(raw).decode('ascii'))
                raw = text.encode()
            columns, rows = recipes.read_csv(raw)
            require(columns == flow['columns'] and len(rows) == item['rows'])
            require(schema is None or types == schema)
            schema = types
            for row in rows:
                value = row[pos]
                require(value and value not in keys)
                keys.add(value)
            block = recipes.csv_bytes(columns, rows)[len(header) :]
            require(stream.tell() + len(block) <= MAX_SIZE)
            stream.write(block)
            digest.update(block)
    landing.recheck()
    return dict(
        columns=flow['columns'],
        rows=len(keys),
        size=stream.tell(),
        parts=entries,
        types=schema,
        sha256=digest.hexdigest(),
    )


def receive(root, run, flow, authorize):
    require(re.fullmatch('[0-9a-f]{32}', run['id']))
    with ExitStack() as stack:
        try:
            landing = Landing(stack, root / run['id'])
            mark = landing.read('_SUCCESS', 66).decode('ascii').rstrip('\r\n')
            require(re.fullmatch('[0-9a-f]{64}', mark) and run.get('sealed', mark) == mark)
            if 'sealed' not in run:
                authorize()
                run.update(sealed=mark)
                ledger.update(run)
            raw = landing.read('manifest.json', 65536)
            require(hashlib.sha256(raw).hexdigest() == mark)
            entries = validate(json.loads(raw.decode('utf-8'), object_pairs_hook=unique), run['id'], flow)
            stream = stack.enter_context(tempfile.TemporaryFile())
            metrics = combine(landing, stream, entries, flow, authorize)
            stream.flush()
            stream.seek(0)
        except (OSError, UnicodeError, RecursionError, json.JSONDecodeError):
            raise ValueError('分片交付不完整或暂存失败，请核对原批次和磁盘空间。') from None
        authorize()
        ready = dict(
            run,
            **metrics,
            source_sha256=mark,
            state='ready',
            remote_state='SUCCESS',
            message='分片已核对并保存快照',
        )
        try:
            return ledger.update(ready, stream=stream)
        except (OSError, sqlite3.OperationalError):
            raise ValueError('分片快照保存失败，请核对可用空间后重新校验。') from None


def publish(db, run, stream):
    inserted = db.execute(
        'INSERT OR IGNORE INTO etl_snapshots VALUES(?,zeroblob(?))', (run['sha256'], run['size'])
    ).rowcount
    rowid = db.execute('SELECT rowid FROM etl_snapshots WHERE sha256=?', (run['sha256'],)).fetchone()[0]
    with db.blobopen('etl_snapshots', 'data', rowid, readonly=not inserted) as blob:
        require(len(blob) == run['size'])
        while chunk := stream.read(CHUNK):
            if inserted:
                blob.write(chunk)
            else:
                require(blob.read(len(chunk)) == chunk)
        require(blob.tell() == run['size'])


def extract(run, first, count, columns):
    require(
        type(first) is int
        and type(count) is int
        and first >= 1
        and 1 <= count <= recipes.MAX_ROWS
        and first + count - 1 <= run['rows']
    )
    require(
        isinstance(columns, list)
        and 1 <= len(columns) <= recipes.MAX_COLUMNS
        and all(c in run['columns'] for c in columns)
        and len(set(columns)) == len(columns)
    )
    # Normalized CSV cells are printable, with exactly one physical line per row.
    indexes = [run['columns'].index(c) for c in columns]
    digest = hashlib.sha256()
    rows = []
    size = 0
    with storage.connect() as db:
        db.execute('BEGIN')
        found = db.execute('SELECT rowid FROM etl_snapshots WHERE sha256=?', (run['sha256'],)).fetchone()
        require(found)
        with db.blobopen('etl_snapshots', 'data', found[0], readonly=True) as blob:
            require(len(blob) == run['size'])
            tail = b''
            number = 0
            while block := blob.read(CHUNK):
                digest.update(block)
                lines = (tail + block).split(b'\n')
                tail = lines.pop()
                require(len(tail) < CHUNK)
                for line in lines:
                    if first <= number < first + count:
                        try:
                            values = next(csv.reader([line.decode('utf8')], strict=True))
                        except (csv.Error, UnicodeError, StopIteration):
                            raise ValueError('分片快照已损坏。') from None
                        require(len(values) == len(run['columns']))
                        row = [values[i] for i in indexes]
                        size += sum(len(v.encode()) + 1 for v in row)
                        require(size <= recipes.MAX_BYTES)
                        rows.append(row)
                    number += 1
    require(not tail and digest.hexdigest() == run['sha256'] and len(rows) == count)
    return rows


def derive(run, body, authorize):
    require(
        run.get('parts')
        and run['state'] == 'ready'
        and body['confirmed'] is True
        and body['sha256'] == run['sha256']
    )
    first, count, columns = body['first'], body['count'], body['columns']
    data = recipes.csv_bytes(columns, extract(run, first, count, columns))
    batch = 'slice-' + storage.digest([run['id'], run['sha256'], first, count, columns])
    child = {
        k: run[k]
        for k in (
            'project',
            'workflow',
            'binding',
            'version',
            'code',
            'task',
            'task_version',
            'task_instance',
            'instance',
            'date',
            'remote_state',
        )
    }
    child.update(
        id=batch[-32:],
        batch=batch,
        attempt=1,
        revision=1,
        created_at=storage.now(),
        updated_at=storage.now(),
        actor=body['actor'],
        state='ready',
        name=run['name'] + ' · 派生',
        parent=run['id'],
        first=first,
        columns=columns,
        source_sha256=run['sha256'],
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
        rows=count,
        message='已从分片快照派生',
    )
    authorize()
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        existing = db.execute('SELECT record FROM etl_runs WHERE batch=?', (batch,)).fetchone()
        if existing:
            return ledger.public(json.loads(existing[0]))
        db.execute('INSERT INTO etl_runs VALUES(?,?,?,?,?)', (child['id'], batch, 1, 1, json.dumps(child)))
        db.execute('INSERT OR IGNORE INTO etl_snapshots VALUES(?,?)', (child['sha256'], data))
    return ledger.public(child)
