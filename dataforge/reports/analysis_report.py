"""Selection reports from frozen experiment snapshots. No database or model access."""

import hashlib
import json
import math
import random
from collections import Counter, defaultdict
from itertools import combinations
from statistics import fmean

from dataforge.datasets import scopes
from dataforge.models import providers, thinking_levels
from dataforge.scenarios.questions import invalid_format

BOOTSTRAP_DRAWS = 2000
# These are local interpretation thresholds, not requirements of the benchmark.
MIN_QUESTIONS = 10
MIN_REPEATS = 5


def _digest(value):
    payload = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(payload.encode()).hexdigest()


def _conditions(exp, across_architectures=False, across_thinking=False):
    """Never trust a caller-supplied protocol hash as the sole compatibility check."""
    manifest = dict(exp['manifest'])
    manifest['datasets'] = [{k: v for k, v in d.items() if k != 'created_at'} for d in manifest['datasets']]
    config = dict(exp['config'])
    if across_thinking:
        config.pop('thinking_mode', None)
        manifest.pop('thinking_mode', None)
        manifest.pop('thinking_options', None)
    if across_architectures:
        # The protocol hash includes the architecture, so compare the underlying
        # snapshots without the architecture and its exposed tools in this view.
        config.pop('architecture')
        config.pop('python_tool', None)
        for field in ('architecture', 'tools', 'python_tool', 'python_runtime', 'python_limits'):
            manifest.pop(field, None)
    return _digest(
        {
            'protocol_hash': None if across_architectures or across_thinking else exp.get('protocol_hash'),
            'manifest': manifest,
            'config': config,
            'grading_kind': exp.get('grading_kind'),
            'commit': exp.get('benchmark_commit'),
            'diagnostic': exp.get('diagnostic'),
        }
    )


def _bins(experiments):
    """A saved connection participates at most once per matched comparison."""
    conditions = defaultdict(list)
    seen = set()
    for exp in experiments:
        if exp['id'] in seen:
            raise ValueError('同一实验只能选择一次')
        seen.add(exp['id'])
        models = {m['id'] for m in exp['models']}
        if not models or len(models) != len(exp['models']):
            raise ValueError('模型连接缺失或重复')
        if not exp.get('manifest', {}).get('datasets') or not exp.get('config', {}).get('architecture'):
            raise ValueError('实验缺少数据或架构快照')
        if type(exp['config'].get('repeats')) is not int or not 1 <= exp['config']['repeats'] <= 20:
            raise ValueError('实验重复次数无效')
        key = _conditions(exp)
        # Within one experiment the same manifest applies to all models. Across
        # experiments, missing protocol evidence must preclude matching.
        if not exp.get('protocol_hash') or not exp['manifest'].get('protocol'):
            key += ':' + exp['id']
        bins = conditions[key]
        for used, cohort in bins:
            if used.isdisjoint(models):
                used.update(models)
                cohort.append(exp)
                break
        else:
            bins.append((set(models), [exp]))
    return [(key, cohort) for key, bins in conditions.items() for _, cohort in bins]


def _macro(values):
    """Average over repetitions, then questions, then datasets with equal weights."""
    strata = defaultdict(list)
    for (ds, _), value in values.items():
        strata[ds].append(value)
    return fmean(fmean(x) for x in strata.values()) if strata else None


def _pass_at_k(n, correct, k):
    # Equivalent to the pinned DAB estimator. Never extrapolate past available n.
    if k > n:
        return None
    if k == 1:
        return correct / n
    return 1 - math.comb(n - correct, k) / math.comb(n, k)


def _bootstrap(values):
    """Sample entire questions within each fixed dataset. Repeats stay together."""
    strata = defaultdict(list)
    for key in sorted(values):
        strata[key[0]].append(values[key])
    if not strata or min(map(len, strata.values())) < 2:
        return None
    if all(len(set(seq)) == 1 for seq in strata.values()):
        point = fmean(seq[0] for seq in strata.values())
        return [point, point]
    randomizer = random.Random(42)
    draws = []
    for _ in range(BOOTSTRAP_DRAWS):
        draws.append(fmean(fmean(randomizer.choices(a, k=len(a))) for a in strata.values()))
    draws.sort()
    return [draws[49], draws[1949]]


def _validator_error(row):
    grading = row.get('grading')
    return bool(row.get('validation_error') or isinstance(grading, dict) and grading.get('status') == 'error')


