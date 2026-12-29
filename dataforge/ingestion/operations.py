"""In-memory operations over a fixed input. No project handles, addresses or credentials."""

import re
from datetime import date

from dataforge.training import recipes


def _check(ok):
    if not ok:
        raise ValueError('请核对所选来源、表、字段、关联键和排序列。')


def csv_columns(data):
    return recipes.read_csv(data.encode())[0]


def project(data, plan, mapping):
    header, rows = recipes.read_csv(data.encode())
    columns, output, removed = recipes.project(header, rows, plan)
    if not isinstance(mapping, dict) or set(mapping) - set(columns):
        raise ValueError('映射须使用输出列名。')
    final = [recipes.field(mapping.get(c, c)) for c in columns]
    if len(set(c.casefold() for c in final)) != len(final) or not recipes.safe_csv(final, output):
        raise ValueError('请检查同名、公式前缀或无效列名。')
    preview = [['•••' if v else '' for v in row] for row in output[:5]]
    return header, len(rows), final, len(output), removed, preview, recipes.csv_bytes(final, output).decode()


def read_csv(data, columns, period):
    header, raw = recipes.read_csv(data.encode())
    _check(set(columns) <= set(header))
    rows = []
    indices = [header.index(c) for c in columns]
    for row in raw:
        record = {key: row[i] for key, i in zip(columns, indices)}
        if period:
            day = record[period['column']]
            try:
                if date.fromisoformat(day).isoformat() != day:
                    raise ValueError
            except ValueError:
                raise ValueError('文件的分区列须为 YYYY-MM-DD 日期。') from None
            if not period['start'] <= day <= period['end']:
                continue
        rows.append(record)
    return dict.fromkeys(columns, 'text'), rows


def _family(t):
    if t in ('smallint', 'integer', 'bigint'):
        return 'integer'
    if t == 'text' or re.fullmatch(r'character varying(?:\(\d+\))?', t):
        return 'text'
    return t


def _sort(value):
    if re.fullmatch(r'-?(0|[1-9][0-9]{0,17})', value):
        return (0, int(value))
    return (1, value)


def combine(inputs, output, order, types, records):
    dimensions = []
    checks = []
    for i, item in enumerate(inputs[1:], 1):
        left, right = item['join']['left'], item['join']['right']
        if _family(types[0][left]) != _family(types[i][right]):
            raise ValueError('关联键类型不兼容，请选择相同类型。')
        lookup = {}
        check = dict(index=i, duplicates=0, empty=0, unmatched=0)
        for row in records[i]:
            value = row[right]
            if not value:
                check['empty'] += 1
                continue
            if value in lookup:
                check['duplicates'] += 1
            lookup[value] = row
        checks.append(check)
        dimensions.append((left, lookup))
    invalid = any(c['empty'] or c['duplicates'] for c in checks)
    unmatched = 0
    rows = []
    size = 0
    for base in records[0]:
        group = [base] + [lookup.get(base[key]) for key, lookup in dimensions]
        if None in group:
            # Count a fact once overall, even if several independent lookups miss it.
            unmatched += 1
            for check in checks:
                if group[check['index']] is None:
                    check['unmatched'] += 1
            continue
        if not invalid and not unmatched:
            row = [group[o['index']][o['column']] for o in output]
            size += sum(len(v.encode()) + 1 for v in row)
            _check(size <= recipes.MAX_BYTES and any(row))
            rows.append(row)
    if invalid or unmatched:
        rows = []
    else:
        rows.sort(key=lambda row: (_sort(row[order]), row))
    return checks, unmatched, rows
