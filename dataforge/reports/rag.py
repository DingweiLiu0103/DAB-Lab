"""Local extractive baseline and exact-quote grading of answers on frozen retrieval."""

import json
import math
import re
import time

from dataforge import storage
from dataforge.assets import controls, knowledge
from dataforge.ingestion import isolation
from dataforge.platform import audit, projects

PROTOCOL = 'rag-exact-v1'
_SCHEMA = """CREATE TABLE IF NOT EXISTS rag_reports(
 id TEXT PRIMARY KEY,project TEXT NOT NULL,source TEXT NOT NULL,basis TEXT NOT NULL,
 created TEXT NOT NULL, content TEXT NOT NULL)"""


def _require(ok):
    if not ok:
        raise ValueError('请核对题目、参考位置、逐条回答及引用。')


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_schema WHERE name='rag_reports'").fetchone()


def _scope(ctx, pid, db):
    scope = projects.require(ctx, pid, 'evaluate', db=db)
    if not {'data', 'export'} <= set(scope['permissions']):
        projects._deny()
    return scope


def _check_source(db, scope, source, column):
    rules, _ = controls._read(db, scope['id'], source)
    if rules.get(column, {}).get('questions') is False:
        projects._deny()
    return knowledge._read(db, scope, source, column)


def read(ctx, pid, key):
    with storage.connect() as db:
        db.execute('BEGIN')
        scope = _scope(ctx, pid, db)
        if not isinstance(key, str) or not _installed(db):
            projects._deny()
        row = db.execute('SELECT content FROM rag_reports WHERE project=? AND id=?', (pid, key)).fetchone()
        if not row:
            projects._deny()
        report = json.loads(row[0])
        _require(storage.digest([pid, report]) == key and report['protocol'] == PROTOCOL)
        _check_source(db, scope, report['source'], report['config']['column'])
    if projects.require(ctx, pid, 'evaluate') != scope:
        projects._deny()
    return dict(report, id=key)


def assets(db, scope, tables):
    from dataforge.assets import catalog

    if not {'data', 'export', 'evaluate'} <= set(scope['permissions']) or not _installed(db):
        return
    visible = {t['version_id']: t['name'] for t in tables}
    pid = scope['id']
    for key, source, basis, created in db.execute(
        'SELECT id,source,basis,created FROM rag_reports WHERE project=? ORDER BY rowid DESC', (pid,)
    ):
        if source in visible:
            yield catalog._asset(
                pid,
                'rag',
                key,
                'RAG · ' + key[:12],
                key,
                protocol=basis,
                parents=[source],
                created=created,
                report=dict(kind='rag', inputs=[dict(name=visible[source], version=source)]),
            )


def grade(references, retrieval, claims):
    evidence = {h['ref']: h['text'] for h in retrieval['hits']}
    missing = set(references) - evidence.keys()
    candidates = set(retrieval['candidates'])
    errors = []
    if missing - candidates:
        errors.append('retrieval')
    if missing & candidates:
        errors.append('rerank')
    supported = correct = total = 0
    for claim in claims:
        text = claim['text']
        supported += any(text in doc for doc in evidence.values())
        total += max(1, len(claim['citations']))
        correct += sum(ref in references and text in evidence.get(ref, '') for ref in claim['citations'])
    if supported < len(claims):
        errors.append('unsupported')
    if not claims:
        errors.append('empty')
    if correct < total:
        errors.append('citation')
    return dict(
        recall=1 - len(missing) / len(references),
        faithfulness=supported / max(1, len(claims)),
        citation_accuracy=correct / max(1, total),
    ), errors