def _score(row, official):
    if _validator_error(row) or row.get('status') not in ('completed', 'failed'):
        return None
    value = row.get('official_passed') if official else row.get('passed')
    if type(value) is not bool:
        return None
    if official and row.get('passed') is not value:
        return None
    grading = row.get('grading')
    if official and isinstance(grading, dict) and grading.get('is_valid', value) is not value:
        return None
    if row.get('status') == 'failed' and value:
        return None
    return int(value)


def _failure(row, score, validator=None):
    # A finish reason belongs to the final model step, not an earlier tool turn.
    if score == 0 and row.get('status') in ('failed', 'completed') and not row.get('budget_stop'):
        last = next((e for e in reversed(row.get('trace') or []) if e.get('event') == 'model'), {})
        intervals = row.get('request_intervals') or []
        if (not intervals or intervals[-1][2]) and (last.get('usage') or {}).get('finish_reason') in (
            'length',
            'max_tokens',
        ):
            return '输出截断'
        if validator and row['status'] == 'completed':
            if invalid_format(row.get('answer'), validator):
                return '格式不符'
            if validator == 'numeric':
                return '数值错误'
    if row.get('budget_stop'):
        return '用量未知' if row['budget_stop'] == 'unknown_usage' else '预算停止'
    if _validator_error(row):
        return '判分异常'
    if row.get('status') == 'cancelled':
        return '已取消'
    if row.get('status') in ('failed', 'interrupted'):
        text = str(row.get('error') or '').lower()
        for reason, indicators in (
            ('模型接口', ('http ', '模型接口', 'api key', '无法连接模型', 'connection', '模型响应过大')),
            ('超时', ('timeout', 'timed out', '超时', '时间上限')),
            ('迭代上限', ('迭代上限', 'step limit', 'iteration limit')),
            ('输出格式', ('json', 'expecting value', 'unterminated string', '未提交答案')),
            ('数据查询', ('database', 'sql', '数据库', 'query', '列名', '表名')),
        ):
            if any(key in text for key in indicators):
                return reason
        return '运行失败'
    if score is None:
        return '未评分'
    if not score:
        return '答案未通过'
    return None


def _number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _group_scores(name, keys, clusters, repeats):
    measured = {key: clusters[key] for key in keys if key in clusters}
    return {
        'name': name,
        'question_count': len(keys),
        'total': len(keys) * repeats,
        'scored': sum(len(v) for v in measured.values()),
        'passed': sum(sum(v) for v in measured.values()),
        'pass1': _macro({key: fmean(v) for key, v in measured.items()}),
    }


def _matches_trial(row, model, config, task):
    """Validate a scored repeat against its frozen question, model and mode."""
    rep = row.get('repeat')
    return (
        type(rep) is int
        and 0 <= rep < config['repeats']
        and row.get('thinking_mode', 'default') == config.get('thinking_mode', 'default')
        and row.get('thinking_api') == config.get('thinking_api')
        and row.get('thinking_level') == config.get('thinking_level')
        and row.get('thinking_param') == config.get('thinking_params', {}).get(model['id'])
        and ('model_version' not in row or (row['model_version'] or '') == (model.get('version') or ''))
        and ('question' not in row or row['question'] == task.get('question'))
    )


def _question_trials(model, exp, rows, tasks, repeats, datasets):
    """Validate and score once for both the full report and scoped question lookups."""
    official = {d['id'] for d in datasets if d.get('source') == 'dab-official'}
    by_key = defaultdict(list)
    invalid = 0
    for row in rows:
        task_key = (row.get('dataset_id'), row.get('task_id'))
        rep = row.get('repeat')
        if task_key not in tasks or not _matches_trial(row, model, exp['config'], tasks[task_key]):
            invalid += 1
            continue
        by_key[(*task_key, rep)].append(row)
    # Keep raw questions, answers and traces out of shareable reports.
    # The array index is the original repeat, including gaps from cancelled runs.
    questions = {
        key: {
            'dataset_id': key[0],
            'task_id': key[1],
            'scores': [None] * repeats,
            'errors': {},
            'wrong_fields': {},
        }
        for key in tasks
    }
    trials = []
    for key, records in by_key.items():
        if len(records) != 1:
            questions[key[:2]]['errors'][key[2]] = '重复记录'
            invalid += len(records)
            continue
        row = records[0]
        scored = _score(row, key[0] in official)
        question = questions[key[:2]]
        question['scores'][key[2]] = scored
        validator = tasks[key[:2]].get('validator') if exp['config'].get('architecture') == 'text' else None
        failure = _failure(row, scored, validator)
        if failure in ('格式不符', '数值错误'):
            question.setdefault('misses', {})[key[2]] = failure
        elif failure and failure != '答案未通过':
            question['errors'][key[2]] = failure
        trials.append((key, row, scored, failure))
    return questions, trials, invalid


