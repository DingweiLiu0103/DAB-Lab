"""Opt-in private OpenAI-compatible endpoints. Declared capabilities never trigger discovery."""

import ipaddress
import json
import re
import time
from urllib.parse import urlsplit

from dataforge import storage as s

PRIVATE = tuple(
    ipaddress.ip_network(net) for net in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', 'fc00::/7')
)
FLAGS = ('tools', 'vision', 'usage', 'stream')


def validate(model, profile):
    if not isinstance(profile, dict) or set(profile) != {'scope', 'context', *FLAGS}:
        raise ValueError('请填写完整私有端点能力')
    if model.get('provider', 'custom') != 'custom' or not model.get('version') or not model.get('secret'):
        raise ValueError('私有端点需要自定义连接、版本标签和独立密钥')
    if (
        type(profile['context']) is not int
        or not 512 <= profile['context'] <= 100_000_000
        or any(type(profile[k]) is not bool for k in FLAGS)
    ):
        raise ValueError('请核对上下文长度和能力开关')
    url = urlsplit(model['base_url'])
    try:
        host = ipaddress.ip_address(url.hostname)
        if url.port == 0 or '%' in url.netloc:
            raise ValueError()
    except ValueError:
        raise ValueError('私有端点请输入明确的 IP 地址与有效端口') from None
    if not (
        (profile['scope'] == 'loopback' and host.is_loopback)
        or (profile['scope'] == 'private' and any(host in net for net in PRIVATE))
    ):
        raise ValueError('地址与私有端点范围不符')
    return dict(profile)


def check(model, *, limit, tools=False, vision=False, stream=False, usage=False, inputs=1):
    profile = model.get('private_endpoint')
    if not profile:
        return
    validate(model, profile)
    for needed, flag, label in (
        (tools, 'tools', '工具调用'),
        (vision, 'vision', '视觉输入'),
        (stream, 'stream', '流式回复'),
        (usage, 'usage', '用量报告'),
    ):
        if needed and not profile[flag]:
            raise ValueError(f'该私有端点未声明支持{label}')
    if limit + inputs > profile['context']:
        raise ValueError('请求的 Token 上限超出声明的上下文长度')


def probe(model, approval, send):
    token = approval.get('probe_id') if isinstance(approval, dict) else None
    snapshot = s.digest(model)
    if (
        not isinstance(token, str)
        or not re.fullmatch('[0-9a-f]{32}', token)
        or approval.get('confirm') is not True
        or approval.get('snapshot') != snapshot
    ):
        raise ValueError('请先核对私有端点和版本，明确确认探测')
    with s.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute(
            'CREATE TABLE IF NOT EXISTS endpoint_probes (token TEXT PRIMARY KEY,snapshot TEXT NOT NULL,created REAL NOT NULL,result TEXT)'
        )
        prior = db.execute('SELECT snapshot,result FROM endpoint_probes WHERE token=?', (token,)).fetchone()
        if prior:
            if prior[0] != snapshot or not prior[1]:
                raise ValueError('探测未完成或结果未知，请核对原请求')
            return json.loads(prior[1])
        db.execute('INSERT INTO endpoint_probes VALUES(?,?,?,NULL)', (token, snapshot, time.time()))
    started = time.monotonic()
    stream = model['private_endpoint']['stream']
    reply, counts = send(
        model,
        [dict(role='user', content='Reply exactly OK.')],
        max_tokens=256,
        timeout=30,
        on_delta=(lambda *_: None) if stream else None,
    )
    if not (reply.get('content') or counts.get('reasoning_detected')):
        raise ValueError('私有端点返回空响应')
    usage = {k: counts.get(k) for k in ('prompt_tokens', 'completion_tokens')}
    known = all(type(v) is int and 0 <= v <= 100_000_000 for v in usage.values())
    cost = None
    if known and model.get('price_configured'):
        cost = (
            usage['prompt_tokens'] * model['input_price'] + usage['completion_tokens'] * model['output_price']
        ) / 1e6
    result = dict(
        ok=True,
        seconds=round(time.monotonic() - started, 3),
        usage_known=known,
        usage=usage if known else {},
        cost=cost,
        stream=stream,
    )
    with s.connect() as db:
        db.execute(
            'UPDATE endpoint_probes SET result=? WHERE token=?', (json.dumps(result, allow_nan=False), token)
        )
    return result
