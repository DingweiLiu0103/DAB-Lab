"""Check ordinary SQLite tables and columns without reading their contents."""

import sqlite3


def require_tables(db, required):
    tables = {row[1] for row in db.execute('PRAGMA main.table_list') if row[2] == 'table'}
    for table, fields in required.items():
        if table not in tables:
            raise sqlite3.DatabaseError('invalid_schema')
        # Only fixed table names from the preflight definitions reach this query.
        columns = {row[1] for row in db.execute(f'PRAGMA main.table_xinfo({table})') if not row[6]}
        if not fields <= columns:
            raise sqlite3.DatabaseError('invalid_schema')
