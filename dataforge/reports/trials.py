"""Authenticated drill-down. Read one trial instead of returning a whole experiment."""

import json

from dataforge import storage as s
from dataforge.evaluation import engine
from dataforge.evaluation.experiments import public_experiment
from dataforge.reports import analysis_report

DETAIL = (
    'id',
    'dataset_id',
    'task_id',
    'model_id',
    'model_name',
    'model_version',
    'repeat',
    'question',
    'answer',
    'status',
    'error',
    'validation_error',
    'grading',
    'official_passed',
    'passed',
    'strict_passed',
    'grading_kind',
    'trace',
    'tokens',
    'usage_known',
    'budget_stop',
    'cost',
    'seconds',
    'tool_errors',
    'tool_calls',
)


def progress(ident, seen=None, logs=False):
    """Append-only trial rows and the completed counter share a transaction.

    A browser that has the current count needs only live metadata. Otherwise
    read one compact projection for both the comparison and the results table.
    """
    if seen is not None and (type(seen) is not int or seen < 0):
        raise ValueError('无效的结果位置')
    with s.connect() as db:
        db.execute('BEGIN')
        row = db.execute("SELECT payload FROM objects WHERE kind='experiments' AND id=?", (ident,)).fetchone()
        if not row:
            raise ValueError('记录不存在')
        exp = json.loads(row[0])
        if exp.get('grading_kind') == 'benchmark':
            # A benchmark appends one row per level, not per completed call.
            exp.setdefault('results', []).extend(
                json.loads(r[0])
                for r in db.execute('SELECT payload FROM trials WHERE experiment=? ORDER BY rowid', (ident,))
            )
            return {'experiment': public_experiment(exp, True)}
        unchanged = seen is not None and exp.get('stats', {}).get('completed') == seen
        inline = exp.pop('results', [])
        rows = []
        if not unchanged:
            rows = [{k: v for k, v in trial.items() if k != 'trace'} for trial in inline]
            rows.extend(
                json.loads(r[0])
                for r in db.execute(
                    "SELECT json_remove(payload, '$.trace') FROM trials WHERE experiment=? ORDER BY rowid",
                    (ident,),
                )
            )
            exp['results'] = rows
    public = public_experiment(exp, True)
    # Live logs can be large too. Only a browser viewing that tab needs them.
    public.pop('live_trace', None)
    if not logs:
        for item in public.get('live_trials', []):
            item.pop('trace', None)
    result = {'experiment': public}
    if not unchanged:
        result['comparison'] = engine.compare(exp)
    else:
        public.pop('performance', None)
    if seen is not None and (unchanged or seen <= len(rows)):
        result['offset'] = seen
        for key in ('manifest', 'models', 'config', 'question_scope'):
            public.pop(key, None)
        if not unchanged:
            public['results'] = rows[seen:]
    return result


def read(body):
    keys = tuple(body.get(k) for k in ('experiment_id', 'dataset_id', 'task_id', 'model_id'))
    repeat = body.get('repeat')
    if not all(isinstance(k, str) and k for k in keys) or type(repeat) is not int:
        raise ValueError('请选择有效的题目和重复序号')
    eid, did, tid, mid = keys
    with s.connect() as db:
        db.execute('BEGIN')
        record = db.execute(
            "SELECT payload FROM objects WHERE kind='experiments' AND id=?", (eid,)
        ).fetchone()
        if not record:
            raise ValueError('实验已不可用')
        exp = json.loads(record[0])
        task = next(
            (
                t
                for ds in exp['manifest'].get('datasets', [])
                if ds['id'] == did
                for t in ds['tasks']
                if t['id'] == tid
            ),
            None,
        )
        model = next((m for m in exp['models'] if m['id'] == mid), None)
        if not model or not task or not 0 <= repeat < exp['config']['repeats']:
            raise ValueError('题目或重复序号不在此实验中')
        row = db.execute(
            'SELECT payload FROM trials WHERE experiment=? AND dataset=? AND task=? AND model=? AND iteration=?',
            (*keys, repeat),
        ).fetchone()
    # Legacy experiments can also store trials in the experiment object.
    matches = [
        r
        for r in exp.get('results', [])
        if (r.get('dataset_id'), r.get('task_id'), r.get('model_id'), r.get('repeat'))
        == (did, tid, mid, repeat)
    ]
    if row:
        matches.append(json.loads(row[0]))
    context = {'question': task.get('question')}
    dataset = next(ds for ds in exp['manifest']['datasets'] if ds['id'] == did)
    if dataset.get('source') in ('scenario-text', 'scenario-table'):
        context['reference'] = {k: task[k] for k in ('expected', 'validator', 'sql', 'tags') if k in task}
    if exp.get('grading_kind') == 'invoice':
        context['ocr_prompt'] = {
            'system': exp['manifest'].get('system_prompt', ''),
            'user': exp['manifest'].get('user_prompt', task.get('question', '')),
        }
    if not matches:
        return {**context, 'missing': True}
    trial = matches[0]
    if (
        len(matches) != 1
        or not analysis_report._matches_trial(trial, model, exp['config'], task)
        or (trial.get('dataset_id'), trial.get('task_id'), trial.get('model_id'), trial.get('repeat'))
        != (did, tid, mid, repeat)
    ):
        raise ValueError('试验重复或与快照不一致，无法对照')
    score = analysis_report._score(trial, dataset.get('source') == 'dab-official')
    validator = task.get('validator') if exp['config'].get('architecture') == 'text' else None
    failure = analysis_report._failure(trial, score, validator)
    if failure in ('输出截断', '格式不符', '数值错误'):
        context['failure_reason'] = failure
    return {**context, **{k: trial[k] for k in DETAIL if k in trial}}
