"""Read-only comparison of a regression result with saved private connections."""

from dataforge import storage
from dataforge.models import endpoints


def _match(exp, model_id, current):
    if not exp or exp.get('status') != 'completed' or not exp.get('protocol_hash'):
        return 'incomplete'
    model = next((m for m in exp['models'] if m['id'] == model_id), None)
    if not model or not model.get('private_endpoint'):
        return 'external'
    if model != current.get(model_id):
        return 'changed'
    config = exp['config']
    arch, limit = config['architecture'], config.get('max_tokens')
    if arch not in ('single', 'react', 'plan', 'vision', 'text') or type(limit) is not int or limit <= 0:
        return 'incomplete'
    try:
        endpoints.check(model, limit=limit, tools=arch in ('plan', 'react'), vision=arch == 'vision')
    except ValueError:
        return 'capability'
    return 'matched'


def compare(result, report, experiments, *, rules=None):
    """Resolve each side by experiment, even when a connection appears in several groups."""
    runs = {exp['id']: exp for exp in experiments}
    current = {m['id']: m for m in storage.all_of('models')}
    sources = {
        (group['group_id'], model['model_id']): runs[model['experiment_id']]
        for group in report['groups']
        for model in group['models']
    }
    matched = result['status'] == 'passed' and bool(result['findings'])
    findings = []
    for row in result['findings']:
        states = {}
        for role in ('baseline', 'candidate'):
            mid = row.get(role + '_id')
            states[role] = _match(sources.get((row.get('group_id'), mid)), mid, current)
        matched = matched and all(state == 'matched' for state in states.values())
        findings.append(dict(row, endpoints=states))
    checked = dict(result, findings=findings, endpoint_check='matched' if matched else 'blocked')
    if matched and len(findings) == 1 and rules is not None:
        row = findings[0]
        pair = {}
        for role in ('baseline', 'candidate'):
            mid = row[role + '_id']
            model = current[mid]
            pair[role] = dict(id=mid, name=model['name'], version=model['version'])
        # Bind the selected direction, thresholds and frozen results, including the two connection snapshots.
        checked['rollout'] = dict(
            pair=pair, evidence=storage.digest(['workspace-text-v1', experiments, pair, rules])
        )
    return checked
