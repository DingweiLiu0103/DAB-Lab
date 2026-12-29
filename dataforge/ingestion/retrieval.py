"""Versioned local sparse embeddings over Unicode code points. No network or model files."""

import math
import time
from collections import Counter

from dataforge.training import recipes

EMBEDDING = 'char-grams-v1'
VERSION = 'cosine-v1'


def _vector(text):
    text = text.casefold()
    counts = Counter(text)
    counts.update(text[i : i + 2] for i in range(len(text) - 1))
    return counts


def _documents(data, column):
    header, rows = recipes.read_csv(data.encode())
    if column not in header:
        raise ValueError('请选择文档列。')
    i = header.index(column)
    return [row[i] for row in rows]


def build(data, config):
    docs = _documents(data, config['column'])
    chunk = config['chunk']
    if sum(map(len, docs)) > 100_000:
        raise ValueError('文档合计最多 10 万字符。')
    vectors = []
    for row, doc in enumerate(docs, 1):
        for start in range(0, len(doc), chunk):
            text = doc[start : start + chunk]
            if text.strip():
                vectors.append([row, start, start + len(text), _vector(text)])
    if not vectors or len(vectors) > 4096:
        raise ValueError('请选择可生成 1–4096 个切片的非空文档列。')
    return vectors


def _norm(v):
    return math.sqrt(sum(n * n for n in v.values()))


def evaluate(data, config, vectors, queries):
    docs = _documents(data, config['column'])
    return [_rank(docs, config, vectors, q) for q in queries]


def retrieve(data, config, vectors, query):
    return evaluate(data, config, vectors, [query])[0]


def _rank(docs, config, vectors, query):
    started = time.perf_counter()
    q = _vector(query)
    norm = _norm(q)
    candidates = []
    for row, start, end, v in vectors:
        product = sum(n * q.get(term, 0) for term, n in v.items())
        if product:
            score = product / (norm * _norm(v))
            candidates.append(
                dict(row=row, start=start, end=end, ref=f'{row}:{start}-{end}', score=round(score, 8))
            )
    candidates.sort(key=lambda hit: -hit['score'])
    limit = config['limit']
    pool = candidates[: 3 * limit]
    ranked = time.perf_counter()
    for rank, hit in enumerate(pool, 1):
        hit['rank'] = rank
        hit['text'] = docs[hit['row'] - 1][hit['start'] : hit['end']]
    if config['rerank']:
        pool.sort(key=lambda hit: query.casefold() not in hit['text'].casefold())
    return dict(
        hits=pool[:limit],
        candidates=[h['ref'] for h in sorted(pool, key=lambda h: h['rank'])],
        retrieval_ms=round((ranked - started) * 1000, 4),
        rerank_ms=round((time.perf_counter() - ranked) * 1000, 4),
    )
