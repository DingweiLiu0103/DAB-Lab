"""Compare two authorized, immutable test snapshots. No numerical dependencies."""

import math
import re

from . import comparison
from .catalog import CATALOG

# Bump when changing test input interpretation, metric formulas or denominators.
PROTOCOL = 'independent-v1'


def _digest(value):
    return isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _source_reason(report):
    task = report.get('task')
    spec = CATALOG.get(report.get('algorithm'))
    facts = report.get('comparison')
    if not facts or not facts.get('protocol'):
        return '旧报告缺少独立测试证据，请重新测试。'
    if facts['protocol'] != PROTOCOL or not spec or spec['task'] != task:
        return '无法核对任务或指标口径。'
    if not all(_digest(report.get(k)) for k in ('model_sha256', 'training_sha256', 'data_sha256')):
        return '模型、训练数据或测试数据指纹缺失。'
    if 'dataset_id' not in report or (
        report['dataset_id'] is not None and not re.fullmatch('[a-f0-9]{32}', str(report['dataset_id']))
    ):
        return '测试集版本来源不明。'
    if type(report.get('samples')) is not int or report['samples'] <= 0:
        return '测试样本数缺失或不一致。'
    if not _digest(facts.get('rows_sha256')):
        return '测试输入或行序无法核对。'
    for part in ('train', 'validation'):
        rows = report.get('independence', {}).get(part, {}).get('rows')
        if type(rows) is not int:
            return '缺少训练或验证分区的重叠检查。'
        if rows:
            return '测试输入与训练或验证数据重复。'
    if task in ('classification', 'regression', 'detection', 'segmentation', 'multitask'):
        if not facts.get('target') or not _digest(report.get('target_sha256')):
            return '目标定义或真实标签无法核对。'
    if task == 'regression':
        q = facts.get('quantile')
        if (
            'quantile' not in facts
            or ('quantile' in spec['params']) != (q is not None)
            or (q is not None and not (_number(q) and 0 < q < 1))
        ):
            return '无法核对目标分位数。'
    if task in ('clustering', 'reduction') and not _digest(facts.get('representation')):
        return '缺少特征表示指纹。'
    if task == 'clustering' and (
        type(report.get('noise')) is not int
        or not 0 <= report['noise'] <= report['samples']
        or not _digest(facts.get('noise_sha256'))
    ):
        return '无法核对聚类排除的噪声行。'
    if task == 'reduction' and (type(facts.get('dimensions')) is not int or facts['dimensions'] <= 0):
        return '降维后维数缺失或不一致，重构误差不可直接比较。'


def _pair_reason(a, b):
    task = a.get('task')
    if task != b.get('task'):
        return '任务类型不同，指标不可直接比较。'
    reason = _source_reason(a) or _source_reason(b)
    if reason:
        return reason
    left, right = a['comparison'], b['comparison']
    if a['data_sha256'] != b['data_sha256'] or a['dataset_id'] != b['dataset_id']:
        return '测试集版本不同。'
    if a['samples'] != b['samples']:
        return '测试样本数缺失或不一致。'
    if left['rows_sha256'] != right['rows_sha256']:
        return '测试输入或行序不一致。'
    if task in ('classification', 'regression', 'detection', 'segmentation', 'multitask'):
        if left['target'] != right['target']:
            return '目标定义不同。'
        if a['target_sha256'] != b['target_sha256']:
            return '真实标签或目标值不一致。'
    if task == 'classification' and (not a.get('classes') or a['classes'] != b.get('classes')):
        return '类别映射不同或缺失。'
    return comparison.task_reason(task, dict(left, noise=a.get('noise')), dict(right, noise=b.get('noise')))


def _threshold(report):
    threshold = report.get('locked', {}).get('threshold') or {}
    if (
        len(report['classes']) == 2
        and threshold.get('positive') == report['classes'][1]
        and threshold.get('kind') in ('probability', 'margin')
        and _number(threshold.get('value'))
        and _digest(threshold.get('split_sha256'))
    ):
        return threshold['kind'], threshold['positive'], threshold['value']


def _supports(matrix, count, samples):
    if (
        not matrix
        or len(matrix) != count
        or any(len(row) != count or any(type(v) is not int or v < 0 for v in row) for row in matrix)
    ):
        return None
    actual = [sum(row) for row in matrix]
    if sum(actual) == samples:
        # scores() includes a class in macro F1 if observed OR predicted.
        return actual, [bool(n or any(row[i] for row in matrix)) for i, n in enumerate(actual)]


def _scores(a, b, reason, locked=False):
    task = a['task']
    left, right = (a.get('locked', {}), b.get('locked', {})) if locked else (a, b)
    x, y = left.get('metrics', {}), right.get('metrics', {})
    allowed = comparison.METRICS.get(task, ())
    notes = {}
    if not reason and task == 'regression' and a['comparison']['quantile'] is not None:
        allowed += ('pinball',)
    if not reason and task == 'classification':
        if locked and (not _threshold(a) or _threshold(a) != _threshold(b)):
            reason = '锁定阈值缺失，或正类、分数类型、阈值不同。'
        else:
            first, second = [
                _supports(r.get('matrix'), len(a['classes']), a['samples']) for r in (left, right)
            ]
            if not first or not second or first[0] != second[0]:
                reason = '分类样本分母缺失或不一致。'
            else:
                if first[1] != second[1]:
                    notes['macro_f1'] = '宏平均 F1 纳入的类别不同，分母不一致。'
                kinds = [r.get('ranking', {}).get('kind') for r in (left, right)]
                if (
                    locked
                    or not all(first[0])
                    or kinds[0] not in ('probability', 'margin')
                    or kinds[0] != kinds[1]
                ):
                    notes['macro_auc'] = notes['macro_ap'] = '分类分数类型或类别覆盖范围无法对齐。'
    metrics, delta = {}, {}
    for key in dict.fromkeys([*x, *y]):
        note = reason or notes.get(key)
        if not note:
            if key not in allowed:
                note = '无法核对任务或指标口径。'
            elif not (_number(x.get(key)) and _number(y.get(key))):
                note = '至少一份报告缺少有效指标值。'
            else:
                delta[key] = comparison.difference(x[key], y[key])
        metrics[key] = dict(comparable=not note, reason=note or '测试样本、目标和指标口径一致。')
    return dict(metrics=metrics, delta=delta, reason=reason)


def compare(a, b):
    reason = _pair_reason(a, b)
    result = _scores(a, b, reason)
    if 'locked' in a or 'locked' in b:
        result['locked'] = _scores(a, b, reason, locked=True)
    return result
