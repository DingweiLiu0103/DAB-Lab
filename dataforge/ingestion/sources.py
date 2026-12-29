"""Recheck operator scope, project grants and credential generation before returning metadata."""

import json
import re
from pathlib import Path

from dataforge import env as runtime_env
from dataforge import storage
from dataforge.assets import controls, files
from dataforge.ingestion import isolation
from dataforge.platform import audit, projects
from dataforge.training import recipes
from dataforge.web.auth import Denied

_SCHEMA = """CREATE TABLE IF NOT EXISTS project_credentials(
    project TEXT NOT NULL,source TEXT NOT NULL,reference TEXT NOT NULL,
    PRIMARY KEY(project,source))"""
_ID = re.compile(r'[a-z][a-z0-9_-]{0,47}')
_TABLE = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,62}\.[A-Za-z_][A-Za-z0-9_]{0,62}')


def _load(key):
    with Path(runtime_env.required(key)).open('rb') as src:
        raw = src.read(262145)
    if len(raw) > 262144:
        raise ValueError
    return json.loads(raw.decode('utf-8-sig'))


def _endpoint(spec):
    if set(spec) != {'host', 'port', 'dbname'} or not re.fullmatch(
        r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,252}|::1', spec['host']
    ):
        raise ValueError
    if (
        type(spec['port']) is not int
        or not 1 <= spec['port'] <= 65535
        or not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_-]{0,62}', spec['dbname'])
    ):
        raise ValueError
    return spec


def _configured(pid):
    if not runtime_env.get('DATAFORGE_SOURCES_FILE'):
        return {}
    try:
        cfg = _load('DATAFORGE_SOURCES_FILE')
        if (
            set(cfg) != {'endpoints', 'sources'}
            or not isinstance(cfg['sources'], list)
            or len(cfg['sources']) > 128
        ):
            raise ValueError
        result = {}
        for spec in cfg['sources']:
            if spec['project'] != pid:
                continue
            key = spec['id']
            name = spec['name']
            if (
                not _ID.fullmatch(key)
                or key in result
                or not 1 <= len(name) <= 80
                or not name.isprintable()
                or not name.strip()
            ):
                raise ValueError
            core = {'id', 'name', 'project', 'kind', 'connector', 'tables'}
            tables = spec['tables']
            if not isinstance(tables, dict) or not 1 <= len(tables) <= 32:
                raise ValueError
            for cols in tables.values():
                if not cols or recipes.names(cols) != cols:
                    raise ValueError
            if spec['connector'] in ('postgres', 'http', 'gcs'):
                endpoint = _endpoint
                if spec['connector'] == 'gcs':
                    from .objects import endpoint

                    if (
                        set(spec) != core | {'endpoint', 'credentials'}
                        or spec['kind'] != 'object'
                        or set(tables) != {'records'}
                    ):
                        raise ValueError
                elif spec['connector'] == 'http':
                    from .http_source import endpoint

                    if (
                        set(spec) != core | {'endpoint', 'credentials', 'key', 'interval_ms'}
                        or spec['kind'] != 'api'
                        or set(tables) != {'records'}
                        or spec['key'] not in tables['records']
                        or type(spec['interval_ms']) is not int
                        or not 100 <= spec['interval_ms'] <= 3000
                    ):
                        raise ValueError
                elif (
                    set(spec) != core | {'endpoint', 'credentials'}
                    or spec['kind'] not in ('warehouse', 'database')
                    or not all(_TABLE.fullmatch(t) for t in tables)
                ):
                    raise ValueError
                refs = spec['credentials']
                if (
                    not isinstance(refs, list)
                    or not 1 <= len(refs) <= 32
                    or len(set(refs)) != len(refs)
                    or not all(_ID.fullmatch(ref) for ref in refs)
                ):
                    raise ValueError
                result[key] = dict(spec, target=endpoint(cfg['endpoints'][spec['endpoint']]))
            elif (
                spec['connector'] == 'project_csv'
                and spec['kind'] == 'file'
                and set(spec) == core | {'version'}
                and set(tables) == {'records'}
                and re.fullmatch('[0-9a-f]{64}', spec['version'])
            ):
                result[key] = spec
            else:
                raise ValueError
        return result
    except (KeyError, TypeError, ValueError, OSError, AttributeError, RecursionError):
        raise ValueError('数据源配置不可用，请联系管理员。') from None


def _refs(db, pid):
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='project_credentials'").fetchone():
        return dict(db.execute('SELECT source,reference FROM project_credentials WHERE project=?', (pid,)))
    return {}


def _generation():
    # Only file metadata enters the revision. Never expose a password digest.
    try:
        stat = Path(runtime_env.required('DATAFORGE_SOURCE_SECRETS')).stat()
        return [stat.st_ino, stat.st_size, stat.st_mtime_ns]
    except (KeyError, OSError, ValueError):
        return None


def connection_version(spec, reference):
    generation = None if spec['connector'] == 'project_csv' else _generation()
    return storage.digest([spec, reference, generation])


