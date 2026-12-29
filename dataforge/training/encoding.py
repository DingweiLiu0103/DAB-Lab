"""Small, JSON-serializable encoders for opt-in mixed tabular data."""

import math
from bisect import bisect_right

import numpy as np


def number(value, column):
    try:
        numeric = float(value)
    except (ValueError, OverflowError):
        return None
    if not math.isfinite(numeric) or abs(numeric) > 1e12:
        raise ValueError(f'第 {column} 列数值须为绝对值不超过 10¹² 的有限数值')
    return numeric


def fit(rows, train, columns=None, plan=None):
    """Only fit rows determine types, fill values, IQR fences, indicator columns and levels."""
    plan = plan or {}
    encoder = []
    width = 0
    for j, values in enumerate(rows[train].T, 1):
        observed = [v for v in values if v]
        if not observed:
            raise ValueError(f'第 {j} 列在训练集全部为空，请补充或移除该列')
        forced = columns and columns[j - 1] in plan.get('categorical', [])
        numeric = [] if forced else [number(v, j) for v in observed]
        bins = plan.get('bins', {}).get(columns[j - 1]) if columns else None
        if bins and (forced or None in numeric):
            raise ValueError(f'第 {j} 列不是数值特征，不能分箱')
        if not forced and None not in numeric:
            strategy = plan.get('impute', 'median')
            fill = (
                float(np.median(numeric))
                if strategy == 'median'
                else float(np.mean(numeric))
                if strategy == 'mean'
                else 0.0
            )
            rule = dict(fill=fill) if plan else dict(median=fill)
            if plan.get('outliers') == 'iqr':
                lower, upper = np.quantile(numeric, [0.25, 0.75])
                span = upper - lower
                # Do not collapse sparse binary/count features when both quartiles agree.
                if span > 0:
                    rule['limits'] = [float(lower - 1.5 * span), float(upper + 1.5 * span)]
            if bins:
                # Equal quantiles share a boundary. A minimum cut would create an empty first bin.
                cuts = np.quantile(numeric, np.arange(1, bins) / bins)
                minimum = min(numeric)
                rule['cuts'] = sorted({float(cut) for cut in cuts if cut > minimum})
            width += 1
        else:
            levels = sorted(set(values))
            width += len(levels)
            rule = dict(levels=levels)
        if plan.get('indicators') and len(observed) < len(values):
            rule['indicator'] = True
            width += 1
        encoder.append(rule)
        if width > 128:
            raise ValueError(f'编码到第 {j} 列时已超过 128 个特征，请移除编号或合并稀有类别')
    return encoder


def apply(rows, encoder):
    if rows.ndim != 2 or rows.shape[1] != len(encoder):
        raise ValueError('表格特征数量与模型不匹配')
    width = sum(len(spec.get('levels', [None])) + int(spec.get('indicator', False)) for spec in encoder)
    result = np.zeros((len(rows), width), dtype=np.float32)
    start = 0
    missing = unknown = categorical = clipped = indicators = 0
    for j, spec in enumerate(encoder):
        levels = spec.get('levels')
        indices = {v: i for i, v in enumerate(levels)} if levels else None
        size = len(levels) if levels else 1
        categorical += int(bool(levels))
        for i, value in enumerate(rows[:, j]):
            if not value:
                missing += 1
                if spec.get('indicator'):
                    result[i, start + size] = 1
            if indices is None:
                numeric = number(value, j + 1) if value else spec.get('fill', spec.get('median'))
                if numeric is None:
                    raise ValueError(f'第 {i + 2} 行第 {j + 1} 列与训练集中的数值类型不符')
                if 'limits' in spec:
                    low, high = spec['limits']
                    bounded = max(low, min(high, numeric))
                    clipped += int(bounded != numeric)
                    numeric = bounded
                result[i, start] = bisect_right(spec['cuts'], numeric) if 'cuts' in spec else numeric
            elif value in indices:
                result[i, start + indices[value]] = 1
            else:
                # An unknown category has no active indicator. Never learn it from held-out rows.
                unknown += 1
        indicators += int(bool(spec.get('indicator')))
        start += size + int(bool(spec.get('indicator')))
    return result, dict(
        source_features=len(encoder),
        categorical_features=categorical,
        missing_values=missing,
        unknown_levels=unknown,
        clipped_values=clipped,
        missing_indicators=indicators,
    )


def select(features, labels, classification, k):
    """Rank by between-class variation fraction or squared Pearson correlation on fit rows."""
    x = features.astype(np.float64)
    x -= x.mean(axis=0)
    energy = np.einsum('ij,ij->j', x, x)
    if classification:
        explained = np.zeros_like(energy)
        for label in np.unique(labels):
            group = x[labels == label]
            explained += len(group) * group.mean(axis=0) ** 2
    else:
        if not np.ptp(labels):
            raise ValueError('筛选特征需要训练集中的目标值有变化')
        y = labels - labels.mean()
        y /= np.max(np.abs(y))
        explained = (x.T @ y) ** 2 / (y @ y)
    scores = np.divide(explained, energy, out=np.full_like(energy, -1), where=energy > 0)
    indices = np.argsort(-scores, kind='stable')[:k]
    return sorted(int(v) for v in indices if scores[v] >= 0)


def prepare(rows, train, meta, y=None):
    plan = meta.get('workbench', {}).get('plan', {})
    columns = meta['columns']
    encoder = fit(rows, train, columns, plan)
    result, description = apply(rows, encoder)
    if plan.get('select_k'):
        selected = select(result[train], y[train], bool(meta['classes']), plan['select_k'])
        if not selected:
            raise ValueError('特征筛选未找到非常量列')
        origins = [
            key
            for key, rule in zip(columns, encoder)
            for _ in range(len(rule.get('levels', [None])) + int(rule.get('indicator', False)))
        ]
        meta.update(
            selected_indices=selected,
            encoded_features=result.shape[1],
            selected_sources=list(dict.fromkeys(origins[i] for i in selected)),
        )
        result = result[:, selected]
    meta.update(
        source_columns=columns,
        encoder=encoder,
        columns=[f'f{i + 1}' for i in range(result.shape[1])],
        **description,
    )
    return result
