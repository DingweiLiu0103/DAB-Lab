"""Compile a small SELECT grammar to an authorized projection. SQL text never reaches the driver."""

import re

from dataforge import storage
from dataforge.assets import files
from dataforge.platform import audit, projects
from dataforge.web.auth import Denied

from . import selection, snapshots, sources

_ID = r'[A-Za-z_][A-Za-z_0-9]{0,62}'
_COLUMN = rf'{_ID}(?:\s+AS\s+{_ID})?'
_FILTER = rf'{_ID}\s*(?:<>|>=|<=|=|>|<)\s*:{_ID}'
_QUERY = re.compile(
    rf'SELECT\s+({_COLUMN}(?:\s*,\s*{_COLUMN})*)\s+FROM\s+({_ID}\.{_ID})'
    rf'(?:\s+WHERE\s+({_FILTER}(?:\s+AND\s+{_FILTER})*))?'
    rf'(?:\s+ORDER\s+BY\s+({_ID})(?:\s+(ASC|DESC))?)?',
    re.I | re.ASCII,
)
_SCHEMA = """CREATE TABLE IF NOT EXISTS project_queries(
    project TEXT, subject TEXT, name TEXT, source TEXT, version TEXT, statement TEXT,
    PRIMARY KEY(project,subject,name))"""


def _check(condition):
    if not condition:
        raise ValueError('仅支持单表 SELECT、列别名、按 AND 连接的命名参数条件与单列排序。')


def parse(statement):
    _check(isinstance(statement, str) and 1 <= len(statement) <= 4096)
    match = _QUERY.fullmatch(statement.strip())
    _check(match)
    columns, table, where, order, direction = match.groups()
    output = []
    for part in columns.split(','):
        field, *alias = part.split()
        output.append(dict(index=0, column=field, name=alias[-1] if alias else field))
    names = [c['name'] for c in output]
    _check(
        len(output) <= 64
        and len(set(n.casefold() for n in names)) == len(output)
        and (not order or order in names)
    )
    filters = []
    if where:
        for expr in re.split(r'\s+AND\s+', where, flags=re.I):
            field, op, key = re.split(r'\s*(<>|>=|<=|=|>|<)\s*:', expr)
            filters.append(dict(column=field, op=op, param=key))
    _check(len(filters) <= 16)
    return (
        table,
        output,
        order or names[0],
        dict(
            sort=next(o['column'] for o in output if o['name'] == (order or names[0])),
            filters=filters,
            descending=(direction or '').upper() == 'DESC',
        ),
    )


def listing(ctx, pid):
    with storage.connect() as db:
        db.execute('BEGIN')
        scope = projects.require(ctx, pid, 'data', db=db)
        if not {'source_view', 'source_use'} <= set(scope['permissions']):
            raise Denied(403, '无权使用项目连接。')
        rows = []
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='project_queries'").fetchone():
            available = {b['spec']['id']: b['version'] for b in sources._bindings(db, scope)}
            for name, source, version, statement in db.execute(
                'SELECT name,source,version,statement FROM project_queries WHERE project=? AND subject=? ORDER BY rowid DESC',
                (pid, projects._subject(ctx, db)),
            ):
                if available.get(source) == version:
                    rows.append(dict(name=name, source=source, sql=statement))
    if projects.require(ctx, pid) != scope:
        raise Denied(403, '项目权限已变化。')
    return dict(revision=scope['revision'], queries=rows)


def write(ctx, action, body, *, current=None):
    fields = {'preview': set(), 'publish': {'proof'}, 'save': {'name'}}
    _check(
        action in fields
        and set(body) == {'project_id', 'revision', 'source', 'version', 'sql', 'params'} | fields[action]
    )
    table, output, order, query = parse(body['sql'])
    pid = body['project_id']
    params = body['params']
    plan = dict(
        project_id=pid,
        revision=body['revision'],
        inputs=[dict(table=table, source=body['source'], version=body['version'])],
        output=output,
        order=order,
    )
    if action == 'save':
        name = body['name']
        _check(params == {} and isinstance(name, str) and name.isprintable() and 1 <= len(name.strip()) <= 60)
        with storage.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            selection._plan(ctx, db, plan, query)
            subject = projects._subject(ctx, db)
            db.execute(_SCHEMA)
            db.execute(
                'INSERT OR REPLACE INTO project_queries VALUES(?,?,?,?,?,?)',
                (pid, subject, name.strip(), body['source'], body['version'], body['sql']),
            )
            if (
                db.execute(
                    'SELECT count(*) FROM project_queries WHERE project=? AND subject=?', (pid, subject)
                ).fetchone()[0]
                > 50
            ):
                raise ValueError('每个项目每人最多保存 50 条查询。')
            audit.record(
                ctx,
                'source.query',
                project=pid,
                target=storage.digest([subject, name]),
                version=storage.digest(plan),
                db=db,
            )
        return dict(saved=True)
    _check(isinstance(params, dict) and set(params) == {f['param'] for f in query['filters']})
    _check(all(isinstance(v, str) and len(v) <= 512 and v.isprintable() for v in params.values()))
    query['params'] = params
    if action == 'publish':
        return snapshots.save(ctx, dict(plan, proof=body['proof']), current=current, query=query)
    result = selection.preview(ctx, plan, current=current, query=query)
    if result['rows'] and result['bytes'] > files.MAX_UPLOAD:
        raise ValueError('查询结果超过 4 MiB，请缩小范围。')
    return result
