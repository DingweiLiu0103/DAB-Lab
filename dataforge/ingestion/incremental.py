"""The last committed project snapshot is the only durable sync cursor."""

import hashlib
import json
from datetime import datetime, timedelta, timezone

from dataforge.training import recipes


def fields(spec, body):
    rule = body['sync']
    if (
        not isinstance(rule, dict)
        or set(rule) != {'key', 'stamp', 'deleted', 'hours', 'mode'}
        or spec['connector'] != 'postgres'
        or len(body['inputs']) != 1
        or 'period' in body['inputs'][0]
        or rule['mode'] not in ('merge', 'rebuild')
        or type(rule['hours']) is not int
        or not 0 <= rule['hours'] <= 720
    ):
        raise ValueError('请选择一张 PostgreSQL 当前状态表以及 0–720 小时回看范围。')
    columns = [recipes.field(rule[k]) for k in ('key', 'stamp', 'deleted')]
    if len(set(columns)) != 3 or columns[0] not in [o['column'] for o in body['output']]:
        raise ValueError('请指定不同的去重键、时间戳和删除标志，并输出去重键。')
    return columns


def series(spec, body):
    from dataforge import storage

    rule = body['sync']
    return '\0sync/' + storage.digest(
        [
            spec['id'],
            spec['target'],
            body['inputs'][0]['table'],
            body['output'],
            body['order'],
            rule['key'],
            rule['stamp'],
            rule['deleted'],
        ]
    )


def baseline(db, scope, spec, body):
    from dataforge.assets import controls, files

    pid = scope['id']
    last = files._latest(db, pid, series(spec, body)) if files._installed(db) else None
    if not last:
        return dict(base=None, watermark=None, raw=None, content=None, types=None)
    base = last['version']
    if body['sync']['mode'] == 'rebuild':
        return dict(base=base, watermark=None, raw=None, content=None, types=None)
    if not any(item['version_id'] == base for item in files.listing(db, scope)):
        raise ValueError('上次同步版本不可用，请核对权限并全量重建。')
    controls.allow(db, pid, base, 'derive', [o['name'] for o in body['output']])
    raw, digest, info = db.execute(
        """SELECT normalized,content_hash,evidence FROM project_files f
        JOIN asset_receipts r ON f.version=r.version WHERE f.project=? AND f.version=?""",
        (pid, base),
    ).fetchone()
    evidence = json.loads(info)
    if hashlib.sha256(raw).hexdigest() != digest or digest != evidence['sha256']:
        raise ValueError('增量基线内容已改变。')
    return dict(
        base=base,
        watermark=evidence['database']['sync']['watermark'],
        raw=raw.decode(),
        content=digest,
        types=evidence['inputs'][0]['types'],
    )


def window(rule, prior):
    mark = prior['watermark']
    since = datetime.fromisoformat(mark) - timedelta(hours=rule['hours']) if mark else None
    return dict(rule, since=since.isoformat() if since else None)


def merge(previous, changes, output, rule, order):
    from .operations import _sort

    key = rule['key']
    position = next(i for i, o in enumerate(output) if o['column'] == key)
    names = [o['name'] for o in output]
    active = {}
    if previous['raw']:
        header, rows = recipes.read_csv(previous['raw'].encode())
        if header != names:
            raise ValueError('增量基线列顺序不同。')
        active = {row[position]: row for row in rows}
        if len(active) != len(rows):
            raise ValueError('增量基线键重复。')
    watermark = datetime.fromisoformat(previous['watermark']) if previous['watermark'] else None
    seen = set()
    removed = inserted = updated = 0
    size = len((previous['raw'] or '').encode())
    for row in changes:
        ident = row[key]
        deleted = row[rule['deleted']]
        try:
            stamp = datetime.fromisoformat(row[rule['stamp']])
        except ValueError:
            raise ValueError('源端时间戳无效。') from None
        if not stamp.tzinfo or not ident or ident in seen or deleted not in ('true', 'false'):
            raise ValueError('存在无效时间、空键、重复键或删除标记。')
        seen.add(ident)
        watermark = max(watermark or stamp, stamp)
        old = active.pop(ident, None)
        if old:
            size -= sum(len(v.encode()) + 1 for v in old)
        if deleted == 'true':
            removed += int(old is not None)
            continue
        values = [row[o['column']] for o in output]
        inserted += int(old is None)
        updated += int(old is not None and old != values)
        active[ident] = values
        size += sum(len(v.encode()) + 1 for v in values)
        if size > recipes.MAX_BYTES:
            raise ValueError('增量合并超过容量上限。')
    if len(active) > recipes.MAX_ROWS or not active:
        raise ValueError('合并后没有有效行或超过行数限制，未推进水位。')
    sync = dict(
        rule,
        base=previous['base'],
        scanned=len(changes),
        inserted=inserted,
        updated=updated,
        removed=removed,
        watermark=watermark.astimezone(timezone.utc).isoformat(),
        timezone='UTC',
    )
    return sorted(active.values(), key=lambda row: (_sort(row[order]), row)), sync
