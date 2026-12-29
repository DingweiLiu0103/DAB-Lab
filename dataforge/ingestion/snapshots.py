"""Promote a verified single-source selection without a scheduler or raw browser round trip."""

from dataforge import storage
from dataforge.assets import files, receipts
from dataforge.platform import projects
from dataforge.training import recipes
from dataforge.web.auth import Denied

from . import incremental, selection


def save(ctx, body, *, current=None, query=None):
    plan = dict(body)
    proof = plan.pop('proof', None)
    if not isinstance(proof, str) or len(proof) != 64:
        raise ValueError('请先核对单源预览。')
    with storage.connect() as db:
        db.execute('BEGIN')
        scope, bindings, _ = selection._plan(ctx, db, plan, query)
        pid = scope['id']
        kind = bindings[0]['spec']['connector']
        if len(bindings) != 1 or kind not in ('postgres', 'http', 'gcs'):
            raise ValueError('请选择单个数据库、HTTP 或对象存储来源。')
        checkpoint = storage.digest([projects._subject(ctx, db), body]) if kind == 'http' else None
        prefix = 'pg' if kind == 'postgres' else kind
        # An exact retry can recover the original receipt even if new rows have arrived.
        ident = prefix + '-' + storage.digest([pid, body] + ([query] if query else []))
        if receipts.installed(db):
            prior = db.execute(
                'SELECT version FROM asset_receipts WHERE project=? AND run=?', (pid, ident)
            ).fetchone()
            if prior:
                files.check_session(current)
                if not any(a['version_id'] == prior[0] for a in files.listing(db, scope)):
                    raise Denied(403, '原快照已不可用。')
                return dict(project_id=pid, version_id=prior[0])
    capture = {}
    review = selection.preview(
        ctx, plan, current=current, snapshot=capture, query=query, checkpoint=checkpoint
    )
    raw = capture['raw']
    if not raw or proof != review['proof'] or len(raw) > files.MAX_UPLOAD:
        raise ValueError('结果超限或已变化，请缩小范围后重新预览。')
    header, rows = recipes.read_csv(raw)
    if not recipes.safe_csv(header, rows) or any(not any(col) for col in zip(*rows)):
        raise ValueError('请检查公式前缀或全空列。')
    files.check_session(current)
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        latest, chosen, _ = selection._plan(ctx, db, plan, query)
        if (
            latest != scope
            or scope != capture['scope']
            or chosen != bindings
            or chosen != [capture['binding']]
        ):
            raise Denied(403, '项目或连接版本已变化。')
        spec = chosen[0]['spec']
        source = review['inputs'][0]
        info = dict(
            kind=kind,
            database=review['database'],
            inputs=[source],
            output=review['output'],
            types=review['types'],
            order=review['order'],
            received_at=storage.now(),
            endpoint_hash=storage.digest(spec['target']),
            sha256=review['sha256'],
            rows=len(rows),
        )
        if query:
            info['query'] = {k: v for k, v in query.items() if k != 'params'}
        key = (
            '\0'
            + prefix
            + '/'
            + storage.digest(
                [spec['id'], info['endpoint_hash'], source['table'], plan['output'], plan['order']]
                + ([info['query']] if query else [])
            )
        )
        if 'sync' in plan:
            key = incremental.series(spec, plan)
            previous = incremental.baseline(db, scope, spec, plan)
            sync = review['database']['sync']
            if previous['base'] != sync['base']:
                raise ValueError('同步基线已更新，请重新预览。')
            if previous['content'] == review['sha256'] and previous['watermark'] == sync['watermark']:
                files.check_session(current)
                return dict(project_id=pid, version_id=previous['base'])
        result = receipts.store(
            db,
            ctx,
            pid,
            raw,
            header,
            rows,
            info,
            kind=kind,
            ident=ident,
            key=key,
            name={'postgres': 'PostgreSQL · ', 'http': 'HTTP · ', 'gcs': 'GCS · '}[kind]
            + spec['name']
            + ' · '
            + source['table'],
            original=source['sha256'],
            content=review['sha256'],
        )
        selection._plan(ctx, db, plan, query)
        files.check_session(current)
        return result
