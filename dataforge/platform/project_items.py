"""Public projections for individual grants. Resolve native ids on the server only."""

import json
from dataclasses import dataclass

from dataforge import storage
from dataforge.training import recipes
from dataforge.training.catalog import CATALOG
from dataforge.web.auth import Denied


@dataclass(frozen=True)
class Entry:
    id: str
    kind: str
    name: str
    owner: str
    source: str
    project: str = ''
    status: str = ''
    shared: bool = False

    def public(self):
        return dict(id=self.id, kind=self.kind, name=self.name)

    def can_cancel(self, ctx):
        return bool(
            self.project
            and self.kind == 'train'
            and self.status in ('queued', 'running')
            and (ctx.full_access or self.owner == ctx.training_scope)
        )

    def read(self, queue, ctx, download):
        if download and self.kind not in ('data', 'model'):
            raise Denied(403, '该条目不支持下载。')
        removable = self.shared or (
            self.project and self.kind == 'train' and self.status in ('done', 'failed', 'cancelled')
        )
        detail = dict(
            self.public(),
            can_cancel=self.can_cancel(ctx),
            removable=bool(ctx.full_access and removable),
            team_run=bool(self.project),
            fields=[],
        )
        with queue.open() as db:
            params = (self.source, self.owner)
            if self.kind == 'data':
                row = db.execute(
                    "SELECT data FROM datasets WHERE id=? AND owner=? AND kind='csv'", params
                ).fetchone()
                if row:
                    columns, rows = recipes.read_csv(row[0])
                    if download:
                        if not recipes.safe_csv(columns, rows):
                            raise ValueError('表格含公式前缀的文本，请仅在工作台内训练')
                        return row[0], f'dab-{self.id}.csv'
                    detail.update(columns=columns, rows=rows[:5])
                    info = dict(samples=len(rows), bytes=len(row[0]))
            elif self.kind == 'evaluate':
                row = db.execute('SELECT summary FROM assessments WHERE id=? AND owner=?', params).fetchone()
                if row:
                    summary = json.loads(row[0])
                    info = {**summary, **summary.get('metrics', {})}
            else:
                table = 'project_jobs' if self.project else 'jobs'
                where = ' AND project=?' if self.project else ''
                if self.project:
                    detail['retained'] = bool(
                        db.execute(
                            'SELECT 1 FROM retained_models WHERE job=? AND project=?',
                            (self.source, self.project),
                        ).fetchone()
                    )
                    params += (self.project,)
                field = 'artifact' if download else 'length(artifact)'
                row = db.execute(
                    f"SELECT config,status,{field} FROM {table} WHERE id=? AND owner=? "
                    f"AND status!='removed'{where}",
                    params,
                ).fetchone()
                if row:
                    config = json.loads(row[0])
                    if download:
                        if row[1] != 'done' or not row[2]:
                            raise Denied(403, '模型不可下载。')
                        engine = CATALOG.get(config.get('algorithm'), {}).get('engine', 'torch')
                        ext = 'pt' if engine == 'torch' else 'zip'
                        return row[2], f'dab-{self.id}.{ext}'
                    info = dict(algorithm=config.get('algorithm'), status=row[1], bytes=row[2])
                    if self.project and config.get('resources'):
                        detail['resources'] = config['resources']
            if not row:
                raise Denied(403, '条目已不可用。')
        for label in ('algorithm', 'status', 'task', 'samples', 'bytes', 'accuracy', 'rmse', 'mae'):
            if isinstance(info.get(label), (str, int, float)):
                detail['fields'].append(dict(label=label, value=info[label]))
        return detail


def _id(kind, owner, source):
    return storage.digest([kind, owner, source])[:32]


def _owned(db, owner, kind, source=None):
    params = (owner,) if source is None else (owner, source)
    where = 'owner=?' if source is None else 'owner=? AND id=?'
    if kind == 'data':
        sql = f"SELECT id,name FROM datasets WHERE kind='csv' AND {where}"
    elif kind == 'evaluate':
        sql = f'SELECT id,summary FROM assessments WHERE {where}'
    elif kind in ('train', 'model'):
        model = ' AND length(artifact)>0' if kind == 'model' else ''
        sql = f"SELECT id,config FROM jobs WHERE status='done' AND {where}{model}"
    else:
        return
    for ident, value in db.execute(sql, params):
        yield ident, value if kind == 'data' else json.loads(value)['name']


def private(queue, owner):
    with queue.open() as db:
        return [
            Entry(_id(kind, owner, ident), kind, name, owner, ident)
            for kind in ('data', 'train', 'model', 'evaluate')
            for ident, name in _owned(db, owner, kind)
        ]


def team(queue, scope, sources):
    items = []
    flags = scope['permissions']
    with queue.open() as db:
        for key, kind, source, owner in sources:
            if kind in flags:
                for ident, name in _owned(db, owner, kind, source):
                    items.append(Entry(key, kind, name, owner, ident, shared=True))
        if 'train' in flags or 'model' in flags:
            for source, owner, config, status, size in db.execute(
                """SELECT id,owner,config,status,length(artifact) FROM project_jobs
                   WHERE project=? AND status!='removed' ORDER BY rowid DESC""",
                (scope['id'],),
            ):
                for kind in ('train', 'model'):
                    if kind in flags and (kind == 'train' or (status == 'done' and size)):
                        items.append(
                            Entry(
                                _id(kind, owner, source),
                                kind,
                                json.loads(config)['name'],
                                owner,
                                source,
                                scope['id'],
                                status,
                            )
                        )
    return items