def _validate_answers(answers, n):
    _require(isinstance(answers, list) and len(answers) == n)
    for answer in answers:
        _require(isinstance(answer, dict) and set(answer) == {'claims', 'generation_ms'})
        ms = answer['generation_ms']
        _require(ms is None or type(ms) in (int, float) and 0 <= ms <= 86400000 and math.isfinite(ms))
        claims = answer['claims']
        _require(isinstance(claims, list) and len(claims) <= 10)
        for claim in claims:
            _require(isinstance(claim, dict) and set(claim) == {'text', 'citations'})
            text, refs = claim['text'], claim['citations']
            _require(isinstance(text, str) and text.strip() and len(text) <= 512)
            _require(
                isinstance(refs, list)
                and len(refs) <= 10
                and all(
                    isinstance(x, str) and re.fullmatch('[0-9]{1,5}:[0-9]{1,3}-[0-9]{1,3}', x) for x in refs
                )
                and len(set(refs)) == len(refs)
            )


def _baseline(retrieval):
    start = time.perf_counter()
    claims = [dict(text=h['text'], citations=[h['ref']]) for h in retrieval['hits'][:1]]
    return dict(claims=claims, generation_ms=round((time.perf_counter() - start) * 1000, 4))


def run(ctx, body):
    pid = body.get('project_id')
    parent = body.get('parent')
    with storage.connect() as db:
        db.execute('BEGIN')
        scope = _scope(ctx, pid, db)
        knowledge._scope(ctx, db, body)
        if parent is None:
            _require(set(body) == {'project_id', 'revision', 'index', 'cases'})
            key = body['index']
            source, data, config, vectors = knowledge._load(db, scope, key)
            _check_source(db, scope, source, config['column'])
    if parent is None:
        cases = body['cases']
        _require(isinstance(cases, list) and 1 <= len(cases) <= 20)
        valid = {f'{r}:{start}-{end}' for r, start, end, _ in vectors}
        for case in cases:
            _require(isinstance(case, dict) and set(case) == {'query', 'references'})
            q, refs = case['query'], case['references']
            _require(isinstance(q, str) and q.strip() and len(q) <= 256)
            _require(
                isinstance(refs, list)
                and 1 <= len(refs) <= 10
                and all(isinstance(x, str) and x in valid for x in refs)
                and len(set(refs)) == len(refs)
            )
        with isolation.claim(ctx, pid, 'knowledge') as job:
            results = job.run(
                'knowledge-evaluate', data, config, vectors, [c['query'].strip() for c in cases]
            )
        answers = [_baseline(r) for r in results]
    else:
        _require(set(body) == {'project_id', 'revision', 'parent', 'answers'})
        previous = read(ctx, pid, parent)
        key, source, config = previous['index'], previous['source'], previous['config']
        cases = previous['cases']
        results = [r['retrieval'] for r in previous['rows']]
        answers = body['answers']
        _validate_answers(answers, len(cases))
    rows = []
    for case, result, answer in zip(cases, results, answers, strict=True):
        scores, errors = grade(case['references'], result, answer['claims'])
        rows.append(dict(answer, retrieval=result, scores=scores, errors=errors))
    scores = {k: sum(r['scores'][k] for r in rows) / len(rows) for k in rows[0]['scores']}
    basis = storage.digest([PROTOCOL, key, cases, [[r['candidates'], r['hits']] for r in results]])
    report = dict(
        protocol=PROTOCOL,
        basis=basis,
        parent=parent,
        index=key,
        source=source,
        config=config,
        cases=cases,
        rows=rows,
        scores=scores,
        created=storage.now(),
    )
    ident = storage.digest([pid, report])
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        knowledge._scope(ctx, db, body)
        _check_source(db, _scope(ctx, pid, db), source, config['column'])
        db.execute(_SCHEMA)
        if db.execute('SELECT count(*) FROM rag_reports WHERE project=?', (pid,)).fetchone()[0] >= 100:
            raise ValueError('每个项目最多保留 100 份 RAG 报告。')
        db.execute(
            'INSERT OR IGNORE INTO rag_reports VALUES(?,?,?,?,?,?)',
            (ident, pid, source, basis, report['created'], json.dumps(report, ensure_ascii=False)),
        )
        audit.record(ctx, 'experiment.run', project=pid, target=ident, version=basis, db=db)
    return dict(report, id=ident)
