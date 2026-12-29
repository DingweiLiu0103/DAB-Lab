"""Resume durable receipts without ever issuing remote writes."""

import logging
import sqlite3
import threading
import time

from dataforge import storage as s

from . import dolphin, ledger, native


def reconcile(bridge, allowed, stopping=lambda: False):
    try:
        native.receive(bridge, allowed, stopping)
    except (ValueError, OSError):
        logging.warning('海豚原生实例待核对，保留交付记录')
    for row in ledger.pending():
        if stopping():
            return

        def authorize():
            if stopping() or not allowed(row['actor']):
                raise ValueError('管理员授权已变化，请人工核对')
            bridge._flow(row['workflow'], row['version'])

        try:
            authorize()
            bridge.dispatch(dict(action='refresh', id=row['id']), row['actor'], authorize)
        except (ValueError, TypeError, KeyError) as error:
            count = row.get('check_errors', 0) + 1
            transient = isinstance(error, dolphin.Unavailable)
            if stopping():
                return
            # A read-only outage can outlast a Web restart. Back off without
            # losing the receipt or sending a second start/stop request.
            retry_at = int(time.time()) + min(120, 2 ** min(count, 7)) if transient and count > 1 else 0
            row.update(
                retry_at=retry_at,
                checked_at=s.now(),
                check_errors=count,
                check_error=str(error) if isinstance(error, ValueError) else '无法确认海豚响应',
                suspended=not transient,
            )
            try:
                ledger.update(row)
            except ledger.Changed:
                pass


def start(bridge, accounts):
    stop = threading.Event()

    def allowed(actor):
        with accounts.open() as db:
            admin = accounts.account(db)
            return bool(admin and actor == admin[0])

    def loop():
        while not stop.wait(2):
            try:
                reconcile(bridge, allowed, stop.is_set)
            except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
                logging.warning('ETL 后台核对暂时不可用，稍后继续')

    thread = threading.Thread(target=loop, name='etl-reconcile', daemon=True)
    thread.start()

    def close():
        stop.set()
        thread.join(12)

    return close
