"""Post-fit tabular validation diagnostics. Never called by search, CV or external testing."""

import numpy as np


def _groups(meta):
    names = meta['columns']
    if meta.get('encoder'):
        names = [
            name
            for name, rule in zip(meta['source_columns'], meta['encoder'], strict=True)
            for _ in range(len(rule.get('levels', [None])) + int(rule.get('indicator', False)))
        ]
        if 'selected_indices' in meta:
            names = [names[index] for index in meta['selected_indices']]
    groups = {}
    for index, name in enumerate(names):
        groups.setdefault(name, []).append(index)
    return groups


def _linear(model, background, row, groups, classification):
    """Interventional SHAP on the fitted feature scale, grouped by source."""
    if model is None or type(model).__name__ not in {
        'Ridge',
        'LinearRegression',
        'Lasso',
        'ElasticNet',
        'BayesianRidge',
        'HuberRegressor',
        'SGDRegressor',
        'LogisticRegression',
        'RidgeClassifier',
        'Perceptron',
        'SGDClassifier',
        'LinearSVC',
    }:
        return None
    weights = np.atleast_2d(model.coef_).astype(float)
    intercept = np.atleast_1d(model.intercept_)
    scores = weights @ row + intercept
    index = int(scores.argmax())
    mean = background.mean(axis=0, dtype=float)
    base = float((weights @ mean + intercept)[index])
    effects = (row - mean) * weights[index]
    terms = [dict(name=name, value=float(effects[indices].sum())) for name, indices in groups.items()]
    return dict(
        row=1,
        class_index=(index if len(weights) > 1 else 1) if classification else None,
        base=base,
        output=float(scores[index]),
        terms=sorted(terms, key=lambda t: -abs(t['value'])),
    )


def validation(model, predict, x, y, train, valid, meta):
    if (
        meta['task'] not in ('classification', 'regression')
        or meta.get('modality') == 'text'
        or x.ndim != 2
        or x.shape[1] > 128
        or len(valid) < 2
    ):
        return None
    groups = _groups(meta)
    if sum(map(len, groups.values())) != x.shape[1]:
        return None
    classification = meta['task'] == 'classification'
    seed, repeats = 42, 5
    rng = np.random.default_rng(seed)
    # Keep the first validation record for local attribution. Sample the rest across class blocks.
    ids = list(valid) if len(valid) <= 128 else [valid[0], *rng.choice(valid[1:], 127, replace=False)]
    sample, expected = x[ids], y[ids]

    def score(rows):
        prediction = np.asarray(predict(rows)).reshape(-1, len(ids))
        if classification:
            return np.mean(prediction == expected, axis=1)
        return np.mean(np.abs(prediction.astype(float) - expected), axis=1)

    baseline = float(score(sample)[0])
    formulas = {op['name']: op for op in meta.get('workbench', {}).get('plan', {}).get('derived', [])}
    ranking = []
    for name, indices in groups.items():
        shuffled = np.tile(sample, (repeats, 1))
        order = np.concatenate([rng.permutation(len(ids)) for _ in range(repeats)])
        shuffled[:, indices] = sample[order][:, indices]
        drops = (baseline - score(shuffled)) * (1 if classification else -1)
        if not np.isfinite(drops).all():
            return None
        ranking.append(
            dict(name=name, formula=formulas.get(name), mean=float(drops.mean()), std=float(drops.std()))
        )
    return dict(
        split=meta['split_sha256'],
        samples=len(ids),
        seed=seed,
        repeats=repeats,
        baseline=baseline,
        metric='accuracy' if classification else 'mae',
        permutation=sorted(ranking, key=lambda item: -item['mean']),
        shap=_linear(model, x[train], sample[0], groups, classification),
    )
