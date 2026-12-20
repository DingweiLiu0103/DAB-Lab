"""Share reviewed work across isolated workspaces without exporting private draft history."""

import json

from dab import storage as s
from dab.paths import ROOT

from . import questions, tables, workshop

FORMAT = 'dab-scenario-v1'


def example(body):
    if body.get('kind') not in ('text', 'table'):
        raise ValueError('请选择示例场景')
    name = 'support' if body['kind'] == 'text' else 'sales'
    path = ROOT / 'docs' / 'examples' / (name + '.scenario.json')
    return restore({'package': json.loads(path.read_bytes())})


def package(body):
    doc = workshop.load(body)
    if not doc['tasks']:
        raise ValueError('请先添加题目')
    tasks = questions.validate(doc, doc['tasks'])
    keys = (
        ('question', 'tags', 'sql')
        if doc['kind'] == 'table'
        else ('question', 'tags', 'validator', 'expected')
    )
    payload = {
        'format': FORMAT,
        'kind': doc['kind'],
        'title': doc['title'],
        'tasks': [{k: task[k] for k in keys} for task in tasks],
    }
    if doc.get('table'):
        payload['content_hash'] = doc['table']['content_hash']
        if doc.get('synthesize'):
            payload['synthetic'] = doc['table']['synthetic']
    return payload


def restore(body):
    pack = body.get('package')
    if (
        not isinstance(pack, dict)
        or pack.get('format') != FORMAT
        or pack.get('kind') not in ('text', 'table')
    ):
        raise ValueError('请选择 DAB Lab 导出的场景包')
    tasks = pack.get('tasks')
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= questions.MAX_TASKS:
        raise ValueError('场景包应包含 1–100 道题')
    doc = dict(
        id=s.uid(),
        version=1,
        title=questions.field(pack.get('title'), '题集名称', 80),
        kind=pack['kind'],
        quantity=min(len(tasks), questions.MAX_PER_TURN),
        brief='延续已导入题目的业务规则和输出格式。请在改题前补充场景说明。',
        updated_at=s.now(),
        authors=[],
        turns=[],
        imported=True,
        append=True,
        share_examples=False,
    )
    if doc['kind'] == 'table':
        generated = 'synthetic' in pack
        source = tables.synthetic(pack['synthetic']) if generated else tables.uploaded(body.get('file'))
        with tables.staged(source, generated=generated) as (table, path):
            if pack.get('content_hash') != table['content_hash']:
                raise ValueError('表格的内容或行列顺序与出题时不一致，请选择原版表格')
            doc.update(table=table, synthesize=generated)
            doc['tasks'] = questions.validate(doc, tasks, staged_path=path)
    else:
        doc['tasks'] = questions.validate(doc, tasks)
    return s.put('scenarios', doc)
