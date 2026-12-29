"""Operator-managed inventory. Browser selections never contain host overrides or keys."""

import hashlib
import json
import os
import re
from pathlib import Path

import asyncssh

DIRECTORY = Path('/keys')
UNLOCK = Path('/run/dab-unlock')
ENABLED = os.getenv('OPS_INVENTORY') == '1'
FIELDS = {'id', 'label', 'group', 'host', 'user', 'port', 'scope', 'root', 'python', 'sftp_only', 'host_key'}


def valid(host, user, port, root, scope, python):
    return (
        re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,252}', host)
        and re.fullmatch(r'[a-z_][a-z0-9_-]{0,31}', user)
        and user != 'root'
        and root.startswith('/')
        and '..' not in root.split('/')
        and root.strip('/')
        and scope in ('host', 'container', 'sandbox')
        and type(port) is int
        and 0 < port < 65536
        and (python == 'python3' or python.startswith('/'))
    )


def _file(path, limit=65536):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError()
    return path.read_bytes()


def inventory():
    entries = {}
    try:
        rows = json.loads(_file(DIRECTORY / 'targets.json', 262144))
        if not isinstance(rows, list) or len(rows) > 32:
            raise ValueError()
        for row in rows:
            if (
                not isinstance(row, dict)
                or set(row) != FIELDS
                or any(
                    not isinstance(row[k], str) or not row[k].isprintable() or not row[k].strip()
                    for k in FIELDS - {'sftp_only', 'port'}
                )
                or not re.fullmatch('[a-z][a-z0-9_-]{0,31}', row['id'])
                or row['id'] in entries
                or max(len(row['group']), len(row['label'])) > 80
                or type(row['sftp_only']) is not bool
                or not valid(row['host'], row['user'], row['port'], row['root'], row['scope'], row['python'])
            ):
                raise ValueError()
            name = row['id']
            public = asyncssh.import_public_key(row['host_key'])
            credential = _file(DIRECTORY / (name + '.key'))
            stamp = (UNLOCK / name).stat().st_mtime_ns
            revision = hashlib.sha256(
                json.dumps([row, stamp], sort_keys=True).encode() + credential
            ).hexdigest()
            entries[name] = dict(row, revision=revision, fingerprint=public.get_fingerprint())
        return entries
    except (OSError, TypeError, ValueError, RecursionError):
        raise ValueError('目标清单或凭据不可用，请核对部署。') from None


def listing():
    return [{k: v for k, v in item.items() if k != 'host_key'} for item in inventory().values()]


def choose(data):
    if set(data) != {'target', 'revision'} or not isinstance(data['target'], str):
        raise ValueError('目标选择无效')
    item = inventory().get(data['target'])
    if not item or item['revision'] != data['revision']:
        raise ValueError('目标或凭据已改变，请刷新后核对')
    return item


def keys(item):
    name = item['id']
    try:
        raw = _file(DIRECTORY / (name + '.key'))
        try:
            asyncssh.import_private_key(raw)
        except asyncssh.KeyImportError:
            pass
        else:
            raise ValueError()
        password = _file(UNLOCK / name, 4096).rstrip(b'\r\n')
        if not password:
            raise ValueError()
        private = asyncssh.import_private_key(raw, passphrase=password)
        return [private], ([asyncssh.import_public_key(item['host_key'])], [], [])
    except (OSError, ValueError, asyncssh.KeyEncryptionError):
        raise ValueError('目标需要独立加密的 SSH 私钥和解锁文件。') from None