def question_scores(exp, model_id):
    """Use the saved task and model snapshots without generating charts or confidence intervals."""
    model = next((m for m in exp['models'] if m['id'] == model_id), None)
    if not model:
        raise ValueError('实验中没有这个模型')
    datasets = exp['manifest']['datasets']
    tasks = {(d['id'], t['id']): t for d in datasets for t in d['tasks']}
    rows = (r for r in exp.get('results') or () if r.get('model_id') == model_id)
    questions, _, _ = _question_trials(model, exp, rows, tasks, exp['config']['repeats'], datasets)
    return questions


def _measure(model, exp, rows, tasks, repeats, datasets, tag_tasks):
    questions, trials, invalid = _question_trials(model, exp, rows, tasks, repeats, datasets)
    mode = exp['config'].get('thinking_mode', 'default')
    official = {d['id'] for d in datasets if d.get('source') == 'dab-official'}
    field_scores = defaultdict(list)
    paired, durations, tokens, costs = {}, [], [], []
    clusters, tools = defaultdict(list), defaultdict(Counter)
    strict = defaultdict(list)
    strict_disagreements = 0
    failures = Counter()
    observed = tool_calls = tool_errors = validation_errors = model_calls = 0
    reasoning, detected = [], 0
    for key, row, scored, failure in trials:
        question = questions[key[:2]]
        observed += 1
        count = row.get('reasoning_tokens')
        if type(count) is int and count >= 0:
            reasoning.append(count)
        if row.get('reasoning_detected') or (type(count) is int and count > 0):
            detected += 1
        if scored is not None:
            if row.get('grading_kind') == 'invoice':
                for field, outcome in (row.get('grading') or {}).get('fields', {}).items():
                    field_scores[field].append(outcome['passed'])
                    if not outcome['passed']:
                        question['wrong_fields'].setdefault(field, []).append(key[2])
            paired[key] = scored
            clusters[key[:2]].append(scored)
            if type(row.get('strict_passed')) is bool:
                strict[key[:2]].append(int(row['strict_passed']))
                if key[0] in official and row['strict_passed'] != scored:
                    strict_disagreements += 1
        if failure:
            failures[failure] += 1
        validation_errors += int(_validator_error(row))
        if _number(row.get('seconds')):
            durations.append(row['seconds'])
        # Do not infer a free request from missing usage in an API response.
        usage_known = _number(row.get('tokens')) and row.get('usage_known', True)
        if row.get('status') == 'failed' and row.get('tokens') == 0:
            usage_known = False
        # Failed requests have a timing interval but no model response in the trace.
        model_calls += sum(not ok for _, _, ok in row.get('request_intervals') or ())
        for event in row.get('trace') or ():
            if event.get('event') == 'model':
                model_calls += 1
                usage = event.get('usage') or {}
                if not (_number(usage.get('prompt_tokens')) and _number(usage.get('completion_tokens'))):
                    usage_known = False
            if event.get('event') != 'tool':
                continue
            name = event.get('name') or 'unknown'
            tool_calls += 1
            tools[name]['calls'] += 1
            result = event.get('result')
            if event.get('error') or isinstance(result, dict) and result.get('error'):
                tool_errors += 1
                tools[name]['errors'] += 1
        if usage_known:
            tokens.append(row['tokens'])
        if usage_known and model.get('price_configured', True) and _number(row.get('cost')):
            costs.append(row['cost'])
    total = len(tasks) * repeats
    complete = bool(
        total
        and exp.get('status') == 'completed'
        and not invalid
        and len(paired) == total
        and observed == total
    )
    point = {key: fmean(seq) for key, seq in clusters.items()}
    # Pairwise agreement, not probability of giving a correct answer.
    agreement = {}
    for key, seq in clusters.items():
        n, c = len(seq), sum(seq)
        if n >= 2:
            agreement[key] = (math.comb(c, 2) + math.comb(n - c, 2)) / math.comb(n, 2)
    pass_k = {'1': _macro(point)}
    if complete:
        for k in sorted({2, 3, 5, 10, 15, 20, repeats}):
            if 1 < k <= repeats:
                pass_k[str(k)] = _macro(
                    {key: _pass_at_k(len(seq), sum(seq), k) for key, seq in clusters.items()}
                )
    durations.sort()
    # These describe the connected data sources, not what an individual task requires.
    environment_tags = {'official-dab', '多库查询', '异构数据', '异构查询', '文档查询'}
    environment_tags.update((d.get('official') or {}).get('dataset') for d in datasets)
    counted = bool(observed and len(reasoning) == observed)
    conflict = bool((mode == 'off' and detected) or (mode == 'on' and counted and not detected))
    metrics = {
        'questions': list(questions.values()),
        'invoice_fields': {k: {'passed': sum(v), 'scored': len(v)} for k, v in field_scores.items()},
        'thinking_mode': mode,
        'thinking_level': exp['config'].get('thinking_level'),
        'thinking_param': exp['config'].get('thinking_params', {}).get(model['id']),
        'reasoning_detected_trials': detected,
        'reasoning_tokens': sum(reasoning) if counted else None,
        'avg_reasoning_tokens': fmean(reasoning) if counted else None,
        'thinking_conflict': conflict,
        'model_id': model['id'],
        'model_name': model.get('name') or model.get('model') or model['id'],
        'performance': exp.get('performance', {}).get(model['id']),
        'model': model.get('model', ''),
        'version': model.get('version') or '',
        'experiment_id': exp['id'],
        'complete': complete,
        'completed': observed,
        'total': total,
        'scored': len(paired),
        'passed': sum(paired.values()),
        'official_scored': sum(key[0] in official for key in paired),
        'strict_scored': sum(map(len, strict.values())),
        'strict_passed': sum(map(sum, strict.values())),
        'strict_pass1': _macro({key: fmean(seq) for key, seq in strict.items()}),
        'strict_disagreements': strict_disagreements,
        'pass1': pass_k['1'],
        'pass_at_k': pass_k,
        'ci95': _bootstrap(point) if complete else None,
        'stability': _macro(agreement) if complete else None,
        'repeated_questions': len(agreement),
        'tokens': sum(tokens) if observed and len(tokens) == observed else None,
        'avg_tokens': fmean(tokens) if observed and len(tokens) == observed else None,
        'cost': math.fsum(costs) if observed and len(costs) == observed else None,
        'avg_cost': fmean(costs) if observed and len(costs) == observed else None,
        'avg_seconds': fmean(durations) if observed and len(durations) == observed else None,
        'p95_seconds': durations[math.ceil(0.95 * observed) - 1]
        if observed and len(durations) == observed
        else None,
        'tool_calls': tool_calls,
        'tool_errors': tool_errors,
        'model_calls': model_calls,
        'tool_error_rate': tool_errors / tool_calls if tool_calls else None,
        'tools': [
            {'name': name, 'calls': counts['calls'], 'errors': counts['errors']}
            for name, counts in sorted(tools.items())
        ],
        'failures': dict(failures.most_common()),
        'validation_errors': validation_errors,
        'invalid_rows': invalid,
        'datasets': [
            {
                'id': d['id'],
                **_group_scores(
                    d.get('name') or d['id'], [(d['id'], t['id']) for t in d['tasks']], clusters, repeats
                ),
            }
            for d in datasets
        ],
        'tags': [
            _group_scores(tag, keys, clusters, repeats)
            for tag, keys in sorted(tag_tasks.items())
            if not official or tag not in environment_tags
        ],
    }
    return metrics, paired


