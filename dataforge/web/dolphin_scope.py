"""Check object ownership before using the fixed service token on the native console."""

import json
import re


def _id(value):
    return int(value) if re.fullmatch(r'[1-9][0-9]{0,18}', str(value)) else None


def _belongs(data, project):
    if isinstance(data, list):
        return all(_belongs(item, project) for item in data)
    if not isinstance(data, dict):
        return True
    for key, value in data.items():
        if key in ('projectCode', 'targetProjectCode', 'sourceProjectCode') and _id(value) != project:
            return False
        if not _belongs(value, project):
            return False
    return True


def _safe_definition(data):
    if isinstance(data, list):
        return all(_safe_definition(item) for item in data)
    if not isinstance(data, dict):
        return True
    # The isolated editor has no global resource store or subproject delegation.
    for key, value in data.items():
        if (
            key
            in (
                'resourceList',
                'resourceId',
                'resourceIds',
                'mainJar',
                'dependence',
                'workflowDefinitionCode',
                'processDefinitionCode',
            )
            and value
        ):
            return False
        if key == 'taskParams' and isinstance(value, str):
            value = json.loads(value)
        if not _safe_definition(value):
            return False
    return True


def _definition(client, code):
    if not code:
        return None
    result = client._request('workflow-definition/' + str(code))
    item = result.get('workflowDefinition') if isinstance(result, dict) else None
    if (
        isinstance(item, dict)
        and item.get('projectCode') == client.project
        and item.get('code') == code
        and _belongs(result, client.project)
    ):
        return result
    return None


def _object(client, kind, ident):
    if not ident:
        return None
    data = client._request(kind + '/' + str(ident))
    if isinstance(data, dict) and data.get('id') == ident and data.get('projectCode') == client.project:
        return data
    return None


def owned(client, method, path, protected, params):
    project = client.project
    for key in ('projectCode', 'targetProjectCode', 'sourceProjectCode'):
        if key in params and params[key] != [str(project)]:
            return False

    def one(key):
        values = params.get(key, [])
        return _id(values[0]) if len(values) == 1 else None

    if path == 'log/detail':
        if set(params) - {'taskInstanceId', 'skipLineNum', 'limit', '_t'}:
            return False
        task = _object(client, 'task-instances', one('taskInstanceId'))
        if not task:
            return False
        instance = _object(client, 'workflow-instances', _id(task.get('workflowInstanceId')))
        key = _id(instance.get('workflowDefinitionCode')) if instance else None
        return bool(key and key not in protected)
    route = path.removeprefix(f'projects/{project}/')
    if route == 'workflow-definition/batch-copy':
        if (
            set(params) != {'codes', 'targetProjectCode'}
            or params['targetProjectCode'] != [str(project)]
            or len(params['codes']) != 1
        ):
            return False
        codes = [_id(k) for k in params['codes'][0].split(',')]
        return 1 <= len(codes) <= 16 and all(
            k and k not in protected and _definition(client, k) for k in codes
        )
    if match := re.fullmatch(r'workflow-instances/([0-9]+)(?:/[^/]+)?', route):
        return bool(_object(client, 'workflow-instances', _id(match[1])))
    if route == 'executors/execute':
        instance = _object(client, 'workflow-instances', one('workflowInstanceId'))
        return bool(
            instance
            and _id(instance.get('workflowDefinitionCode'))
            and _id(instance['workflowDefinitionCode']) not in protected
        )
    if match := re.fullmatch(r'schedules/([0-9]+)(?:/[^/]+)?', route):
        schedule = _object(client, 'schedules', _id(match[1]))
        key = _id(schedule.get('workflowDefinitionCode')) if schedule else None
        if (
            not key
            or key in protected
            or 'workflowDefinitionCode' in params
            and one('workflowDefinitionCode') != key
        ):
            return False
        return bool(_definition(client, key))
    if route in ('executors/start-workflow-instance', 'schedules') and method == 'POST':
        key = one('workflowDefinitionCode')
        return bool(key and key not in protected and _definition(client, key))
    match = re.fullmatch(r'workflow-definition/([0-9]+)(?:/release)?', route)
    if match and method != 'GET' and not _definition(client, _id(match[1])):
        return False
    if method in ('POST', 'PUT') and (route == 'workflow-definition' or match):
        for key in ('taskDefinitionJson', 'taskRelationJson'):
            if key not in params:
                continue
            if len(params[key]) != 1:
                return False
            items = json.loads(params[key][0])
            if (
                not isinstance(items, list)
                or not _belongs(items, project)
                or not all(isinstance(t, dict) for t in items)
            ):
                return False
            if key == 'taskDefinitionJson' and not _safe_definition(items):
                return False
            codes = {_id(t.get(k)) for t in items for k in ('code', 'preTaskCode', 'postTaskCode')} - {None}
            if codes:
                for bound in protected:
                    definition = _definition(client, bound)
                    if not definition or not isinstance(definition.get('taskDefinitionList'), list):
                        return False
                    if any(
                        not isinstance(t, dict) or _id(t.get('code')) in codes
                        for t in definition['taskDefinitionList']
                    ):
                        return False
    return True


def restrict(response, path, project):
    # Global resources and data sources have no independently provable project ownership.
    data = response.get('data')
    if path in ('projects/created-and-authed', 'projects/list-dependent'):
        if not isinstance(data, list):
            return False
        response['data'] = [p for p in data if isinstance(p, dict) and p.get('code') == project]
    elif path in ('resources/list', 'data-sources/list'):
        response['data'] = []
    elif not _belongs(data, project):
        return False
    return True
