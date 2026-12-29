"""Verified node logs. Filter on public fields only, and never accept a client path."""

import hmac
import json
import re
from pathlib import Path

from dataforge import env as runtime_env
from dataforge import storage
from dataforge.training import node_logs, node_report

from . import nodes, projects


def _check(ok):
    if not ok:
        raise ValueError('日志验证失败，请检查节点和筛选条件。')


def _lines(folder, key):
    for suffix in ('.log.1', '.log'):
        path = Path(folder) / (key + suffix)
        _check(not path.is_symlink())
        try:
            with path.open('rb') as stream:
                data = stream.read(node_logs.ROTATE + 1)
        except FileNotFoundError:
            continue
        _check(len(data) <= node_logs.ROTATE)
        # The last write may still be incomplete. Re-read it on the next poll.
        for line in data.split(b'\n')[:-1]:
            _check(0 < len(line) <= 2048)
            yield json.loads(line)


def _visible(queue, scope, ctx):
    with queue.open() as db:
        db.execute('BEGIN')
        if not queue.online(db):
            projects._deny()
        token = db.execute('SELECT token FROM worker WHERE id=1').fetchone()[0]
        if scope['personal']:
            rows = db.execute('SELECT id FROM jobs WHERE owner=?', (ctx.training_scope,))
        else:
            rows = db.execute('SELECT id FROM project_jobs WHERE project=?', (scope['id'],))
        return token, {r[0] for r in rows}


def read(ctx, queue, pid, targets, filters):
    _check(set(filters) <= {'node', 'cursor', 'instance', 'job', 'keyword', 'host', 'start', 'end'})
    for k in ('node', 'cursor', 'instance', 'job', 'keyword', 'host'):
        _check(isinstance(filters.get(k, ''), str) and len(filters.get(k, '')) <= 128)
    start, end = filters.get('start', 0), filters.get('end', 1e12)
    _check(type(start) in (float, int) and type(end) in (float, int) and 0 <= start <= end <= 1e12)
    key = filters.get('node')
    _check(isinstance(key, str) and re.fullmatch('[0-9a-f]{32}', key))
    inventory = nodes.listing(ctx, queue, pid, targets)
    current = next((r for r in inventory['nodes'] if r['id'] == key), None)
    if not current or not current['worker'] or current['management'] not in ('verified', 'unbound'):
        projects._deny()
    with storage.connect() as db:
        scope = nodes._scope(ctx, pid, db)
        raw = db.execute('SELECT secret FROM compute_nodes WHERE project=? AND id=?', (pid, key)).fetchone()
        if not raw or not raw[0]:
            projects._deny()
        secret = storage.protect(raw[0], decrypt=True)
    token, jobs = _visible(queue, scope, ctx)
    worker = node_report.signature(secret, ['worker', token])
    records = {}
    for pair in _lines(runtime_env.required('DATAFORGE_NODE_REPORT_DIR'), key):
        _check(isinstance(pair, list) and len(pair) == 2)
        event, sig = pair
        _check(
            isinstance(event, dict)
            and isinstance(sig, str)
            and sig.isascii()
            and hmac.compare_digest(node_report.signature(secret, ['log', event]), sig)
        )
        if event.get('worker') != worker or event.get('job') not in jobs:
            continue
        _check(
            event['node'] == key
            and event['event'] in node_logs.EVENTS
            and type(event['stamp']) is int
            and re.fullmatch('[A-Za-z0-9._:-]{1,128}', event['instance'])
        )
        cursor = storage.digest(sig)
        records[cursor] = dict(
            id=cursor,
            at=event['stamp'] / 1e9,
            job=event['job'],
            event=event['event'],
            host=current['target'] or key,
            instance=event['instance'],
            metrics=node_logs.clean(event['metrics']),
        )
    cursor = filters.get('cursor', '')
    gap = bool(cursor and cursor not in records)
    pending = bool(cursor and not gap)
    items = []
    more = False
    for ident, item in records.items():
        if pending:
            pending = ident != cursor
            continue
        if len(items) >= 50:
            more = True
            break
        cursor = ident
        if not start <= item['at'] <= end:
            continue
        if any(filters.get(k) and filters[k] != item[k] for k in ('host', 'job', 'instance')):
            continue
        if filters.get('keyword', '').casefold() not in json.dumps(item).casefold():
            continue
        items.append(item)
    if not any(r['id'] == key and r['worker'] for r in nodes.listing(ctx, queue, pid, targets)['nodes']):
        projects._deny()
    return dict(items=items, cursor=cursor, gap=gap, more=more)