def _differences(a, b):
    differences = defaultdict(list)
    for key in sorted(a.keys() & b.keys()):
        differences[key[:2]].append(b[key] - a[key])
    values = {key: fmean(seq) for key, seq in differences.items()}
    return values, {
        'paired_questions': len(values),
        'paired_trials': sum(map(len, differences.values())),
        'wins': sum(v > 0 for v in values.values()),
        'losses': sum(v < 0 for v in values.values()),
        'ties': sum(v == 0 for v in values.values()),
        'delta': _macro(values),
    }


def _label(model):
    version = model['version']
    return model['model_name'] + (f' · {version}' if version else '')


def _pair(baseline, candidate, complete, repeats, demo, same_target):
    base, a = baseline
    other, b = candidate
    values, counts = _differences(a, b)
    interval = _bootstrap(values) if complete else None
    deltas = {}
    for name in ('avg_cost', 'avg_seconds', 'avg_tokens', 'tool_error_rate', 'stability'):
        deltas[name + '_delta'] = (
            other[name] - base[name] if other[name] is not None and base[name] is not None else None
        )
    decision = 'insufficient'
    small_sample = False
    if not complete:
        reason = '实验未完整判分或记录不匹配。请检查异常并补齐结果。'
    elif demo:
        reason = '包含演示题或合成样本，不能据此给出正式选型建议。'
    elif same_target:
        reason = '两条连接指向相同的模型、服务和版本，无法判断换模收益。'
    elif any(m['failures'].get('模型接口') for m in (base, other)):
        reason = '有模型接口异常，请排除服务或连接问题后再比较。'
    elif len(values) < MIN_QUESTIONS or repeats < MIN_REPEATS or not interval:
        small_sample = True
        reason = (
            f'本地选型建议至少配对 {MIN_QUESTIONS} 题，每库至少 2 题，每题至少运行 '
            f'{MIN_REPEATS} 次。目前仅可描述样本表现。'
        )
    elif interval[0] <= 0 <= interval[1]:
        decision, reason = 'inconclusive', '通过率差值的 95% 区间包含零，现有证据无法区分两者。'
    elif interval[1] < 0:
        decision, reason = 'retain', '候选通过率的配对差值区间低于零。若以准确性为先，建议保留基线。'
    else:
        tradeoffs = []
        for metric, label in (('avg_cost', '成本'), ('avg_seconds', '耗时'), ('avg_tokens', 'Token 用量')):
            change = deltas[metric + '_delta']
            if change is None:
                tradeoffs.append(label + '未知')
            elif change > 0:
                tradeoffs.append(label + '上升')
        if deltas['stability_delta'] is not None and deltas['stability_delta'] < 0:
            tradeoffs.append('稳定性降低')
        if (deltas['tool_error_rate_delta'] or 0) > 0 or (not base['tool_calls'] and other['tool_errors']):
            tradeoffs.append('工具错误增加')
        if tradeoffs:
            decision = 'tradeoff'
            reason = '候选通过率较高，但' + '、'.join(tradeoffs) + '。建议结合业务预算复核。'
        else:
            decision, reason = (
                'candidate',
                '候选通过率较高，已测资源与稳定性指标未见退步。建议在同类任务上试用。',
            )
    return {
        'baseline_id': base['model_id'],
        'candidate_id': other['model_id'],
        'baseline': _label(base),
        'candidate': _label(other),
        **counts,
        'ci95': interval,
        'decision': decision,
        'reason': reason,
        'small_sample': small_sample,
        **deltas,
    }


