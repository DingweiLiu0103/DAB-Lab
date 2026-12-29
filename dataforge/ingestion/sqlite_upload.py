"""Read one ordinary table from a frozen SQLite upload inside the bounded worker."""

import base64
import math
import re
import sqlite3
from contextlib import closing, contextmanager

from dataforge.training import recipes


@contextmanager
def open_snapshot(raw):
    if not raw.startswith(b'SQLite format 3\0') or raw[18:20] != b'\x01\x01':
        raise ValueError('请上传完整、已关闭且不依赖 WAL 的 SQLite 数据库。')
    with closing(sqlite3.connect(':memory:')) as db:
        db.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
        db.setconfig(sqlite3.SQLITE_DBCONFIG_TRUSTED_SCHEMA, False)
        db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1024 * 1024)
        db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 65536)
        db.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 256)
        db.deserialize(raw)
        db.execute('PRAGMA temp_store=MEMORY')
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        yield db


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def cell(value, types):
    if value is None:
        types.add('null')
        return ''
    if isinstance(value, bytes) or (isinstance(value, float) and not math.isfinite(value)):
        raise ValueError('暂不支持二进制列或非有限数值。')
    types.add({str: 'text', int: 'integer', float: 'real'}[type(value)])
    return str(value)


def extract(encoded, table):
    try:
        with open_snapshot(base64.b64decode(encoded, validate=True)) as db:
            tables = {}
            for name, sql in db.execute(
                "SELECT name,sql FROM sqlite_schema WHERE type='table' AND name NOT GLOB 'sqlite_*' ORDER BY name LIMIT 33"
            ):
                if not re.match(r'CREATE\s+TABLE\s', sql, re.I):
                    raise ValueError('请移除虚拟表后再上传。')
                if not name.isprintable() or not 1 <= len(name) <= 80:
                    raise ValueError('表名应为 1–80 个可打印字符。')
                tables[name] = True
            if not tables or len(tables) > 32:
                raise ValueError('数据库须有 1–32 张普通表。')
            if table is None:
                return list(tables)
            if not isinstance(table, str) or table not in tables:
                raise ValueError('请选择已上传文件中的普通表。')
            columns = list(
                db.execute('SELECT name,pk,hidden FROM pragma_table_xinfo(?) ORDER BY cid', (table,))
            )
            if not 1 <= len(columns) <= recipes.MAX_COLUMNS or any(c[2] for c in columns):
                raise ValueError('请使用 1–129 列且无生成列的普通表。')
            names = [recipes.field(c[0]) for c in columns]
            if len(set(names)) != len(names):
                raise ValueError('列名不能重复。')
            without = db.execute(
                "SELECT wr FROM pragma_table_list WHERE schema='main' AND name=?", (table,)
            ).fetchone()[0]
            if without:
                order = [c[0] for c in sorted(columns, key=lambda c: c[1]) if c[1]]
            else:
                shadowed = {c[0].lower() for c in columns}
                order = [key for key in ('rowid', '_rowid_', 'oid') if key not in shadowed][:1]
            if not order:
                raise ValueError('缺少可用的稳定排序列。')

            def authorize(op, first, second, schema, trigger):
                allowed = op == sqlite3.SQLITE_SELECT or (
                    op == sqlite3.SQLITE_READ and schema == 'main' and first == table and trigger is None
                )
                return sqlite3.SQLITE_OK if allowed else sqlite3.SQLITE_DENY

            db.set_authorizer(authorize)
            ordering = ','.join(map(quote, order))
            cur = db.execute(
                f'SELECT * FROM main.{quote(table)} ORDER BY {ordering} LIMIT ?', (recipes.MAX_ROWS + 1,)
            )
            rows = []
            types = {n: set() for n in names}
            while page := cur.fetchmany(256):
                if len(rows) + len(page) > recipes.MAX_ROWS:
                    raise ValueError('表格最多 20,000 行。')
                for row in page:
                    rows.append([cell(v, types[n]) for n, v in zip(names, row, strict=True)])
            return dict(
                table=table,
                order=order,
                types={k: sorted(v) for k, v in types.items()},
                csv=recipes.csv_bytes(names, rows).decode(),
            )
    except (sqlite3.Error, UnicodeError, TypeError, AttributeError):
        raise ValueError('SQLite 表不可用，请检查完整性、列类型与大小。') from None
