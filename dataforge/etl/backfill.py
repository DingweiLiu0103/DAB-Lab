"""DolphinScheduler owns the clock. Only a reviewed list of missing days may start here."""

import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dataforge import env as runtime_env
from dataforge import storage

from . import config, dolphin, ledger, native


def now():
    return datetime.now(timezone.utc)


def require(condition):
    if not condition:
        raise ValueError('补数范围、授权、计划或分区状态已改变，请重新预览。')


def calendars(bridge):
    path = runtime_env.get('DATAFORGE_ETL_CALENDARS_FILE')
    if not path or bridge.workspace_project:
        return {}
    try:
        with Path(path).open('rb') as stream:
            raw = stream.read(65537)
        require(len(raw) <= 65536)
        items = json.loads(raw.decode('utf-8-sig'))
        require(isinstance(items, list) and len(items) <= 32)
        rules = {}
        for rule in items:
            require(
                set(rule) == {'project', 'code', 'version', 'zone', 'due', 'window', 'parallel', 'upstream'}
            )
            require(
                all(config.positive(rule[k]) for k in ('project', 'code', 'version', 'window', 'parallel'))
            )
            require(rule['project'] == bridge.client.project and rule['code'] not in rules)
            require(
                rule['window'] <= 90
                and rule['parallel'] <= 4
                and re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', rule['due'])
            )
            ZoneInfo(rule['zone'])
            deps = rule['upstream']
            require(
                isinstance(deps, list)
                and len(deps) <= 8
                and all(
                    set(d) == {'code', 'version'} and all(config.positive(v) for v in d.values())
                    for d in deps
                )
            )
            require(len({d['code'] for d in deps}) == len(deps))
            rules[rule['code']] = rule

        def visit(code, seen):
            require(code not in seen)
            if code in rules and code not in done:
                for dep in rules[code]['upstream']:
                    visit(dep['code'], seen | {code})
                done.add(code)

        done = set()
        for code in rules:
            visit(code, set())
        return rules
    except (ValueError, TypeError, KeyError, AttributeError, OSError, RecursionError, ZoneInfoNotFoundError):
        raise ValueError('请核对海豚补数计划、时区和上游依赖。') from None


def window(body):
    first, last = body['first'], body['last']
    for day in (first, last):
        require(isinstance(day, str))
        ledger.check_search(day)
    start = date.fromisoformat(first)
    count = (date.fromisoformat(last) - start).days + 1
    require(1 <= count <= 31)
    return [(start + timedelta(days=i)).isoformat() for i in range(count)]


def read_plan(bridge, flow, actor):
    rule = calendars(bridge).get(flow['code'])
    require(
        rule and rule['version'] == flow['version'] and flow.get('native') and actor == flow['approved_by']
    )
    flows = {f['code']: f for f in bridge.flows}
    require(flows.get(flow['code']) == flow)
    upstream = []
    for dep in rule['upstream']:
        item = flows.get(dep['code'])
        require(item and item['version'] == dep['version'])
        upstream.append(item)
    return rule, upstream


def partition(db, bridge, flow, day):
    batch = storage.digest([bridge.origin, flow['code'], flow['version'], day])
    data = db.execute(
        'SELECT record FROM etl_runs WHERE batch=? ORDER BY attempt DESC LIMIT 1', (batch,)
    ).fetchone()
    if data:
        run = json.loads(data[0])
        if (
            not run.get('workspace_project')
            and run['binding'] == storage.digest([bridge.origin, flow])
            and run['state'] == 'ready'
        ):
            return 'ready', (run['id'], run['sha256'])
        return 'conflict', None
    other = db.execute(
        """SELECT 1 FROM etl_runs WHERE json_extract(record,'$.project')=?
        AND json_extract(record,'$.code')=? AND json_extract(record,'$.date')=?
        AND json_extract(record,'$.workspace_project') IS NULL LIMIT 1""",
        (bridge.client.project, flow['code'], day),
    ).fetchone()
    return ('conflict' if other else 'missing'), None