def _benchmark_scope(dataset):
    proof = dataset.get('benchmark')
    if (
        dataset.get('source') != 'scenario-text'
        or not isinstance(proof, dict)
        or proof.get('official') is not False
        or proof.get('upstream') != 'google/BIG-bench'
    ):
        return {}
    fields = (
        'upstream',
        'task',
        'commit',
        'sha256',
        'repository_license',
        'attribution',
        'protocol',
        'execution',
    )
    if not all(isinstance(proof.get(key), str) and proof[key] for key in fields):
        return {}
    return {'benchmark': {key: proof[key] for key in (*fields, 'official')}}


def _group(key, cohort, baseline_id, architecture_entries):
    first = cohort[0]
    config = first['config']
    manifest = first['manifest']
    datasets = manifest['datasets']
    repeats = config['repeats']
    tasks, tag_tasks, scope = {}, defaultdict(list), []
    if len({d['id'] for d in datasets}) != len(datasets):
        raise ValueError('数据集编号重复')
    for ds in datasets:
        if not ds.get('tasks'):
            raise ValueError('数据集缺少题目快照')
        scope.append(
            {
                'id': ds['id'],
                'name': ds.get('name') or ds['id'],
                'source': ds.get('source'),
                'revision': ds.get('revision'),
                'task_ids': [t['id'] for t in ds['tasks']],
                **_benchmark_scope(ds),
            }
        )
        for task in ds['tasks']:
            task_key = (ds['id'], task['id'])
            if task_key in tasks:
                raise ValueError('数据集内题目编号重复')
            tasks[task_key] = task
            tags = task.get('tags') or []
            if isinstance(tags, list):
                for tag in {t.strip() for t in tags if isinstance(t, str) and t.strip()}:
                    tag_tasks[tag].append(task_key)

    measured, targets = {}, {}
    valid = all(
        manifest.get(name, value) == value
        for name, value in config.items()
        if name
        in (
            'architecture',
            'python_tool',
            'temperature',
            'max_tokens',
            'max_steps',
            'max_trial_tokens',
            'max_batch_calls',
            'trial_timeout',
            'concurrency',
        )
    )
    for exp in cohort:
        mode = exp['config'].get('thinking_mode', 'default')
        adapter = exp['config'].get('thinking_api')
        if mode != exp['manifest'].get('thinking_mode', 'default') or adapter != exp['manifest'].get(
            'thinking_api'
        ):
            valid = False
        if mode == 'level':
            level = exp['config'].get('thinking_level')
            try:
                expected = thinking_levels.compile_level(
                    level, exp['config'].get('thinking_params'), [m['id'] for m in exp['models']]
                )
                if (
                    adapter != 'level'
                    or exp['manifest'].get('thinking_level') != level
                    or exp['manifest'].get('thinking_options') != expected
                ):
                    valid = False
            except ValueError:
                valid = False
        elif mode != 'default':
            flag = {'enable_thinking': mode == 'on'}
            expected = {'chat_template_kwargs': flag} if adapter == 'template' else flag
            if adapter == 'auto':
                expected = {m['id']: providers.options(m, mode) for m in exp['models']}
            if (
                mode not in ('on', 'off')
                or adapter not in ('template', 'direct', 'auto')
                or exp['manifest'].get('thinking_options') != expected
            ):
                valid = False
        results = defaultdict(list)
        for row in exp.get('results') or []:
            results[row.get('model_id')].append(row)
        total = len(tasks) * repeats * len(exp['models'])
        if exp.get('total', total) != total:
            valid = False
        for model in exp['models']:
            mid = model['id']
            targets[mid] = (model.get('base_url'), model.get('model'), model.get('version') or '')
            measured[mid] = _measure(model, exp, results.pop(mid, []), tasks, repeats, datasets, tag_tasks)
        if results:
            valid = False

    models = [m for m, _ in measured.values()]
    models.sort(key=lambda m: m['model_id'] != baseline_id)
    complete = valid and all(m['complete'] for m in models)
    synthetic = any(d.get('id') == 'invoice-zh-v1' for d in datasets)
    demo = any(d.get('source') == 'demo' for d in datasets)
    warnings, pairs = [], []
    if any(m['thinking_conflict'] for m in models):
        warnings.append('接口返回的推理信号与请求模式不符。请检查模型支持情况，本组不参与思考模式配对。')
    elif mode == 'level':
        warnings.append(
            '按请求的思考等级统计。不同模型的同名等级不保证使用相同推理预算，接口也可能忽略参数。'
        )
    elif mode != 'default' and any(
        not m['reasoning_detected_trials'] and m['reasoning_tokens'] is None for m in models
    ):
        warnings.append('按请求的思考模式展示。接口未提供足够的推理用量信息，无法确认开关实际生效。')
    diagnostic = first.get('diagnostic')
    if diagnostic:
        warnings.append('诊断复跑只覆盖所选题目，不替换原成绩，不用于正式选型。')
    if not complete:
        warnings.append('存在未完成、未评分、重复或与快照不符的记录。仅统计可用结果，不推断选型结论。')
        for model in models:
            model['ci95'] = None
    elif first.get('protocol_hash') and manifest.get('protocol'):
        for exp in cohort:
            for model in exp['models']:
                architecture_entries.append((exp, model, measured[model['id']]))
    if any(m['validation_errors'] for m in models):
        warnings.append('判分异常已从通过率分母剔除，请修复后复测。')
    if any(m['strict_disagreements'] for m in models):
        warnings.append('部分官方判分与严格复核结果不同。主指标采用官方判分，请查看试验明细。')
    if synthetic:
        warnings.append('合成发票仅用于字段识别测试，结果不代表真实票据表现。')
    elif first.get('grading_kind') == 'invoice':
        warnings.append('整票通过要求所选字段全部正确。字段准确率按已评分票据统计。')
    elif demo:
        warnings.append('含演示数据，不用于正式选型。')
    if repeats == 1:
        warnings.append('每题仅运行一次，无法估计重复稳定性。')
    if complete and any(m['ci95'] and m['ci95'][0] == m['ci95'][1] for m in models):
        warnings.append('重采样区间收缩为单点时，仍不能排除样本以外的不确定性。')
    if any(m['avg_cost'] is None for m in models):
        warnings.append('缺少价格或完整用量，相关成本未知。')
    if len(cohort) > 1:
        warnings.append('不同实验按相同快照配对，服务负载与运行时间可能影响资源指标。')
    if baseline_id not in measured:
        warnings.append('本组没有所选基线，无法配对。')
    else:
        for mid, entry in measured.items():
            if mid != baseline_id:
                same = bool(targets[mid][1]) and targets[baseline_id] == targets[mid]
                pair = _pair(measured[baseline_id], entry, complete, repeats, demo or synthetic, same)
                if diagnostic:
                    pair.update(
                        decision='insufficient',
                        reason='诊断复跑结果仅供排查，不推断换模收益。',
                        small_sample=False,
                    )
                pairs.append(pair)
    experiment_ids = [exp['id'] for exp in cohort]
    return {
        'group_id': _digest([key, experiment_ids])[:16],
        **({'diagnostic': diagnostic} if diagnostic else {}),
        'architecture': config['architecture'],
        **(
            {
                'ocr_prompt': {
                    'system': manifest.get('system_prompt', ''),
                    'user': manifest.get('user_prompt', datasets[0]['tasks'][0].get('question', '')),
                }
            }
            if first.get('grading_kind') == 'invoice' and not synthetic
            else {}
        ),
        'thinking_mode': mode,
        'thinking_api': adapter,
        'thinking_level': config.get('thinking_level'),
        'protocol': manifest.get('protocol'),
        'protocol_hash': first.get('protocol_hash'),
        'grading_kind': first.get('grading_kind'),
        'benchmark_commit': first.get('benchmark_commit'),
        'python_tool': bool(manifest.get('python_tool')),
        'budget': {
            k: config.get(k)
            for k in (
                'temperature',
                'max_tokens',
                'max_steps',
                'trial_timeout',
                'concurrency',
                'max_trial_tokens',
                'max_batch_calls',
            )
        },
        'experiment_ids': experiment_ids,
        'scope': scope,
        **(
            {'question_scope': scopes.describe(datasets, first.get('benchmark_commit'))}
            if first.get('grading_kind') == 'official-dab'
            else {}
        ),
        'question_count': len(tasks),
        'repeats': repeats,
        'complete': complete,
        'warnings': warnings,
        'models': models,
        'pairs': pairs,
    }


