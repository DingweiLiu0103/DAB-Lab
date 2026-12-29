"""Workspace-local drafts with optimistic revision checks and immutable publication."""

import json
from contextlib import contextmanager

from dataforge import storage as s
from dataforge.datasets.catalog import public_dataset

from . import questions, tables

_BUSY = set()


def _settings(body):
    count = body.get('quantity')
    if type(count) is not int or not 1 <= count <= questions.MAX_PER_TURN:
        raise ValueError(f'题目数量需要在 1–{questions.MAX_PER_TURN} 之间')
    share = body.get('share_examples', False)
    if type(share) is not bool:
        raise ValueError('请确认是否允许发送前三行样例')
    return dict(
        title=questions.field(body.get('title'), '名称', 80),
        brief=questions.field(body.get('brief'), '场景说明', 4000),
        quantity=count,
        share_examples=share,
        append=body.get('append') is True,
    )


def create(body, *, submission=None):
    return save_new(build_draft(body), submission=submission)


def save_new(doc, *, submission):
    if not submission:
        return s.put('scenarios', doc)
    with s.LOCK, s.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        return insert_new(db, doc, submission)


def insert_new(db, doc, submission):
    """Bind a new draft and its receipt to the caller's workspace transaction."""
    token, fingerprint = submission
    if source := doc.get('project_source'):
        from dataforge.assets import controls

        controls.allow(db, source['project_id'], source['version'], 'questions', source['columns'])
    db.execute("""CREATE TABLE IF NOT EXISTS draft_receipts(
        submission TEXT PRIMARY KEY,digest TEXT NOT NULL,draft TEXT NOT NULL)""")
    prior = db.execute('SELECT digest,draft FROM draft_receipts WHERE submission=?', (token,)).fetchone()
    if prior:
        if prior[0] != fingerprint:
            raise ValueError('草稿提交编号已用于其他配置。')
        return get(prior[1])
    db.execute('INSERT INTO draft_receipts VALUES(?,?,?)', (token, fingerprint, doc['id']))
    db.execute("INSERT INTO objects VALUES('scenarios',?,?)", (doc['id'], json.dumps(doc)))
    return doc


def build_draft(body, *, prepared=None):
    """Prepare a verified draft before the caller commits it to the workspace."""
    kind = body.get('kind')
    if kind not in ('text', 'table'):
        raise ValueError('请选择文本或表格场景')
    settings = _settings(body)
    doc = dict(
        id=s.uid(), version=1, kind=kind, **settings, tasks=[], turns=[], authors=[], updated_at=s.now()
    )
    if kind == 'table' and body.get('synthesize') is True:
        if body.get('file'):
            raise ValueError('生成虚构表格时无需上传数据')
        doc.update(synthesize=True, share_examples=False)
    elif kind == 'table':
        doc['table'] = prepared if prepared is not None else tables.prepare(body.get('file'))
    else:
        doc['share_examples'] = False
    return doc


def summaries():
    return s.scenario_summaries()


def get(ident):
    if not isinstance(ident, str):
        raise ValueError('请先选择场景草稿')
    return s.get('scenarios', ident)


def load(body):
    doc = get(body.get('id'))
    if type(body.get('version')) is not int or body['version'] != doc['version']:
        raise ValueError('草稿已更新，请重新载入后再操作')
    return doc


def _snapshot(doc, tasks):
    table = doc.get('table')
    return dict(
        name=doc['title'],
        source='scenario-' + doc['kind'],
        tasks=tasks,
        table_sha256=table['sha256'] if table else None,
        **({'project_source': doc['project_source']} if 'project_source' in doc else {}),
        authors=doc['authors'],
        synthetic=doc.get('synthesize', False),
        imported=doc.get('imported', False),
        **({'retest_source': doc['retest_source']} if 'retest_source' in doc else {}),
    )


def _save(doc):
    with s.LOCK:
        load(doc)
        # Keep an unchanged publication when only authoring preferences change.
        # Never label edited questions or answers as the reviewed snapshot.
        if (
            doc.get('published')
            and doc['published'] != 'scenario-' + s.digest(_snapshot(doc, doc['tasks']))[:24]
        ):
            doc.pop('published')
        doc.update(version=doc['version'] + 1, updated_at=s.now())
        return s.put('scenarios', doc)


