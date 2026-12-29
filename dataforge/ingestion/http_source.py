"""One operator-pinned GET per isolated worker. No redirect, browser URL or ambient proxy."""

import http.client
import json
import math
import re
from urllib.parse import urlencode


def endpoint(target):
    host = target['host']
    if (
        set(target) != {'scheme', 'host', 'port', 'path'}
        or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}|::1', host)
        or type(target['port']) is not int
        or not 1 <= target['port'] <= 65535
        or not re.fullmatch(r'/[A-Za-z0-9._~/-]{1,255}', target['path'])
        or '//' in target['path']
        or '..' in target['path'].split('/')
        or (target['scheme'] != 'https' and not (target['scheme'] == 'http' and host in ('127.0.0.1', '::1')))
    ):
        raise ValueError
    return target


def unique(items):
    data = dict(items)
    if len(data) != len(items):
        raise ValueError
    return data


def text(value):
    if value is None:
        return ''
    if (
        isinstance(value, bool)
        or not isinstance(value, (str, int, float))
        or (isinstance(value, float) and not math.isfinite(value))
    ):
        raise ValueError
    value = str(value).strip()
    if len(value) > 512 or not value.isprintable():
        raise ValueError
    return value


def page(target, credential, columns, key, cursor):
    endpoint(target)
    if credential['target'] != target:
        raise ValueError
    transport = http.client.HTTPSConnection if target['scheme'] == 'https' else http.client.HTTPConnection
    path = target['path'] + ('?' + urlencode({'cursor': cursor}) if cursor else '')
    conn = transport(target['host'], target['port'], timeout=4)
    try:
        conn.request(
            'GET',
            path,
            headers={'Accept': 'application/json', 'Authorization': 'Bearer ' + credential['token']},
        )
        response = conn.getresponse()
        if response.status == 429:
            delay = response.getheader('Retry-After', '')
            return dict(limited=min(3600, max(1, int(delay))) if re.fullmatch('[0-9]{1,8}', delay) else 60)
        if (
            response.status != 200
            or response.headers.get_content_type() != 'application/json'
            or response.getheader('Content-Encoding')
        ):
            raise ValueError
        raw = response.read(1024**2 + 1)
        if len(raw) > 1024**2 or response.length not in (None, 0):
            raise ValueError
    finally:
        conn.close()
    result = json.loads(raw.decode('utf8'), object_pairs_hook=unique)
    if not isinstance(result, dict) or set(result) != {'rows', 'next', 'snapshot'}:
        raise ValueError
    rows = result['rows']
    for token in (result['snapshot'], result['next'] if result['next'] is not None else 'end'):
        if not isinstance(token, str) or not re.fullmatch('[!-~]{1,512}', token):
            raise ValueError
    if not isinstance(rows, list) or len(rows) > 2000 or (not rows and result['next'] is not None):
        raise ValueError
    clean = []
    for item in rows:
        if not isinstance(item, dict) or not set(columns) <= item.keys():
            raise ValueError
        row = {column: text(item[column]) for column in columns}
        if not row[key]:
            raise ValueError
        clean.append(row)
    return dict(rows=clean, next=result['next'], snapshot=result['snapshot'])
