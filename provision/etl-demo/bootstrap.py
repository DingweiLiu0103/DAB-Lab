"""Create a single synthetic demo workflow in a new private standalone server."""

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


def publish(token, project):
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
            rawScript=Path(__file__).with_name('orders.conf').read_text('utf8'),
            startupScript='seatunnel.sh',
            localParams=[],
            resourceList=[],
        ),
        flag='YES',
        workerGroup='default',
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
    workflow = request(
        base + 'workflow-definition',
        access=token,
        name='daily_orders',
        globalParams=json.dumps(parameters),
        locations=json.dumps([dict(taskCode=code, x=200, y=150)]),
        taskRelationJson=json.dumps([link]),
        taskDefinitionJson=json.dumps([task]),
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


def setup():
    if CONFIG.is_file():
        config = json.loads(CONFIG.read_text('utf8'))
        flow = config['workflows'][0]
        request(f'projects/{config["project"]}/workflow-definition/{flow["code"]}', access=config['token'])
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
    binding = dict(url=URL, allow_http=True, project=project, token=token, workflows=[flow])
    os.umask(0o077)
    pending = CONFIG.with_suffix('.tmp')
    pending.write_text(json.dumps(binding), encoding='utf8')
    pending.replace(CONFIG)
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