def review(db, bridge, flow, actor, dates):
    rule, deps = read_plan(bridge, flow, actor)
    local = now().astimezone(ZoneInfo(rule['zone']))
    end = local.date() - timedelta(days=int(local.strftime('%H:%M') < rule['due']))
    start = end - timedelta(days=rule['window'] - 1)
    active = db.execute(
        """SELECT count(*) FROM etl_runs WHERE json_extract(record,'$.project')=?
        AND json_extract(record,'$.code')=? AND json_extract(record,'$.workspace_project') IS NULL
        AND json_extract(record,'$.state') IN ('pending','running','unknown','paused','stopping')""",
        (bridge.client.project, flow['code']),
    ).fetchone()[0]
    # The worker can be between durable landing and ledger registration after downtime.
    pending = {
        ident: day
        for item, _, _, day, ident in native.discover(bridge, lambda owner: owner == actor, lambda: False)
        if item['code'] == flow['code']
    }
    active += len(pending)
    slots = max(0, rule['parallel'] - active)
    days, selected, inputs = [], [], {}
    for day in dates:
        state, _ = partition(db, bridge, flow, day)
        if state == 'missing' and day in pending.values():
            state = 'conflict'
        if state == 'missing':
            if day < start.isoformat():
                state = 'expired'
            elif day > end.isoformat():
                state = 'early'
            else:
                refs = [partition(db, bridge, up, day)[1] for up in deps]
                if not all(refs):
                    state = 'waiting'
                elif len(selected) < slots:
                    selected.append(day)
                    inputs[day] = refs
        days.append(dict(date=day, state=state))
    result = dict(
        days=days,
        selected=selected,
        active=active,
        zone=rule['zone'],
        due=rule['due'],
        start=start.isoformat(),
        end=end.isoformat(),
        parallel=rule['parallel'],
        upstream=[f['name'] for f in deps],
    )
    pin = storage.digest([actor, bridge.origin, flow, rule, deps])
    result['proof'] = storage.digest([pin, result, inputs])
    return result, pin, inputs


def check(bridge, flow, actor, authorize, day, proof):
    # Only GET of a definition is safe to repeat. The actual submission is never retried.
    for attempt in (1, 2):
        authorize()
        result = 'changed'
        try:
            task = bridge.client.check(flow)
            result = 'verified'
            return task
        except dolphin.Unavailable:
            result = 'unavailable'
            if attempt == 2:
                raise
        finally:
            with storage.connect() as db:
                db.execute(
                    'INSERT INTO etl_checks VALUES(?,?,?,?,?,?,?)',
                    (
                        storage.digest([bridge.origin, flow]),
                        day,
                        actor,
                        proof,
                        attempt,
                        result,
                        storage.now(),
                    ),
                )


def handle(bridge, body, actor, authorize):
    authorize()
    flow = bridge._flow(body['workflow'], body['version'])
    dates = window(body)
    with storage.connect() as db:
        db.execute('BEGIN')
        view, pin, inputs = review(db, bridge, flow, actor, dates)
        if body['action'] == 'gaps':
            checks = db.execute(
                """SELECT day,attempt,result,created FROM etl_checks WHERE binding=?
                AND day BETWEEN ? AND ? ORDER BY rowid DESC LIMIT 62""",
                (storage.digest([bridge.origin, flow]), dates[0], dates[-1]),
            ).fetchall()
            return dict(view, checks=[dict(r) for r in reversed(checks)])
    require(body['confirmed'] is True and body['proof'] == view['proof'] and view['selected'])
    runs = []
    for day in view['selected']:
        task = check(bridge, flow, actor, authorize, day, view['proof'])

        def guard(db, run):
            current, key, references = review(db, bridge, flow, actor, [run['date']])
            require(
                key == pin
                and current['selected'] == [run['date']]
                and references == {run['date']: inputs[run['date']]}
            )
            run.update(
                trigger='backfill', calendar=pin, review=view['proof'], dependencies=references[run['date']]
            )

        result = bridge._start(flow, day, actor, authorize, prepared=(task, guard))
        runs.append(dict(date=day, id=result['id'], state=result['state']))
        if result['state'] == 'unknown':
            break
    return dict(runs=runs)
