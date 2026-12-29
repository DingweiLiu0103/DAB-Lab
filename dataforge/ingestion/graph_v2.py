"""Plan cardinality before expanding rows. DuckDB only receives in-memory keys and indices."""

from collections import Counter

from dataforge.training import recipes

from . import graph_v1

VERSION = 'graph-v2'


def execute(sources, nodes, target):
    return graph_v1.execute(sources, nodes, target, merge=_merge)


def _merge(node, first, second):
    import duckdb

    left, a = recipes.read_csv(first.encode())
    right, b = recipes.read_csv(second.encode())
    union = node['op'] == 'union'
    required = {'id', 'op', 'edge', 'other'}
    if set(node) != required | (set() if union else {'left', 'right', 'cardinality'}):
        raise ValueError('合并配置无效。')
    if union:
        if left != right:
            raise ValueError('纵向合并需要完全相同的列名和顺序。')
        expected = len(a) + len(b)
        columns = left
        bindings = [list(range(len(a))), list(range(len(b)))]
        statement = """SELECT 0 AS side, unnest(?) AS pos UNION ALL
                     SELECT 1 AS side, unnest(?) AS pos ORDER BY side,pos"""
        observed = dict(left=len(a), right=len(b), expanded=len(b))
    else:
        if (
            node['cardinality'] not in ('one_to_many', 'many_to_one')
            or node['left'] not in left
            or node['right'] not in right
        ):
            raise ValueError('请核对关联列和基数。')
        li, ri = left.index(node['left']), right.index(node['right'])
        x = [r[li] for r in a]
        y = [r[ri] for r in b]
        if '' in x or '' in y:
            raise ValueError('关联列存在空键。')
        ca, cb = Counter(x), Counter(y)
        expected = sum(n * cb[k] for k, n in ca.items())
        missing = sum(n for k, n in ca.items() if k not in cb)
        duplicates = sum(v - 1 for v in (cb if node['cardinality'] == 'many_to_one' else ca).values())
        if duplicates or missing:
            raise ValueError(
                f'重复键 {duplicates}，未匹配 {missing}，预计从 {len(a)} 行得到 {expected} 行，不能发布。'
            )
        columns = left + right[:ri] + right[ri + 1 :]
        if len(set(c.casefold() for c in columns)) != len(columns):
            raise ValueError('输出列名重复，请先改名。')
        observed = dict(
            left=len(a), right=len(b), duplicates=duplicates, unmatched=missing, expanded=expected - len(a)
        )
        bindings = [x, list(range(len(a))), y, list(range(len(b)))]
        statement = """WITH a AS (SELECT unnest(?) AS k, unnest(?) AS i),
                          b AS (SELECT unnest(?) AS k, unnest(?) AS j)
                     SELECT i,j FROM a INNER JOIN b USING(k) ORDER BY i,j"""
    if len(columns) > 128 or expected > recipes.MAX_ROWS:
        raise ValueError('合并结果超过列数或行数上限。')
    try:
        with duckdb.connect(
            config=dict(
                threads='1', memory_limit='96MB', max_temp_directory_size='0B', enable_external_access='false'
            )
        ) as db:
            matches = db.execute(statement, bindings).fetchall()
    except duckdb.Error:
        raise ValueError('无法在资源限额内合并。') from None
    if len(matches) != expected:
        raise ValueError('行数核对不一致。')
    if union:
        rows = [(a, b)[side][i] for side, i in matches]
    else:
        rows = [a[i] + b[j][:ri] + b[j][ri + 1 :] for i, j in matches]
    if not recipes.safe_csv(columns, rows):
        raise ValueError('请核对公式前缀。')
    return columns, len(rows), recipes.csv_bytes(columns, rows).decode(), observed
