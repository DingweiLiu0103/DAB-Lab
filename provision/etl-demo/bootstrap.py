"""Prepare the isolated synthetic single- and two-stage demo workflows."""

import http.cookiejar
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener

URL = 'http://dolphin:12345/dolphinscheduler'
CONFIG = Path('/binding/config.json')
COLUMNS = ['buyer', 'region', 'days', 'units', 'price', 'refund_7d']


def request(route, *, access=None, **fields):
    headers = {'token': access} if access else {}
    data = urlencode(fields).encode() if fields else None
    req = Request(f'{URL}/{route}', data=data, headers=headers)
    with client.open(req, timeout=15) as response:
        result = json.load(response)
    if result.get('code') != 0:
        raise RuntimeError(f'{route} failed (code {result.get("code")})')
    return result.get('data')


def publish(token, project, multi=False, *, script=None, worker_group='default'):
    base = f'projects/{project}/'
    code = request(base + 'task-definition/gen-task-codes?genNum=1', access=token)[0]
    parameters = [dict(prop=k, value='', direct='IN', type='VARCHAR') for k in ('dab_date', 'dab_run_id')]
    task = dict(
        code=code,
        name='SeaTunnel orders',
        version=1,
        taskType='SEATUNNEL',
        taskParams=dict(
            useCustom=True,
            rawScript=script or Path(__file__).with_name('orders.conf').read_text('utf8'),
            startupScript='seatunnel.sh',
            localParams=[],
            resourceList=[],
        ),
        flag='YES',
        workerGroup=worker_group,
        taskPriority='MEDIUM',
        failRetryTimes=0,
        failRetryInterval=1,
        timeoutFlag='CLOSE',
        timeout=0,
        delayTime=0,
        environmentCode=-1,
    )
    link = dict(
        name='',
        preTaskCode=0,
        preTaskVersion=0,
        postTaskCode=code,
        postTaskVersion=1,
        conditionType='NONE',
        conditionParams={},
    )
    tasks = [task]
    edges = [link]
    if multi:
        task['taskParams']['rawScript'] = task['taskParams']['rawScript'].replace(
            '/exchange/', '/exchange/staging-'
        )
        output = request(base + 'task-definition/gen-task-codes?genNum=1', access=token)[0]
        tasks.append(
            dict(
                task,
                code=output,
                name='Calculate amount',
                taskParams=dict(
                    task['taskParams'], rawScript=Path(__file__).with_name('amount.conf').read_text('utf8')
                ),
            )
        )
        for stage, node in zip(('reserve', 'deliver'), tasks, strict=True):
            params = node['taskParams']
            marker = (
                f'# DAB {stage} '
                '${system.project.code} ${system.workflow.definition.code} ${system.workflow.instance.id} '
                '${system.task.instance.id} ${dab_date} ${dab_run_id}\n'
            )
            params['rawScript'] = marker + params['rawScript']
        edges.append(dict(link, preTaskCode=code, preTaskVersion=1, postTaskCode=output))
        for param in parameters:
            param['value'] = 'native' if param['prop'] == 'dab_run_id' else '$[yyyy-MM-dd]'
    workflow = request(
        base + 'workflow-definition',
        access=token,
        name='orders_with_amount' if multi else 'daily_orders',
        globalParams=json.dumps(parameters),
        locations=json.dumps([dict(taskCode=t['code'], x=140 + 280 * i, y=150) for i, t in enumerate(tasks)]),
        taskRelationJson=json.dumps(edges),
        taskDefinitionJson=json.dumps(tasks),
    )
    request(base + f'workflow-definition/{workflow["code"]}/release', access=token, releaseState='ONLINE')
    return dict(
        id='orders',
        name='每日订单 · PostgreSQL 示例',
        code=workflow['code'],
        version=workflow['version'],
        columns=COLUMNS,
        header=True,
        key='days',
        min_rows=120,
        max_rows=120,
    )


def save_config(binding):
    os.umask(0o077)
    pending = CONFIG.with_suffix('.tmp')
    pending.write_text(json.dumps(binding), encoding='utf8')
    pending.replace(CONFIG)


def setup():
    if CONFIG.is_file():
        config = json.loads(CONFIG.read_text('utf8'))
        flow = config['workflows'][0]
        request(f'projects/{config["project"]}/workflow-definition/{flow["code"]}', access=config['token'])
        # Upgrade the isolated demo only. Never replace a workflow edited in the studio.
        if 'allow_bindings' not in config and config.get('url') == URL and flow.get('id') == 'orders':
            project = config['project']
            items = request(f'projects/{project}/workflow-definition/simple-list', access=config['token'])
            if not any(i['name'] == 'orders_with_amount' for i in items):
                publish(config['token'], project, True)
            config['allow_bindings'] = True
            save_config(config)
        return
    # Only the fresh, unpublished demo uses the upstream initial login. Retire it after setup.
    request('login', userName='admin', userPassword='dolphinscheduler123')
    user = request(
        'users/create',
        userName='dab_demo',
        userPassword=secrets.token_hex(8) + 'aB0!',
        email='demo@example.invalid',
        tenantId=-1,
        state=1,
    )
    expiry = datetime.now(timezone.utc) + timedelta(days=90)
    token = request(
        'access-tokens',
        userId=user['id'],
        expireTime=expiry.strftime('%Y-%m-%d %H:%M:%S'),
        token=secrets.token_hex(16),
    )['token']
    cookies.clear()
    project = request('projects', access=token, projectName='DAB_ETL')['code']
    flow = publish(token, project)
    publish(token, project, True)
    binding = dict(
        url=URL, allow_http=True, allow_bindings=True, project=project, token=token, workflows=[flow]
    )
    save_config(binding)
    request('login', userName='admin', userPassword='dolphinscheduler123')
    request(
        'users/update',
        id=1,
        userName='admin',
        userPassword=secrets.token_hex(8) + 'aB0!',
        tenantId=-1,
        email='demo-admin@example.invalid',
        state=1,
    )
    # The password change invalidates this session.
    cookies.clear()


if __name__ == '__main__':
    cookies = http.cookiejar.CookieJar()
    client = build_opener(ProxyHandler({}), HTTPCookieProcessor(cookies))
    setup()
    print('DAB ETL demo ready.')
