"""The browser supplies neither SQL, an address, nor a credential."""

from contextlib import contextmanager

import psycopg
from psycopg import sql

from dataforge.training import recipes

_QUERY = """SELECT n.nspname,c.relname,a.attname,pg_catalog.format_type(a.atttypid,a.atttypmod),
    pg_catalog.has_column_privilege(c.oid,a.attnum,'SELECT'),
    pg_catalog.has_table_privilege(c.oid,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES')
        OR pg_catalog.has_any_column_privilege(c.oid,'INSERT,UPDATE,REFERENCES')
    FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
    JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid
    WHERE c.relkind IN ('r','p','v','m') AND a.attnum>0 AND NOT a.attisdropped
    AND n.nspname||'.'||c.relname = ANY(%s) AND a.attname=ANY(%s)
    LIMIT 4097"""


@contextmanager
def connect(endpoint, credential):
    local = endpoint['host'] in ('127.0.0.1', '::1')
    with psycopg.connect(
        **endpoint,
        user=credential['user'],
        password=credential['password'],
        sslmode='disable' if local else 'verify-full',
        connect_timeout=4,
        options='-c default_transaction_read_only=on -c statement_timeout=4000 -c lock_timeout=1000 -c search_path=pg_catalog',
        application_name='dab-catalog',
    ) as db:
        db.read_only = True
        yield db


def metadata(endpoint, credential, tables):
    with connect(endpoint, credential) as db:
        return _metadata(db, tables)


def _metadata(db, tables):
    fields = sorted({col for cols in tables.values() for col in cols})
    rows = db.execute(_QUERY, (list(tables), fields)).fetchall()
    observed = {}
    for schema, table, col, kind, read, write in rows:
        key = schema + '.' + table
        if key not in tables or col not in tables[key]:
            continue
        if not read or write or not kind or len(kind) > 128:
            raise ValueError
        observed[key, col] = kind
    return {
        table: [dict(name=col, type=observed[table, col]) for col in cols] for table, cols in tables.items()
    }


def _project(db, table, columns, period, query, sync=None):
    """Read only validated identifiers. Bound database and client memory per result."""
    fields = sql.SQL(',').join(sql.SQL('left({}::text,513)').format(sql.Identifier(c)) for c in columns)
    statement = sql.SQL('SELECT {} FROM {}').format(fields, sql.Identifier(*table.split('.')))
    values = []
    if period:
        statement += sql.SQL(' WHERE {} BETWEEN %s AND %s').format(sql.Identifier(period['column']))
        values = [period['start'], period['end']]
    if query:
        comparisons = {op: sql.SQL(op) for op in ('=', '<>', '>', '<', '>=', '<=')}
        terms = []
        for rule in query['filters']:
            terms.append(sql.SQL('{} {} %s').format(sql.Identifier(rule['column']), comparisons[rule['op']]))
            values.append(query['params'][rule['param']])
        if terms:
            statement += sql.SQL(' WHERE ') + sql.SQL(' AND ').join(terms)
        direction = sql.SQL('DESC') if query['descending'] else sql.SQL('ASC')
        order = [sql.SQL('{} {}').format(sql.Identifier(query['sort']), direction)]
        order.extend(sql.Identifier(c) for c in columns if c != query['sort'])
        statement += sql.SQL(' ORDER BY ') + sql.SQL(',').join(order)
    if sync:
        stamp, key = sql.Identifier(sync['stamp']), sql.Identifier(sync['key'])
        if sync['since']:
            statement += sql.SQL(' WHERE {} >= %s::timestamptz').format(stamp)
            values.append(sync['since'])
        statement += sql.SQL(' ORDER BY {},{}').format(stamp, key)
    statement += sql.SQL(' LIMIT {}').format(sql.Literal(recipes.MAX_ROWS + 1))
    rows = []
    size = 0
    with db.cursor(name='dab_preflight') as cursor:
        cursor.itersize = 64
        cursor.execute(statement, values)
        for record in cursor:
            if len(rows) >= recipes.MAX_ROWS:
                raise ValueError
            for cell in record:
                if cell is None:
                    continue
                if len(cell) > 512 or not cell.isprintable() or cell != cell.strip():
                    raise ValueError
                size += len(cell.encode()) + 1
            if size > recipes.MAX_BYTES:
                raise ValueError
            rows.append(dict(zip(columns, (v or '' for v in record))))
    return rows


def extract(target, credential, table, columns, period, query=None, sync=None):
    # Catalog checks, transaction metadata and every fetch share one read snapshot.
    with connect(target, credential) as db:
        db.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        if sync:
            db.execute("SET LOCAL TIME ZONE 'UTC'")
            db.execute("SET LOCAL DateStyle TO 'ISO, YMD'")
        properties = db.execute("""SELECT current_setting('transaction_isolation'),
            current_setting('transaction_read_only'),current_setting('server_version_num'),
            current_setting('TimeZone')""").fetchone()
        if properties[:2] != ('repeatable read', 'on'):
            raise ValueError
        database = dict(isolation=properties[0], server_version=properties[2], timezone=properties[3])
        schema = _metadata(db, {table: columns})[table]
        types = {c['name']: c['type'] for c in schema}
        if period and types[period['column']] != 'date':
            raise ValueError
        if sync:
            if (
                period
                or query
                or types[sync['stamp']] != 'timestamp with time zone'
                or types[sync['deleted']] != 'boolean'
                or types[sync['key']].split('(')[0]
                not in ('text', 'character varying', 'integer', 'bigint', 'smallint', 'uuid')
            ):
                raise ValueError
            # A current-state feed must have one non-null row per key across all windows.
            invalid = sql.SQL("""SELECT 1 FROM {} GROUP BY {} HAVING count(*)>1 OR
                bool_or({} IS NULL OR {} IS NULL OR {} IS NULL) LIMIT 1""").format(
                sql.Identifier(*table.split('.')),
                *(sql.Identifier(sync[k]) for k in ('key', 'key', 'stamp', 'deleted')),
            )
            if db.execute(invalid).fetchone():
                raise ValueError
            return types, _project(db, table, columns, period, query, sync), database
        return types, _project(db, table, columns, period, query), database
