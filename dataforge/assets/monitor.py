"""Per-version online request windows and optional, one-use delayed feedback."""

import hashlib
import json
import math
from time import time as now
from uuid import uuid4

from dataforge import storage
from dataforge.platform import audit
from dataforge.training.catalog import CATALOG

WINDOW = 20
CATEGORY_LIMIT = 32
LABEL_WINDOW = 10
TTL = 7 * 86400
FIELDS = {
    'monitor': {'id'},
    'feedback': {'id', 'receipt', 'confirmed', 'label'},
    'track': {'generation', 'columns', 'rows', 'confirmed'},
}


def _init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS serving_metrics(
      project TEXT,version TEXT,payload TEXT,PRIMARY KEY(project,version))""")
    db.execute("""CREATE TABLE IF NOT EXISTS serving_receipts(
      id TEXT PRIMARY KEY,project TEXT,version TEXT,created REAL,payload TEXT)""")
    db.execute('DELETE FROM serving_receipts WHERE created<=?', (now() - TTL,))


def forget(db, pid, key):
    _init(db)
    for table in ('serving_metrics', 'serving_receipts'):
        db.execute(f'DELETE FROM {table} WHERE project=? AND version=?', (pid, key))


def _window():
    return dict(
        start=now(),
        requests=0,
        errors=0,
        rows=0,
        latency_ms=0,
        max_ms=0,
        cpu_seconds=0,
        unmetered=0,
        cells=0,
        missing=0,
        bins={},
    )


def _read(db, pid, key):
    _init(db)
    row = db.execute(
        'SELECT payload FROM serving_metrics WHERE project=? AND version=?', (pid, key)
    ).fetchone()
    if row:
        return json.loads(row[0])
    return dict(
        total=_window(),
        current=_window(),
        last=None,
        reference=None,
        alerts=[],
        events=[],
        labels=0,
        accuracy=None,
        mae=None,
        loss=0,
        recent_loss=0,
        scale=0,
        cost=None,
    )


def _save(db, pid, key, state):
    db.execute(
        'INSERT OR REPLACE INTO serving_metrics VALUES(?,?,?)', (pid, key, json.dumps(state, allow_nan=False))
    )


def _signal(state, code, active):
    alerts = state['alerts']
    if (code in alerts) == active:
        return
    if active:
        alerts.append(code)
    else:
        alerts.remove(code)
    state['events'] = (
        state['events'] + [dict(at=now(), code=code, state='open' if active else 'recovered')]
    )[-40:]


def _bin(value):
    if value is None or isinstance(value, str) and not value.strip():
        return 'missing'
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return 'text'
    if not math.isfinite(number):
        return 'invalid'
    if number == 0:
        return 'zero'
    return ('-' if number < 0 else '+') + str(max(-4, min(12, math.floor(math.log10(abs(number))))))


def _profile(w, rows, category_key):
    if not isinstance(rows, list) or len(rows) > 500:
        return
    for row in rows:
        if not isinstance(row, list):
            continue
        w['rows'] += 1
        for i, v in enumerate(row[:128]):
            bucket = _bin(v)
            if bucket == 'text' and isinstance(v, str):
                categories = w.setdefault('categories', {})
                values = categories.setdefault(str(i), {})
                if values is not None:
                    token = hashlib.blake2b(
                        v.strip().encode('utf8', errors='replace'),
                        key=category_key,
                        person=bytes([i]),
                        digest_size=12,
                    ).hexdigest()
                    if token not in values and len(values) >= CATEGORY_LIMIT:
                        categories[str(i)] = None
                    else:
                        values[token] = values.get(token, 0) + 1
            bins = w['bins'].setdefault(str(i), {})
            bins[bucket] = bins.get(bucket, 0) + 1
            w['cells'] += 1
            w['missing'] += bucket == 'missing'


def _distance(a, b):
    left, right = sum(a.values()), sum(b.values())
    return sum(abs(a.get(k, 0) * right - b.get(k, 0) * left) for k in a.keys() | b.keys()) / (
        2 * left * right
    )


def _distribution(window):
    # An old partial window has only aggregate text counts. Never mix the two formats.
    result = {}
    for col, counts in window['bins'].items():
        categories = window.get('categories', {}).get(col)
        if categories and sum(categories.values()) == counts.get('text'):
            result[col] = {**{k: v for k, v in counts.items() if k != 'text'}, **categories}
    return result


def _drift(state, window):
    numeric = state['reference']
    fine = _distribution(window)
    if 'category_reference' not in state and not window['errors'] and 'missing' not in state['alerts']:
        # Keep the established numeric baseline while older text windows age out.
        if all(
            'text' not in counts
            or col in window.get('categories', {})
            and (col in fine or window['categories'][col] is None)
            for col, counts in window['bins'].items()
        ):
            state['category_reference'] = fine
    original = state.get('category_reference', {})
    distances = {}
    coarse = []
    for col, left in numeric.items():
        right = window['bins'][col]
        if col in original and col in fine:
            left, right = original[col], fine[col]
        elif 'text' in left or 'text' in right:
            coarse.append(int(col) + 1)
        distances[int(col) + 1] = _distance(left, right)
    window['distance'] = max(distances.values())
    window['drift_columns'] = sorted(k for k, v in distances.items() if v >= 0.3)
    window['coarse_columns'] = sorted(coarse)
    _signal(state, 'drift', bool(window['drift_columns']))


def _stats(w):
    period = max(0.001, w.get('end', now()) - w['start'])
    return dict(
        {k: v for k, v in w.items() if k != 'categories'},
        requests_per_second=w['requests'] / period,
        average_ms=w['latency_ms'] / max(1, w['requests']),
        missing_rate=w['missing'] / w['cells'] if w['cells'] else None,
    )


def observe(db, pid, key, rows, ok, ms, cpu):
    state = _read(db, pid, key)
    w = state['current']
    if 'category_key' not in state:
        state['category_key'] = uuid4().hex
    _profile(w, rows, bytes.fromhex(state['category_key']))
    total = state['total']
    total['rows'] += len(rows) if isinstance(rows, list) and len(rows) <= 500 else 0
    for x in (total, w):
        x['requests'] += 1
        x['errors'] += not ok
        x['latency_ms'] += ms
        x['max_ms'] = max(x['max_ms'], ms)
        x['cpu_seconds'] += cpu or 0
        x['unmetered'] += cpu is None
    if w['requests'] == WINDOW:
        w['end'] = now()
        _signal(state, 'errors', w['errors'] >= 2)
        if w['cells']:
            _signal(state, 'missing', w['missing'] / w['cells'] >= 0.1)
            if state['reference'] is None and not w['errors'] and 'missing' not in state['alerts']:
                state['reference'] = w['bins']
            reference = state['reference']
            if reference and reference.keys() == w['bins'].keys():
                _drift(state, w)
        state['last'] = _stats(w)
        state['current'] = _window()
    _save(db, pid, key, state)


def summary(db, pid, key):
    data = _read(db, pid, key)
    result = {k: data[k] for k in ('last', 'alerts', 'events', 'accuracy', 'mae', 'labels', 'cost')}
    total = _stats(data['total'])
    for k in ('bins', 'missing_rate', 'missing', 'cells'):
        total.pop(k)
    return dict(result, version=key, total=total, current=_stats(data['current']))


def parse_label(task, label):
    if task == 'classification':
        if not isinstance(label, str) or not label.strip() or len(label) > 128:
            raise ValueError('请填写分类标签。')
        return label
    else:
        if isinstance(label, str) and len(label) <= 64:
            try:
                label = float(label)
            except ValueError:
                raise ValueError('请填写数值标签。') from None
        if type(label) not in (float, int) or not -1e12 <= label <= 1e12:
            raise ValueError('请填写有限数值标签。')
        return label


def score(db, pid, key, task, prediction, label):
    state = _read(db, pid, key)
    label = parse_label(task, label)
    classification = task == 'classification'
    if classification:
        loss = int(str(prediction) != label)
    else:
        loss = abs(label - prediction)
        state['scale'] += abs(label)
    state['loss'] += loss
    state['recent_loss'] += loss
    state['labels'] += 1
    mean = state['loss'] / state['labels']
    if classification:
        state['accuracy'] = 1 - mean
    else:
        state['mae'] = mean
    if state['labels'] % LABEL_WINDOW == 0:
        threshold = 0.2 * (LABEL_WINDOW if classification else state['scale'])
        _signal(state, 'quality', state['recent_loss'] > threshold)
        state['recent_loss'] = state['scale'] = 0
    _save(db, pid, key, state)


def issue(db, pid, key, payload, result):
    _init(db)
    if 'prediction' not in result['rows'][0]:
        return
    if db.execute('SELECT count(*) FROM serving_receipts WHERE project=?', (pid,)).fetchone()[0] >= 2000:
        raise ValueError('项目待回填数量已达上限。')
    token = uuid4().hex
    cfg = db.execute('SELECT config FROM retained_models WHERE project=? AND id=?', (pid, key)).fetchone()
    task = CATALOG[json.loads(cfg[0])['algorithm']]['task']
    item = dict(task=task, prediction=result['rows'][0]['prediction'], digest=storage.digest(payload))
    db.execute(
        'INSERT INTO serving_receipts VALUES(?,?,?,?,?)',
        (token, pid, key, now(), storage.protect(json.dumps(item))),
    )
    result.update(receipt=token, task=task)


def receipt(db, pid, key, token):
    _init(db)
    if not isinstance(token, str) or len(token) != 32:
        raise ValueError('请核对预测回执。')
    row = db.execute(
        'SELECT created,payload FROM serving_receipts WHERE project=? AND version=? AND id=?',
        (pid, key, token),
    ).fetchone()
    if not row:
        raise ValueError('回执不匹配、已使用或已过期。')
    return dict(json.loads(storage.protect(row[1], decrypt=True)), created=row[0])


def feedback(ctx, db, jobs, pid, key, body):
    if body['confirmed'] is not True:
        raise ValueError('请明确确认回填。')
    token = body['receipt']
    item = receipt(jobs, pid, key, token)
    score(jobs, pid, key, item['task'], item['prediction'], body['label'])
    jobs.execute('DELETE FROM serving_receipts WHERE id=?', (token,))
    audit.record(ctx, 'annotation.label', project=pid, target=key, version='feedback', db=db)
    return summary(jobs, pid, key)
