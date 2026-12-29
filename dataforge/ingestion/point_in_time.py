"""Stateless point-in-time lookup against a pinned immutable history."""

import hashlib
import json
import re
from datetime import datetime, timezone

from dataforge.training import recipes

_FIELDS = {'left', 'right', 'at', 'event', 'available', 'features', 'missing', 'calculation', 'fit'}
_TIME = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)')


def _instant(raw):
    try:
        if _TIME.fullmatch(raw):
            return datetime.fromisoformat(raw).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        pass
    raise ValueError('时点必须为带时区的 ISO 8601 时间，最多六位小数秒。')


def lookup(node, first, second, version):
    left, queries = recipes.read_csv(first.encode())
    right, history = recipes.read_csv(second.encode())
    if (
        set(node) != _FIELDS | {'id', 'op', 'edge', 'other'}
        or node['fit'] != 'none'
        or node['calculation'] != 'asof-v1'
        or node['missing'] not in ('empty', 'reject')
    ):
        raise ValueError('仅支持无拟合的时点关联，请核对计算版本与缺失处理。')
    features = node['features']
    keys = [node[k] for k in ('right', 'event', 'available')]
    columns = left + features if isinstance(features, list) else []
    if (
        not columns
        or not features
        or len(columns) > 128
        or len(set(c.casefold() for c in columns)) != len(columns)
        or len(set(keys)) != 3
        or any(c not in right for c in keys)
        or any(c not in right or c in keys for c in features)
        or node['left'] == node['at']
        or any(node[k] not in left for k in ('left', 'at'))
    ):
        raise ValueError('请核对实体键、时间列和不重名的特征。')
    li, at = left.index(node['left']), left.index(node['at'])
    ri, event, available = map(right.index, keys)
    indices = list(map(right.index, features))
    events = []
    seen = set()
    for i, row in enumerate(history):
        when, known = _instant(row[event]), _instant(row[available])
        identity = row[ri], when, known
        if not row[ri] or identity in seen:
            raise ValueError('存在空实体键或同一实体的业务时间与可用时间同时重复。')
        seen.add(identity)
        events.append((max(when, known), when, known, i))
    events.sort()
    # Sweep availability once. A late correction to an older event must not
    # overwrite a newer event. Restore the caller's row order afterwards.
    latest = {}
    pos = missing = size = 0
    rows = [None] * len(queries)
    for cutoff, i in sorted((_instant(row[at]), i) for i, row in enumerate(queries)):
        while pos < len(events) and events[pos][0] <= cutoff:
            _, when, known, j = events[pos]
            entity = history[j][ri]
            candidate = when, known, j
            if entity not in latest or latest[entity] < candidate:
                latest[entity] = candidate
            pos += 1
        query = queries[i]
        if not query[li]:
            raise ValueError('查询表的实体键不能为空。')
        match = latest.get(query[li])
        missing += match is None
        values = [history[match[2]][k] for k in indices] if match else [''] * len(indices)
        if node['missing'] == 'reject' and '' in values:
            raise ValueError(f'查询第 {i + 1} 行缺少时点特征。')
        size += sum(len(v.encode()) + 1 for v in values)
        if size > recipes.MAX_BYTES:
            raise ValueError('特征结果过大。')
        rows[i] = query + values
    if not recipes.safe_csv(columns, rows):
        raise ValueError('请核对公式前缀。')
    definition = dict(history=version, **{key: node[key] for key in _FIELDS})
    digest = hashlib.sha256(json.dumps(definition, sort_keys=True).encode()).hexdigest()
    return (
        columns,
        len(rows),
        recipes.csv_bytes(columns, rows).decode(),
        dict(
            left=len(queries),
            right=len(history),
            unmatched=missing,
            definition=digest,
            fit='none',
            calculation='asof-v1',
        ),
    )
