"""Independent eight-node graphs. Edges are binary, undirected and in upper-triangle order."""

import numpy as np

from . import recipes

N = 8
ROWS, COLS = np.triu_indices(N, k=1)
COLUMNS = [f'v{i + 1}' for i in range(N)] + [f'e{i + 1}_{j + 1}' for i, j in zip(ROWS, COLS, strict=True)]


def example(seed=42):
    rng = np.random.default_rng(seed)
    rows = []
    labels = []
    for i in range(240):
        nodes = rng.permutation(N)
        adj = np.zeros((N, N))
        # Both shapes have seven edges and randomized node numbering.
        adj[nodes[0] if i % 2 else nodes[:-1], nodes[1:]] = 1
        rows.append(np.r_[rng.normal(size=N), (adj + adj.T)[ROWS, COLS]])
        labels.append('星形' if i % 2 else '路径')
    return np.array(rows, dtype=np.float32), labels, list(COLUMNS)


def validate(data, labeled):
    header, rows = recipes.read_csv(data)
    if (header[:-1] if labeled else header) != COLUMNS:
        raise ValueError('图分类要求 v1 至 v8 和按上三角顺序排列的 e1_2 至 e7_8。')
    for i, r in enumerate(rows, 1):
        if any(v not in ('0', '1') for v in r[N : len(COLUMNS)]):
            raise ValueError(f'图分类第 {i} 行的边只能填写 0 或 1。')


def normalize(x, train, meta):
    values = x[train, :N].astype(np.float64)
    mean = np.zeros(x.shape[1])
    scale = np.ones(x.shape[1])
    mean[:N] = values.mean()
    scale[:N] = values.std() or 1.0
    meta.update(mean=mean.tolist(), scale=scale.tolist(), modality='graph', preprocessing='graph-8-v1')
    return ((x - mean) / scale).astype(np.float32)
