"""Resample only supervised training partitions. Report counts before and after, never synthetic rows."""

import numpy as np


def describe(y, train, meta):
    method = meta.get('workbench', {}).get('plan', {}).get('balance', 'none')
    if method == 'none':
        return
    counts = np.bincount(y[train])
    size = int(counts.max())
    if size * len(counts) > 40000 or size * len(counts) > len(train) * 4:
        raise ValueError('类别平衡后超过 4 万行或原训练量的 4 倍，请先调整类别分布')
    if method == 'smote':
        if meta.get('categorical_features') or meta.get('missing_indicators'):
            raise ValueError('SMOTE 只适用于纯数值特征，含类别列时请选择随机过采样')
        if int(counts.min()) < 2:
            raise ValueError('SMOTE 需要每折训练中每类至少 2 个样本')
    meta['resampling'] = dict(
        method=method,
        before=counts.tolist(),
        after=[size] * len(counts),
        added=int(size * len(counts) - len(train)),
    )


def resample(partition):
    x, y, train, valid, meta = partition
    info = meta.get('resampling')
    if not info or not info['added']:
        return partition
    rng = np.random.default_rng(meta.get('seed') or 0)
    values = [x]
    labels = [y]
    for i, (before, after) in enumerate(zip(info['before'], info['after'])):
        if before == after:
            continue
        members = x[train][y[train] == i]
        source = rng.integers(before, size=after - before)
        added = members[source]
        if info['method'] == 'smote':
            from sklearn import config_context
            from sklearn.neighbors import NearestNeighbors

            # X=None excludes the sample itself. All neighbors belong to this fit partition.
            with config_context(working_memory=32):
                neighbors = (
                    NearestNeighbors(n_neighbors=min(5, before - 1), n_jobs=1)
                    .fit(members)
                    .kneighbors(return_distance=False)
                )
            other = neighbors[source, rng.integers(neighbors.shape[1], size=len(source))]
            added = added + rng.random((len(source), 1), dtype=np.float32) * (members[other] - added)
        values.append(added)
        labels.append(np.full(len(added), i, dtype=y.dtype))
    features = np.concatenate(values)
    indices = train + list(range(len(x), len(features)))
    return features, np.concatenate(labels), indices, valid, meta
