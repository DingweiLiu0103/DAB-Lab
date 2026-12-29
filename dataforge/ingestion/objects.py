"""GCS JSON API subset with versioned reads under one fixed bucket and prefix."""

import base64
import hashlib
import http.client
import json
import re
from datetime import date
from urllib.parse import quote, urlencode

from .http_source import unique

MAX_BYTES = 4 * 1024**2
MAX_OBJECTS = 16


def endpoint(target):
    if (
        set(target) != {'host', 'scheme', 'port', 'bucket', 'prefix'}
        or type(target['port']) is not int
        or not 1 <= target['port'] <= 65535
        or not (
            (target['host'], target['scheme'], target['port']) == ('storage.googleapis.com', 'https', 443)
            or (target['host'] in ('127.0.0.1', '::1') and target['scheme'] == 'http')
        )
        or not re.fullmatch('[a-z0-9][a-z0-9-]{1,61}[a-z0-9]', target['bucket'])
        or not re.fullmatch('(?:[A-Za-z0-9_-]{1,64}/){1,6}', target['prefix'])
    ):
        raise ValueError
    return target


def fetch(target, credential, path, limit):
    if credential['target'] != endpoint(target):
        raise ValueError
    cls = http.client.HTTPSConnection if target['scheme'] == 'https' else http.client.HTTPConnection
    client = cls(target['host'], target['port'], timeout=4)
    try:
        client.request(
            'GET',
            '/storage/v1/b/' + target['bucket'] + '/o' + path,
            headers={'Authorization': 'Bearer ' + credential['token']},
        )
        response = client.getresponse()
        if response.status != 200 or response.getheader('Content-Encoding'):
            raise ValueError
        data = response.read(limit + 1)
        if len(data) > limit or response.length not in (None, 0):
            raise ValueError
        return data
    finally:
        client.close()


def part(target, name):
    match = re.fullmatch(
        re.escape(target['prefix'])
        + r'dt=(\d{4}-\d\d-\d\d)/part-([0-9]{1,5})-of-([0-9]{1,5})\.(csv|parquet)',
        name,
    )
    if not match or not 0 <= int(match[2]) < int(match[3]) <= MAX_OBJECTS:
        raise ValueError
    return date.fromisoformat(match[1]).isoformat(), int(match[2]), int(match[3]), match[4]


def listing(target, credential):
    query = urlencode(
        dict(
            prefix=target['prefix'],
            maxResults=MAX_OBJECTS + 1,
            fields='nextPageToken,items(name,generation,size)',
        )
    )
    data = json.loads(fetch(target, credential, '?' + query, 65536), object_pairs_hook=unique)
    if data.get('nextPageToken') or not 1 <= len(data['items']) <= MAX_OBJECTS:
        raise ValueError
    groups = {}
    result = []
    total = 0
    for item in data['items']:
        name = item['name']
        stamp, index, count, fmt = part(target, name)
        size = int(item['size'])
        total += size
        if size <= 0 or total > MAX_BYTES or not re.fullmatch('[1-9][0-9]{0,19}', item['generation']):
            raise ValueError
        expected, ids = groups.setdefault(stamp, (count, set()))
        if expected != count or index in ids:
            raise ValueError
        ids.add(index)
        result.append(
            dict(
                name=name, generation=item['generation'], size=size, partition=stamp, index=index, format=fmt
            )
        )
    if any(len(ids) != count for count, ids in groups.values()):
        raise ValueError
    return sorted(result, key=lambda x: (x['partition'], x['index']))


def download(target, credential, item):
    part(target, item['name'])
    path = (
        '/' + quote(item['name'], safe='') + '?' + urlencode(dict(alt='media', generation=item['generation']))
    )
    raw = fetch(target, credential, path, min(item['size'], MAX_BYTES))
    if len(raw) != item['size']:
        raise ValueError
    return base64.b64encode(raw).decode()


def extract(job, spec, credential, columns, period, check):
    from dataforge.training import recipes

    from .operations import read_csv

    def request(name, *args):
        check()
        try:
            result = job.run(name, spec['target'], credential, *args)
        except ValueError:
            raise ValueError('对象读取失败，请核对版本、分片编号、授权和大小。') from None
        check()
        return result

    manifest = request('object-list')
    evidence = []
    rows = []
    schema = None
    total = 0
    for item in manifest:
        content = request('object-get', item)
        raw = base64.b64decode(content, validate=True)
        if item['format'] == 'parquet':
            types, text = job.run('object-parquet', content)
            raw_table = text.encode()
        else:
            types = None
            raw_table = raw
        header, chunk = recipes.read_csv(raw_table)
        current = types or ['text'] * len(header)
        if (
            not set(columns) <= set(header)
            or (schema is not None and schema != (header, current))
            or len(rows) + len(chunk) > recipes.MAX_ROWS
        ):
            raise ValueError('对象字段或类型变化，或累计行数超限。')
        schema = header, current
        total += len(raw_table)
        if total > MAX_BYTES:
            raise ValueError('分区解码结果超限。')
        rows.extend(chunk)
        evidence.append(
            dict(
                {k: v for k, v in item.items() if k != 'name'},
                name_hash=hashlib.sha256(item['name'].encode()).hexdigest(),
                sha256=hashlib.sha256(raw).hexdigest(),
                rows=len(chunk),
            )
        )
    if request('object-list') != manifest:
        raise ValueError('读取期间对象清单已变化，请重新核对。')
    normalized = recipes.csv_bytes(header, rows)
    _, result = read_csv(normalized.decode(), columns, period)
    mapping = {c: current[header.index(c)] for c in columns}
    return (
        mapping,
        result,
        dict(objects=evidence, schema=hashlib.sha256(json.dumps(schema).encode()).hexdigest()),
    )


def parquet(path):
    import duckdb

    from dataforge.training import recipes

    with duckdb.connect(config=dict(threads='1', memory_limit='96MB', max_temp_directory_size='0B')) as db:
        db.execute('SET allowed_paths = ?', [[path]])
        db.execute('SET enable_external_access=false')
        db.execute('SET lock_configuration=true')
        result = db.execute('SELECT * FROM read_parquet(?, hive_partitioning=false) LIMIT 20001', [path])
        header = [c[0] for c in result.description]
        types = [str(c[1]) for c in result.description]
        if not 1 <= len(header) <= recipes.MAX_COLUMNS or any(
            not re.fullmatch(
                r'(?:U?(?:TINY|SMALL|BIG|HUGE)?INT(?:EGER)?|FLOAT|DOUBLE|DECIMAL\(\d+,\d+\)|VARCHAR|DATE|TIMESTAMP|BOOLEAN)',
                t,
            )
            for t in types
        ):
            raise ValueError('Parquet 列数或类型不支持。')
        rows = []
        size = 0
        while chunk := result.fetchmany(128):
            for values in chunk:
                row = ['' if v is None else str(v) for v in values]
                size += sum(len(v.encode()) + 1 for v in row)
                if size > MAX_BYTES or len(rows) >= recipes.MAX_ROWS:
                    raise ValueError('Parquet 解码结果超限。')
                rows.append(row)
    return types, recipes.csv_bytes(header, rows).decode()
