"""Validation comparisons and task rules shared with independent tests."""

import math

from .catalog import CATALOG

METRICS = {
    'classification': ('accuracy', 'macro_f1', 'balanced_accuracy', 'macro_auc', 'macro_ap'),
    'regression': ('mae', 'rmse', 'r2'),
    'clustering': ('silhouette',),
    'reduction': ('reconstruction_mse',),
    'anomaly': ('outlier_rate',),
    'detection': ('box_f1', 'box_recall', 'presence_accuracy'),
    'segmentation': ('dice', 'mask_iou'),
    'multitask': ('joint_accuracy', 'refund_accuracy', 'late_accuracy'),
}


def breakdown(report):
    matrix = report.get('matrix')
    classes = report.get('classes')
    if not classes or not matrix or len(matrix) != len(classes):
        return []
    if any(len(row) != len(classes) or any(type(v) is not int or v < 0 for v in row) for row in matrix):
        return []
    rows = []
    for i, row in enumerate(matrix):
        support = sum(row)
        if not support:
            return []
        predicted = sum(r[i] for r in matrix)
        rows.append(
            dict(name=classes[i], samples=support, correct=row[i], f1=2 * row[i] / (support + predicted))
        )
    return rows


def summary(job):
    validation = job['validation'] or {}
    task = CATALOG[job['config']['algorithm']]['task']
    last = job['metrics'][-1] if job['metrics'] else {}
    values = {k: last.get(k) for k in METRICS[task]}
    quantile = job['config'].get('params', {}).get('quantile')
    if quantile is not None:
        values['pinball'] = last.get('pinball')
    classes = breakdown(validation) if task == 'classification' else []
    if classes:
        values.update(
            accuracy=sum(c['correct'] for c in classes) / sum(c['samples'] for c in classes),
            macro_f1=sum(c['f1'] for c in classes) / len(classes),
            balanced_accuracy=sum(c['correct'] / c['samples'] for c in classes) / len(classes),
        )
    return dict(
        id=job['id'],
        name=job['config']['name'],
        algorithm=job['config']['algorithm'],
        task=task,
        quantile=quantile,
        noise=validation.get('noise'),
        metrics=values,
        classes=classes,
        cross_validation=validation.get('cross_validation'),
        fit_seconds=validation.get('fit_seconds'),
        elapsed=job['finished'] - job['started'] if job['started'] and job['finished'] else None,
        data_sha256=validation.get('data_sha256'),
        split_sha256=validation.get('split_sha256'),
        train=validation.get('train'),
        validation=validation.get('validation'),
    )


def difference(a, b):
    if a is not None and b is not None and math.isfinite(a) and math.isfinite(b):
        return b - a


def dimensions(params):
    return params.get('n_components') or params.get('latent')


def task_reason(task, a, b):
    if task == 'regression' and a.get('quantile') != b.get('quantile'):
        return '预测目标分位数不同，不能直接比较误差。'
    if task == 'clustering' and (a.get('noise') or b.get('noise')):
        # Validation used to store only totals. Counts alone cannot prove the same rows were excluded.
        if (
            not a.get('noise_sha256')
            or a['noise_sha256'] != b.get('noise_sha256')
            or a['noise'] != b['noise']
        ):
            return '聚类含噪声点，计算轮廓系数时排除了噪声，样本范围可能不同。'
    if task in ('clustering', 'reduction'):
        if not a.get('representation') or a['representation'] != b.get('representation'):
            return '特征处理方案不同，距离或重构误差不可直接比较。'
    if task == 'reduction' and (not a.get('dimensions') or a['dimensions'] != b.get('dimensions')):
        return '降维后维数缺失或不一致，重构误差不可直接比较。'
    if task == 'anomaly':
        return '无异常真值，检出比例仅用于描述，不能表示准确率或提升。'


def _validation_facts(job, row):
    config = job['config']
    return dict(
        quantile=row['quantile'],
        noise=row['noise'],
        representation=(config.get('preprocessing'), config.get('workbench', {}).get('version')),
        dimensions=dimensions(config.get('params', {})),
    )


def compare(left, right):
    a, b = summary(left), summary(right)
    result = dict(baseline=a, candidate=b, delta={}, per_class=[])
    if a['task'] != b['task']:
        return dict(result, reason='任务类型不同，指标不可直接比较。')
    for key, title in [('data_sha256', '训练数据'), ('split_sha256', '训练与验证划分')]:
        if not a[key] or not b[key]:
            return dict(result, reason=f'历史记录缺少{title}指纹，无法核对。')
        if a[key] != b[key]:
            return dict(result, reason=f'{title}不一致，不能计算提升幅度。')
    if not a['train'] or not a['validation'] or any(a[key] != b[key] for key in ('train', 'validation')):
        return dict(result, reason='划分样本数缺失或不一致。')
    reason = task_reason(a['task'], _validation_facts(left, a), _validation_facts(right, b))
    if reason:
        return dict(result, reason=reason)
    if a['task'] == 'classification':

        def labels(row):
            return [(c['name'], c['samples']) for c in row['classes']]

        if (
            not a['classes']
            or labels(a) != labels(b)
            or sum(c['samples'] for c in a['classes']) != a['validation']
        ):
            return dict(result, reason='类别映射或逐类样本数不一致，请检查分类报告。')
        result['per_class'] = [
            dict(
                name=x['name'],
                samples=x['samples'],
                baseline=x['f1'],
                candidate=y['f1'],
                delta=y['f1'] - x['f1'],
            )
            for x, y in zip(a['classes'], b['classes'])
        ]
    result['delta'] = {key: difference(a['metrics'][key], b['metrics'][key]) for key in a['metrics']}
    first, second = a['cross_validation'], b['cross_validation']
    if first or second:
        if (
            first
            and second
            and first.get('split_sha256')
            and first['split_sha256'] == second.get('split_sha256')
            and len(first['folds']) == len(second['folds'])
        ):
            result['cv_delta'] = {
                key: difference(
                    (first['summary'].get(key) or {}).get('mean'),
                    (second['summary'].get(key) or {}).get('mean'),
                )
                for key in a['metrics']
            }
        else:
            result['cv_note'] = '交叉验证记录缺失或折次划分不同，仅比较最终模型的留出验证结果。'
    return result
