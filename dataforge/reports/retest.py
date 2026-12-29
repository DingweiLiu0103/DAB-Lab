"""Describe a local supplement without changing report scoring or the original run."""

import json
from collections import defaultdict
from functools import cache
from statistics import mean

from dataforge import storage as s

from . import analysis_report, history_report


def _content(task):
    value = {k: v for k, v in task.items() if k != 'id'}
    value['tags'] = sorted(task.get('tags') or [])
    if task.get('validator') == 'set' and isinstance(task.get('expected'), list):
        value['expected'] = sorted(task['expected'], key=s.digest)
    return s.digest(value)


def _partition(before, after):
    """Use both full banks, even for a run that selected only a few questions."""
    remaining = {t['id']: t for t in before['tasks']}
    by_question = {t['question']: t for t in before['tasks']}
    same_table = before.get('table_sha256') == after.get('table_sha256')
    groups = {}
    for task in after['tasks']:
        old = by_question.get(task['question'])
        if old and remaining.pop(old['id'], None):
            same = same_table and _content(task) == _content(old)
            groups[task['id']] = ('same' if same else 'changed', old['id'])
    # Ordinal IDs cannot prove lineage. A remaining same-ID edit is a possible replacement.
    for task in after['tasks']:
        tid = task['id']
        if tid not in groups:
            groups[tid] = ('changed', tid) if tid in remaining else ('added', None)
    return groups


def _bank(exp, bank):
    for ds in exp['manifest']['datasets']:
        if ds['id'] != bank['id'] or ds.get('revision') != bank.get('revision'):
            continue
        saved = {t['id']: t for t in bank['tasks']}
        if ds.get('source') != bank.get('source') or any(saved.get(t['id']) != t for t in ds['tasks']):
            break
        if ds['source'] == 'scenario-table':
            actual = exp['manifest'].get('database_fingerprints', {}).get(ds['id'] + '/main')
            if not actual or actual != ds.get('table_sha256') or actual != bank.get('table_sha256'):
                break
        return ds
    return None


def _scores(exp, ds, model):
    tasks = {(ds['id'], t['id']): (t, None) for t in ds['tasks']}
    valid = history_report._scored(exp, model, tasks, set())
    values = defaultdict(list)
    for row in exp.get('results', []):
        if row.get('model_id') == model['id'] and (row.get('dataset_id'), row.get('task_id')) in valid:
            values[row['task_id']].append(analysis_report._score(row, False))
    return {tid: mean(scores) for tid, scores in values.items()}


def _original(eid, config):
    anchor = s.get('experiments', eid, detail=False, missing_ok=True)
    if not anchor:
        return None
    with s.connect() as db:
        candidates = [anchor]
        if anchor.get('batch_id'):
            candidates = (
                json.loads(r[0])
                for r in db.execute(
                    """SELECT payload FROM objects WHERE kind='experiments'
                       AND json_extract(payload,'$.batch_id')=?""",
                    (anchor['batch_id'],),
                )
            )
        matching = [
            exp
            for exp in candidates
            if exp.get('status') == 'completed' and all(exp['config'].get(k) == v for k, v in config)
        ]
        if len(matching) != 1:
            return None
        old = matching[0]
        old.setdefault('results', []).extend(
            json.loads(r[0])
            for r in db.execute(
                """SELECT json_remove(payload,'$.trace','$.answer','$.error')
                   FROM trials WHERE experiment=?""",
                (old['id'],),
            )
        )
        return old


def _paired(exp, old, before, current_ds, model, matches, current):
    if exp.get('status') != 'completed':
        return dict(reason='待本次实验完成后核对')
    if not old or not (ds := _bank(old, before)):
        return dict(reason='原实验或对应架构、思考模式不可用')
    if old.get('diagnostic') or exp.get('diagnostic') or exp.get('grading_kind') != old.get('grading_kind'):
        return dict(reason='诊断实验或评分类型不同')
    original = next(
        (m for m in old['models'] if history_report._connection(m) == history_report._connection(model)), None
    )
    if not original:
        return dict(reason='原模型连接或版本不同')
    # The assistant stores its loop default even for one-call architectures.
    # A larger bank may also need a larger batch budget.
    ignored = {'max_batch_calls'}
    if exp['config']['architecture'] in ('text', 'single'):
        ignored.update(('max_steps', 'max_trial_tokens'))
    differences = history_report._differences(exp, old, ignore_fields=ignored)
    if differences:
        return dict(reason='条件不同 · ' + '、'.join(differences))
    prior = _scores(old, ds, original)

    # Calls stopped by a budget cannot be evidence of model improvement.
    def stopped(run, did):
        return {
            r['task_id']
            for r in run.get('results', [])
            if r.get('model_id') == model['id'] and r.get('dataset_id') == did and r.get('budget_stop')
        }

    previous_stops = stopped(old, ds['id'])
    current_stops = stopped(exp, current_ds['id'])
    pairs = [
        (prior[prev], current[tid])
        for tid, prev in matches.items()
        if prev in prior and tid in current and prev not in previous_stops and tid not in current_stops
    ]
    if not pairs:
        return dict(reason='没有双方均完整判分的未变题')
    a, b = (mean(values) for values in zip(*pairs))
    return dict(
        questions=len(pairs),
        before=a,
        after=b,
        delta=b - a,
        budget_changed=exp['config'].get('max_batch_calls') != old['config'].get('max_batch_calls'),
    )


def build(experiments):
    """Return aggregates only, for the authenticated workspace report."""
    rows = []
    original = cache(_original)
    bank = cache(lambda did: s.get('datasets', did, missing_ok=True))
    for exp in experiments:
        for ds in exp['manifest']['datasets']:
            source = ds.get('retest_source')
            if not source or ds.get('source') not in ('scenario-text', 'scenario-table'):
                continue
            before, after = bank(source['dataset_id']), bank(ds['id'])
            if (
                not before
                or not after
                or before.get('revision') != source['revision']
                or before.get('source') != ds['source']
                or not _bank(exp, after)
            ):
                rows.append(dict(dataset=ds['name'], unavailable=True))
                continue
            groups = _partition(before, after)
            chosen = {t['id'] for t in ds['tasks']}
            matches = {tid: prev for tid, (kind, prev) in groups.items() if tid in chosen and kind == 'same'}
            config = tuple(
                (k, exp['config'].get(k)) for k in ('architecture', 'thinking_mode', 'thinking_level')
            )
            old = original(source['experiment_id'], config)
            for model in exp['models']:
                current = _scores(exp, ds, model)
                scores = {}
                for kind in ('same', 'changed', 'added'):
                    ids = [tid for tid in chosen if groups[tid][0] == kind]
                    values = [current[tid] for tid in ids if tid in current]
                    scores[kind] = dict(
                        questions=len(ids), scored=len(values), pass1=mean(values) if values else None
                    )
                rows.append(
                    dict(
                        dataset=ds['name'],
                        revision=ds['revision'],
                        original_revision=source['revision'],
                        experiment_id=exp['id'],
                        model_id=model['id'],
                        groups=scores,
                        paired=_paired(exp, old, before, ds, model, matches, current),
                    )
                )
    return rows
