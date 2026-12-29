"""Single-use local operator reviews. The journal lives beside the operator-owned registry."""

import hashlib
import json
import os
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager


@contextmanager
def journal(path):
    with closing(sqlite3.connect(path.with_suffix('.reviews.sqlite'))) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS reviews(
            token TEXT PRIMARY KEY,created REAL,actor TEXT,plan TEXT,status TEXT,updated REAL)""")
        yield db


def fingerprint(value):
    return hashlib.sha256(value.encode()).hexdigest()


def actor():
    if hasattr(os, 'getuid'):
        return str(os.getuid())
    return os.environ.get('USERDOMAIN', '') + '\\' + os.environ.get('USERNAME', '')


def issue(path, plan):
    code = secrets.token_hex(16)
    now = time.time()
    with journal(path) as db:
        db.execute(
            "INSERT INTO reviews VALUES(?,?,?,?,'pending',?)",
            (fingerprint(code), now, actor(), json.dumps(plan, sort_keys=True), now),
        )
    return dict(plan, confirm=code, expires=now + 90)


@contextmanager
def reviewed(path, plan, confirm):
    key = fingerprint(confirm)
    now = time.time()
    with journal(path) as db:
        count = db.execute(
            """UPDATE reviews SET status='requested',updated=?
            WHERE token=? AND created BETWEEN ? AND ? AND actor=? AND plan=? AND status='pending'""",
            (now, key, now - 90, now, actor(), json.dumps(plan, sort_keys=True)),
        ).rowcount
        if not count:
            raise ValueError('目标或任务已变化，或确认已失效，请重新预览')
    result = 'unknown'
    try:
        yield
        result = 'completed'
    finally:
        with journal(path) as db:
            db.execute("UPDATE reviews SET status=?,updated=? WHERE token=?", (result, time.time(), key))
