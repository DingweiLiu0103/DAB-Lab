"""Evaluate local release criteria on an exported analysis JSON. No network or database."""

import argparse
import json
import math
import sys
from pathlib import Path

from . import analysis_report as report


def _valid_number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def load_json(raw):
    """Reject ambiguous report or rule fields before the decoder can overwrite them."""

    def unique(pairs):
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError('报告或规则 JSON 存在重复字段')
        return fields

    def finite(text):
        number = float(text)
        if not math.isfinite(number):
            raise ValueError('报告或规则 JSON 包含非有限数值')
        return number

    try:
        return json.loads(raw, object_pairs_hook=unique, parse_float=finite, parse_constant=finite)
    except RecursionError as exc:
        raise ValueError('报告或规则 JSON 嵌套过深') from exc


def _validate(rules):
    allowed = {
        'max_drop_pp',
        'max_cost_increase_pct',
        'critical_questions',
        'architecture',
        'baseline_id',
        'candidate_id',
    }
    if not isinstance(rules, dict) or set(rules) - allowed:
        raise ValueError('规则存在未知字段')
    for key in ('architecture', 'baseline_id', 'candidate_id'):
        if key in rules and (not isinstance(rules[key], str) or not rules[key].strip()):
            raise ValueError(key + ' 应为非空字符串')
    for key in ('max_drop_pp', 'max_cost_increase_pct'):
        if key in rules and (not _valid_number(rules[key]) or rules[key] < 0):
            raise ValueError(key + ' 应为非负数')
    if rules.get('max_drop_pp', 0) > 100:
        raise ValueError('通过率下降不能超过 100 个百分点')
    critical = rules.get('critical_questions', {})
    if not isinstance(critical, dict) or any(
        not did
        or not isinstance(ids, list)
        or not ids
        or any(not isinstance(i, str) or not i for i in ids)
        or len(ids) != len(set(ids))
        for did, ids in critical.items()
    ):
        raise ValueError('critical_questions 应按数据集 ID 列出不重复的题号')


def _scores(model, tasks, repeats):
    scores = {}
    for q in model.get('questions', []):
        key = q['dataset_id'], q['task_id']
        if key not in tasks or len(q['scores']) != repeats or q.get('errors'):
            return None
        for i, value in enumerate(q['scores']):
            if type(value) is not int or value not in (0, 1) or (*key, i) in scores:
                return None
            scores[(*key, i)] = value
    count = len(tasks) * repeats
    if (
        model.get('complete') is not True
        or len(scores) != count
        or any(
            type(model.get(key)) is not int or model[key] != count for key in ('total', 'completed', 'scored')
        )
        or type(model.get('passed')) is not int
        or model['passed'] != sum(scores.values())
    ):
        return None
    return scores


def _inspect(group, pair, rules):
    """Recalculate score deltas from the aligned trials before trusting the aggregate."""
    failed, review = [], []
    if (
        group.get('diagnostic')
        or group.get('complete') is not True
        or pair.get('decision') not in ('candidate', 'tradeoff', 'retain', 'inconclusive')
    ):
        return failed, ['诊断、合成、判分不完整或不满足配对条件']
    scope = group['scope']
    tasks = {(d['id'], tid) for d in scope for tid in d['task_ids']}
    if len({d['id'] for d in scope}) != len(scope) or len(tasks) != sum(len(d['task_ids']) for d in scope):
        return failed, ['题集或题号重复']
    n = group['repeats']
    if (
        not tasks
        or len(tasks) != group['question_count']
        or len(tasks) < report.MIN_QUESTIONS
        or type(n) is not int
        or not report.MIN_REPEATS <= n <= 20
    ):
        return failed, ['题目或重复次数不足']
    models = {m['model_id']: m for m in group['models']}
    base, other = models[pair['baseline_id']], models[pair['candidate_id']]
    a, b = _scores(base, tasks, n), _scores(other, tasks, n)
    if not a or not b:
        return failed, ['逐题记录缺失、重复、异常或与汇总不符']
    values, counts = report._differences(a, b)
    interval = report._bootstrap(values)
    if (
        not interval
        or interval != pair.get('ci95')
        or not all(_valid_number(v) for v in pair['ci95'])
        or any(pair.get(k) != v or not _valid_number(pair[k]) for k, v in counts.items())
    ):
        return failed, ['配对统计与逐题记录不一致或无法估计区间']
    floor = -rules.get('max_drop_pp', 0) / 100
    if interval[1] < floor - 1e-12:
        failed.append(f"确认退步 · 配对差值 {counts['delta'] * 100:.2f} 个百分点，区间上界低于阈值")
    elif interval[0] < floor - 1e-12:
        review.append('配对区间跨过允许的下降阈值')
    for did, keys in rules.get('critical_questions', {}).items():
        for tid in keys:
            delta = values.get((did, tid))
            name = f'{did}/{tid}'
            if delta is None:
                review.append('缺少关键题 ' + name)
            elif delta == -1:
                failed.append(f'关键题 {name} 从全部通过变为全部未通过（每侧 {n} 次）')
            elif delta < 0:
                review.append(f'关键题 {name} 下降 {-delta * 100:.2f} 个百分点')
    if 'max_cost_increase_pct' in rules:
        x, y = base.get('avg_cost'), other.get('avg_cost')
        delta = pair.get('avg_cost_delta')
        if not all(_valid_number(v) and v >= 0 for v in (x, y, base.get('cost'), other.get('cost'))):
            review.append('配置了成本规则但单价或用量缺失')
        elif (
            x != base['cost'] / len(a)
            or y != other['cost'] / len(b)
            or not _valid_number(delta)
            or delta != y - x
        ):
            review.append('平均费用与总费用、配对次数或费用差额不一致')
        elif x == 0 and y > 0:
            review.append('基线费用为零，无法计算成本增幅')
        elif x > 0 and y / x - 1 > rules['max_cost_increase_pct'] / 100 + 1e-12:
            failed.append(f'平均成本上升 {(y / x - 1) * 100:.2f}%，超过上限')
    return failed, review


