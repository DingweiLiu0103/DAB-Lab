"""Workspace approval ledger for a trusted, separately launched offline LoRA worker."""

import json
import math
import re
import time
from uuid import uuid4

from dataforge import storage
from dataforge.platform import audit
from dataforge.web.auth import Denied

SCHEMA = """CREATE TABLE IF NOT EXISTS sft_runs(
    id TEXT PRIMARY KEY, status TEXT NOT NULL, revision TEXT NOT NULL,
    token TEXT, details TEXT NOT NULL, trials TEXT)"""
PAGE = 25
HEX = re.compile('[0-9a-f]{64}')


def today():
    return storage.now()[:10]


def _require(ok):
    if not ok:
        raise ValueError('请核对微调作业、授权期限和当前阶段。')


def _view(row):
    return dict(json.loads(row['details']), run=row['id'], revision=row['revision'], status=row['status'])


def _read(db, run):
    _require(isinstance(run, str) and HEX.fullmatch(run))
    row = db.execute('SELECT id,status,revision,token,details FROM sft_runs WHERE id=?', (run,)).fetchone()
    _require(row is not None)
    return row


def stage(record, image, expires):
    """Only called by the operator after revalidating a registered local input set."""
    run = record['run']
    _require(HEX.fullmatch(run) and HEX.fullmatch(image) and expires >= today())
    details = dict(
        inputs=record['inputs'],
        image=image,
        expires=expires,
        plan=record['plan'],
        samples={part: record['data'][part]['examples'] for part in ('train', 'validation', 'test')},
        test_sha256=record['data']['test']['sha256'],
    )
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute(SCHEMA)
        previous = db.execute('SELECT details FROM sft_runs WHERE id=?', (run,)).fetchone()
        if previous:
            saved = json.loads(previous[0])
            _require(all(saved[k] == v for k, v in details.items()))
        else:
            _require(db.execute('SELECT count(*) FROM sft_runs').fetchone()[0] < 200)
            details.update(changed=storage.now(), phase='train')
            db.execute(
                "INSERT INTO sft_runs VALUES(?,'ready',?,NULL,?,NULL)",
                (run, uuid4().hex, json.dumps(details)),
            )
        return _view(_read(db, run))


def _update(db, row, status, token=None, trials=None, **changes):
    details = dict(json.loads(row['details']), changed=storage.now(), **changes)
    db.execute(
        'UPDATE sft_runs SET status=?,revision=?,token=?,details=?,trials=? WHERE id=?',
        (
            status,
            uuid4().hex,
            token,
            json.dumps(details, allow_nan=False),
            json.dumps(trials, allow_nan=False) if trials is not None else None,
            row['id'],
        ),
    )
    return _view(_read(db, row['id']))


