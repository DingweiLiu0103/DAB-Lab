"""Resolve two completed answers against the original question and connection snapshots."""

import json

from dataforge import storage as s
from dataforge.reports import trials


def read(selection):
    keys = [selection.get(k) for k in ('experiment', 'first', 'second')]
    if not all(isinstance(k, str) and k for k in keys) or keys[1] == keys[2]:
        raise ValueError('请选择同一题的两份不同回答')
    exp = s.get('experiments', keys[0], detail=False)
    with s.connect() as db:
        candidates = list(exp.get('results', []))
        candidates.extend(
            json.loads(r[0])
            for r in db.execute(
                """SELECT json_remove(payload,'$.trace') FROM trials WHERE experiment=?
               AND json_extract(payload,'$.id') IN (?,?) LIMIT 3""",
                keys,
            )
        )
    if exp.get('status') != 'completed' or exp['config']['architecture'] in ('benchmark', 'vision'):
        raise ValueError('请选择已完成的文本或表格实验')
    rows = []
    for key in keys[1:]:
        matches = [r for r in candidates if r.get('id') == key]
        if len(matches) != 1:
            raise ValueError('回答已删除或重复')
        row = matches[0]
        model = next((m for m in exp['models'] if m['id'] == row.get('model_id')), None)
        verified = trials.read(
            dict(
                experiment_id=keys[0], **{k: row[k] for k in ('dataset_id', 'task_id', 'model_id', 'repeat')}
            )
        )
        if (
            not model
            or verified.get('id') != key
            or verified.get('status') != 'completed'
            or verified.get('answer') is None
            or verified['answer'] != row.get('answer')
            or not verified.get('question')
        ):
            raise ValueError('请选择已完成且与快照一致的回答')
        architecture = exp['config']['architecture']
        usage = row.get('usage') or {}
        verified.update(
            owners=[
                name
                for source in (exp, row, model)
                for name in (source.get('owner'), source.get('created_by'))
                if isinstance(name, str)
            ],
            input_scope=dict(
                architecture=architecture,
                protocol=exp.get('protocol_hash'),
                question=s.digest(verified['question']),
                schema=architecture == 'single',
                tools=architecture in ('react', 'plan'),
            ),
            usage={k: usage[k] for k in ('prompt_tokens', 'completion_tokens') if type(usage.get(k)) is int},
        )
        rows.append((verified, model))
    first, second = (r[0] for r in rows)
    if any(first[k] != second[k] for k in ('dataset_id', 'task_id', 'question')):
        raise ValueError('请选择同一题的回答')
    ds = next(ds for ds in exp['manifest']['datasets'] if ds['id'] == first['dataset_id'])
    return rows, ds
