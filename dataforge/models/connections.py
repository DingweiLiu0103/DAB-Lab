"""Validate saved model connections and probe them without exposing credentials."""

import math
import time

from dataforge import storage as s

from . import client, endpoints, providers


def configure(body, *, list_only=False):
    ident = body.get('id') or s.uid()
    previous = s.get('models', ident) if body.get('id') else {}
    provider = body.get('provider', previous.get('provider', 'custom'))
    if not isinstance(provider, str):
        raise ValueError('请选择供应商')
    url = providers.endpoint(
        provider, body.get('base_url', providers.CATALOG.get(provider, {}).get('url', ''))
    )
    key = body.get('api_key', '')
    if not isinstance(key, str) or (
        key and (not key.isascii() or not key.isprintable() or key.strip() != key)
    ):
        raise ValueError('API Key 格式无效，请检查空格和换行')
    if (
        previous
        and (url != previous['base_url'] or provider != previous.get('provider', 'custom'))
        and not key
    ):
        raise ValueError('供应商或地址已变更，请重新填写 API Key')
    if provider != 'custom' and not (key or previous.get('secret')):
        raise ValueError('请填写该供应商的 API Key')
    if list_only:
        if provider == 'custom':
            raise ValueError('自定义连接请直接输入模型 ID')
        return {
            'models': providers.model_ids(
                {'provider': provider, 'base_url': url}, key or s.model_key(previous)
            )
        }
    if not str(body.get('model', '')).strip():
        raise ValueError('模型 ID 不能为空')
    model = {
        'id': ident,
        'provider': provider,
        'name': str(body.get('name') or body['model'])[:120],
        'model': str(body['model'])[:200],
        'base_url': url,
        'version': str(body.get('version', previous.get('version', ''))).strip()[:120],
        'secret': s.protect(body['api_key']) if body.get('api_key') else previous.get('secret', ''),
        'input_price': float(body.get('input_price', 0)),
        'output_price': float(body.get('output_price', 0)),
        'price_configured': bool(body.get('price_configured', False)),
    }
    if not all(math.isfinite(model[k]) and model[k] >= 0 for k in ('input_price', 'output_price')):
        raise ValueError('请输入非负价格')
    profile = body.get('private_endpoint', previous.get('private_endpoint'))
    if profile is not None:
        model['private_endpoint'] = endpoints.validate(model, profile)
    s.put('models', model)
    return dict(s.public_model(model), snapshot_id=s.digest(model))


def probe(model_id, approval=None):
    model = s.get('models', model_id)
    if isinstance(approval, dict) and 'snapshot' in approval and approval['snapshot'] != s.digest(model):
        raise ValueError('模型连接已变更，请刷新后重新核对')
    if model.get('private_endpoint'):
        return endpoints.probe(model, approval, client.api_call)
    started = time.monotonic()
    msg, usage = client.api_call(
        model, [{'role': 'user', 'content': 'Reply exactly OK.'}], max_tokens=256, timeout=30
    )
    if not (msg.get('content') or usage.get('reasoning_detected')):
        raise ValueError('模型返回空响应，请核对模型 ID 和参数')
    return {
        'ok': True,
        'response': msg.get('content'),
        'usage': usage,
        'seconds': round(time.monotonic() - started, 2),
    }
