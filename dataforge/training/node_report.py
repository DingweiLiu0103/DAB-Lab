"""Optional one-way status files. No inbound network, SSH or task control."""

import hashlib
import hmac
import json
import os
import platform
import re
import tempfile
import time
from pathlib import Path

from dataforge import env as runtime_env

FIELDS = ('cpus', 'memory', 'memory_used', 'torch', 'gpu', 'gpu_uuid', 'vram', 'vram_used', 'utilization')


def signature(secret, record):
    wire = json.dumps(record, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()
    return hmac.new(bytes.fromhex(secret), wire, hashlib.sha256).hexdigest()


def publish(folder, identity, instance, lease, info):
    ident = identity['id']
    if not re.fullmatch('[a-f0-9]{32}', ident) or time.time() >= identity['expires']:
        raise ValueError('节点身份已过期或不可用')
    secret = identity['secret']
    report = dict(
        id=ident,
        instance=instance,
        runtime=platform.python_version(),
        stamp=time.time_ns(),
        worker=signature(secret, ['worker', lease]),
        resources={k: info.get(k) for k in FIELDS},
    )
    data = json.dumps(dict(report=report, signature=signature(secret, report)), allow_nan=False).encode()
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as temp:
        temp.write(data)
    try:
        os.replace(temp.name, Path(folder) / (ident + '.json'))
    finally:
        Path(temp.name).unlink(missing_ok=True)


def heartbeat(lease, info):
    path = runtime_env.get('DATAFORGE_NODE_IDENTITY')
    if not path:
        return
    try:
        ticket = json.loads(Path(path).read_text(encoding='utf8'))
        publish(runtime_env.required('DATAFORGE_NODE_REPORT_DIR'), ticket, runtime_env.required('DATAFORGE_NODE_INSTANCE'), lease, info)
    except (KeyError, OSError, TypeError, ValueError, RecursionError):
        # Optional telemetry must never invalidate a running job or print a credential.
        return
