"""Immutable publication-time table profiles and scoped dependency checks."""

import json
import re
from datetime import date

from dataforge import storage
from dataforge.platform import projects
from dataforge.training import recipes
from dataforge.web.auth import Denied

from . import catalog, controls

_INTEGER = re.compile(r'-?(?:0|[1-9][0-9]*)')
_NUMBER = re.compile(r'-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?')
_DEFAULT = dict(
    type='auto',
    unit='',
    definition='',
    owner='',
    unique=False,
    enum=[],
    max_missing=100,
    max_age=None,
    level='warn',
)


def today():
    return storage.now()[:10]


def _date(value):
    try:
        return date.fromisoformat(value) if len(value) == 10 and value[4] == '-' else None
    except ValueError:
        return None


def _text(value, limit):
    return isinstance(value, str) and value.isprintable() and len(value) <= limit


def _rule(rule):
    if not isinstance(rule, dict) or set(rule) - _DEFAULT.keys():
        raise ValueError('请核对字段字典。')
    item = {**_DEFAULT, **rule}
    values = item['enum']
    age = item['max_age']
    limit = item['max_missing']
    if (
        item['type'] not in ('auto', 'text', 'integer', 'number', 'date')
        or item['level'] not in ('block', 'warn')
        or type(item['unique']) is not bool
        or type(limit) not in (int, float)
        or not 0 <= limit <= 100
        or age is not None
        and (type(age) is not int or not 0 <= age <= 36500 or item['type'] != 'date')
        or not isinstance(values, list)
        or len(values) > 50
        or any(not _text(v, 80) or not v.strip() for v in values)
        or len(set(values)) != len(values)
        or not _text(item['unit'], 40)
        or not _text(item['owner'], 80)
        or not _text(item['definition'], 300)
    ):
        raise ValueError('字典类型、枚举、时效或缺失率配置无效。')
    return item


def _profile(values, rule, day):
    selected = [v for v in values if v]
    kind = rule['type']
    if kind == 'auto':
        kind = 'text'
        if selected:
            for key, valid in (
                ('integer', _INTEGER.fullmatch),
                ('number', _NUMBER.fullmatch),
                ('date', _date),
            ):
                if all(valid(v) for v in selected):
                    kind = key
                    break
    errors = {}

    def mark(code, line):
        issue = errors.setdefault(code, dict(code=code, level=rule['level'], count=0, lines=[]))
        issue['count'] += 1
        if line is not None and len(issue['lines']) < 5:
            issue['lines'].append(line)

    seen = set()
    options = set(rule['enum'])
    latest = None
    missing = len(values) - len(selected)
    exceeds = missing * 100 > len(values) * rule['max_missing']
    for line, v in enumerate(values, 2):
        if not v:
            if rule['unique'] or exceeds:
                mark('missing', line)
            continue
        if rule['unique'] and v in seen:
            mark('duplicate', line)
        seen.add(v)
        if options and v not in options:
            mark('enum', line)
        if kind == 'date':
            d = _date(v)
            if not d:
                mark('type', line)
            elif rule['max_age'] is not None and d > day:
                mark('future', line)
            elif latest is None or d > latest:
                latest = d
        elif (kind == 'integer' and not _INTEGER.fullmatch(v)) or (
            kind == 'number' and not _NUMBER.fullmatch(v)
        ):
            mark('type', line)
    age = (day - latest).days if latest else None
    if rule['max_age'] is not None and (age is None or age > rule['max_age']):
        mark('stale', None)
    return dict(
        type=kind, missing=missing, missing_rate=missing / len(values), distinct=len(seen), age=age
    ), errors.values()


def _saved(db, pid, version):
    if (
        not version
        or version in controls.unavailable(db, pid)
        or not db.execute("SELECT 1 FROM sqlite_schema WHERE name='asset_quality'").fetchone()
    ):
        return {}
    row = db.execute(
        "SELECT report FROM asset_quality WHERE project=? AND version=?", (pid, version)
    ).fetchone()
    return json.loads(row[0]) if row else {}


def check(db, pid, header, rows, base, overrides=None, *, source=None, mapping=None):
    prior = _saved(db, pid, base)
    original = prior.get('dictionary', {})
    if source:
        original = {
            mapping.get(k, k): v
            for k, v in _saved(db, pid, source).get('dictionary', {}).items()
            if k in mapping and mapping[k] in header
        }
    if overrides is None:
        overrides = {}
    if not isinstance(overrides, dict) or set(overrides) - set(header):
        raise ValueError('字典包含未知列。')
    day = today()
    previous = prior.get('columns', {})
    changes = dict(added=[], removed=[], changed=[])
    dictionary = {}
    columns = {}
    issues = []
    for i, key in enumerate(header):
        rule = _rule(overrides.get(key, original.get(key, {})))
        if rule != _DEFAULT:
            dictionary[key] = rule
        meta, errors = _profile([row[i] for row in rows], rule, date.fromisoformat(day))
        columns[key] = meta
        issues.extend(dict(e, column=key) for e in errors)
        if previous and key not in previous:
            changes['added'].append(key)
        elif key in previous and previous[key]['type'] != meta['type']:
            changes['changed'].append(key)
    for key in previous:
        if key not in columns:
            changes['removed'].append(key)
            issues.append(
                dict(
                    column=key,
                    code='removed',
                    level=prior['dictionary'].get(key, {}).get('level', 'warn'),
                    count=1,
                    lines=[],
                )
            )
    return dict(
        base=base,
        day=day,
        rows=len(rows),
        columns=columns,
        dictionary=dictionary,
        issues=issues,
        blocked=any(issue['level'] == 'block' for issue in issues),
        changes=changes,
    )


def derived(db, pid, source, name, mapping, data, plan):
    # A dropped column can have the same name as a retained column after renaming.
    kept = [*plan['features'], plan.get('target')]
    mapping = {key: mapping.get(key, key) for key in kept if key}
    row = db.execute(
        """SELECT version FROM project_recipes WHERE project=? AND name=?
                   AND version IS NOT NULL ORDER BY revision DESC LIMIT 1""",
        (pid, name),
    ).fetchone()
    return check(db, pid, *recipes.read_csv(data), row[0] if row else None, source=source, mapping=mapping)


def record(db, pid, version, result):
    if result['blocked']:
        raise ValueError('质量检查存在阻断项，请修正数据并重新预览。')
    db.execute("""CREATE TABLE IF NOT EXISTS asset_quality(
        project TEXT NOT NULL, version TEXT PRIMARY KEY,report TEXT NOT NULL)""")
    db.execute(
        'INSERT INTO asset_quality VALUES(?,?,?)', (pid, version, json.dumps(result, ensure_ascii=False))
    )


def descendants(assets, version):
    found = {version}
    result = []
    while True:
        before = len(found)
        for row in assets:
            if row['version_id'] not in found and found.intersection(row['parents']):
                found.add(row['version_id'])
                result.append({k: row[k] for k in ('version_id', 'kind', 'name')})
        if len(found) == before:
            return result


def report(ctx, queue, pid, version):
    assets = catalog.build(ctx, queue, pid)['assets']
    if not any(a['version_id'] == version and a['kind'] in ('table', 'derived') for a in assets):
        raise Denied(403, '项目版本不可用。')
    with storage.connect() as db:
        db.execute('BEGIN')
        projects.require(ctx, pid, 'data', db=db)
        result = _saved(db, pid, version)
    if not result:
        raise ValueError('此版本未记录发布质量检查。')
    affected = descendants(assets, result['base']) if any(result['changes'].values()) else []
    return dict(result, version_id=version, affected=affected)