def _architecture_pairs(entries):
    """Compare each architecture once per model snapshot, without pooling histories."""
    order = ('single', 'react', 'plan')
    fingerprints, families = {}, defaultdict(list)
    for exp, model, measured in entries:
        arch = exp['config']['architecture']
        if arch not in order:
            continue
        if exp['id'] not in fingerprints:
            fingerprints[exp['id']] = _conditions(exp, across_architectures=True)
        key = (fingerprints[exp['id']], model['id'])
        for snapshot, variants in families[key]:
            if snapshot == model and arch not in variants:
                variants[arch] = (exp['manifest'], measured)
                break
        else:
            families[key].append((model, {arch: (exp['manifest'], measured)}))

    pairs = []
    for family in families.values():
        for _, variants in family:
            for base_arch, cand_arch in combinations(sorted(variants, key=order.index), 2):
                left, (base, a) = variants[base_arch]
                right, (other, b) = variants[cand_arch]
                if a.keys() != b.keys():
                    continue
                if (
                    left.get('python_tool')
                    and right.get('python_tool')
                    and any(left.get(k) != right.get(k) for k in ('python_runtime', 'python_limits'))
                ):
                    continue
                _, counts = _differences(a, b)
                pairs.append(
                    {
                        'model_id': base['model_id'],
                        'model_name': base['model_name'],
                        'model': base['model'],
                        'version': base['version'],
                        'baseline_architecture': base_arch,
                        'candidate_architecture': cand_arch,
                        'baseline_experiment_id': base['experiment_id'],
                        'candidate_experiment_id': other['experiment_id'],
                        'baseline_python_tool': bool(left.get('python_tool')),
                        'candidate_python_tool': bool(right.get('python_tool')),
                        'tools_changed': any(left.get(k) != right.get(k) for k in ('tools', 'python_tool')),
                        'reason': '仅描述同一模型在相同题目与预算下的变化。架构与工具可能同时变化。',
                        **counts,
                    }
                )
    return pairs


