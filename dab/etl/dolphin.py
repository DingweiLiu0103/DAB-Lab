"""Small, bounded DolphinScheduler 3.4 client. No proxies, redirects or implicit POST retries."""

import http.client
import json
import time
from urllib.parse import urlencode

from .config import positive

MAX_REPLY = 2 * 1024 * 1024
PARAMS = {'dab_date', 'dab_run_id'}


class Unavailable(ValueError):
    """No trustworthy response. A submitted operation may already have taken effect."""


def parameters(obj):
    data = obj.get('globalParams')
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, RecursionError):
            return {}
    if not isinstance(data, list) or len(data) != 2 or not all(isinstance(p, dict) for p in data):
        return {}
    return {
        p['prop']: p.get('value')
        for p in data
        if isinstance(p.get('prop'), str)
        and p.get('direct', 'IN') == 'IN'
        and p.get('type', 'VARCHAR') == 'VARCHAR'
    }


class Client:
    def __init__(self, url, token, project):
        self.url, self.token, self.project = url, token, project

    def _request(self, route, fields=None, timeout=6):
        factory = http.client.HTTPSConnection if self.url.scheme == 'https' else http.client.HTTPConnection
        connection = factory(self.url.hostname, self.url.port, timeout=timeout)
        try:
            headers = {'token': self.token, 'Accept': 'application/json'}
            body = None
            if fields is not None:
                headers['Content-Type'] = 'application/x-www-form-urlencoded'
                body = urlencode(fields).encode()
            target = f'{self.url.path}/projects/{self.project}/{route}'
            connection.request('GET' if body is None else 'POST', target, body, headers)
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError
            raw = response.read(MAX_REPLY + 1)
            if len(raw) > MAX_REPLY:
                raise ValueError
            result = json.loads(raw)
            if not isinstance(result, dict) or type(result.get('code')) is not int or result['code'] != 0:
                raise ValueError
            return result.get('data')
        except (OSError, ValueError, RecursionError, http.client.HTTPException):
            raise Unavailable('海豚未返回有效响应，请检查服务、令牌和项目权限') from None
        finally:
            connection.close()

    def check(self, flow):
        if 'definition' in flow:
            from .bindings import verify

            return verify(self, flow)
        data = self._request(f'workflow-definition/{flow["code"]}')
        if not isinstance(data, dict):
            raise Unavailable('无法读取海豚工作流定义')
        definition = data.get('workflowDefinition')
        if (
            not isinstance(definition, dict)
            or definition.get('code') != flow['code']
            or definition.get('projectCode') != self.project
            or definition.get('version') != flow['version']
            or definition.get('releaseState') != 'ONLINE'
            or set(parameters(definition)) != PARAMS
        ):
            raise ValueError('海豚流程未上线，或项目、版本、批次参数与配置不符')
        tasks = data.get('taskDefinitionList')
        if not isinstance(tasks, list) or len(tasks) != 1 or not isinstance(tasks[0], dict):
            raise ValueError('仅支持单个 SeaTunnel 任务的工作流')
        task = tasks[0]
        if (
            task.get('taskType') != 'SEATUNNEL'
            or not positive(task.get('code'))
            or not positive(task.get('version'))
            or task.get('flag', 'YES') != 'YES'
            or task.get('projectCode', self.project) != self.project
        ):
            raise ValueError('须绑定已启用的 SeaTunnel 任务')
        return task['code'], task['version']

    def start(self, run):
        data = self._request(
            'executors/start-workflow-instance',
            dict(
                workflowDefinitionCode=run['code'],
                scheduleTime='',
                failureStrategy='END',
                warningType='NONE',
                workflowInstancePriority='MEDIUM',
                workerGroup='default',
                tenantCode='default',
                startParams=json.dumps(dict(dab_run_id=run['id'], dab_date=run['date'])),
            ),
        )
        if isinstance(data, list) and len(data) == 1 and positive(data[0]):
            return data[0]
        raise Unavailable('未取得海豚实例编号')

    def _matches(self, run, instance, detail):
        if run.get('native'):
            from .native import matches

            return matches(run, instance, detail, self.project)
        return (
            isinstance(detail, dict)
            and detail.get('id') == instance
            and detail.get('projectCode') == self.project
            and detail.get('workflowDefinitionCode') == run['code']
            and detail.get('workflowDefinitionVersion') == run['version']
            and detail.get('dryRun', 0) == 0
            and parameters(detail) == dict(dab_date=run['date'], dab_run_id=run['id'])
        )

    def inspect(self, run, candidate=None):
        instance = run.get('instance') or candidate
        if instance:
            detail = self._request(f'workflow-instances/{instance}')
            # 3.4.3 can expose the new ID before the master populates globalParams.
            # This is not sufficient proof for an attachment, a stop or a receipt.
            if (
                run.get('instance')
                and isinstance(detail, dict)
                and detail.get('id') == instance
                and detail.get('projectCode') == self.project
                and detail.get('workflowDefinitionCode') == run['code']
                and detail.get('workflowDefinitionVersion') == run['version']
                and detail.get('state') == 'SUBMITTED_SUCCESS'
                and not parameters(detail)
            ):
                raise Unavailable('海豚正在初始化实例参数，稍后继续核对')
            if not self._matches(run, instance, detail):
                raise ValueError('海豚实例的项目、版本、日期或批次编号不符，已停止操作')
            return instance, detail.get('state')
        # The list omits globalParams in 3.4. Verify each candidate through the detail endpoint.
        matches = {}
        deadline = time.monotonic() + 10
        seen = set()
        for page in range(1, 11):
            listing = self._request(
                f'workflow-instances?workflowDefinitionCode={run["code"]}&pageNo={page}&pageSize=10',
                timeout=max(0.1, deadline - time.monotonic()),
            )
            if not isinstance(listing, dict) or not isinstance(listing.get('totalList'), list):
                raise Unavailable('无法读取海豚实例列表')
            items = listing['totalList']
            total = listing.get('total')
            if type(total) is not int or total < 0 or total > 100 or len(items) > 10:
                raise ValueError('候选实例太多或分页不完整，请指定海豚实例编号')
            for item in items:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise Unavailable('核对海豚实例超时，请指定实例编号')
                if not isinstance(item, dict) or not positive(item.get('id')) or item['id'] in seen:
                    raise ValueError('实例列表有变化，请稍后核对')
                candidate = item['id']
                seen.add(candidate)
                detail = self._request(f'workflow-instances/{candidate}', timeout=remaining)
                if self._matches(run, candidate, detail):
                    matches[candidate] = detail.get('state')
            if len(seen) == total:
                break
            if len(items) != 10:
                raise ValueError('实例分页不完整，请指定海豚实例编号')
        else:
            raise ValueError('请指定海豚实例编号')
        if len(matches) != 1:
            raise ValueError('未找到唯一匹配的海豚实例，请核对批次后指定实例编号。此操作不会重新提交')
        return next(iter(matches.items()))

    def successful_task_id(self, run):
        data = self._request(f'workflow-instances/{run["instance"]}/tasks')
        tasks = data.get('taskList') if isinstance(data, dict) else None
        graph = run.get('contract', {}).get('definition', {})
        expected = {int(n['code']): n['version'] for n in graph.get('nodes', [])} or {
            run['task']: run['task_version']
        }
        if not isinstance(tasks, list) or len(tasks) != len(expected):
            return None
        received = {}
        for task in tasks:
            if not isinstance(task, dict):
                return None
            code = task.get('taskCode')
            if not (
                positive(code)
                and code in expected
                and code not in received
                and positive(task.get('id'))
                and task['id'] not in received.values()
                and task.get('workflowInstanceId') == run['instance']
                and positive(task.get('taskDefinitionVersion'))
                and task['taskDefinitionVersion'] == expected[code]
                and task.get('taskType') == 'SEATUNNEL'
                and task.get('state') == 'SUCCESS'
                and task.get('dryRun', 0) == 0
                and task.get('retryTimes', 0) == 0
                and task.get('projectCode', self.project) == self.project
            ):
                return None
            received[code] = task['id']
        if run.get('native') and received.get(int(graph['nodes'][0]['code'])) != run['entry_instance']:
            return None
        if graph:
            run['receipts'] = [dict(**n, instance=received[int(n['code'])]) for n in graph['nodes']]
        return received.get(run['task'])

    def stop(self, instance):
        self._request('executors/execute', dict(workflowInstanceId=instance, executeType='STOP'))
