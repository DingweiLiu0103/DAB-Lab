"""Immutable private text templates. An experiment references only the content id."""

import json
import re

from dataforge import storage as s
from dataforge.platform import audit
from dataforge.scenarios import questions
from dataforge.web.auth import Denied

RENDERER = 'text-slots-v1'
SLOTS = ['question', 'format']
PLACEHOLDER = re.compile(r'{{(question|format)}}')


def _admin(ctx):
    if not ctx or not ctx.full_access:
        raise Denied(403, '提示词版本仅限完整管理员')


def _init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS prompt_versions(
        id TEXT PRIMARY KEY,name TEXT NOT NULL,revision INTEGER NOT NULL,record TEXT NOT NULL,
        UNIQUE(name,revision))""")


def listing(ctx):
    _admin(ctx)
    with s.connect() as db:
        _init(db)
        return dict(
            versions=[
                dict(json.loads(r[1]), id=r[0])
                for r in db.execute('SELECT id,record FROM prompt_versions ORDER BY rowid DESC')
            ]
        )


def render(template, values):
    if template.get('renderer') != RENDERER or template.get('variables') != SLOTS:
        raise ValueError('提示词渲染器版本不支持')
    if set(values) != set(SLOTS) or any(not isinstance(v, str) or not v.strip() for v in values.values()):
        raise ValueError('缺少题面或输出规范')
    user = template['user']
    if sorted(PLACEHOLDER.findall(user)) != sorted(SLOTS) or re.search('[{}]', PLACEHOLDER.sub('', user)):
        raise ValueError('请在用户模板中各使用一次 {{question}} 和 {{format}}，不支持其他变量')
    return [
        dict(role='system', content=template['system']),
        dict(role='user', content=PLACEHOLDER.sub(lambda m: values[m[1]], user)),
    ]


def save(ctx, body):
    _admin(ctx)
    if set(body) != {'name', 'system', 'user', 'change', 'parent'}:
        raise ValueError('请填写完整模板')
    record = {
        k: questions.field(body[k], label, n)
        for k, label, n in (
            ('name', '名称', 60),
            ('system', '系统提示词', 2000),
            ('user', '用户模板', 2000),
            ('change', '变更说明', 200),
        )
    }
    if '{{' in record['system'] or '}}' in record['system']:
        raise ValueError('系统提示词不支持变量')
    record.update(renderer=RENDERER, variables=SLOTS, parent=body['parent'], created=s.now())
    render(record, dict(question='Q', format='F'))
    with s.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        _init(db)
        if db.execute('SELECT count(*) FROM prompt_versions').fetchone()[0] >= 200:
            raise ValueError('工作区最多保存 200 个提示词版本')
        prior = db.execute(
            'SELECT id,revision,record FROM prompt_versions WHERE name=? ORDER BY revision DESC LIMIT 1',
            (record['name'],),
        ).fetchone()
        if (prior[0] if prior else None) != body['parent']:
            raise ValueError('模板版本已改变，请重新读取')
        if prior and all(json.loads(prior[2])[k] == record[k] for k in ('system', 'user')):
            raise ValueError('提示词未改变')
        record['revision'] = prior[1] + 1 if prior else 1
        key = s.digest(record)
        db.execute(
            'INSERT INTO prompt_versions VALUES(?,?,?,?)',
            (key, record['name'], record['revision'], json.dumps(record)),
        )
        audit.record(ctx, 'prompt.save', db=db, target=key, version=record['revision'])
        return dict(record, id=key)


def _load(key):
    if not isinstance(key, str) or not re.fullmatch('[a-f0-9]{64}', key):
        raise ValueError('请选择提示词版本')
    with s.connect() as db:
        _init(db)
        row = db.execute('SELECT record FROM prompt_versions WHERE id=?', (key,)).fetchone()
    if not row or s.digest(template := json.loads(row[0])) != key:
        raise ValueError('提示词版本缺失或指纹不一致')
    return template


def messages(key, task, formats):
    return render(_load(key), dict(question=task.get('question'), format=formats.get(task.get('validator'))))


def _pair(body, *, with_sample=False):
    keys = body.get('versions')
    if (
        set(body) != {'model', 'dataset', 'versions', 'max_tokens', 'max_batch_calls'}
        or not isinstance(keys, list)
        or len(keys) != 2
        or keys[0] == keys[1]
        or not all(isinstance(body[k], str) for k in ('dataset', 'model'))
    ):
        raise ValueError('请选择一份文本题集、一个模型和两个不同版本')
    templates = [_load(key) for key in keys]
    ds = s.get('datasets', body['dataset'])
    model = s.get('models', body['model'])
    if ds.get('source') != 'scenario-text' or not ds.get('tasks'):
        raise ValueError('仅支持已发布的文本场景')
    if not s.public_model(model)['has_key']:
        raise ValueError('请先配置模型连接')
    calls = 2 * len(ds['tasks'])
    if (
        type(body['max_tokens']) is not int
        or not 128 <= body['max_tokens'] <= 16384
        or type(body['max_batch_calls']) is not int
        or body['max_batch_calls'] != calls
        or calls > 10000
    ):
        raise ValueError('每题每版调用一次，批次上限必须等于题数的两倍，最多一万次')
    for template in templates:
        for task in ds['tasks']:
            render(
                template,
                dict(question=task.get('question'), format=questions.FORMATS.get(task.get('validator'))),
            )
    snapshots = dict(models={model['id']: s.digest(model)}, datasets={ds['id']: s.digest(ds)})
    request = dict(
        name='自定义提示词对照',
        architectures=['text'],
        model_ids=[model['id']],
        dataset_ids=[ds['id']],
        max_tokens=body['max_tokens'],
        max_batch_calls=calls,
        prompt_versions=keys,
        snapshots=snapshots,
        **({'project_egress': True} if ds.get('project_source') else {}),
    )
    return (request, ds['tasks'][0]) if with_sample else request


def preview(ctx, body):
    _admin(ctx)
    request, task = _pair(body, with_sample=True)
    return dict(
        snapshot=s.digest(request),
        calls=request['max_batch_calls'],
        project_data=bool(request.get('project_egress')),
        sample=[messages(k, task, questions.FORMATS) for k in body['versions']],
    )


def confirm(ctx, body):
    _admin(ctx)
    form = dict(body)
    if form.pop('confirm', False) is not True:
        raise ValueError('请确认提示词、模型和预算')
    token = form.pop('submission_id', None)
    snapshot = form.pop('snapshot', None)
    request = _pair(form)
    if not isinstance(token, str) or not re.fullmatch('[0-9a-f]{32}', token) or snapshot != s.digest(request):
        raise ValueError('模型、提示词或题集已改变，请重新预览')
    return dict(request, submission_id=token)


def compare(ctx, ident):
    from dataforge.reports.analysis_report import question_scores

    _admin(ctx)
    if not isinstance(ident, str):
        raise ValueError('请选择提示词实验')
    record = s.get('experiments', ident, detail=False)
    if not record.get('prompt_version') or not record.get('batch_id'):
        raise ValueError('缺少提示词版本')
    group = [s.get('experiments', e['id']) for e in s.history() if e.get('batch_id') == record['batch_id']]
    if len(group) != 2 or {e.get('prompt_side') for e in group} != {'A', 'B'}:
        raise ValueError('需要同批次的两个版本')
    a, b = sorted(group, key=lambda x: x['prompt_side'])

    def evidence(exp):
        return [
            exp['config'],
            exp['models'],
            {k: v for k, v in exp['manifest'].items() if k != 'prompt_version'},
        ]

    if evidence(a) != evidence(b) or any(
        e['status'] != 'completed'
        or e['manifest'].get('prompt_version') != e['prompt_version']
        or s.digest(e['manifest']) != e['protocol_hash']
        for e in group
    ):
        raise ValueError('需要已完成且条件一致的实验')
    scores = [question_scores(e, e['models'][0]['id']) for e in (a, b)]
    pairs = [(row['scores'][0], scores[1][k]['scores'][0]) for k, row in scores[0].items()]
    invalid = sum(None in pair for pair in pairs)
    return dict(
        versions=[a['prompt_version'], b['prompt_version']],
        gains=pairs.count((0, 1)),
        losses=pairs.count((1, 0)),
        both_right=pairs.count((1, 1)),
        both_wrong=pairs.count((0, 0)),
        invalid=invalid,
        total=len(pairs),
    )