def _thinking_pairs(entries):
    """Compare completed off/on snapshots, never inferred modes or pooled runs."""
    families = defaultdict(lambda: {'off': [], 'on': []})
    fingerprints = {}
    for exp, model, measurement in entries:
        mode = exp['config'].get('thinking_mode')
        if mode not in ('off', 'on') or measurement[0]['thinking_conflict']:
            continue
        if exp['id'] not in fingerprints:
            fingerprints[exp['id']] = _conditions(exp, across_thinking=True)
        key = (fingerprints[exp['id']], _digest(model))
        families[key][mode].append((exp, measurement))
    pairs = []
    for variants in families.values():
        # Prefer exact batch partners, then pair any remaining independent runs once.
        for same_batch in (True, False):
            for base_exp, (base, a) in list(variants['off']):
                partner = next(
                    (
                        item
                        for item in variants['on']
                        if not same_batch
                        or (base_exp.get('batch_id') and item[0].get('batch_id') == base_exp['batch_id'])
                    ),
                    None,
                )
                if not partner:
                    continue
                variants['off'].remove((base_exp, (base, a)))
                variants['on'].remove(partner)
                other_exp, (other, b) = partner
                if a.keys() != b.keys():
                    continue
                values, counts = _differences(a, b)
                diff = {
                    key + '_delta': other[key] - base[key]
                    if other[key] is not None and base[key] is not None
                    else None
                    for key in ('avg_seconds', 'avg_tokens', 'avg_reasoning_tokens', 'avg_cost')
                }
                pairs.append(
                    {
                        'model_id': base['model_id'],
                        'architecture': base_exp['config']['architecture'],
                        'baseline_experiment_id': base_exp['id'],
                        'candidate_experiment_id': other_exp['id'],
                        'baseline_mode': 'off',
                        'candidate_mode': 'on',
                        'ci95': _bootstrap(values),
                        'signals_consistent': base['reasoning_tokens'] == 0
                        and other['reasoning_detected_trials'] > 0,
                        **counts,
                        **diff,
                    }
                )
    return pairs


