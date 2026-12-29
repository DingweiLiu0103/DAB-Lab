"""Immutable local indexes. Every search rechecks source, field and workspace grants."""

import json

from dataforge import storage
from dataforge.ingestion import isolation, retrieval
from dataforge.platform import audit, projects
from dataforge.web.auth import Denied

from . import controls, files, receipts, transforms

_SCHEMA = """CREATE TABLE IF NOT EXISTS knowledge_indexes(
    id TEXT PRIMARY KEY, project TEXT NOT NULL, source TEXT NOT NULL, config TEXT NOT NULL,
    chunks INTEGER NOT NULL, vectors TEXT NOT NULL)"""


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_schema WHERE name='knowledge_indexes'").fetchone()


def _scope(ctx, db, body):
    scope = files._authorize(ctx, body, db)
    if 'export' not in scope['permissions']:
        projects._deny()
    return scope


def _read(db, scope, source, column):
    pid = scope['id']
    if not isinstance(source, str) or source in receipts.hidden(db, scope):
        projects._deny()
    data = transforms._source(db, pid, source)
    rules, _ = controls.allow(db, pid, source, 'derive', [column])
    controls.allow(db, pid, source, 'download', [column])
    if rules.get(column, {}).get('mask'):
        raise Denied(403, '脱敏字段不可作为知识库。')
    return data


def _describe(index, source, config, chunks):
    return dict(id=index, source=source, config=config, chunks=chunks)


def options(ctx, pid):
    scope = projects.require(ctx, pid, 'export')
    sources = transforms.options(ctx, pid)['sources']
    indexes = []
    with storage.connect() as db:
        db.execute('BEGIN')
        _scope(ctx, db, dict(project_id=pid, revision=scope['revision']))
        available = {}
        for source in sources:
            rules, _ = controls._read(db, pid, source['id'])
            source['columns'] = [
                c
                for c in source['columns']
                if not rules.get(c, {}).get('mask')
                and all(rules.get(c, {}).get(k, True) for k in ('derive', 'download'))
            ]
            if source['columns']:
                available[source['id']] = source
        if _installed(db):
            for key, version, config, count in db.execute(
                'SELECT id,source,config,chunks FROM knowledge_indexes WHERE project=? ORDER BY rowid DESC',
                (pid,),
            ):
                config = json.loads(config)
                if version in available and config['column'] in available[version]['columns']:
                    indexes.append(_describe(key, version, config, count))
    if scope != projects.require(ctx, pid, 'data'):
        projects._deny()
    return dict(
        revision=scope['revision'],
        sources=list(available.values()),
        indexes=indexes,
        embedding=retrieval.EMBEDDING,
    )


def build(ctx, body):
    if (
        set(body) != {'project_id', 'revision', 'source', 'column', 'embedding', 'chunk', 'limit', 'rerank'}
        or body['embedding'] != retrieval.EMBEDDING
        or not isinstance(body['column'], str)
        or type(body['chunk']) is not int
        or not 16 <= body['chunk'] <= 512
        or type(body['limit']) is not int
        or not 1 <= body['limit'] <= 10
        or type(body['rerank']) is not bool
    ):
        raise ValueError('仅支持本机嵌入。请核对文档列、切片长度和检索配置。')
    pid, source = body['project_id'], body['source']
    config = {k: body[k] for k in ('column', 'embedding', 'chunk', 'limit', 'rerank')}
    config.update(retrieval=retrieval.VERSION, reranker='phrase-v1' if body['rerank'] else 'none')
    with storage.connect() as db:
        db.execute('BEGIN')
        scope = _scope(ctx, db, body)
        data = _read(db, scope, source, body['column'])
    with isolation.claim(ctx, pid, 'knowledge') as job:
        vectors = job.run('knowledge-build', data, config)
    key = storage.digest([pid, source, config, vectors])
    encoded = json.dumps(vectors, ensure_ascii=False, separators=(',', ':'))
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        _read(db, _scope(ctx, db, body), source, body['column'])
        db.execute(_SCHEMA)
        if not db.execute('SELECT 1 FROM knowledge_indexes WHERE id=?', (key,)).fetchone():
            if (
                db.execute('SELECT count(*) FROM knowledge_indexes WHERE project=?', (pid,)).fetchone()[0]
                >= 20
            ):
                raise ValueError('每个项目最多保留 20 个知识库版本。')
            db.execute(
                'INSERT INTO knowledge_indexes VALUES(?,?,?,?,?,?)',
                (key, pid, source, json.dumps(config), len(vectors), encoded),
            )
            audit.record(ctx, 'data.transform', project=pid, target=source, version=key, db=db)
    return _describe(key, source, config, len(vectors))


def _load(db, scope, key):
    pid = scope['id']
    if not isinstance(key, str) or not _installed(db):
        projects._deny()
    row = db.execute(
        'SELECT source,config,vectors FROM knowledge_indexes WHERE project=? AND id=?', (pid, key)
    ).fetchone()
    if not row:
        projects._deny()
    source, config, vectors = row[0], json.loads(row[1]), json.loads(row[2])
    data = _read(db, scope, source, config['column'])
    if (
        key != storage.digest([pid, source, config, vectors])
        or config['embedding'] != retrieval.EMBEDDING
        or config['retrieval'] != retrieval.VERSION
        or config['reranker'] != ('phrase-v1' if config['rerank'] else 'none')
    ):
        raise ValueError('索引校验失败或版本不可用，请重新建库。')
    return source, data, config, vectors


def search(ctx, body):
    if (
        set(body) != {'project_id', 'revision', 'index', 'query'}
        or not isinstance(body['query'], str)
        or not 1 <= len(body['query'].strip()) <= 256
    ):
        raise ValueError('请输入 1–256 字的查询。')
    pid, key = body['project_id'], body['index']
    with storage.connect() as db:
        db.execute('BEGIN')
        scope = _scope(ctx, db, body)
        source, data, config, vectors = _load(db, scope, key)
    with isolation.claim(ctx, pid, 'knowledge') as job:
        result = job.run('knowledge-search', data, config, vectors, body['query'].strip())
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        _read(db, _scope(ctx, db, body), source, config['column'])
        audit.record(ctx, 'data.export', project=pid, target=source, version=key, db=db)
    return dict(result, index=key, source=source, column=config['column'])
