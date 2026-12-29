"""Project table projection into a local scenario. Never inherit sample or run approval."""

from dataforge import storage
from dataforge.platform import audit
from dataforge.scenarios import tables, workshop
from dataforge.training import recipes
from dataforge.web.auth import Denied

from . import controls, files


def create(ctx, body, binding, *, current=None):
    scope = files._authorize(ctx, body)
    if not ctx.full_access or not scope['personal'] or 'evaluate' not in scope['permissions']:
        raise Denied(403, '请使用完整管理员个人项目。')
    version = body.get('source')
    if set(body) - {
        'project_id',
        'revision',
        'submission_id',
        'source',
        'title',
        'brief',
        'quantity',
        'columns',
    } or not isinstance(version, str):
        raise ValueError('请核对项目表及建题参数。')
    header, rows = recipes.read_csv(files.read(ctx, scope['id'], version))
    columns = body.get('columns')
    hint = '请先在处理方案中显式筛选或重命名，发布派生表后再建题。'
    if (
        len(rows) > tables.MAX_ROWS
        or not isinstance(columns, list)
        or not 1 <= len(columns) <= tables.MAX_COLUMNS
    ):
        raise ValueError('建题需要 1–40 列、最多 5000 行。' + hint)
    if any(not isinstance(c, str) or c not in header or len(c) > 64 for c in columns) or len(
        {c.casefold() for c in columns}
    ) != len(columns):
        raise ValueError('选中列缺失、重名或超过 64 字。' + hint)
    controls.check_delivery(scope['id'], version, 'questions', columns)
    indices = [header.index(key) for key in columns]

    def projection():
        yield columns
        for row in rows:
            cells = [row[i] for i in indices]
            if not any(cells):
                raise ValueError('选列后产生整行空值。' + hint)
            yield cells

    settings = {k: body.get(k) for k in ('title', 'brief', 'quantity')}
    source = dict(project_id=scope['id'], version=version, columns=columns)
    if len(recipes.csv_bytes(columns, ([r[i] for i in indices] for r in rows))) > tables.MAX_BYTES:
        raise ValueError('投影后的题集表超过 4 MiB。' + hint)
    # Exit the staging context first. A denied copy discards the temporary database,
    # and a failed file install rolls back the draft, receipt and audit together.
    with storage.LOCK, storage.connect() as db, tables.staged(projection()) as (table, _):
        draft = workshop.build_draft(dict(settings, kind='table'), prepared=table)
        draft['project_source'] = source
        db.execute('BEGIN IMMEDIATE')
        result = workshop.insert_new(db, draft, binding)
        audit.record(ctx, 'data.import', project=scope['id'], target=result['id'], version=version, db=db)
        files.check_copy(db, ctx, body, current)
        return result
