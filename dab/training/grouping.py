"""Keep every row of an entity together in the outer split and in each inner fold."""

import numpy as np


def _counts(groups, classes):
    # Caller uses integer group codes. Reindex after the outer split as some groups disappear.
    _, ids = np.unique(groups, return_inverse=True)
    counts = np.zeros((ids.max() + 1, classes.max() + 1), dtype=np.int32)
    np.add.at(counts, (ids, classes), 1)
    return ids, counts


def _choose(counts, fraction, rng, minimum):
    """Try seeded group orders, seeking the requested fraction in rows and per class."""
    members, labels = np.nonzero(counts)
    totals = counts.sum(axis=0)
    sizes = counts.sum(axis=1)
    n = len(counts)
    best = None
    score = float('inf')
    if n < 2:
        return None
    for _ in range(64):
        order = rng.permutation(n)
        cumulative = np.cumsum(sizes[order])
        first, last = 1, n - 1
        if len(totals) > 1:
            # Bound the cut so that both sides contain every class, even for mixed-label groups.
            ranks = np.empty(n, dtype=int)
            ranks[order] = np.arange(n)
            left = np.full(len(totals), n)
            right = np.full(len(totals), -1)
            np.minimum.at(left, labels, ranks[members])
            np.maximum.at(right, labels, ranks[members])
            first, last = left.max() + 1, right.min()
        first = max(first, np.searchsorted(cumulative, minimum) + 1)
        last = min(last, np.searchsorted(cumulative, cumulative[-1] - minimum, side='right'))
        if last < first:
            continue
        cut = first + np.abs(cumulative[first - 1 : last] - fraction * cumulative[-1]).argmin()
        picked = order[:cut]
        valid = counts[picked].sum(axis=0)
        error = abs(valid.sum() / totals.sum() - fraction) + np.mean(abs(valid / totals - fraction))
        if error < score:
            score, best = error, picked
            if not error:
                break
    return best


def holdout(groups, labels, policy):
    if policy['method'] != 'random':
        raise ValueError('分组数据不能按行顺序留出，请使用分组随机划分')
    rng = np.random.default_rng(policy['seed'])
    fraction = policy['percent'] / 100
    classes = labels if labels is not None else np.zeros(len(groups), dtype=int)
    ids, counts = _counts(groups, classes)
    if len(counts) < 2:
        raise ValueError('分组划分至少需要两个不同的组')
    if np.any(np.count_nonzero(counts, axis=0) < 2):
        raise ValueError('分组划分要求每类出现在至少两个组中')
    if labels is not None and np.all(np.count_nonzero(counts, axis=1) == 1):
        # Split pure-label entities one class at a time, including rare classes.
        chosen = []
        for values in counts.T:
            indices = np.flatnonzero(values)
            subset = _choose(values[indices, None], fraction, rng, 1)
            chosen.extend(indices[subset])
    else:
        chosen = _choose(counts, fraction, rng, 1 if labels is not None else 2)
    if chosen is None:
        raise ValueError('未找到两侧样本充足且覆盖各类的分组划分，请调整分组或种子')
    mask = np.isin(ids, chosen)
    return np.flatnonzero(~mask).tolist(), np.flatnonzero(mask).tolist()


def folds(groups, labels, n, seed):
    """Split only the outer training rows. Refuse a fold missing any class."""
    from sklearn.model_selection import GroupKFold, StratifiedGroupKFold

    classes = labels if labels is not None else np.zeros(len(groups), dtype=int)
    ids, counts = _counts(groups, classes)
    if len(counts) < n or np.any(np.count_nonzero(counts, axis=0) < n):
        raise ValueError(f'{n} 折分组验证要求留出后训练集每类至少有 {n} 个组，回归至少 {n} 个组')
    for attempt in range(4 if labels is not None else 1):
        splitter = (
            StratifiedGroupKFold(n_splits=n, shuffle=True, random_state=seed + attempt)
            if labels is not None
            else GroupKFold(n_splits=n)
        )
        parts = list(splitter.split(ids, classes, groups=ids))
        if all(
            (len(np.unique(classes[valid])) == counts.shape[1] if labels is not None else len(valid) >= 2)
            for _, valid in parts
        ):
            return [(train.tolist(), valid.tolist()) for train, valid in parts]
    raise ValueError('无法构成有效的分组验证折，分类每折须覆盖各类，回归每折至少两行。请减少折数或调整分组。')
