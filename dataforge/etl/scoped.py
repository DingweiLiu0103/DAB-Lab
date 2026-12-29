"""A project may release and use only the operator-approved, isolated scheduler templates."""

import json
import re
from pathlib import Path

from dataforge import env as runtime_env
from dataforge import storage
from dataforge.platform import audit, projects
from dataforge.training import recipes
from dataforge.web.auth import Denied

from . import TERMINAL, Integration, config, delivery, ledger

_SCHEMA = """CREATE TABLE IF NOT EXISTS etl_releases(
    project TEXT NOT NULL,workflow TEXT NOT NULL,proof TEXT NOT NULL,
    task_proof TEXT NOT NULL,state TEXT NOT NULL,
    PRIMARY KEY(project,workflow))"""
_ACTIONS = {
    'design': 'etl_design',
    'publish': 'etl_publish',
    'withdraw': 'etl_publish',
    'start': 'etl_run',
    'retry': 'etl_run',
    'cancel': 'etl_run',
    'refresh': 'etl_run',
    'preview': 'etl_read',
    'register': 'etl_read',
}


def _deny():
    raise Denied(403, '项目、授权或流程版本已变化，请重新核对。')


def _mapping(pid):
    path = runtime_env.get('DATAFORGE_ETL_PROJECTS_FILE')
    if not path:
        return None
    try:
        with Path(path).open('rb') as fp:
            raw = fp.read(131073)
        if len(raw) > 131072:
            raise ValueError
        entries = json.loads(raw.decode('utf-8-sig'))
        if not isinstance(entries, dict) or len(entries) > 32:
            raise ValueError
        selected = None
        paths = [storage.DATA.resolve()]
        for env in ('DATAFORGE_TRAINING_DIR', 'DATAFORGE_KEY_DIR'):
            if runtime_env.get(env):
                paths.append(Path(runtime_env.required(env)).resolve())
        addresses = set()
        tokens = set()
        services = set()
        workers = set()
        if runtime_env.get('DATAFORGE_ETL_CONFIG'):
            url, token, project, _, root, _ = config.load(
                runtime_env.required('DATAFORGE_ETL_CONFIG'), runtime_env.get('DATAFORGE_ETL_LANDING')
            )
            addresses.add((url.hostname, url.port, project))
            paths.append(root)
            tokens.add(token)
        for key, row in entries.items():
            if not re.fullmatch('[0-9a-f]{32}', key) or set(row) - {'staging'} != {
                'config',
                'landing',
                'worker',
                'tenant',
                'service',
            }:
                raise ValueError
            if any(
                not re.fullmatch('[a-zA-Z][a-zA-Z0-9_-]{0,55}', row[k]) or row[k].lower() == 'default'
                for k in ('worker', 'tenant', 'service')
            ):
                raise ValueError
            if not all(Path(row[k]).is_absolute() for k in ('config', 'landing')):
                raise ValueError
            if 'staging' in row:
                staging = Path(row['staging'])
                if not staging.is_absolute():
                    raise ValueError
                staging = staging.resolve(strict=True)
                if (
                    not staging.is_dir()
                    or staging.parent == staging
                    or any(staging.is_relative_to(p) or p.is_relative_to(staging) for p in paths)
                ):
                    raise ValueError
                row['staging'] = staging
                paths.append(staging)
            validated = config.load(row['config'], row['landing'], scoped=True)
            url, token, project, flows, root, editable = validated
            if key == pid:
                selected = (row, validated)
            address = (url.hostname, url.port, project)
            if (
                editable
                or not flows
                or address in addresses
                or token in tokens
                or row['service'] in services
                or row['worker'] in workers
                or any(root.is_relative_to(p) or p.is_relative_to(root) for p in paths)
            ):
                raise ValueError
            paths.append(root)
            addresses.add(address)
            services.add(row['service'])
            tokens.add(token)
            workers.add(row['worker'])
        return selected
    except (ValueError, KeyError, TypeError, AttributeError, OSError, RecursionError):
        raise ValueError('项目海豚配置无效，请核对服务身份、Worker 和独立结果目录。') from None


def _bridge(pid, *, initialize=True):
    mapping = _mapping(pid)
    if not mapping:
        return None
    mapping, validated = mapping
    bridge = Integration(
        mapping['config'], mapping['landing'], None, validated=validated, initialize=initialize
    )
    if not bridge.client or bridge.editable:
        raise ValueError('项目海豚配置不可用。')
    bridge.workspace_project = pid
    bridge.client.service = mapping['service']
    bridge.client.worker_group = mapping['worker']
    bridge.client.tenant = mapping['tenant']
    bridge.origin = storage.digest(
        [bridge.origin, pid, mapping['service'], mapping['worker'], mapping['tenant'], str(bridge.root)]
    )
    bridge.staging = mapping.get('staging')
    if bridge.staging:
        bridge.origin = storage.digest([bridge.origin, str(bridge.staging)])
    return bridge


