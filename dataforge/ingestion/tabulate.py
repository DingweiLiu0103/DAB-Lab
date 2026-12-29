"""Bounded one-input table operations, with explicit grain, output order and field lineage."""

import re
from decimal import Decimal, localcontext

from dataforge.training import recipes

from .point_in_time import _instant

_GROUP = {'groups', 'column', 'method', 'name'}
_FIELDS = {
    'aggregate': _GROUP,
    'pivot': _GROUP | {'category', 'levels'},
    'unpivot': {'columns', 'label', 'name'},
    'split': {'column', 'separator', 'names'},
    'convert': {'column', 'kind'},
}
OPS = frozenset(_FIELDS)


def _names(values):
    result = recipes.names(values)
    if not result or values != result or len({c.casefold() for c in result}) != len(result):
        raise ValueError('输出字段须非空、不重名且不超过 128 列。')
    return result


def _decimal(value, line):
    if not re.fullmatch(r'[+-]?[0-9]{1,18}(?:\.[0-9]{1,6})?', value):
        raise ValueError(f'第 {line} 行需要十进制数，整数最多 18 位，小数最多 6 位。')
    return Decimal(value)


def _group(n, header, rows):
    pivot = n['op'] == 'pivot'
    keys = _names(n['groups'])
    measure = n['column']
    method = n['method']
    required = keys + [measure] + ([n['category']] if pivot else [])
    _names(required)
    if any(c not in header for c in required) or method not in ('sum', 'count', 'min', 'max'):
        raise ValueError('请核对分组粒度、指标列和汇总方法。')
    levels = _names(n['levels']) if pivot else ['']
    if len(levels) > 32:
        raise ValueError('透视最多 32 个取值。')
    name = recipes.field(n['name'])
    columns = _names(keys + ([name + '_' + v for v in levels] if pivot else [name]))
    group = list(map(header.index, keys))
    col = header.index(measure)
    cat = header.index(n['category']) if pivot else None
    totals = {}
    missing = 0
    with localcontext() as context:
        context.prec = 36
        for line, r in enumerate(rows, 1):
            key = tuple(r[i] for i in group)
            level = r[cat] if pivot else ''
            if '' in key or level not in levels:
                raise ValueError(f'第 {line} 行分组键为空或透视类别未声明。')
            values = totals.setdefault(key, {})
            if not r[col]:
                missing += 1
                continue
            if method == 'count':
                values[level] = values.get(level, 0) + 1
            else:
                v = _decimal(r[col], line)
                if method == 'sum':
                    values[level] = values.get(level, 0) + v
                else:
                    values[level] = (min if method == 'min' else max)(values.get(level, v), v)
    fill = '0' if method == 'count' else ''
    result = [list(key) + [str(values.get(v, fill)) for v in levels] for key, values in totals.items()]
    lineage = {c: [c] if c in keys else required for c in columns}
    return columns, result, lineage, missing


def _unpivot(n, header, rows):
    values = _names(n['columns'])
    if any(c not in header for c in values) or len(rows) * len(values) > recipes.MAX_ROWS:
        raise ValueError('请核对逆透视列，展开结果不得超过 20,000 行。')
    keep = [c for c in header if c not in values]
    columns = _names(keep + [n['label'], n['name']])
    keys = list(map(header.index, keep))
    idx = list(map(header.index, values))
    size = missing = 0
    result = []
    for r in rows:
        group = [r[i] for i in keys]
        size += sum(len(v.encode()) + 1 for v in group) * len(idx)
        if size > recipes.MAX_BYTES:
            raise ValueError('逆透视结果超过大小限制。')
        for i in idx:
            missing += not r[i]
            result.append(group + [header[i], r[i]])
    return columns, result, {c: [c] if c in keep else values for c in columns}, missing


def _replace(n, header, rows):
    column = n['column']
    split = n['op'] == 'split'
    if column not in header:
        raise ValueError('请选择处理列。')
    pos = header.index(column)
    if split:
        names = _names(n['names'])
        sep = n['separator']
        if (
            not 2 <= len(names) <= 16
            or not isinstance(sep, str)
            or not 1 <= len(sep) <= 8
            or not sep.isprintable()
        ):
            raise ValueError('请指定分隔符和 2–16 个输出列名。')
    else:
        names = [column]
        if n['kind'] not in ('integer', 'decimal', 'utc'):
            raise ValueError('请指定整数、小数或 UTC 时间。')
    columns = _names(header[:pos] + names + header[pos + 1 :])
    result = []
    missing = 0
    for line, r in enumerate(rows, 1):
        value = r[pos]
        if not value:
            new = [''] * len(names)
            missing += 1
        elif split:
            new = [s.strip() for s in value.split(sep)]
            if len(new) != len(names):
                raise ValueError(f'第 {line} 行拆分数量不符。')
        elif n['kind'] == 'utc':
            try:
                new = [_instant(value).isoformat().replace('+00:00', 'Z')]
            except ValueError:
                raise ValueError(f'第 {line} 行需要带时区的时间。') from None
        else:
            number = _decimal(value, line)
            if n['kind'] == 'integer' and number != int(number):
                raise ValueError(f'第 {line} 行不能无损转换为整数。')
            new = [str(int(number)) if n['kind'] == 'integer' else format(number, 'f')]
        result.append(r[:pos] + new + r[pos + 1 :])
    return columns, result, {c: [column if c in names else c] for c in columns}, missing


def apply(node, data):
    op = node['op']
    if set(node) != _FIELDS[op] | {'op', 'id', 'edge'}:
        raise ValueError('表格节点参数无效。')
    header, rows = recipes.read_csv(data.encode())
    run = _group if op in ('aggregate', 'pivot') else _unpivot if op == 'unpivot' else _replace
    columns, result, lineage, missing = run(node, header, rows)
    if not recipes.safe_csv(columns, result):
        raise ValueError('请核对公式前缀。')
    return (
        columns,
        len(result),
        recipes.csv_bytes(columns, result).decode(),
        dict(input=len(rows), missing=missing, lineage=lineage, calculation='table-v1'),
    )
