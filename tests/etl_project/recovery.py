"""Capture a stopped synthetic scheduler and restore it on a new metadata volume."""

import json
import os
import shutil
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dataforge import storage
from dataforge.assets import files
from dataforge.etl import ledger, scoped
from dataforge.platform import nodes
from dataforge.platform.access import ProjectContext
from dataforge.training import node_report, recipes
from dataforge.training.queue import Queue
from dataforge.web.auth import Denied
from maintenance import recovery
from tests import test_selection
from tests.etl_project.run import Delivery, configure, ds

ROOT = Path('/drill')
VAULT = Path('/vault')
STOPPED = ROOT / 'stopped'
RESTORED = ROOT / 'restored'


def offline_schedule(client, sid):
    rows = client._request('schedules?pageNo=1&pageSize=10')
    items = [r for r in rows['totalList'] if r['id'] == sid]
    if len(items) != 1 or items[0]['releaseState'] != 'OFFLINE':
        raise ValueError('schedule not frozen')
    return dict(code=items[0]['workflowDefinitionCode'], state='OFFLINE', id=sid)


def source(case):
    os.environ['DATAFORGE_KEY_DIR'] = str(VAULT / 'original')
    case.setUp()
    case.execute('file')
    bridge = scoped._bridge(case.pid)
    client = bridge.client
    flow = bridge.flows[0]
    now = datetime.now(timezone(timedelta(hours=8))) + timedelta(minutes=2)
    spec = dict(
        timezoneId='Asia/Shanghai',
        startTime=now.strftime('%Y-%m-%d %H:%M:%S'),
        endTime=(now + timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S'),
        crontab='0 30 12 * * ? *',
    )
    # Creating a test schedule returns HTTP 201, outside the DAB batch client's API.
    schedule = ds.request(
        f'projects/{client.project}/schedules',
        access=client.token,
        workflowDefinitionCode=flow['code'],
        schedule=json.dumps(spec),
        warningType='NONE',
        failureStrategy='END',
        tenantCode=client.tenant,
        workerGroup=client.worker_group,
    )
    frozen = offline_schedule(client, schedule['id'])
    case.assertEqual(frozen['code'], flow['code'])
    nodes.issue(case.ctx, case.pid, 'before', VAULT / 'old')
    etl = STOPPED / 'etl'
    etl.mkdir(parents=True)
    configure(STOPPED / 'services.json', dict(release='drill', objects=False, etl=True))
    configure(etl / 'workflows.json', [flow])
    configure(etl / 'schedules.json', [frozen])
    configure(
        VAULT / 'client.json',
        dict(
            project=client.project,
            token=client.token,
            service=client.service,
            tenant=client.tenant,
            pid=case.pid,
        ),
    )
    for name, manager, filename in [
        ('workspace', storage.connect(), 'state.sqlite'),
        ('training', case.training.open(), 'jobs.sqlite'),
    ]:
        folder = STOPPED / name
        folder.mkdir()
        with manager as db, closing(sqlite3.connect(folder / filename)) as dest:
            db.backup(dest)
    print('PASS frozen workflow, offline schedule and registered receipt')


def offline(case):
    etl = STOPPED / 'etl'
    shutil.copyfile('/metadata/demo.mv.db', etl / 'metadata.dump')
    shutil.copytree('/out-b', etl / 'landing')
    receipt = recovery.capture(STOPPED, VAULT / 'original', ROOT / 'backup', VAULT / 'sealed')
    result = recovery.restore(ROOT / 'backup', VAULT / 'sealed', RESTORED, VAULT / 'new', max_age=3600)
    case.assertEqual(receipt['id'], result['id'])
    case.assertFalse(any(Path('/restore').iterdir()))
    case.assertFalse(any(Path('/landing').iterdir()))
    shutil.copyfile(RESTORED / 'etl' / 'metadata.dump', '/restore/demo.mv.db')
    shutil.copytree(RESTORED / 'etl' / 'landing', '/landing', dirs_exist_ok=True)
    print('PASS metadata and exports restored offline', result['seconds'])


def verify(case):
    from urllib.parse import urlsplit

    from dataforge.etl.dolphin import Client

    config = json.loads((VAULT / 'client.json').read_text())
    pid = config['pid']
    client = Client(urlsplit('http://restored:12345/dolphinscheduler'), config['token'], config['project'])
    client.service = config['service']
    client.tenant = config['tenant']
    client.worker_group = 'beta'
    (flow,) = json.loads((RESTORED / 'etl' / 'workflows.json').read_text())
    client.check(flow, proposal=True)
    (schedule,) = json.loads((RESTORED / 'etl' / 'schedules.json').read_text())
    case.assertEqual(offline_schedule(client, schedule['id']), schedule)
    storage.DATA = RESTORED / 'workspace'
    ctx = ProjectContext('admin', True, False)
    os.environ['DATAFORGE_KEY_DIR'] = str(VAULT / 'new')
    with storage.connect() as db:
        batch, version = db.execute('SELECT run,version FROM asset_receipts').fetchone()
        case.assertEqual(db.execute('SELECT count(*) FROM etl_releases').fetchone()[0], 0)
    run = ledger.load(batch)
    case.assertEqual(client.inspect(run), (run['instance'], 'SUCCESS'))
    case.assertEqual(client._request('workflow-instances?pageNo=1&pageSize=10')['total'], 1)
    case.assertEqual(
        storage.digest(json.loads((RESTORED / 'batches.jsonl').read_text())), storage.digest(run)
    )
    with case.assertRaises(Denied):
        files.read(ctx, pid, version)
    # Reapprove just the known synthetic file after verifying the uploaded bytes.
    (item,) = run['selection']['inputs']
    source_version = item['asset_version']
    case.assertEqual(item['source'], 'lookup')
    expected = recipes.csv_bytes(test_selection.COLUMNS, test_selection.ROWS)
    case.assertEqual(files.read(ctx, pid, source_version), expected)
    configure(
        Path(os.environ['DATAFORGE_SOURCES_FILE']),
        dict(
            endpoints={},
            sources=[
                dict(
                    id='lookup',
                    name='lookup',
                    project=pid,
                    kind='file',
                    connector='project_csv',
                    version=source_version,
                    tables={'records': test_selection.COLUMNS},
                )
            ],
        ),
    )
    raw = files.read(ctx, pid, version)
    case.assertEqual(raw, expected)
    case.assertEqual(raw, ledger.read(run))
    case.assertEqual(len(raw.splitlines()), len(test_selection.ROWS) + 1)
    case.assertTrue((RESTORED / 'etl' / 'landing' / batch / 'result.csv').is_file())
    queue = Queue(RESTORED / 'training')
    reports = Path('/tmp/reports')
    reports.mkdir()
    os.environ['DATAFORGE_NODE_REPORT_DIR'] = str(reports)
    nodes.issue(ctx, pid, 'after', VAULT / 'new-ticket')
    for name in ('old', 'new-ticket'):
        node_report.publish(reports, json.loads((VAULT / name).read_text()), name, 'synthetic', dict(cpus=2))
    state = {r['name']: r['status'] for r in nodes.listing(ctx, queue, pid, [])['nodes']}
    case.assertEqual(state, {'before': 'revoked', 'after': 'online'})
    print(
        'PASS restored workflow, one instance, no schedule restart, same snapshot, revoked and reissued nodes'
    )


if __name__ == '__main__':
    os.umask(0o077)
    test = Delivery()
    try:
        {'source': source, 'offline': offline, 'verify': verify}[sys.argv[1]](test)
    finally:
        test.doCleanups()