def edit(body):
    with s.LOCK:
        doc = load(body)
        if doc['id'] in _BUSY:
            raise ValueError('智能体正在生成题目，请稍后再编辑')
        doc.update(_settings({**doc, **body}))
        if not doc.get('table'):
            doc['share_examples'] = False
        doc['tasks'] = questions.validate(doc, body.get('tasks', doc['tasks']))
        return _save(doc)


@contextmanager
def generating(body):
    with s.LOCK:
        doc = load(body)
        if doc['id'] in _BUSY:
            raise ValueError('智能体正在生成题目，请勿重复提交')
        _BUSY.add(doc['id'])
    try:
        yield doc
    finally:
        with s.LOCK:
            _BUSY.discard(doc['id'])


def accept(doc, proposal, source, instruction, *, usage=None):
    if not isinstance(proposal, dict):
        raise ValueError('请返回包含 tasks 或 clarify 的 JSON 对象')
    if proposal.get('clarify'):
        if proposal.get('tasks'):
            raise ValueError('请在追问和提交完整题集之间选择一个')
        message = questions.field(proposal['clarify'], '追问', 800)
        kind = 'clarify'
    else:
        message = questions.field(proposal.get('message', '已生成完整题集，请逐题核对。'), '建议', 800)
        if doc.get('synthesize') and not doc.get('table'):
            with tables.staged(tables.synthetic(proposal.get('data')), generated=True) as (table, path):
                tasks = questions.validate(
                    {**doc, 'table': table},
                    proposal.get('tasks'),
                    required_count=doc['quantity'],
                    staged_path=path,
                )
            doc['table'] = table
        else:
            if 'data' in proposal:
                raise ValueError('当前场景无需返回数据表，请仅返回题目')
            incoming = proposal.get('tasks')
            if not isinstance(incoming, list) or len(incoming) != doc['quantity']:
                raise ValueError(f"本轮需要 {doc['quantity']} 道题")
            previous = doc['tasks'] if doc.get('append') else []
            tasks = questions.validate(doc, previous + incoming)
        kind = 'tasks'
        if source not in doc['authors']:
            doc['authors'].append(source)
        doc['tasks'] = tasks
        if len(tasks) > questions.MAX_PER_TURN:
            doc['append'] = True
    turn = dict(kind=kind, instruction=instruction, message=message, author=source, at=s.now())
    if usage is not None:
        turn.update(usage=usage)
    doc['turns'] = (doc['turns'] + [turn])[-10:]
    return _save(doc)


def publish(body):
    if body.get('reviewed') is not True:
        raise ValueError('发布前请核对题目、评分方式和标准答案')
    with s.LOCK:
        doc = load(body)
        if doc['id'] in _BUSY:
            raise ValueError('请等待出题完成再发布')
        tasks = questions.validate(doc, doc['tasks'])
        if not tasks:
            raise ValueError('请先生成或添加题目')
        table = doc.get('table')
        db = {}
        if table:
            db['main'] = dict(type='sqlite', path=str(tables.verified(table)))
        snapshot = _snapshot(doc, tasks)
        digest = s.digest(snapshot)
        dataset = dict(
            **snapshot,
            id='scenario-' + digest[:24],
            revision=digest[:12],
            databases=db,
            ability='表格分析' if table else '文本直答',
            ability_note='单表查询和聚合，参考 SQL 本地校验'
            if table
            else '按题使用文本、数值、集合或 JSON 评分',
            description=tables.schema(table) if table else '',
            created_at=s.now(),
        )
        doc.update(published=dataset['id'], version=doc['version'] + 1, updated_at=s.now())
        # Either both the immutable bank and its draft pointer are stored, or neither is.
        with s.connect() as db_conn:
            db_conn.execute(
                'INSERT OR IGNORE INTO objects VALUES (?,?,?)',
                ('datasets', dataset['id'], json.dumps(dataset, ensure_ascii=False)),
            )
            db_conn.execute(
                'INSERT OR REPLACE INTO objects VALUES (?,?,?)',
                ('scenarios', doc['id'], json.dumps(doc, ensure_ascii=False)),
            )
        return {'dataset': public_dataset(s.get('datasets', dataset['id'])), 'draft': doc}
