"""One browser-authorized local flow per grant. No execution by a model or bearer token."""

from typing import Literal

from pydantic import Field

from dataforge import storage
from dataforge.assets import controls, graphs, quality
from dataforge.web.auth import Denied

from . import project_read
from .registry import Args, Id, tool


class Draft(Args):
    version: int = Field(ge=0)
    source: Id
    columns: list[Id] = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=48)
    deduplicate: bool = False
    filter_column: str = Field(default='', max_length=80)
    equals: str = Field(default='', max_length=64)


class Request(Args):
    operation: Literal['increase', 'run', 'publish']
    version: int = Field(ge=1)
    limit: int = Field(default=0, ge=0, le=20000)


def require(ok):
    if not ok:
        raise ValueError('请核对授权范围、输入行数、草稿版本和已完成的步骤。')


def _input(link, plan):
    scope = link.check()
    require('data' in scope['permissions'])
    asset = project_read._find(link, plan['source'])
    require(asset['kind'] in ('table', 'derived'))
    with storage.connect() as db:
        db.execute('BEGIN')
        fields, expiry = controls.allow(db, link.pid, plan['source'], 'derive')
        require(not expiry and not any(p.get('mask') for p in fields.values()))
        report = quality._saved(db, link.pid, plan['source'])
    require(report and all(c in report['columns'] for c in plan['columns']))
    require(not plan['filter_column'] or plan['filter_column'] in report['columns'])
    return dict(source_name=asset['name'], rows=report['rows'], project=scope['name'])


def _graph(link, plan):
    nodes = [dict(id='source', op='input', version=plan['source'])]

    def add(ident, op, **params):
        edge = dict(node=nodes[-1]['id'], output='table', input='rows')
        nodes.append(dict(id=ident, op=op, edge=edge, **params))

    if plan['filter_column']:
        add('filtered', 'filter', column=plan['filter_column'], test='eq', value=plan['equals'])
    add('kept', 'select', columns=plan['columns'], mapping={})
    if plan['deduplicate']:
        add('unique', 'deduplicate')
    add('output', 'output', name=plan['name'])
    return dict(link.public(), nodes=nodes, processor=graphs.CURRENT)


def _replace(grant):
    for action in grant.actions.values():
        if action.kind.startswith('flow_') and action.status == 'pending':
            action.status = 'replaced'


def _view(grant):
    draft = grant.flow
    if not draft:
        return dict(version=0, state='empty')
    view = {k: v for k, v in draft.items() if k not in ('proof', 'before')}
    view['actions'] = [
        dict(action_id=a.id, kind=a.kind, status=a.public()['status'])
        for a in grant.actions.values()
        if a.kind.startswith('flow_') and a.payload['version'] == draft['version']
    ]
    return view


@tool('flows', '起草项目流程', writes=True)
def flow_draft(grant, args: Draft):
    """仅改当前授权的一个草稿，首次 version=0。source 用当前项目表版本号。先可选等值筛选，再选列和可选去重。无执行或发布。修改使旧确认和提额失效。"""
    plan = args.model_dump(exclude={'version'})
    require(args.name.isprintable() and len(set(args.columns)) == len(args.columns))
    require(bool(args.filter_column) == bool(args.equals) and (not args.equals or args.equals.isprintable()))
    info = _input(grant.binding, plan)
    old = grant.flow
    require(not old or old['state'] != 'published')
    version = old['version'] if old else 0
    if old and old['plan'] == plan and args.version in (version, version - 1):
        return _view(grant)
    require(args.version == version)
    _replace(grant)
    grant.flow = dict(
        version=version + 1, plan=plan, before=old.get('plan'), limit=1000, state='draft', **info
    )
    return _view(grant)


@tool('flows', '读取项目流程草稿')
def flow_status(grant, args: Args):
    """只读检查本连接的草稿版本、预算、申请状态、运行行数和已发布的版本。断线后先核对，不重发操作。"""
    if grant.flow:
        _input(grant.binding, grant.flow['plan'])
    return _view(grant)


@tool('flows', '申请项目流程操作', writes=True)
def request_flow(grant, args: Request):
    """只申请一次浏览器确认。increase 仅提高当前草稿的输入行数上限，run 在本地试跑，publish 发布已试跑版本。每一步等待用户确认，再用 flow_status 核对版本。"""
    d = grant.flow
    require(d and d['version'] == args.version and d['state'] != 'published')
    require(_input(grant.binding, d['plan'])['rows'] == d['rows'])
    if args.operation == 'increase':
        require(d['state'] == 'draft' and d['limit'] < d['rows'] <= args.limit)
    else:
        require(args.limit == 0 and d['rows'] <= d['limit'])
        require(d['state'] == ('reviewed' if args.operation == 'publish' else 'draft'))
    payload = dict(args.model_dump(), fingerprint=storage.digest([d, _graph(grant.binding, d['plan'])]))
    preview = dict(
        d['plan'],
        title=d['plan']['name'],
        version=d['version'],
        before=d['before'],
        project=d['project'],
        source_name=d['source_name'],
        rows=d['rows'],
        output_rows=d.get('output_rows'),
        limit=d['limit'],
        requested=args.limit,
        processor=graphs.CURRENT,
        cost=0,
    )
    return grant.request('flow_' + args.operation, payload, preview)


def decide(grant, payload):
    """The hub already consumed the one-time approval under the issuing session lock."""
    d = grant.flow
    link = grant.binding
    require(d and 'flows' in grant.scopes and d['version'] == payload['version'])
    graph = _graph(link, d['plan'])
    require(storage.digest([d, graph]) == payload['fingerprint'])
    try:
        require(_input(link, d['plan'])['rows'] == d['rows'])
        if payload['operation'] == 'increase':
            require(d['limit'] < d['rows'] <= payload['limit'] <= 20000)
            d.update(limit=payload['limit'], version=d['version'] + 1)
            result = dict(limit=d['limit'], version=d['version'])
        elif payload['operation'] == 'run':
            require(d['state'] == 'draft' and d['rows'] <= d['limit'])
            review = graphs.review(link.ctx, graph)
            d.update(state='reviewed', proof=review['proof'], output_rows=review['steps'][-1]['rows'])
            result = dict(version=d['version'], rows=d['output_rows'])
        else:
            require(
                payload['operation'] == 'publish' and d['state'] == 'reviewed' and d['rows'] <= d['limit']
            )
            saved = graphs.publish(link.ctx, dict(graph, proof=d['proof'], confirmed=True))
            d.update(state='published', output=saved['outputs']['output'])
            result = dict(version=d['version'], output=d['output'])
    except (Denied, ValueError):
        raise ValueError('输入、权限或流程已变化，请重新核对。') from None
    _replace(grant)
    return result
