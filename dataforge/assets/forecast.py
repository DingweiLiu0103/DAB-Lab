"""Read-only rolling validation of an authorized immutable table."""

from dataforge import storage
from dataforge.ingestion import isolation
from dataforge.platform import audit, projects
from dataforge.web.auth import Denied

from . import controls, files


def review(ctx, body):
    pid, version = body.get('project_id'), body.get('source')
    cols = [body.get(k) for k in ('entity', 'day', 'target')]
    params = [body.get(k) for k in ('lookback', 'horizon', 'folds')]
    if (
        set(body)
        != {'project_id', 'source', 'revision', 'entity', 'day', 'target', 'lookback', 'horizon', 'folds'}
        or not all(isinstance(c, str) and 1 <= len(c) <= 256 for c in [pid, version, *cols])
        or len(set(cols)) != 3
        or type(body.get('revision')) is not int
        or any(
            type(v) is not int or not low <= v <= high
            for v, low, high in zip(params, (2, 1, 2), (90, 14, 10))
        )
    ):
        raise ValueError('请选择不同的列，并检查回看天数、预测跨度和回测次数。')

    def check():
        scope = projects.require(ctx, pid, 'train')
        if not {'data', 'export'} <= set(scope['permissions']) or scope['revision'] != body['revision']:
            raise Denied(403, '项目版本或权限已变化。')
        raw = files.read(ctx, pid, version)
        with storage.connect() as db:
            rules, _ = controls.allow(db, pid, version, 'train', cols)
            controls.allow(db, pid, version, 'test', cols)
            controls.allow(db, pid, version, 'derive', cols)
            if any(rules.get(c, {}).get('mask') for c in cols):
                projects._deny()
        return raw

    raw = check()
    with isolation.claim(ctx, pid, 'forecast') as job:
        result = job.run('forecast', raw.decode(), cols, *params)
    if check() != raw:
        projects._deny()
    audit.record(ctx, 'data.export', project=pid, target='forecast', version=version)
    return dict(result, source=version, settings=dict(body))