def build_report(experiments, baseline_id=None):
    """Analyze immutable trial snapshots independently of current saved connections."""
    experiments = list(experiments)
    bins = _bins(experiments)
    if experiments and baseline_id is None:
        baseline_id = experiments[0]['models'][0]['id']
    architecture_entries = []
    groups = [_group(key, cohort, baseline_id, architecture_entries) for key, cohort in bins]
    architecture_pairs = _architecture_pairs(architecture_entries)
    thinking_pairs = _thinking_pairs(architecture_entries)
    warnings = []
    if len({(g['architecture'], g['thinking_mode'], g.get('thinking_level')) for g in groups}) < len(groups):
        warnings.append('同架构的独立实验或条件不同的结果已分组，未合并计算。')
    all_ids = [m['model_id'] for group in groups for m in group['models']]
    variants = defaultdict(list)
    for exp in experiments:
        for model in exp['models']:
            variants[model['id']].append(model)
    if any(any(m != models[0] for m in models[1:]) for models in variants.values()):
        warnings.append('同一连接在不同实验中的配置有变化，模型和价格均以各次快照为准。')
    if groups and baseline_id not in all_ids:
        warnings.append('所选基线不在这些实验中。')
    pairs = [pair for group in groups for pair in group['pairs']]
    evidence = [p for p in pairs if p['decision'] in ('candidate', 'tradeoff', 'retain')]
    if not groups:
        status, summary = 'empty', '请选择要分析的实验。'
    elif any(not g['complete'] for g in groups):
        status, summary = 'incomplete', '部分实验未完整判分，暂不作整体选型判断。'
    elif not pairs:
        status = 'descriptive'
        if thinking_pairs:
            summary = '按相同模型、架构、题目和预算配对。差值为开启思考减去关闭思考。'
        elif architecture_pairs:
            summary = '可观察同一模型在不同架构上的表现。缺少同条件的模型配对，无法判断换模收益。'
        elif len(set(all_ids)) == 1:
            summary = '仅有一个模型连接，无法判断替换收益。'
        else:
            summary = '尚无条件一致的基线与候选，请按相同配置和题目补测。'
    elif not evidence:
        status, summary = 'inconclusive', '现有样本不足以支持替换基线。请查看各组配对结果。'
    elif len(pairs) == 1:
        status, summary = 'evidence', evidence[0]['reason']
    else:
        status = 'evidence'
        summary = (
            f'{len(pairs)} 项配对中有 {len(evidence)} 项达到本地选型的证据要求。'
            '请按对应架构和任务范围查看建议。'
        )
    return {
        'baseline_id': baseline_id,
        'status': status,
        'summary': summary,
        'warnings': warnings,
        'groups': groups,
        'architecture_pairs': architecture_pairs,
        'thinking_pairs': thinking_pairs,
        'method': {
            'thinking_pairs': '逐题对比同一模型在相同架构、参数格式、题目和预算下的两种请求。推理 Token 来自接口，不重复计入总量。未报告的用量显示为未知。',
            'pass1': '按题平均各次得分，再按数据集内题目、数据集逐层等权平均。未判分项不计入分母。',
            'pass_at_k': '在每题已有运行中无放回抽取 k 次，估计至少一次通过的概率。',
            'strict_pass1': '仅统计可严格复核的题目。官方任务的主指标始终来自官方验证器。',
            'stability': '同题两次判定一致的比例，按题与数据集等权。稳定失败也计为一致。',
            'ci95': '差值为候选减基线。固定数据集，按题配对重采样 2000 次，取 95% 百分位区间。'
            '每库至少 2 题。区间仅针对单个比较，未校正多重比较。',
            'architecture_pairs': '相同连接与版本按题对齐，比较两种架构下各题的平均通过率。'
            '通过率提高、降低和不变的题数分别记作胜、负、平。仅描述样本。',
            'decision': f'本地建议至少 {MIN_QUESTIONS} 道配对题且每题至少 {MIN_REPEATS} 次。'
            '仅针对所测任务。重复运行未必独立，成本和耗时为样本均值。',
        },
    }