def _pins(db, pid):
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='etl_releases'").fetchone():
        return {}
    return {r['workflow']: dict(r) for r in db.execute('SELECT * FROM etl_releases WHERE project=?', (pid,))}


def _pin(bridge, flow, record):
    if record and storage.digest([bridge.origin, flow, record['task_proof']]) == record['proof']:
        return record
    return None


def _public(run, read):
    fields = ['id', 'workflow', 'version', 'date', 'state', 'attempt']
    if read:
        fields.extend(['rows', 'sha256'])
    return {k: run[k] for k in fields if k in run}


def listing(ctx, pid, *, history=None):
    scope = projects.require(ctx, pid)
    rights = set(scope['permissions'])
    if not rights.intersection(_ACTIONS.values()):
        _deny()
    bridge = _bridge(pid, initialize=history is None)
    result = dict(project_id=pid, revision=scope['revision'], flows=[], runs=[])
    if not bridge:
        return result
    editor = bool(rights.intersection({'etl_design', 'etl_publish'}))
    reader = {'etl_read', 'data'} <= rights
    approved = set()
    withdrawn = set()
    with storage.connect() as db:
        db.execute('BEGIN')
        pins = _pins(db, pid)
        for flow in bridge.flows:
            pin = _pin(bridge, flow, pins.get(flow['id']))
            state = pin['state'] if pin else 'unreviewed'
            if state in ('published', 'withdrawn'):
                visible = approved if state == 'published' else withdrawn
                visible.add(storage.digest([bridge.origin, dict(flow, task_proof=pin['task_proof'])]))
            if state != 'published' and not editor:
                continue
            result['flows'].append(
                dict(
                    id=flow['id'],
                    name=flow['name'],
                    version=flow['version'],
                    state=state,
                    selection=flow.get('selection'),
                    proof=pin['proof'] if pin else None,
                )
            )
        if (approved or withdrawn) and ('etl_run' in rights or reader):
            seen_batches = set()
            for row in db.execute(
                """SELECT record FROM etl_runs
                WHERE json_extract(record,'$.workspace_project')=? ORDER BY rowid DESC LIMIT ?""",
                (pid, -1 if history else 100),
            ):
                run = json.loads(row[0])
                if run['binding'] in approved or (
                    'etl_run' in rights and run['binding'] in withdrawn and run['state'] not in TERMINAL
                ):
                    readable = reader and run['binding'] in approved
                    if readable and run.get('selection'):
                        try:
                            delivery.check(ctx, db, scope, run['selection'])
                        except (Denied, ValueError):
                            readable = False
                    if history:
                        result['runs'].append(history(run, readable))
                        continue
                    public = _public(run, readable)
                    if (
                        run.get('selection')
                        and run['state'] == 'failed'
                        and run['batch'] not in seen_batches
                        and run['binding'] in approved
                        and 'etl_run' in rights
                        and (ctx.full_access or run['actor'] == ctx.username)
                    ):
                        public['can_retry'] = True
                    seen_batches.add(run['batch'])
                    result['runs'].append(
                        dict(
                            public,
                            can_register=bool(readable and run.get('selection') and run['state'] == 'ready'),
                            can_cancel=ctx.full_access or run['actor'] == ctx.username,
                        )
                    )
    if projects.require(ctx, pid) != scope:
        _deny()
    return result


