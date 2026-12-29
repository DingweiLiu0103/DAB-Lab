"""Read only heartbeat and terminal status metadata from the optional training queue."""

import shutil
import sqlite3
import time
from contextlib import closing

from dataforge import storage
from dataforge.training.queue import LEASE

MIN_FREE = 1024**3
FAILURES = 3


def sample(training):
    """Missing evidence cannot clear an alert. Never create a disconnected jobs.sqlite."""
    paths = [storage.DATA]
    issues = {}
    jobs = []
    if training is not None:
        paths.append(training.path.parent)
        uri = training.path.resolve().as_uri() + '?mode=ro'
        try:
            with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
                db.execute('BEGIN')
                online = db.execute('SELECT 1 FROM worker WHERE seen>?', (time.time() - LEASE,))
                issues['training_offline'] = not online.fetchone()
                # The queue holds at most 50 jobs. Ignore cancellation and unconfirmed outcomes.
                for table, offset in (('jobs', 0), ('project_jobs', 1)):
                    if not db.execute("SELECT 1 FROM sqlite_schema WHERE name=?", (table,)).fetchone():
                        continue
                    jobs.extend(
                        db.execute(
                            f"""SELECT finished, rowid*2+?, status FROM {table}
                        WHERE finished IS NOT NULL AND status IN ('failed','done')""",
                            (offset,),
                        )
                    )
                jobs.sort()
        except sqlite3.Error:
            issues['training_offline'] = True

    free = []
    for path in paths:
        try:
            free.append(shutil.disk_usage(path).free)
        except OSError:
            continue
    if any(value < MIN_FREE for value in free):
        issues['low_disk'] = True
    elif len(free) == len(paths):
        issues['low_disk'] = False
    return issues, jobs


def _delivery(db, at):
    """Only terminal attempts count towards the failure streak of a pinned flow."""
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='etl_runs'").fetchone():
        return {}
    waiting, overdue = db.execute(
        """
        SELECT count(*),coalesce(max(julianday(?) - julianday(json_extract(record,'$.created_at'))),0)
        FROM etl_runs WHERE json_extract(record,'$.state')
            IN ('unknown','pending','running','paused','stopping','invalid')""",
        (at,),
    ).fetchone()
    failed = db.execute(
        """
        WITH terminal AS (
            SELECT json_extract(record,'$.state') AS outcome,
                json_extract(record,'$.binding') AS flow,
                row_number() OVER (PARTITION BY json_extract(record,'$.binding')
                    ORDER BY json_extract(record,'$.updated_at') DESC, rowid DESC) AS recent
            FROM etl_runs WHERE json_extract(record,'$.state') IN ('failed','conflict','ready')
        )
        SELECT 1 FROM terminal WHERE recent<=? AND outcome!='ready'
            GROUP BY flow HAVING count(*)=? LIMIT 1""",
        (FAILURES, FAILURES),
    ).fetchone()
    return dict(etl_overdue=overdue >= 1 / 24, etl_backlog=waiting >= 10, etl_failures=bool(failed))


def transitions(db, at, issues, jobs):
    """Update the active set and its notification history in the same transaction."""
    db.execute('CREATE TABLE IF NOT EXISTS platform_alerts(code TEXT PRIMARY KEY, since TEXT NOT NULL)')
    db.execute("""CREATE TABLE IF NOT EXISTS platform_training_cursor(
        id INTEGER PRIMARY KEY CHECK(id=1), finished REAL, position INTEGER, failures INTEGER)""")

    def transition(code, active):
        if active:
            changed = db.execute('INSERT OR IGNORE INTO platform_alerts VALUES(?,?)', (code, at))
        else:
            changed = db.execute('DELETE FROM platform_alerts WHERE code=?', (code,))
        if changed.rowcount:
            events.append(('alert.open' if active else 'alert.recover', code))

    events = []
    for code, active in (issues | _delivery(db, at)).items():
        transition(code, active)

    # The cursor survives deletion and restart. Re-reading one failed job must
    # neither count it twice nor turn a deleted job into a successful recovery.
    cursor = db.execute('SELECT finished,position,failures FROM platform_training_cursor').fetchone()
    last, pos, failures = cursor or (0, 0, 0)
    for finished, position, status in jobs:
        if (finished, position) <= (last, pos):
            continue
        last, pos = finished, position
        failures = failures + 1 if status == 'failed' else 0
        if failures == FAILURES or not failures:
            transition('repeated_failures', failures == FAILURES)
    if jobs and (not cursor or tuple(cursor) != (last, pos, failures)):
        db.execute('INSERT OR REPLACE INTO platform_training_cursor VALUES(1,?,?,?)', (last, pos, failures))
    return events
