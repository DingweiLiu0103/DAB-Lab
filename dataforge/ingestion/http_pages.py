"""Recheck authorization on every page. Persist encrypted partials only after explicit save."""

import json
import time

from dataforge import storage
from dataforge.training import recipes
from dataforge.web.auth import Denied


class Unavailable(ValueError):
    """Preserve a confirmed partial only for a transport failure or a rate limit."""


def request(job, spec, credential, columns, cursor, check):
    target = storage.digest(spec['target'])
    while True:
        job.check()
        check()
        with storage.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS http_limits(target TEXT PRIMARY KEY,until REAL)')
            row = db.execute('SELECT until FROM http_limits WHERE target=?', (target,)).fetchone()
            now = time.time()
            wait = row[0] - now if row else 0
            if wait <= 0:
                db.execute(
                    'INSERT OR REPLACE INTO http_limits VALUES(?,?)',
                    (target, now + spec['interval_ms'] / 1000),
                )
                break
        if wait > 3:
            raise Unavailable('HTTP 服务处于限流期，请稍后再试。')
        time.sleep(wait)
    try:
        data = job.run('http-page', spec['target'], credential, columns, spec['key'], cursor)
    except Exception:
        raise Unavailable('HTTP 只读请求失败，请核对授权、字段、响应大小及分页格式。') from None
    if 'limited' in data:
        with storage.connect() as db:
            db.execute(
                'UPDATE http_limits SET until=max(until,?) WHERE target=?',
                (time.time() + data['limited'], target),
            )
        raise Unavailable('HTTP 服务限流，请稍后按原配置重试。')
    check()
    return data


def checkpoint(key, content=None, *, clear=False):
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute(
            'CREATE TABLE IF NOT EXISTS http_checkpoints(id TEXT PRIMARY KEY,expires REAL,content TEXT)'
        )
        db.execute('DELETE FROM http_checkpoints WHERE expires<=?', (time.time(),))
        if clear:
            db.execute('DELETE FROM http_checkpoints WHERE id=?', (key,))
        elif content is not None:
            text = json.dumps(content, ensure_ascii=False)
            if len(text.encode()) > 6 * 1024**2:
                raise ValueError('HTTP 断点内容超限。')
            db.execute(
                'INSERT OR REPLACE INTO http_checkpoints VALUES(?,?,?)',
                (key, time.time() + 900, storage.protect(text)),
            )
            if db.execute('SELECT sum(length(content)) FROM http_checkpoints').fetchone()[0] > 64 * 1024**2:
                raise ValueError('HTTP 临时保存空间不足。')
        else:
            row = db.execute('SELECT content FROM http_checkpoints WHERE id=?', (key,)).fetchone()
            if row:
                return json.loads(storage.protect(row[0], decrypt=True))


def extract(job, spec, credential, columns, period, check, key):
    from .operations import read_csv

    requested = list(dict.fromkeys([*columns, spec['key']]))
    state = checkpoint(key) if key else None
    state = state or dict(rows=[], cursors=[], snapshot=None)
    rows = state['rows']
    seen = {r[spec['key']] for r in rows}
    size = sum(sum(len(v.encode()) + 1 for v in r.values()) for r in rows)
    try:
        while True:
            if len(state['cursors']) >= 32:
                raise ValueError('HTTP 页数超限。')
            cursor = state['cursors'][-1] if state['cursors'] else None
            page = request(job, spec, credential, requested, cursor, check)
            if state['snapshot'] is None:
                state['snapshot'] = page['snapshot']
            if state['snapshot'] != page['snapshot'] or page['next'] in state['cursors']:
                raise ValueError('HTTP 快照变化或游标循环。')
            for row in page['rows']:
                ident = row[spec['key']]
                if ident in seen:
                    raise ValueError('HTTP 来源存在重复键或重复页。')
                seen.add(ident)
                size += sum(len(v.encode()) + 1 for v in row.values())
                if len(seen) > recipes.MAX_ROWS or size > 4 * 1024**2:
                    raise ValueError('HTTP 来源超限。')
                rows.append(row)
            if page['next'] is None:
                break
            state['cursors'].append(page['next'])
            if key:
                checkpoint(key, state)
    except Unavailable:
        raise
    except (ValueError, Denied):
        if key:
            checkpoint(key, clear=True)
        raise
    if key:
        checkpoint(key, clear=True)
    if not rows:
        raise ValueError('HTTP 来源没有数据。')
    csv = recipes.csv_bytes(requested, [[r[k] for k in requested] for r in rows])
    types, records = read_csv(csv.decode(), columns, period)
    return (
        types,
        records,
        dict(pages=len(state['cursors']) + 1, snapshot=storage.digest(state['snapshot']), key=spec['key']),
    )
