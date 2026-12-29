"""Durable independent test snapshots and validation-only operating points."""

import hashlib
import json
import time

from . import assessment_comparison, checks

SCHEMA = """
CREATE TABLE IF NOT EXISTS assessments (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, created REAL NOT NULL,
    summary TEXT NOT NULL, report TEXT NOT NULL, samples TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS thresholds (
    job TEXT NOT NULL, owner TEXT NOT NULL, choice TEXT NOT NULL, PRIMARY KEY(job, owner));
"""


def locked(db, job, owner):
    item = db.execute('SELECT choice FROM thresholds WHERE job=? AND owner=?', (job, owner)).fetchone()
    return json.loads(item[0]) if item else None


def lock(queue, body, owner):
    job, index = body.get('id'), body.get('index')
    if set(body) != {'id', 'index'} or not isinstance(job, str) or type(index) is not int:
        raise ValueError('请从验证结果中选择阈值')
    with queue.open(True) as db:
        row = db.execute(
            "SELECT validation FROM jobs WHERE id=? AND status='done' AND (?='' OR owner=?)",
            (job, owner, owner),
        ).fetchone()
        validation = json.loads(row[0]) if row and row[0] else {}
        options = validation.get('thresholds', [])
        if not 0 <= index < len(options):
            raise ValueError('没有对应的验证阈值')
        choice = dict(
            options[index],
            kind=validation['ranking']['kind'],
            positive=validation['classes'][1],
            split_sha256=validation['split_sha256'],
        )
        prior = locked(db, job, owner)
        if prior and prior != choice:
            raise ValueError('此模型已锁定阈值，请刷新查看')
        if not prior:
            db.execute('INSERT INTO thresholds VALUES(?,?,?)', (job, owner, json.dumps(choice)))
        return choice


def save(queue, ident, owner):
    # The caller can name a preview, never supply metrics, predictions or ownership.
    with queue.open(True) as db:
        if db.execute('SELECT 1 FROM assessments WHERE id=? AND owner=?', (ident, owner)).fetchone():
            return dict(id=ident)
        row = db.execute(
            "SELECT result,created FROM previews WHERE id=? AND owner=? AND status='done' AND created>?",
            (ident, owner, time.time() - checks.RETENTION),
        ).fetchone()
        result = json.loads(row[0]) if row else {}
        if not result.get('evaluation') or not result.get('sample_rows'):
            raise ValueError('未找到可保存的测试结果，请重新测试')
        return _store(db, ident, owner, row[1], result)


def reconcile(queue, ident, owner, *, job_id, dataset_id, before_commit):
    """Resolve one pipeline test and save a matching result in the same transaction."""

    def matches(report):
        return report.get('job_id') == job_id and report.get('dataset_id') == dataset_id

    with queue.open(True) as db:
        saved = db.execute('SELECT report FROM assessments WHERE id=? AND owner=?', (ident, owner)).fetchone()
        if saved:
            return 'saved' if matches(json.loads(saved[0])) else 'mismatch'
        row = db.execute(
            'SELECT status,created,result FROM previews WHERE id=? AND owner=?', (ident, owner)
        ).fetchone()
        if not row:
            return 'missing'
        if row['created'] <= time.time() - checks.RETENTION:
            return 'expired'
        if row['status'] in ('queued', 'running'):
            return 'pending'
        if row['status'] != 'done':
            return 'failed'
        result = json.loads(row['result'] or '{}')
        if result.get('warning'):
            return 'overlap'
        report = result.get('evaluation')
        if not report or not result.get('sample_rows'):
            return 'failed'
        if not matches(report):
            return 'mismatch'
        _store(db, ident, owner, row['created'], result)
        before_commit()
        return 'saved'


def _store(db, ident, owner, created, result):
    report = result['evaluation']
    job = db.execute(
        "SELECT config FROM jobs WHERE id=? AND status='done' AND (?='' OR owner=?)",
        (report['job_id'], owner, owner),
    ).fetchone()
    if not job:
        raise ValueError('训练记录已删除')
    total, own = db.execute('SELECT count(*), sum(owner=?) FROM assessments', (owner,)).fetchone()
    if total >= 200 or (owner and (own or 0) >= 40):
        raise ValueError('测试报告数量已达上限，请先删除旧报告')
    samples = result['sample_rows']
    summary = {
        k: report[k]
        for k in ('job_id', 'algorithm', 'task', 'data_sha256', 'model_sha256', 'metrics', 'samples')
    }
    summary['name'] = json.loads(job[0])['name']
    summary['dataset_id'] = report.get('dataset_id')
    summary['overlap'] = any(
        report['independence'].get(part, {}).get('rows') for part in ('train', 'validation')
    )
    # The same raw workbench file may be projected onto different targets.
    actual = samples.get('actual', [])
    if report['task'] == 'classification':
        actual = [report['classes'][i] for i in actual]
    if len(actual) == report['samples']:
        summary['target_sha256'] = hashlib.sha256(json.dumps(actual).encode()).hexdigest()
    if 'locked' in report:
        summary['locked'] = report['locked']
    db.execute(
        'INSERT INTO assessments VALUES(?,?,?,?,?,?)',
        (ident, owner, created, json.dumps(summary), json.dumps(report), json.dumps(samples)),
    )
    return dict(id=ident)


def listing(queue, owner):
    with queue.open() as db:
        return dict(
            reports=[
                dict(json.loads(row['summary']), id=row['id'], owner=row['owner'], created=row['created'])
                for row in db.execute(
                    "SELECT id,owner,created,summary FROM assessments WHERE ?='' OR owner=? ORDER BY created DESC",
                    (owner, owner),
                )
            ]
        )


def read(queue, ident, owner):
    with queue.open() as db:
        row = db.execute(
            "SELECT report,samples FROM assessments WHERE id=? AND (?='' OR owner=?)", (ident, owner, owner)
        ).fetchone()
        if not row:
            raise ValueError('找不到测试报告')
        return dict(report=json.loads(row[0]), rows=json.loads(row[1]))


def compare(queue, baseline, candidate, owner):
    with queue.open() as db:
        rows = db.execute(
            "SELECT id,report,summary FROM assessments WHERE id IN (?,?) AND (?='' OR owner=?)",
            (baseline, candidate, owner, owner),
        ).fetchall()
    if len(rows) != 2:
        raise ValueError('找不到测试报告')
    # Authorize both snapshots before decoding either. No dependency on a live job or preview.
    pair = {
        row['id']: dict(
            json.loads(row['report']), target_sha256=json.loads(row['summary']).get('target_sha256')
        )
        for row in rows
    }
    return dict(
        baseline=baseline,
        candidate=candidate,
        **assessment_comparison.compare(pair[baseline], pair[candidate]),
    )


def remove(queue, ident, owner):
    with queue.open(True) as db:
        if not db.execute(
            "DELETE FROM assessments WHERE id=? AND (?='' OR owner=?)", (ident, owner, owner)
        ).rowcount:
            raise ValueError('找不到测试报告')
        db.execute('DELETE FROM previews WHERE id=?', (ident,))
        return dict(ok=True)
