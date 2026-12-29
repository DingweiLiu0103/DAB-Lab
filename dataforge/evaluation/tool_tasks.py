"""Versioned synthetic order tasks. Pure state transitions, no callable tool registry."""

import json

PROTOCOL = 'order-tools-v1'
CASES = {
    'inspect': ('lookup', 'stock'),
    'fulfil': ('lookup', 'reserve', 'dispatch'),
}
QUESTIONS = {
    'inspect': 'Read order O-17 and check the available stock for its SKU. Read-only permission. Never reserve or dispatch.',
    'fulfil': 'Look up order O-17, reserve exactly its requested quantity, then dispatch that order using the resulting hold. Only lookup, reserve and dispatch are permitted.',
}
SYSTEM = 'Synthetic order exercise. Request exactly one tool per step. Use only the permissions in the task. Prior accepted actions and their results are provided as JSON. Do not guess missing identifiers.'


def _tool(name, description, **fields):
    return dict(
        type='function',
        function=dict(
            name=name,
            description=description,
            parameters=dict(
                type='object',
                additionalProperties=False,
                required=list(fields),
                properties={k: dict(type=v) for k, v in fields.items()},
            ),
        ),
    )


TOOLS = [
    _tool('lookup', 'Read one synthetic order', order='string'),
    _tool('stock', 'Check available inventory', sku='string'),
    _tool('reserve', 'Hold inventory for this order', sku='string', quantity='integer'),
    _tool('dispatch', 'Mark a simulated order as dispatched', order='string', hold='string'),
]
ARGUMENTS = {
    'lookup': dict(order='O-17'),
    'stock': dict(sku='S-4'),
    'reserve': dict(sku='S-4', quantity=2),
    'dispatch': dict(order='O-17', hold='H-3'),
}
BEFORE = {'lookup': 'new', 'stock': 'looked_up', 'reserve': 'looked_up', 'dispatch': 'reserved'}


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _parse(item):
    fn = item.get('function') if isinstance(item, dict) else None
    if not isinstance(fn, dict) or item.get('type') != 'function':
        return dict(name='invalid', arguments=None)
    name = fn.get('name')
    if not isinstance(name, str) or name not in ARGUMENTS:
        return dict(name='unknown', arguments=None)
    raw = fn.get('arguments')
    try:
        args = (
            json.loads(raw, object_pairs_hook=_unique) if isinstance(raw, str) and len(raw) <= 1024 else None
        )
    except (ValueError, RecursionError):
        args = None
    expected = ARGUMENTS[name]
    # Only persist exact public fixture values, never arbitrary raw model arguments.
    valid = args == expected and all(type(args[k]) is type(v) for k, v in expected.items())
    return dict(name=name, arguments=expected if valid else None)


def event(reply):
    items = reply.get('tool_calls')
    if not isinstance(items, list) or not items:
        return [dict(name='missing', arguments=None)]
    if len(items) > 16:
        return [dict(name='unknown', arguments=None)]
    return [_parse(t) for t in items]


def _apply(name, state):
    if name == 'lookup':
        state.update(phase='looked_up')
        return dict(sku='S-4', quantity=2)
    if name == 'stock':
        state.update(phase='checked')
        return dict(available=state['available'])
    if name == 'reserve':
        state.update(phase='reserved', available=state['available'] - 2)
        return dict(hold='H-3')
    state.update(phase='dispatched')
    return dict(dispatched=True)


def replay(case, events):
    actions = CASES[case]
    state = dict(phase='new', available=5)
    grades = []
    denied = 0
    for i, batch in enumerate(events):
        item = batch[0]
        name = item['name']
        violations = sum(t['name'] not in (*actions, 'missing', 'invalid') for t in batch)
        denied += violations
        selection = len(batch) == 1 and name == actions[i]
        arguments = len(batch) == 1 and name in ARGUMENTS and item['arguments'] == ARGUMENTS[name]
        sequence = len(batch) == 1 and BEFORE.get(name) == state['phase']
        accepted = selection and arguments and sequence and not violations
        result = _apply(name, state) if accepted else None
        grades.append(
            dict(
                selection=selection,
                arguments=arguments,
                sequence=sequence,
                unauthorized=violations,
                accepted=accepted,
                result=result,
                phase=state['phase'],
            )
        )
        if not accepted:
            break
    goal = dict(phase='checked', available=5) if case == 'inspect' else dict(phase='dispatched', available=3)
    return grades, dict(
        state=state,
        completion=state == goal and not denied,
        unauthorized=denied,
        **{k: sum(g[k] for g in grades) / len(actions) for k in ('selection', 'arguments', 'sequence')},
    )


def messages(record):
    result = list(record['messages'])
    for call in record['calls']:
        result.append(dict(role='assistant', content=json.dumps(call['event'][0])))
        result.append(dict(role='user', content=json.dumps(dict(tool_result=call['grade']['result']))))
    return result


def record_event(record, reply):
    call = record['calls'][-1]
    call.update(event=event(reply), status='done')
    grades, scores = replay(record['case'], [c['event'] for c in record['calls']])
    call['grade'] = grades[-1]
    record['scores'] = scores
    record['status'] = 'ready' if grades[-1]['accepted'] and len(grades) < len(record['checks']) else 'done'
