"""Read only local, operator-managed bindings. The browser chooses a short workflow ID."""

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from dataforge.training import recipes


def positive(value):
    return type(value) is int and 0 < value < 2**63


def _workflow(item, *, scoped=False):
    if isinstance(item, dict) and 'selection' in item:
        if not scoped or not re.fullmatch('[0-9a-f]{64}', item['selection']):
            raise ValueError
    if not isinstance(item, dict) or set(item) - {
        'id',
        'name',
        'code',
        'version',
        'columns',
        'header',
        'key',
        'min_rows',
        'max_rows',
        'selection',
        'format',
    }:
        raise ValueError
    name, ident = item['name'], item['id']
    if (
        not re.fullmatch(r'[a-z][a-z0-9_-]{0,47}', ident)
        or not positive(item['code'])
        or not positive(item['version'])
    ):
        raise ValueError
    if not isinstance(name, str) or not name.strip() or len(name) > 60 or not name.isprintable():
        raise ValueError
    columns = item['columns']
    if (
        not isinstance(columns, list)
        or not 1 <= len(columns) <= recipes.MAX_COLUMNS
        or any(recipes.field(c) != c for c in columns)
        or len({c.casefold() for c in columns}) != len(columns)
    ):
        raise ValueError
    limit = recipes.MAX_ROWS
    if 'format' in item:
        if (
            scoped
            or item['format'] != 'parts-v1'
            or 'key' not in item
            or item.get('header', True) is not True
        ):
            raise ValueError
        from .parts import MAX_ROWS

        limit = MAX_ROWS
    flow = dict({'header': True, 'min_rows': 1, 'max_rows': limit}, **item)
    if type(flow['header']) is not bool or ('key' in flow and flow['key'] not in columns):
        raise ValueError
    if (
        not positive(flow['min_rows'])
        or not positive(flow['max_rows'])
        or not flow['min_rows'] <= flow['max_rows'] <= limit
    ):
        raise ValueError
    return flow


def load(path, root, *, scoped=False):
    if not path or not root:
        raise ValueError
    with Path(path).open('rb') as file:
        raw = file.read(65537)
    if len(raw) > 65536:
        raise ValueError
    cfg = json.loads(raw.decode('utf-8-sig'))
    if not isinstance(cfg, dict) or set(cfg) - {
        'url',
        'token',
        'project',
        'workflows',
        'allow_http',
        'allow_bindings',
    }:
        raise ValueError
    url = cfg['url'].rstrip('/')
    if not re.fullmatch(r'https?://[A-Za-z0-9.:\[\]_-]+(?:/[A-Za-z0-9_-]+)*', url):
        raise ValueError
    parsed = urlsplit(url)
    if not parsed.hostname or parsed.port == 0 or not positive(cfg['project']):
        raise ValueError
    if (
        parsed.scheme != 'https'
        and parsed.hostname not in ('localhost', '127.0.0.1', '::1')
        and cfg.get('allow_http') is not True
    ):
        raise ValueError
    if not re.fullmatch(r'[!-~]{1,2048}', cfg['token']):
        raise ValueError
    editable = cfg.get('allow_bindings', False)
    if type(editable) is not bool:
        raise ValueError
    items = cfg['workflows']
    if not isinstance(items, list) or not (0 if editable else 1) <= len(items) <= 32:
        raise ValueError
    workflows = [_workflow(item, scoped=scoped) for item in items]
    if len({w['id'] for w in workflows}) != len(items) or len({w['code'] for w in workflows}) != len(items):
        raise ValueError
    landing = Path(root).resolve(strict=True)
    if not landing.is_dir() or landing.parent == landing:
        raise ValueError
    return parsed, cfg['token'], cfg['project'], workflows, landing, editable
