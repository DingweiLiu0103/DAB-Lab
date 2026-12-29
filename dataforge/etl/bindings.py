"""Opt-in metadata-only selection of a versioned SeaTunnel DAG."""

from graphlib import TopologicalSorter

from dataforge import storage as s

from . import config, dolphin, ledger


def catalog(client, excluded):
    items = client._request('workflow-definition/simple-list')
    if not isinstance(items, list):
        raise ValueError('无法读取工作流目录')
    return [
        dict(code=str(f['code']), name=f['name'][:100])
        for f in items
        if isinstance(f, dict)
        and f.get('projectCode') == client.project
        and config.positive(f.get('code'))
        and f['code'] not in excluded
        and isinstance(f.get('name'), str)
    ]


def describe(client, code):
    doc = client._request(f'workflow-definition/{code}')
    if not isinstance(doc, dict):
        raise ValueError('无法读取海豚工作流')
    meta = doc.get('workflowDefinition')
    if not isinstance(meta, dict) or meta.get('projectCode') != client.project or meta.get('code') != code:
        raise ValueError('工作流项目不符')
    version = meta.get('version')
    if not config.positive(version) or meta.get('releaseState') != 'ONLINE':
        raise ValueError('请先将工作流上线')
    if set(dolphin.parameters(meta)) != dolphin.PARAMS:
        raise ValueError('请只声明 dab_date 和 dab_run_id 两个 IN / VARCHAR 全局参数')
    tasks = doc.get('taskDefinitionList')
    relations = doc.get('workflowTaskRelationList')
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= 32 or not isinstance(relations, list):
        raise ValueError('请选择含 1–32 个 SeaTunnel 节点的工作流')
    nodes = {}
    names = set()
    for task in tasks:
        if (
            not isinstance(task, dict)
            or task.get('taskType') != 'SEATUNNEL'
            or task.get('flag') != 'YES'
            or task.get('projectCode') != client.project
            or not config.positive(task.get('code'))
            or not config.positive(task.get('version'))
            or task.get('failRetryTimes') != 0
        ):
            raise ValueError('流程仅支持已启用、关闭自动重试的本项目 SeaTunnel 节点')
        name = task.get('name')
        if not isinstance(name, str) or not name.strip() or name.strip() in names or task['code'] in nodes:
            raise ValueError('存在空白或重复的节点名称或编号')
        names.add(name.strip())
        nodes[task['code']] = dict(code=str(task['code']), version=task['version'], name=name[:100])
    parents = {k: set() for k in nodes}
    leaves = set(nodes)
    for edge in relations:
        a, b = (edge.get('preTaskCode'), edge.get('postTaskCode')) if isinstance(edge, dict) else (None, None)
        if (
            type(a) is not int
            or type(b) is not int
            or b not in nodes
            or (a and a not in nodes)
            or edge.get('conditionType') != 'NONE'
            or edge.get('workflowDefinitionCode') != code
            or edge.get('workflowDefinitionVersion') != version
            or edge.get('projectCode') != client.project
            or edge.get('postTaskVersion') != nodes[b]['version']
            or (a and edge.get('preTaskVersion') != nodes[a]['version'])
        ):
            raise ValueError('节点依赖、版本或项目与流程不符')
        if a:
            parents[b].add(a)
            leaves.discard(a)
    try:
        order = list(TopologicalSorter(parents).static_order())
    except ValueError:
        raise ValueError('节点存在循环依赖') from None
    if len(leaves) != 1:
        raise ValueError('请将所有上游汇入唯一的最终输出节点')
    native = (
        dolphin.parameters(meta).get('dab_run_id') == 'native' and sum(not ps for ps in parents.values()) == 1
    )
    return dict(
        name=str(meta.get('name', ''))[:60],
        version=version,
        native=native,
        nodes=[nodes[k] for k in order],
        output=str(order[-1]),
        fingerprint=s.digest(
            [
                meta.get('globalParams'),
                sorted((k, sorted(v), nodes[k]['version']) for k, v in parents.items()),
            ]
        ),
    )


def verify(client, flow):
    current = describe(client, flow['code'])
    if current != flow['definition']:
        raise ValueError('流程或节点已变化，请重新核对绑定')
    node = current['nodes'][-1]
    return int(node['code']), node['version']


def manage(bridge, body, actor, authorize):
    if not bridge.editable:
        raise ValueError('管理员绑定功能未启用')
    action = body['action']
    fixed = {f['code'] for f in bridge.fixed}
    if action == 'catalog':
        return dict(items=catalog(bridge.client, fixed))
    if action == 'unbind':
        ident = body['workflow']
        if not isinstance(ident, str) or not any(
            f['id'] == ident and 'definition' in f for f in bridge.flows
        ):
            raise ValueError('只能停用在工作台创建的绑定')
        authorize()
        ledger.unbind(bridge.origin, ident)
        return dict(ok=True)
    raw = body['code']
    if (
        not isinstance(raw, str)
        or not raw.isascii()
        or not raw.isdecimal()
        or len(raw) > 19
        or raw.startswith('0')
        or not config.positive(int(raw))
        or int(raw) in fixed
    ):
        raise ValueError('请选择可绑定的工作流')
    code = int(raw)
    info = describe(bridge.client, code)
    old = next((f for f in bridge.flows if f['code'] == code), None)
    previous = old['id'] if old else ''
    if action == 'definition':
        prior = {k: old.get(k) for k in ('columns', 'key', 'header', 'min_rows', 'max_rows')} if old else None
        return dict(**info, previous=previous, prior_version=old and old['version'], prior=prior)
    if (
        not config.positive(body['version'])
        or body['version'] != info['version']
        or body['output'] != info['output']
        or body['fingerprint'] != info['fingerprint']
        or body['previous'] != previous
    ):
        raise ValueError('流程或绑定版本已改变，请重新检查')
    rules = body['rules']
    if not isinstance(rules, dict) or set(rules) != {'columns', 'key', 'header', 'min_rows', 'max_rows'}:
        raise ValueError('请核对输出规则')
    try:
        flow = config._workflow(
            dict(
                id='flow-' + s.uid(),
                code=code,
                version=info['version'],
                name=info['name'],
                **{k: v for k, v in rules.items() if k != 'key' or v != ''},
            )
        )
    except (ValueError, TypeError, KeyError):
        raise ValueError('请核对列名、主键及行数限制，列名不可重复，行数范围为 1–20,000') from None
    native = body.get('native', False)
    if type(native) is not bool or native and not info['native']:
        raise ValueError('原生交付需将 dab_run_id 默认值设为 native 并使用唯一入口节点')
    if native:
        latest = bridge.client._request(
            f'workflow-instances?workflowDefinitionCode={code}&pageNo=1&pageSize=10'
        )
        if not isinstance(latest, dict) or not isinstance(latest.get('totalList'), list):
            raise ValueError('无法核对启用前的实例')
        ids = [i.get('id') for i in latest['totalList'] if isinstance(i, dict)]
        if len(ids) != len(latest['totalList']) or not all(map(config.positive, ids)):
            raise ValueError('无法确定交付起点')
        flow['after'] = max(ids, default=0)
    flow.update(definition=info, approved_by=actor, native=native)
    authorize()
    ledger.bind(bridge.origin, flow, previous)
    return dict(workflow=flow['id'])