def check(doc, rules):
    _validate(rules)
    if (
        not isinstance(doc, dict)
        or not isinstance(doc.get('groups'), list)
        or doc.get('format') == 'dab-lab-summary-v1'
    ):
        raise ValueError('请提供分析 JSON 或本地详细报告 JSON，分享摘要不能用于逐题检查')
    findings = []
    for group in doc['groups']:
        arch = group.get('architecture')
        if rules.get('architecture', arch) != arch:
            continue
        pairs = group.get('pairs', [])
        baseline = doc.get('baseline_id')
        models = [model['model_id'] for model in group.get('models', [])]
        model_ids = set(models)
        candidates = {p['candidate_id'] for p in pairs}
        expected = model_ids - {baseline}
        if (
            not baseline
            or baseline not in model_ids
            or len(model_ids) != len(models)
            or len(candidates) != len(pairs)
            or any(p['baseline_id'] != baseline for p in pairs)
            or not candidates <= expected
        ):
            findings.append(dict(architecture=arch, failed=[], review=['同组模型或配对重复、缺失或基线不符']))
            continue
        if 'candidate_id' in rules:
            expected &= {rules['candidate_id']}
        if not expected or rules.get('baseline_id', baseline) != baseline:
            findings.append(dict(architecture=arch, failed=[], review=['缺少符合条件的同组配对']))
            continue
        for missing in sorted(expected - candidates):
            findings.append(
                dict(
                    architecture=arch,
                    group_id=group['group_id'],
                    baseline_id=baseline,
                    candidate_id=missing,
                    failed=[],
                    review=['候选缺少同组配对'],
                )
            )
        for pair in pairs:
            if pair['candidate_id'] not in expected:
                continue
            failed, review = _inspect(group, pair, rules)
            findings.append(
                dict(
                    architecture=arch,
                    group_id=group['group_id'],
                    baseline_id=pair['baseline_id'],
                    candidate_id=pair['candidate_id'],
                    failed=failed,
                    review=review,
                )
            )
    if not findings:
        findings.append(dict(failed=[], review=['找不到指定评测组']))
    status = (
        'failed'
        if any(item['failed'] for item in findings)
        else ('review' if any(item['review'] for item in findings) else 'passed')
    )
    return {'status': status, 'findings': findings}


def main():
    parser = argparse.ArgumentParser(description='按本地选型规则检查一份实验分析 JSON，不发起模型调用')
    parser.add_argument('report', type=Path)
    parser.add_argument('--rules', required=True, type=Path, help='JSON 格式的比较规则')
    args = parser.parse_args()
    try:
        result = check(load_json(args.report.read_bytes()), load_json(args.rules.read_bytes()))
    except (KeyError, ValueError, OSError, TypeError, AttributeError, OverflowError, RecursionError) as exc:
        print(f'报告或规则格式错误 · {exc}', file=sys.stderr)
        return 3
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return {'passed': 0, 'failed': 1, 'review': 2}[result['status']]