def write(ctx, body, *, current=None):
    action = body.get('action')
    pid = body.get('project_id')
    if not isinstance(action, str) or action not in _ACTIONS or not isinstance(pid, str):
        _deny()
    scope = projects.require(ctx, pid, _ACTIONS[action])
    reader = {'etl_read', 'data'} <= set(scope['permissions'])
    if (
        type(body.get('revision')) is not int
        or body['revision'] != scope['revision']
        or action in ('preview', 'register')
        and not reader
    ):
        _deny()
    bridge = _bridge(pid)
    if not bridge:
        _deny()
    setup = action in ('design', 'publish', 'withdraw')
    fields = {'action', 'project_id', 'revision'}
    if setup or action == 'start':
        fields.update(('workflow', 'version'))
        if action != 'design':
            fields.add('proof')
        if action == 'start':
            fields.add('date')
        key, version = body.get('workflow'), body.get('version')
    else:
        fields.add('id')
        if not isinstance(body.get('id'), str) or not re.fullmatch('[a-f0-9]{32}', body['id']):
            _deny()
        try:
            run = ledger.load(body['id'])
        except ValueError:
            _deny()
        if run.get('workspace_project') != pid:
            _deny()
        key, version = run['workflow'], run['version']
    flow = bridge._flow(key, version)
    if action == 'start' and flow.get('selection'):
        fields.add('selection')
    if set(body) != fields:
        raise ValueError('请核对项目流程参数。')
    with storage.connect() as db:
        before = _pin(bridge, flow, _pins(db, pid).get(key))
    if action != 'design':
        if not before or action in ('publish', 'withdraw', 'start') and body.get('proof') != before['proof']:
            _deny()
        allowed = {'reviewed'} if action == 'publish' else {'published'}
        if action in ('cancel', 'refresh'):
            allowed.add('withdrawn')
            if before['state'] == 'withdrawn':
                reader = False
        if before['state'] not in allowed:
            _deny()

    def authorize():
        if current and not current():
            _deny()
        active = _bridge(pid)
        if (
            not active
            or active.origin != bridge.origin
            or active.client.token != bridge.client.token
            or active._flow(key, version) != flow
            or projects.require(ctx, pid) != scope
        ):
            _deny()
        with storage.connect() as db:
            if _pin(bridge, flow, _pins(db, pid).get(key)) != before:
                _deny()
            if flow.get('selection') and action in ('start', 'retry', 'preview', 'refresh', 'register'):
                delivery.check(
                    ctx, db, scope, bridge.review if action in ('start', 'retry') else run['selection']
                )

    if setup:
        if action == 'design' and before and before['state'] == 'published':
            raise ValueError('请先停用已发布版本。')
        task = before['task_proof'] if action == 'withdraw' else bridge.client.check(flow, proposal=True)
        proof = storage.digest([bridge.origin, flow, task])
        if action == 'publish' and proof != before['proof']:
            _deny()
        authorize()
        state = dict(design='reviewed', publish='published', withdraw='withdrawn')[action]
        with storage.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute(_SCHEMA)
            if (
                projects.require(ctx, pid, db=db) != scope
                or _pin(bridge, flow, _pins(db, pid).get(key)) != before
            ):
                _deny()
            if (
                action == 'design'
                and db.execute(
                    """SELECT 1 FROM etl_runs
                   WHERE json_extract(record,'$.workspace_project')=?
                     AND json_extract(record,'$.workflow')=?
                     AND json_extract(record,'$.state') IN ('pending','running','stopping','unknown','paused','invalid')
                   LIMIT 1""",
                    (pid, key),
                ).fetchone()
            ):
                raise ValueError('请先同步或停止未完成的批次。')
            db.execute(
                'INSERT OR REPLACE INTO etl_releases VALUES(?,?,?,?,?)', (pid, key, proof, task, state)
            )
            audit.record(ctx, 'etl.' + action, project=pid, target=storage.digest(key), version=proof, db=db)
        return dict(project_id=pid, proof=proof, state=state)

    pinned = dict(flow, task_proof=before['task_proof'])
    bridge.fixed = [pinned]
    if action != 'start' and run['binding'] != storage.digest([bridge.origin, pinned]):
        _deny()
    if action in ('cancel', 'retry') and not ctx.full_access and run['actor'] != ctx.username:
        _deny()
    if action == 'retry' and (not flow.get('selection') or run['state'] != 'failed'):
        raise ValueError('仅已确认失败的选源批次可以重试。')
    if flow.get('selection'):
        if action == 'cancel':
            reader = False
        if action in ('start', 'retry'):
            choice = (
                body['selection']
                if action == 'start'
                else dict(run['selection']['query'], proof=run['selection']['proof'])
            )
            bridge.review, bridge.projections = delivery.prepare(ctx, scope, flow, choice, current)
            bridge.client.review = bridge.review
            if bridge.projections and not bridge.staging:
                raise ValueError('未配置项目文件交付目录。')
        authorize()
    if action == 'register':
        from dataforge.assets import receipts

        if not flow.get('selection'):
            _deny()
        result = receipts.register(ctx, scope, run, before['proof'], current=current)
        authorize()
        return result
    if action == 'preview':
        if run['state'] != 'ready':
            raise ValueError('仅可核对已接收的快照。')
        header, rows = recipes.read_csv(ledger.read(run))
        result = dict(
            id=run['id'],
            columns=header,
            rows=len(rows),
            sample=[['•••' if v else '' for v in r] for r in rows[:5]],
        )
    else:
        payload = (
            dict(action=action, workflow=key, version=version, date=body['date'])
            if action == 'start'
            else dict(action=action, id=run['id'])
        )
        result = _public(bridge.dispatch(payload, ctx.username, authorize), reader)
        if flow.get('selection') and result['state'] in TERMINAL | {'invalid'}:
            delivery.cleanup(bridge.staging, ledger.load(result['id']))
    audit.record(ctx, 'etl.' + action, project=pid, target=result['id'], version=before['proof'])
    authorize()
    return result
