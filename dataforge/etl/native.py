"""Consume explicit Worker reservations, never pick up arbitrary landing files."""

import hashlib
import os
import re
from datetime import date

from dataforge import storage as s

from . import dolphin, ledger

MARKER = re.compile(
    r'dab\.([1-9]\d{0,18})\.([1-9]\d{0,18})\.([1-9]\d{0,18})\.([1-9]\d{0,18})\.(\d{4}-\d\d-\d\d)\.([0-9a-f]{32})',
    re.ASCII,
)


def matches(run, instance, detail, project):
    if not isinstance(detail, dict):
        return False
    params = dolphin.parameters(detail)
    day = params.get('dab_date')
    if day == '$[yyyy-MM-dd]':
        day = str(detail.get('scheduleTime') or detail.get('startTime'))[:10]
    return (
        detail.get('projectCode') == project
        and detail.get('id') == instance
        and detail.get('workflowDefinitionCode') == run['code']
        and detail.get('workflowDefinitionVersion') == run['version']
        and detail.get('dryRun', 0) == 0
        and detail.get('runTimes') == 1
        and params.get('dab_run_id') == 'native'
        and day == run['date']
    )


def discover(bridge, allowed, stopping):
    flows = {f['code']: f for f in bridge.flows if f.get('native') and allowed(f['approved_by'])}
    if not flows:
        return
    # Only filenames are read. The durable run ID is also the receipt checkpoint.
    with os.scandir(bridge.root) as entries, s.connect() as db:
        for entry in entries:
            if stopping():
                return
            marker = MARKER.fullmatch(entry.name)
            if not marker or not entry.is_file(follow_symlinks=False):
                continue
            project, code, instance, task, day, ident = marker.groups()
            flow = flows.get(int(code))
            if not flow or int(project) != bridge.client.project or int(instance) <= flow['after']:
                continue
            expected = hashlib.sha256(f'{project}.{code}.{instance}'.encode()).hexdigest()[:32]
            if expected != ident or db.execute('SELECT 1 FROM etl_runs WHERE id=?', (ident,)).fetchone():
                continue
            try:
                date.fromisoformat(day)
            except ValueError:
                continue
            yield flow, int(instance), int(task), day, ident


def receive(bridge, allowed, stopping):
    for flow, instance, task, day, ident in discover(bridge, allowed, stopping):
        try:
            register(bridge, flow, instance, task, day, ident, stopping, allowed)
        except dolphin.Unavailable:
            # A stale reservation must not block subsequent workflow instances.
            continue


def register(bridge, flow, instance, task, day, ident, stopping, allowed):
    target = flow['definition']['nodes'][-1]
    now = s.now()
    run = dict(
        id=ident,
        instance=instance,
        entry_instance=task,
        native=True,
        contract=flow,
        workflow=flow['id'],
        name=flow['name'],
        actor=flow['approved_by'],
        created_at=now,
        updated_at=now,
        project=bridge.client.project,
        batch=s.digest([bridge.origin, flow['code'], flow['version'], day]),
        binding=s.digest([bridge.origin, flow]),
        date=day,
        code=flow['code'],
        version=flow['version'],
        task=int(target['code']),
        task_version=target['version'],
        attempt=1,
        revision=1,
        state='pending',
        message='海豚已登记交付，等待核对结果',
    )
    detail = bridge.client._request(f'workflow-instances/{instance}')
    if not matches(run, instance, detail, bridge.client.project):
        return
    tasks = bridge.client._request(f'workflow-instances/{instance}/tasks')
    first = flow['definition']['nodes'][0]
    if (
        not isinstance(tasks, dict)
        or not isinstance(tasks.get('taskList'), list)
        or not any(
            isinstance(t, dict)
            and t.get('id') == task
            and t.get('workflowInstanceId') == instance
            and t.get('taskCode') == int(first['code'])
            and t.get('taskDefinitionVersion') == first['version']
            and t.get('projectCode') == bridge.client.project
            and t.get('taskType') == 'SEATUNNEL'
            for t in tasks['taskList']
        )
    ):
        return
    run['trigger'] = 'schedule' if detail.get('scheduleTime') else 'manual'
    if not stopping() and allowed(run['actor']):
        ledger.claim_native(run)
