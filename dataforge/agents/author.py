"""Draft authoring. A grant may only see versions it created or was explicitly given."""

from typing import Any, Literal

from pydantic import Field

from dataforge.scenarios import exchange, questions, tables, workshop

from .registry import Args, Id, tool


class Description(Args):
    title: str = Field(min_length=1, max_length=80)
    brief: str = Field(min_length=1, max_length=4000, description='业务规则、覆盖范围和评分要求')


class NewDraft(Description):
    kind: Literal['text', 'table']


class Upload(Args):
    name: str = Field(max_length=180, description='例如 orders.csv 或 orders.xlsx')
    content: str = Field(max_length=5_592_408, description='文件内容的标准 Base64，最大 4 MiB')


class ImportTable(Description):
    file: Upload


class ImportScenario(Args):
    package: dict = Field(description='平台导出的 dab-scenario-v1 JSON 对象，含 kind、title 和 tasks')
    file: Upload = Field(default=None, description='真实表格场景需同时提交原版表格')


class DraftId(Args):
    draft_id: Id


class ReadDraft(DraftId):
    task_ids: list[Id] = Field(
        default_factory=list, max_length=100, description='可只读指定题号，留空读取全部'
    )


class Version(DraftId):
    version: int = Field(ge=1, description='最近一次工具返回的草稿版本')


class Question(Args):
    question: str = Field(max_length=2000)
    tags: list[str] = Field(default_factory=list, max_length=5)
    validator: Literal['exact', 'numeric', 'set', 'json'] = Field(default=None, description='文本题评分方式')
    expected: Any = Field(default=None, description='仅文本题。依次为字符串、数值、字符串列表或 JSON 对象')
    sql: str = Field(default=None, max_length=4000, description='仅表格题。只读查询 records 表，得到单行单列')


class Matrix(Args):
    columns: list[str] = Field(min_length=2, max_length=12)
    rows: list[list[Any]] = Field(min_length=5, max_length=40, description='5–40 行虚构数据，依列顺序排列')


class Write(Version):
    tasks: list[Question] = Field(min_length=1, max_length=20, description='本次 1–20 题')
    mode: Literal['append', 'replace'] = Field(description='追加新题，或替换现有全部题目')
    data: Matrix = Field(default=None, description='仅首次给空白合成表格出题时提交')
    note: str = Field(default='请核对题目与参考答案。', max_length=800)


def remember(grant, doc):
    grant.drafts[doc['id']] = doc['version']
    return draft_summary(doc)


def draft_summary(doc):
    info = dict(
        draft_id=doc['id'],
        version=doc['version'],
        title=doc['title'],
        kind=doc['kind'],
        task_count=len(doc['tasks']),
        needs_data=bool(doc.get('synthesize') and not doc.get('table')),
    )
    if doc.get('table'):
        info['schema'] = tables.schema(doc['table'])
    return info


def owned(grant, ident, version=None):
    issued = grant.drafts.get(ident)
    if not issued:
        raise ValueError('只能访问当前连接创建的草稿或对话中已选的版本')
    if version is not None and issued != version:
        raise ValueError('版本不一致，请用 get_draft 获取当前版本')
    return workshop.load({'id': ident, 'version': issued})


def check_limit(grant):
    if len(grant.drafts) >= 24:
        raise ValueError('单个连接最多处理 24 份草稿，请在平台内继续编辑或建立新连接')


@tool('datasets', '新建场景', writes=True)
def create_draft(grant, args: NewDraft):
    """先创建空白场景，再用 write_questions 出题。text 用于文本直答，table 用于合成业务数据。已有草稿请复用。"""
    check_limit(grant)
    return remember(
        grant, workshop.create({**args.model_dump(), 'quantity': 5, 'synthesize': args.kind == 'table'})
    )


@tool('datasets', '导入表格', writes=True, external_only=True)
def import_table(grant, args: ImportTable):
    """从上传的 UTF-8 CSV 或 XLSX 新建表格草稿，返回 records 表结构。只接受文件内容。"""
    check_limit(grant)
    return remember(grant, workshop.create({**args.model_dump(), 'kind': 'table', 'quantity': 5}))


@tool('datasets', '导入场景包', writes=True, external_only=True)
def import_scenario(grant, args: ImportScenario):
    """导入现有 DataForge 场景包并校验，生成独立草稿。真实表格需原文件，合成表随包提供。"""
    check_limit(grant)
    return remember(grant, exchange.restore(args.model_dump(exclude_none=True)))


@tool('datasets', '查看草稿')
def get_draft(grant, args: ReadDraft):
    """读取此连接的题目、评分规则、表结构和版本。表格不返回样例行或查询结果。"""
    doc = owned(grant, args.draft_id)
    selected = set(args.task_ids)
    tasks = [t for t in doc['tasks'] if not selected or t['id'] in selected]
    if selected and len(tasks) != len(selected):
        raise ValueError('草稿中没有指定题号')
    keys = (
        ('id', 'question', 'tags', 'sql')
        if doc['kind'] == 'table'
        else ('id', 'question', 'tags', 'validator', 'expected')
    )
    return {
        **remember(grant, doc),
        'brief': doc['brief'],
        'tasks': [{key: task[key] for key in keys} for task in tasks],
    }


@tool('datasets', '写入并校验题目', writes=True)
def write_questions(grant, args: Write):
    """文本题给出 validator 和 expected，表格题只给从 records 计算的 sql。首轮合成表另附 data。最多 100 题。"""
    doc = owned(grant, args.draft_id, args.version)
    items = [q.model_dump(exclude_none=True) for q in args.tasks]
    for q in items:
        if doc['kind'] == 'text' and ('sql' in q or 'expected' not in q):
            raise ValueError('文本题请提供标准答案并移除 sql')
        if doc['kind'] == 'table' and ('expected' in q or 'validator' in q or not q.get('sql')):
            raise ValueError('表格题请只提供问题、标签与参考 SQL，答案由平台计算')
    if args.mode == 'append' and len(doc['tasks']) + len(items) > questions.MAX_TASKS:
        raise ValueError('一个题集最多 100 题')
    proposal = {'tasks': items, 'message': args.note}
    if args.data:
        proposal['data'] = args.data.model_dump()
    with workshop.generating(doc) as current:
        current.update(quantity=len(items), append=args.mode == 'append')
        saved = workshop.accept(current, proposal, grant.author, '')
    return remember(grant, saved)


@tool('datasets', '申请发布题集', writes=True)
def request_publish(grant, args: Version):
    """请用户在平台核对草稿并确认发布。返回 action_id。需确认后才有可用于评测的 dataset_id。"""
    doc = owned(grant, args.draft_id, args.version)
    if not doc['tasks']:
        raise ValueError('请先写入题目')
    info = remember(grant, doc)
    return grant.request('publish', {'id': doc['id'], 'version': doc['version']}, info)


def publish(grant, payload):
    owned(grant, payload['id'], payload['version'])
    result = workshop.publish({**payload, 'reviewed': True})
    return {**remember(grant, result['draft']), 'dataset_id': result['dataset']['id']}
