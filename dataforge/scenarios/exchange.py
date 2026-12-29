"""Share reviewed work across isolated workspaces without exporting private draft history."""

import json

from dataforge import storage as s
from dataforge.paths import ROOT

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
        raise ValueError('请选择 DataForge 导出的场景包')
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


def _published_source(ident, revision):
    """Recover only the pinned task snapshot and its verified, local table."""
    if not isinstance(ident, str):
        raise ValueError('请选择要复制的场景题集')
    ds = s.get('datasets', ident)
    if ds.get('source') not in ('scenario-text', 'scenario-table'):
        raise ValueError('仅可复制已发布的文本或表格场景题集')
    if not revision or revision != ds.get('revision'):
        raise ValueError('题集版本已变化，请刷新后重新选择')
    source = dict(
        kind=ds['source'].removeprefix('scenario-'),
        title=ds['name'],
        tasks=ds['tasks'],
        authors=ds['authors'],
        brief='请沿用已有题目的业务规则和输出格式，补充场景要求后再出题。',
        quantity=min(len(ds['tasks']), questions.MAX_PER_TURN),
        imported=ds.get('imported', False),
        synthesize=ds.get('synthetic', False),
        **({'project_source': ds['project_source']} if 'project_source' in ds else {}),
    )
    if source['kind'] == 'table':
        # A published version has no private scenario text or sample rows. Read only
        # matching table metadata, even if its original draft now has different tasks.
        with s.connect() as db:
            row = db.execute(
                """SELECT json_extract(payload,'$.table') FROM objects
                WHERE kind='scenarios' AND json_extract(payload,'$.table.sha256')=?
                AND (json_type(payload,'$.table.synthetic') IS NOT NULL)=? LIMIT 1""",
                (ds.get('table_sha256'), int(source['synthesize'])),
            ).fetchone()
        if not row:
            raise ValueError('原始表格元数据不可用，无法复制此版本')
        source['table'] = json.loads(row[0])
    return source


def duplicate(body):
    """Fork an exact saved revision into a private, unreviewed local draft."""
    with s.LOCK:
        if 'dataset_id' in body:
            if 'id' in body:
                raise ValueError('请只选择一个复制来源')
            source = _published_source(body['dataset_id'], body.get('revision'))
        else:
            source = workshop.load(body)
        doc = dict(
            id=s.uid(),
            version=1,
            title=source['title'][:75] + ' · 副本',
            kind=source['kind'],
            brief=source['brief'],
            quantity=source['quantity'],
            updated_at=s.now(),
            authors=source['authors'],
            turns=[],
            append=bool(source['tasks']),
            share_examples=False,
        )
        for key in ('synthesize', 'imported', 'table', 'project_source'):
            if key in source:
                doc[key] = source[key]
        if 'reference_experiment_id' in body:
            eid = body['reference_experiment_id']
            if 'dataset_id' not in body or not isinstance(eid, str) or not eid:
                raise ValueError('补题需要指定原实验与已发布的题集版本')
            exp = s.get('experiments', eid, detail=False)
            if exp.get('status') != 'completed' or not any(
                ds['id'] == body['dataset_id'] and ds.get('revision') == body['revision']
                for ds in exp.get('manifest', {}).get('datasets', [])
            ):
                raise ValueError('请从已完成的实验中选择原题集版本')
            doc['retest_source'] = dict(
                experiment_id=eid, dataset_id=body['dataset_id'], revision=body['revision']
            )
        doc['tasks'] = questions.validate(doc, source['tasks'])
        if doc['tasks'] != source['tasks']:
            raise ValueError('题目重新校验后结果已变化，请先核对原版')
        return s.put('scenarios', doc)