def report_index(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sft_runs'").fetchone():
        return []
    reports = []
    for row in db.execute("SELECT id,details FROM sft_runs WHERE status='completed'"):
        details = json.loads(row['details'])
        scores = details['comparison']
        reports.append(
            dict(
                id=row['id'],
                adapter=details['adapter'],
                changed=details['changed'],
                count=details['samples']['test'],
                base=scores['base']['passed'],
                adapted=scores['adapted']['passed'],
            )
        )
    return reports


def _analysis(view, raw):
    """Project only frozen outcomes into the common report, without creating runnable experiments."""
    from dataforge.reports.analysis_report import build_report

    trials = _trials(view, json.loads(raw))
    dataset = dict(
        id=view['test_sha256'],
        name='LoRA 独立题集',
        source='sft-holdout',
        tasks=[dict(id=str(item['id'])) for item in trials],
    )
    models = []
    results = []
    for role, label, version in [('base', '基座', view['inputs']), ('adapted', 'LoRA', view['adapter'])]:
        scores = view['comparison'][role]
        _require(
            sum(item[role] for item in trials) == scores['passed']
            and math.isclose(sum(item[role + '_ms'] for item in trials) / len(trials), scores['latency_ms'])
        )
        models.append(dict(id=role, model=role, name=label, version=version[:12], price_configured=False))
        results.extend(
            dict(
                dataset_id=dataset['id'],
                task_id=str(item['id']),
                model_id=role,
                repeat=0,
                status='completed',
                passed=item[role],
                seconds=item[role + '_ms'] / 1000,
                usage_known=False,
                cost=None,
            )
            for item in trials
        )
    experiment = dict(
        id=view['run'],
        status='completed',
        models=models,
        results=results,
        config=dict(architecture='text', repeats=1, max_tokens=32, temperature=0),
        grading_kind='sft-exact',
        protocol_hash=view['image'],
        manifest=dict(protocol='sft-greedy-v1', datasets=[dataset]),
    )
    report = build_report([experiment], 'base')
    for model in report['groups'][0]['models']:
        role = model['model_id']
        model['gpu_bytes'] = view['comparison'][role]['gpu_bytes']
        for q in model['questions']:
            q['latency_ms'] = trials[int(q['task_id']) - 1][role + '_ms']
    report['sft'] = {k: view[k] for k in ('run', 'inputs', 'adapter', 'test_sha256', 'image', 'changed')}
    return report


# A service is a temporary local stdio session. Never persist prompts, responses or a default route.
SERVICE_SECONDS = 900


def _session(db, row, service=None, token=None):
    details = json.loads(row['details'])
    if service is None:
        details.pop('service', None)
    else:
        details['service'] = service
    db.execute(
        'UPDATE sft_runs SET details=?,revision=?,token=? WHERE id=?',
        (json.dumps(details), uuid4().hex, token, row['id']),
    )
    return _view(_read(db, row['id']))


def _active(view):
    return (
        view['status'] == 'completed'
        and not view.get('archived')
        and view['expires'] >= today()
        and time.time() < view['service']['until']
    )


def _require_idle(db):
    # Release expired reservations only. An actual worker must still acknowledge shutdown.
    db.execute(
        """UPDATE sft_runs SET details=json_remove(details,'$.service'),revision=lower(hex(randomblob(16)))
                  WHERE token IS NULL AND json_extract(details,'$.service.mode')='approved'
                  AND (json_extract(details,'$.service.until')<=? OR json_extract(details,'$.expires')<?)""",
        (time.time(), today()),
    )
    _require(
        not db.execute("""SELECT 1 FROM sft_runs WHERE status IN ('running','cancelling')
                                OR json_type(details,'$.service') IS NOT NULL""").fetchone()
    )


def _service_action(db, row, view, action):
    service = view.get('service')
    if action == 'serve':
        _require(
            service is None
            and view['status'] == 'completed'
            and not view.get('archived')
            and view['expires'] >= today()
            and view['plan']['gpu_mib'] == 0
        )
        _require_idle(db)
        return _session(db, row, dict(mode='approved', until=int(time.time()) + SERVICE_SECONDS))
    _require(service is not None)
    if action == 'stop':
        return _session(db, row)
    source, target = ('base', 'adapted') if action == 'promote' else ('adapted', 'base')
    _require(_active(view) and row['token'] and service['mode'] == source)
    return _session(db, row, dict(service, mode=target), row['token'])


def claim_service(run, image, revision):
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = _read(db, run)
        view = _view(row)
        _require(
            view['revision'] == revision
            and view['image'] == image
            and view.get('service', {}).get('mode') == 'approved'
            and _active(view)
        )
        token = uuid4().hex
        state = _session(db, row, dict(view['service'], mode='starting'), token)
        return dict(state, token=token)


def ready_service(job):
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = _read(db, job['run'])
        view = _view(row)
        _require(row['token'] == job['token'] and view['revision'] == job['revision'] and _active(view))
        _session(db, row, dict(view['service'], mode='base'), job['token'])


def service_route(job):
    with storage.connect() as db:
        row = _read(db, job['run'])
        view = _view(row)
        if row['token'] != job['token'] or not _active(view):
            return None
        return view['service']['mode'], view['revision']


def close_service(job):
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = _read(db, job['run'])
        if row['token'] == job['token']:
            _session(db, row)


def request(ctx, body, *, current):
    if not ctx.full_access:
        raise Denied(403, '仅完整管理员可核对微调作业。')
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if not current():
            raise Denied(403, '管理员会话已失效。')
        db.execute(SCHEMA)
        if body == {'action': 'list'}:
            return dict(
                jobs=[
                    _view(row)
                    for row in db.execute(
                        'SELECT id,status,revision,details FROM sft_runs ORDER BY rowid DESC'
                    )
                ],
                today=today(),
            )
        row = _read(db, body.get('run'))
        view = _view(row)
        action = body.get('action')
        if action == 'analysis':
            _require(set(body) == {'action', 'run'} and view['status'] == 'completed')
            raw = db.execute('SELECT trials FROM sft_runs WHERE id=?', (row['id'],)).fetchone()[0]
            db.commit()  # Release the writer before computing paired bootstrap intervals.
            return _analysis(view, raw)
        if action == 'report':
            offset = body.get('offset')
            _require(
                set(body) == {'action', 'run', 'offset'}
                and type(offset) is int
                and view['status'] == 'completed'
                and 0 <= offset < view['samples']['test']
            )
            raw = db.execute('SELECT trials FROM sft_runs WHERE id=?', (row['id'],)).fetchone()[0]
            total = view['samples']['test']
            return dict(
                trials=json.loads(raw)[offset : offset + PAGE],
                offset=offset,
                total=total,
                next_offset=offset + PAGE if offset + PAGE < total else None,
                previous_offset=max(0, offset - PAGE) if offset else None,
            )
        _require(set(body) == {'action', 'run', 'revision', 'confirmed'} and body['confirmed'] is True)
        if body['revision'] != row['revision']:
            raise Denied(409, '微调作业已变化，请刷新后重新核对。')
        if action in ('serve', 'promote', 'rollback', 'stop'):
            result = _service_action(db, row, view, action)
        elif action in ('archive', 'restore'):
            _require('service' not in view)
            archive = action == 'archive'
            _require(
                view.get('adapter')
                and row['status'] in ('trained', 'completed', 'failed', 'cancelled')
                and view.get('archived', False) != archive
                and (archive or view['expires'] >= today())
            )
            # Preserve the evaluation timestamp and every trial across archive/restore.
            details = dict(json.loads(row['details']), archived=archive)
            db.execute(
                'UPDATE sft_runs SET details=?,revision=? WHERE id=?',
                (json.dumps(details), uuid4().hex, row['id']),
            )
            result = _view(_read(db, row['id']))
        elif action == 'cancel':
            _require(row['status'] in ('queued', 'running'))
            status = 'cancelled' if row['status'] == 'queued' else 'cancelling'
            result = _update(db, row, status, token=row['token'])
        else:
            _require(
                not view.get('archived')
                and action == view['phase']
                and view['expires'] >= today()
                and row['status'] in ('ready', 'trained', 'failed', 'cancelled')
            )
            result = _update(db, row, 'queued')
        audit.record(ctx, 'sft.' + action, target=row['id'], version=result['revision'], db=db)
        return result


def adapter_snapshot(run, image):
    """Read the digest held by this workspace, never from an operator-supplied adapter path."""
    with storage.connect() as db:
        view = _view(_read(db, run))
    _require(
        view['image'] == image
        and view['phase'] == 'compare'
        and view['expires'] >= today()
        and HEX.fullmatch(view.get('adapter', ''))
    )
    return view


def claim(run, image, phase):
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = _read(db, run)
        view = _view(row)
        _require(
            row['status'] == 'queued'
            and not view.get('archived')
            and view['phase'] == phase
            and view['image'] == image
            and view['expires'] >= today()
        )
        _require_idle(db)
        token = uuid4().hex
        return dict(_update(db, row, 'running', token=token), token=token)


def cancellation(run, image):
    """Identify the exact pending cancellation. Do not consume it until the engine confirms absence."""
    with storage.connect() as db:
        row = _read(db, run)
        _require(row['status'] == 'cancelling' and _view(row)['image'] == image)
        _require(isinstance(row['token'], str) and re.fullmatch('[0-9a-f]{32}', row['token']))
        return dict(run=run, token=row['token'])


def stopping(job):
    with storage.connect() as db:
        row = _read(db, job['run'])
        return row['status'] != 'running' or row['token'] != job['token']


def _number(value):
    _require(type(value) in (float, int) and 0 <= value < 1e18 and math.isfinite(value))
    return value


def _training(view, raw, adapter):
    _require(
        isinstance(adapter, str) and HEX.fullmatch(adapter) and raw['steps'] == view['plan']['max_steps']
    )
    _require(all(raw[k] is True for k in ('frozen', 'updated', 'rollback', 'reloaded')))
    _require(all(raw[k]['samples'] == view['samples'][k] for k in ('train', 'validation')))
    return dict(
        adapter=adapter,
        phase='compare',
        training=dict(
            steps=raw['steps'],
            first_loss=_number(raw['first_loss']),
            last_loss=_number(raw['last_loss']),
            validation_loss=_number(raw['validation']['loss']),
            seconds=_number(raw['seconds']),
            gpu_bytes=None if raw['gpu_bytes'] is None else _number(raw['gpu_bytes']),
        ),
    )


def _comparison(view, raw):
    count = view['samples']['test']
    _require(
        raw['adapter'] == view['adapter']
        and raw['test_sha256'] == view['test_sha256']
        and raw['decoding'] == 'greedy'
        and raw['max_new_tokens'] == 32
    )
    trials = _trials(view, raw['trials'])
    return dict(comparison=_summary(raw, trials, count), trials=trials)


def _trials(view, items):
    _require(isinstance(items, list) and len(items) == view['samples']['test'])
    trials = []
    for n, item in enumerate(items, 1):
        _require(item['id'] == n and type(item['base']) is bool and type(item['adapted']) is bool)
        trials.append(
            dict(
                id=n,
                base=item['base'],
                adapted=item['adapted'],
                base_ms=_number(item['base_ms']),
                adapted_ms=_number(item['adapted_ms']),
            )
        )
    return trials


def _summary(raw, trials, count):
    summary = {}
    for key in ('base', 'adapted'):
        values = raw[key]
        passed = sum(item[key] for item in trials)
        latency = sum(item[key + '_ms'] for item in trials) / count
        _require(
            values['samples'] == count
            and values['passed'] == passed
            and values['cost'] is None
            and math.isclose(_number(values['latency_ms']), latency)
        )
        summary[key] = dict(
            passed=passed,
            latency_ms=latency,
            gpu_bytes=None if values['gpu_bytes'] is None else _number(values['gpu_bytes']),
        )
    return summary


def finish(job, raw, adapter=None):
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = _read(db, job['run'])
        _require(row['status'] in ('running', 'cancelling') and row['token'] == job['token'])
        if row['status'] == 'cancelling':
            return _update(db, row, 'cancelled')
        if raw is None:
            return _update(db, row, 'failed')
        view = _view(row)
        _require(
            view['expires'] >= today()
            and raw['run'] == row['id']
            and raw['image'] == view['image']
            and raw['device'] == ('cuda' if view['plan']['gpu_mib'] else 'cpu')
        )
        if view['phase'] == 'train':
            return _update(db, row, 'trained', **_training(view, raw, adapter))
        return _update(db, row, 'completed', **_comparison(view, raw))
