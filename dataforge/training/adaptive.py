"""Worker-only adaptive scheduling. Inputs are public settings and inner-fold scores."""

from functools import partial

import numpy as np

from . import automl
from .metrics import scores


def choose(pool, rows, settings):
    from scipy.special import ndtr
    from sklearn.gaussian_process import GaussianProcessRegressor
    from sklearn.gaussian_process.kernels import Matern

    available = [p for p in pool if all(p != r['settings'] for r in rows)]
    # Ensure each requested family gets a trial before using the acquisition function.
    observed = [r for r in rows if r['status'] == 'done']
    if len(rows) < len(settings['algorithms']) or len(observed) < 2:
        return available[0]
    if settings['interactions'] and not any(r['settings'].get('interactions') for r in rows):
        return next((p for p in available if p.get('interactions')), available[0])

    # Model family and parameter values are categorical. Avoid imposing a spurious ordering.
    def keys(p):
        return {
            ('method', p['algorithm']),
            ('cross', bool(p.get('interactions'))),
            ('lr', p.get('lr')),
            *p.get('params', {}).items(),
        }

    axes = sorted(set.union(*(keys(p) for p in pool)), key=repr)

    def vector(p):
        choices = keys(p)
        return [int(k in choices) for k in axes]

    sign = -1 if settings['metric'] in automl.MINIMIZE else 1
    target = np.array([sign * r['mean'] for r in observed])
    process = GaussianProcessRegressor(
        kernel=Matern(length_scale=2.0, nu=2.5), normalize_y=True, optimizer=None, alpha=1e-5
    )
    process.fit([vector(r['settings']) for r in observed], target)
    mean, std = process.predict([vector(p) for p in available], return_std=True)
    gain = mean - target.max()
    z = gain / np.maximum(std, 1e-12)
    improvement = gain * ndtr(z) + std * np.exp(-z * z / 2) / np.sqrt(2 * np.pi)
    return available[int(np.argmax(improvement))]


def retain(cache, rows, number, values):
    # Only the best two distinct eligible families can be used for the final OOF trial.
    cache[number] = values
    seen = set()
    for row in sorted((r for r in rows if r['id'] in cache), key=lambda r: r['rank']):
        method = row['settings']['algorithm']
        if method in seen or len(seen) >= 2:
            del cache[row['id']]
        else:
            seen.add(method)


def evaluator(setting, rows, cache, fit, values):
    if not setting.get('blend'):
        if setting['algorithm'] in automl.BLEND:
            return partial(fit, collect=values)
        return fit
    if len(cache) != 2:
        raise ValueError('可用于融合的不同算法不足两种')
    setting['members'] = [rows[i - 1]['settings'] for i in cache]
    predictions = iter(zip(*cache.values(), strict=True))

    def evaluate(config, partition, report):
        _, y, _, valid, meta = partition
        a, b = next(predictions)
        mean = (a + b) / 2
        classification = meta['task'] == 'classification'
        return scores(
            meta['task'],
            y[valid],
            mean.argmax(axis=1) if classification else mean,
            meta['classes'],
            evidence=('probability', mean) if classification else None,
        )

    return evaluate
