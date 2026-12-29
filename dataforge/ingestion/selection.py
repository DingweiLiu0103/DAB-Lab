"""Read-only preflight for a bounded fact table and up to three many-to-one lookups."""

import hashlib
import re
from datetime import date

from dataforge import storage
from dataforge.assets import controls, files
from dataforge.platform import audit, projects
from dataforge.training import recipes
from dataforge.web.auth import Denied

from . import incremental, isolation, sources


def _check(ok):
    if not ok:
        raise ValueError('请核对所选来源、表、字段、关联键和排序列。')


def _period(value):
    _check(isinstance(value, dict) and set(value) == {'column', 'start', 'end'})
    for k in ('start', 'end'):
        v = value[k]
        _check(isinstance(v, str) and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', v))
        try:
            date.fromisoformat(v)
        except ValueError:
            raise ValueError('日期范围无效。') from None
    _check(value['start'] <= value['end'])


def _plan(ctx, db, body, query=None):
    _check(
        isinstance(body, dict)
        and set(body) - {'sync'} == {'project_id', 'revision', 'inputs', 'output', 'order'}
    )
    pid = body['project_id']
    _check(isinstance(pid, str))
    scope = projects.require(ctx, pid, 'data', db=db)
    inputs, output = body['inputs'], body['output']
    _check(
        isinstance(inputs, list)
        and 1 <= len(inputs) <= 4
        and isinstance(output, list)
        and 1 <= len(output) <= 64
    )
    used = [[] for _ in inputs]
    bindings = []

    def use(index, name):
        _check(type(index) is int and 0 <= index < len(inputs) and recipes.field(name) == name)
        if name not in used[index]:
            used[index].append(name)

    for item in output:
        _check(isinstance(item, dict) and set(item) == {'index', 'column', 'name'})
        use(item['index'], item['column'])
    names = [item['name'] for item in output]
    _check(
        recipes.names(names) == names
        and len({n.casefold() for n in names}) == len(names)
        and body['order'] in names
        and all(used)
    )
    for i, item in enumerate(inputs):
        keys = {'source', 'version', 'table'} | ({'join'} if i else set())
        _check(isinstance(item, dict) and set(item) in (keys, keys | {'period'}))
        if 'period' in item:
            _period(item['period'])
            use(i, item['period']['column'])
        if i:
            join = item['join']
            _check(isinstance(join, dict) and set(join) == {'left', 'right'})
            use(0, join['left'])
            use(i, join['right'])
        binding = sources._resolve(
            ctx, db, 'preview', dict(body, source=item['source'], version=item['version'])
        )
        bindings.append(binding)
    if 'sync' in body:
        _check(query is None)
        for col in incremental.fields(bindings[0]['spec'], body):
            use(0, col)
    if query is not None:
        _check(len(bindings) == 1 and bindings[0]['spec']['connector'] == 'postgres')
        for rule in query['filters']:
            use(0, rule['column'])
    for i, binding in enumerate(bindings):
        spec = binding['spec']
        if spec['connector'] in ('http', 'gcs'):
            _check(len(inputs) == 1)
        if spec['connector'] == 'http':
            use(i, spec['key'])
        table = inputs[i]['table']
        _check(
            isinstance(table, str) and table in spec['tables'] and set(used[i]) <= set(spec['tables'][table])
        )
        # LocalFile binds fields by position. Keep the approved schema order
        # independently of output aliases, output order and hidden join keys.
        used[i] = [name for name in spec['tables'][table] if name in used[i]]
        if spec['connector'] == 'project_csv':
            controls.allow(db, pid, spec['version'], 'derive', used[i])
    _check(len({(item['source'], item['table']) for item in inputs}) == len(inputs))
    return scope, bindings, used


def _read(ctx, job, binding, item, columns, query, check, checkpoint, window):
    spec = binding['spec']
    period = item.get('period')
    if spec['connector'] == 'project_csv':
        data = files.read(ctx, spec['project'], spec['version'])
        return (*job.run('read_csv', data.decode(), columns, period), None)
    if spec['connector'] in ('http', 'gcs'):
        from . import http_pages, objects

        try:
            credential = sources._credential(spec, binding['active'])
        except Exception:
            raise ValueError('只读凭据不可用。') from None
        if spec['connector'] == 'gcs':
            return objects.extract(job, spec, credential, columns, period, check)
        return http_pages.extract(job, spec, credential, columns, period, check, checkpoint)
    try:
        credential = sources._credential(spec, binding['active'])
        args = [spec['target'], credential, item['table'], columns, period, query]
        if window:
            args.append(window)
        return job.run('extract', *args)
    except Exception:
        raise ValueError('只读取数失败，请核对连接、只读权限、日期类型和数据量。') from None


def preview(ctx, body, *, current=None, capture=None, snapshot=None, query=None, checkpoint=None):
    with storage.connect() as db:
        db.execute('BEGIN')
        scope, bindings, used = _plan(ctx, db, body, query)
        prior = incremental.baseline(db, scope, bindings[0]['spec'], body) if 'sync' in body else None
    window = incremental.window(body['sync'], prior) if prior else None
    pid = scope['id']
    direct = bool(prior) or bindings[0]['spec']['connector'] in ('http', 'gcs')
    _check(not direct or capture is None)
    native = len(bindings) == 1 and bindings[0]['spec']['connector'] in ('postgres', 'http', 'gcs')
    _check(snapshot is None or native)

    def verify(db):
        if _plan(ctx, db, body, query) != (scope, bindings, used):
            raise Denied(403, '项目或连接版本已变化。')

        if prior and incremental.baseline(db, scope, bindings[0]['spec'], body) != prior:
            raise ValueError('增量基线已更新，请重新预览。')

    def session():
        if current and not current():
            raise Denied(403, '账号已变更，请重新登录。')

    def check():
        session()
        with storage.connect() as db:
            db.execute('BEGIN')
            verify(db)

    inputs, output = body['inputs'], body['output']
    evidence = []
    read_times = []
    all_types = []
    records = []
    with isolation.claim(ctx, pid, 'selection') as job:
        for i, (binding, item, columns) in enumerate(zip(bindings, inputs, used)):
            session()
            if i:
                with storage.connect() as db:
                    db.execute('BEGIN')
                    verify(db)
            types, rows, database = _read(ctx, job, binding, item, columns, query, check, checkpoint, window)
            read_times.append(storage.now())
            if capture is not None and binding['spec']['connector'] == 'project_csv':
                capture[i] = recipes.csv_bytes(columns, [[r[k] for k in columns] for r in rows])
            records.append(rows)
            all_types.append(types)
            # Stable across different physical row orders. Preserve duplicates and column boundaries.
            hashes = sorted(storage.digest([r[k] for k in columns]) for r in rows)
            evidence.append(
                dict(
                    **item,
                    connector=binding['spec']['connector'],
                    asset_version=binding['spec'].get('version'),
                    rows=len(rows),
                    types=types,
                    columns=columns,
                    sha256=storage.digest([columns, hashes]),
                )
            )
        joins = []
        names = [o['name'] for o in output]
        types = [all_types[o['index']][o['column']] for o in output]
        if prior:
            if prior['types'] and prior['types'] != all_types[0]:
                raise ValueError('来源字段类型变化，请重新核对。')
            rows, sync = job.run('sync-merge', prior, records[0], output, window, names.index(body['order']))
            database['sync'] = sync
            duplicates = unmatched = 0
        elif query:
            duplicates = unmatched = 0
            rows = [[row[o['column']] for o in output] for row in records[0]]
        else:
            joins, unmatched, rows = job.run(
                "combine", inputs, output, names.index(body['order']), all_types, records
            )
            duplicates = sum(c['duplicates'] for c in joins)
    raw = recipes.csv_bytes(names, rows) if rows else None
    digest = hashlib.sha256(raw).hexdigest() if raw else None
    blueprint = [{k: v for k, v in item.items() if k not in ('rows', 'sha256')} for item in evidence]
    template = storage.digest(['selection-v1', pid, blueprint, output, body['order']]) if digest else None
    proof = (
        storage.digest([body, evidence, digest] + ([database] if native else []) + ([query] if query else []))
        if digest
        else None
    )
    if capture is not None or snapshot is not None:
        for item, stamp in zip(evidence, read_times):
            item['read_at'] = stamp
    session()
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        verify(db)
        audit.record(
            ctx, 'source.preview', project=pid, target=storage.digest(body), version=proof or '', db=db
        )
    if snapshot is not None:
        snapshot.update(raw=raw, scope=scope, binding=bindings[0])
    return dict(
        database=database if native else None,
        template=None if query or direct else template,
        bytes=len(raw or b''),
        inputs=evidence,
        output=output,
        order=body['order'],
        types=types,
        columns=names,
        rows=len(rows),
        valid=bool(rows),
        duplicates=duplicates,
        unmatched=unmatched,
        **({'joins': joins} if joins else {}),
        sha256=digest,
        proof=proof,
        sample=[['•••' if v else '' for v in row] for row in rows[:5]],
    )
