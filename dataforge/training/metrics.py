"""Validation on held-out data. Never retain row-level predictions in the queue."""

import numpy as np


def class_evidence(model, engine, sample):
    """Continuous class scores in the same encoded class order at fit and test time."""
    if engine == 'torch':
        logits = sample.astype(np.float64)
        values = np.exp(logits - logits.max(axis=1, keepdims=True))
        return 'probability', values / values.sum(axis=1, keepdims=True)
    if engine == 'lightgbm':
        values = getattr(model, 'booster_', model).predict(sample)
        if values.ndim == 1:
            values = np.column_stack((1 - values, values))
        return 'probability', values
    if hasattr(model, 'predict_proba'):
        return 'probability', np.asarray(model.predict_proba(sample))
    if hasattr(model, 'decision_function'):
        margins = np.asarray(model.decision_function(sample))
        if margins.ndim == 1:
            margins = np.column_stack((-margins, margins))
        return 'margin', margins
    return None


def _ranking(labels, evidence, curve):
    """One-vs-rest ROC AUC and non-interpolated AP, keeping ties at one threshold."""
    positives = int(labels.sum())
    negatives = len(labels) - positives
    if not positives or not negatives:
        return dict(auc=None, ap=None)
    order = np.argsort(-evidence, kind='stable')
    points = np.flatnonzero(np.r_[np.diff(evidence[order]) != 0, True])
    tp = labels[order].cumsum()[points]
    fp = points + 1 - tp
    recall = np.r_[0.0, tp / positives]
    false_alarm = np.r_[0.0, fp / negatives]
    precision = np.r_[1.0, tp / (points + 1)]
    auc = np.sum(np.diff(false_alarm) * (recall[:-1] + recall[1:]) / 2)
    ap = np.sum(np.diff(recall) * precision[1:])
    result = dict(auc=float(auc), ap=float(ap))
    if curve:
        # Only aggregate rates, never thresholds, row scores or labels.
        keep = np.linspace(0, len(points), min(len(points) + 1, 81), dtype=np.int64)
        result['curve'] = np.column_stack((false_alarm, recall, precision))[keep].round(6).tolist()
        result['sampled'] = len(keep) < len(points) + 1
    return result


def validation_thresholds(expected, kind, positive):
    # Fixed probability grid. Margins have no fixed range, so sample their validation distribution.
    if kind == 'probability':
        grid = np.arange(1, 100) / 100
    else:
        grid = np.unique(np.r_[0.0, np.quantile(positive, np.linspace(0, 1, 51))])
    actual = expected == 1
    count = int(actual.sum())
    options = []
    for value in grid:
        selected = positive >= value
        tp = int((selected & actual).sum())
        predictions = int(selected.sum())
        options.append(
            dict(
                value=float(value),
                precision=tp / predictions if predictions else None,
                recall=tp / count if count else None,
                f1=2 * tp / (count + predictions) if count + predictions else None,
            )
        )
    return options


def scores(task, expected, predicted, classes, *, quantile=None, evidence=None, validation=False):
    if not np.isfinite(predicted).all():
        raise ValueError('预测值不是有限数，请检查特征或调整参数')
    from . import structured

    if task in structured.TARGETS:
        return structured.measure(task, expected, predicted), {}
    if task == 'classification':
        count = len(classes)
        pairs = expected * count + predicted
        matrix = np.bincount(pairs, minlength=count**2).reshape(count, count)
        tp = matrix.diagonal()
        # A separate test set need not contain every trained class. Omit
        # classes absent from both observations and predictions from macro F1.
        support = matrix.sum(axis=0) + matrix.sum(axis=1)
        present = support > 0
        f1 = 2 * tp[present] / support[present]
        actual = matrix.sum(axis=1)
        observed = actual > 0
        metrics = dict(
            accuracy=float(tp.sum() / len(expected)),
            macro_f1=float(f1.mean()),
            balanced_accuracy=float((tp[observed] / actual[observed]).mean()),
        )
        details = dict(matrix=matrix.tolist())
        if evidence is not None:
            kind, values = evidence
            if values.shape != (len(expected), count) or not np.isfinite(values).all():
                raise ValueError('分类分数无效，请检查数据和模型参数')
            if validation and count == 2:
                details['thresholds'] = validation_thresholds(expected, kind, values[:, 1])
            ranks = [_ranking(expected == i, values[:, i], count == 2) for i in range(count)]
            details['ranking'] = dict(kind=kind, classes=ranks)
            for key in ('auc', 'ap'):
                complete = all(r[key] is not None for r in ranks)
                metrics['macro_' + key] = float(np.mean([r[key] for r in ranks])) if complete else None
        return metrics, details
    if task in ('regression', 'reduction'):
        diff = expected.astype(np.float64) - predicted
        mse = np.mean(diff**2)
        if task == 'reduction':
            return dict(reconstruction_mse=float(mse)), {}
        # Floating-point mean rounding can give a constant decimal column non-zero variance.
        variance = np.var(expected) if np.ptp(expected) else 0.0
        values = dict(
            mae=float(np.mean(np.abs(diff))),
            rmse=float(np.sqrt(mse)),
            r2=float(1 - mse / variance) if variance else None,
        )
        if quantile is not None:
            values['pinball'] = float(np.maximum(quantile * diff, (quantile - 1) * diff).mean())
        return values, {}
    if task == 'clustering':
        from sklearn.metrics import silhouette_score

        assigned = predicted != -1
        noise = int((~assigned).sum())
        predicted, expected = predicted[assigned], expected[assigned]
        ids, counts = np.unique(predicted, return_counts=True)
        silhouette = None
        if 1 < len(ids) < len(predicted):
            # Chunk pairwise distances rather than constructing a full distance matrix.
            silhouette = float(silhouette_score(expected, predicted, working_memory=32))
        return dict(silhouette=silhouette), dict(
            clusters=dict(zip(map(str, ids), counts.tolist())), noise=noise
        )
    if task == 'anomaly':
        outliers = int((predicted == -1).sum())
        return dict(outlier_rate=outliers / len(predicted)), dict(outliers=outliers)
    raise ValueError('未知任务类型')