def _bindings(db, scope):
    pid = scope['id']
    refs = _refs(db, pid)
    accessible = None
    for key, spec in _configured(pid).items():
        default = None
        following = None
        if spec['connector'] == 'project_csv':
            if accessible is None:
                accessible = {item['version_id'] for item in files.listing(db, scope)}
            if spec['version'] not in accessible:
                continue
        else:
            choices = spec['credentials']
            default = refs.get(key, choices[0])
            if default not in choices:
                continue
            pos = choices.index(default)
            if pos + 1 < len(choices):
                following = choices[pos + 1]
        version = connection_version(spec, default)
        yield dict(spec=spec, version=version, active=default, following=following)


def listing(ctx, pid):
    with storage.connect() as db:
        db.execute('BEGIN')
        scope = projects.require(ctx, pid, 'source_view', db=db)
        items = []
        for binding in _bindings(db, scope):
            spec = binding['spec']
            public = {k: spec[k] for k in ('id', 'name', 'connector', 'kind', 'tables')}
            items.append(
                dict(
                    public,
                    version=binding['version'],
                    rotate=bool(binding['following'] and 'source_rotate' in scope['permissions']),
                )
            )
        return dict(project_id=pid, revision=scope['revision'], sources=items)


def _resolve(ctx, db, action, body):
    pid = body['project_id']
    scope = projects.require(ctx, pid, 'source_view', db=db)
    permission = 'source_rotate' if action == 'rotate' else 'source_use'
    if (
        permission not in scope['permissions']
        or type(body['revision']) is not int
        or body['revision'] != scope['revision']
    ):
        raise Denied(403, '数据源权限已变化。')
    for binding in _bindings(db, scope):
        if binding['spec']['id'] == body['source'] and binding['version'] == body['version']:
            if action == 'rotate' and not binding['following']:
                break
            return binding
    raise Denied(403, '连接或允许范围已变化，请重新核对。')


def _credential(spec, ref):
    vault = _load('DATAFORGE_SOURCE_SECRETS')
    secret = vault[ref]
    if spec['connector'] in ('http', 'gcs'):
        if (
            set(secret) != {'target', 'token'}
            or secret['target'] != spec['target']
            or not re.fullmatch('[!-~]{1,2048}', secret['token'])
        ):
            raise ValueError
        return secret
    if (
        set(secret) != {'target', 'user', 'password'}
        or secret['target'] != spec['target']
        or not re.fullmatch('[a-zA-Z_][a-zA-Z0-9_-]{0,62}', secret['user'])
        or not isinstance(secret['password'], str)
        or not 1 <= len(secret['password']) <= 2048
        or '\0' in secret['password']
    ):
        raise ValueError
    return secret


def _probe(ctx, spec, credential):
    if spec['connector'] == 'project_csv':
        pid, key = spec['project'], spec['version']
        data = files.read(ctx, pid, key)
        with isolation.claim(ctx, pid, 'probe') as job:
            header = job.run('csv_columns', data.decode())
        names = spec['tables']['records']
        with storage.connect() as db:
            controls.allow(db, pid, key, 'derive', names)
        if not set(names) <= set(header):
            raise ValueError
        return {'records': [dict(name=n, type='text') for n in names]}
    with isolation.claim(ctx, spec['project'], 'probe') as job:
        if spec['connector'] == 'gcs':
            job.run('object-list', spec['target'], credential)
            return {'records': [dict(name=n, type='declared') for n in spec['tables']['records']]}
        if spec['connector'] == 'http':
            from .http_pages import request

            names = spec['tables']['records']
            data = request(job, spec, credential, names, None, lambda: None)
            if not data['rows']:
                raise ValueError
            return {'records': [dict(name=n, type='text') for n in names]}
        return job.run('metadata', spec['target'], credential, spec['tables'])


def write(ctx, action, body, *, current=None):
    if action not in ('probe', 'rotate') or set(body) != {'project_id', 'revision', 'source', 'version'}:
        raise ValueError('请仅选择已批准的连接。')
    pid = body['project_id']
    if not isinstance(pid, str):
        raise ValueError('请选择项目。')
    with storage.connect() as db:
        db.execute('BEGIN')
        binding = _resolve(ctx, db, action, body)
    ref = binding['following'] if action == 'rotate' else binding['active']
    spec = binding['spec']
    event = dict(project=pid, target=storage.digest([pid, spec['id']]), version=binding['version'])
    try:
        credential = _credential(spec, ref) if ref else None
        metadata = _probe(ctx, spec, credential)
    except Exception:
        audit.record(ctx, 'source.' + action, result='failed', **event)
        raise ValueError('只读检查失败，请核对连接、凭据、表字段和只读权限。') from None
    if current is not None and not current():
        raise Denied(403, '账号已变更，请重新登录。')
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        _resolve(ctx, db, action, body)
        if action == 'rotate':
            db.execute(_SCHEMA)
            db.execute('INSERT OR REPLACE INTO project_credentials VALUES(?,?,?)', (pid, spec['id'], ref))
        audit.record(ctx, 'source.' + action, db=db, **event)
    return dict(project_id=pid, metadata=metadata if action == 'probe' else {})
