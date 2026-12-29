"""Bounded graph of fixed, versioned table operators. Runs in the sealed interpreter."""

import re

from dataforge.training import recipes

from . import operations, point_in_time, tabulate

VERSION = 'graph-v1'
_PORTS = {'select', 'filter', 'derive', 'deduplicate', 'output'}


def _need(condition):
    if not condition:
        raise ValueError('请检查节点参数、输入输出端口与依赖。')


def _sort(nodes, target, multi=False):
    _need(isinstance(nodes, list) and 1 <= len(nodes) <= 24)
    graph = {}
    for node in nodes:
        _need(isinstance(node, dict))
        key = node.get('id')
        _need(isinstance(key, str) and re.fullmatch('[A-Za-z][A-Za-z0-9_]{0,30}', key) and key not in graph)
        graph[key] = node
    edges = {}
    secondary = {}
    for key, node in graph.items():
        try:
            if node.get('op') == 'input':
                _need(set(node) == {'id', 'op', 'version'} and isinstance(node['version'], str))
                continue
            edge = node['edge']
            if multi and node['op'] in ('join', 'union', 'asof'):
                other = node['other']['node']
                _need(
                    node['other'] == dict(node=other, output='table', input='other')
                    and other in graph
                    and graph[other].get('op') != 'output'
                    and other != edge['node']
                )
                if node['op'] == 'asof':
                    _need(graph[other]['op'] == 'input')
                secondary[key] = other
            else:
                _need(
                    (node['op'] in _PORTS or multi and node['op'] in tabulate.OPS) and isinstance(edge, dict)
                )
            parent = edge['node']
            _need(
                edge == dict(node=parent, output='table', input='rows')
                and parent in graph
                and graph[parent].get('op') != 'output'
            )
            edges[key] = parent
        except (KeyError, ValueError, TypeError):
            raise ValueError(key + ' · 输入端口或依赖无效。') from None
    ordered = {}
    visiting = []

    def visit(key):
        if key in visiting:
            raise ValueError('循环依赖 · ' + ' → '.join(visiting + [key]))
        if key in ordered:
            return
        visiting.append(key)
        if key in edges:
            visit(edges[key])
        if key in secondary:
            visit(secondary[key])
        visiting.pop()
        ordered[key] = graph[key]

    for key in graph:
        visit(key)
    if target is not None:
        _need(isinstance(target, str) and target in graph)
        ordered.clear()
        visit(target)
    else:
        parents = set(edges.values()) | set(secondary.values())
        for key, node in graph.items():
            if key not in parents and node['op'] != 'output':
                raise ValueError(key + ' · 请连接输出节点。')
    return ordered, edges


def _step(node, header, data):
    op = node['op']
    keys = set(node) - {'id', 'op', 'edge'}
    config = dict(task='unsupervised', features=header)
    mapping = {}
    if op == 'select':
        _need(keys == {'columns', 'mapping'})
        config.update(features=node['columns'])
        mapping = node['mapping']
    elif op == 'derive':
        rule = dict(name=node['name'], left=node['left'], op=node['method'])
        if 'right' in keys:
            rule['right'] = node['right']
        _need(keys == set(rule) - {'op'} | {'method'})
        config.update(derived=[rule])
    elif op == 'filter':
        _need(keys == {'column', 'test', 'value'})
        config.update(filters=[dict(column=node['column'], op=node['test'], value=node['value'])])
    else:
        _need(op == 'deduplicate' and not keys)
        config.update(deduplicate=True)
    plan = recipes.recipe(config)
    _, _, columns, count, _, _, raw = operations.project(data, plan, mapping)
    return columns, count, raw, dict(plan=plan, mapping=mapping)


def execute(sources, nodes, target, *, merge=None):
    ordered, edges = _sort(nodes, target, merge is not None)
    tables = {}
    steps = []
    outputs = {}
    names = set()
    total = 0
    for key, node in ordered.items():
        op = node['op']
        before = []
        operation = None
        metrics = None
        try:
            if op == 'input':
                data = sources[node['version']]
                columns, rows = recipes.read_csv(data.encode())
                count = len(rows)
                del rows
            else:
                before, count, data = tables[edges[key]]
                if op == 'asof' and merge:
                    other = node['other']['node']
                    columns, count, data, metrics = point_in_time.lookup(
                        node, data, tables[other][2], ordered[other]['version']
                    )
                elif op in ('join', 'union') and merge:
                    other = tables[node['other']['node']]
                    columns, count, data, metrics = merge(node, data, other[2])
                elif op in tabulate.OPS and merge:
                    columns, count, data, metrics = tabulate.apply(node, data)
                elif op == 'output':
                    _need(
                        set(node) == {'op', 'id', 'edge', 'name'}
                        and recipes.field(node['name']) == node['name']
                    )
                    _need(node['name'].casefold() not in names)
                    names.add(node['name'].casefold())
                    columns = before
                    if target is None:
                        outputs[key] = data
                else:
                    columns, count, data, operation = _step(node, before, data)
            total += len(data.encode())
            _need(total <= 24 * 1024**2)
            tables[key] = (columns, count, data)
            steps.append(
                dict(
                    id=key,
                    rows=count,
                    columns=columns,
                    added=[c for c in columns if c not in before],
                    dropped=[c for c in before if c not in columns],
                    operation=operation,
                    **({'metrics': metrics} if metrics else {}),
                )
            )
        except (KeyError, TypeError, AttributeError):
            raise ValueError(key + ' · 字段或节点配置无效。') from None
        except ValueError as exc:
            raise ValueError(key + ' · ' + str(exc)) from None
    return dict(steps=steps, outputs=outputs)
