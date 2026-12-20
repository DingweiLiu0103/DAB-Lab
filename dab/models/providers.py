"""Named OpenAI SDK endpoints. Never forward a key to a different endpoint."""

import json
import re
import ssl
from functools import lru_cache
from urllib.parse import urlsplit

CATALOG = {
    'custom': dict(name='自定义 · OpenAI 兼容', url='', style='template', models=[]),
    'deepseek': dict(
        name='DeepSeek',
        url='https://api.deepseek.com',
        style='thinking',
        models=['deepseek-flash', 'deepseek-v4-pro'],
    ),
    'qwen': dict(
        name='通义千问 · 百炼北京',
        url='https://dashscope.aliyuncs.com/compatible-mode/v1',
        region='cn-beijing',
        style='direct',
        models=['qwen-plus', 'qwen-max', 'qwen-vl-plus'],
    ),
    'qwen-intl': dict(
        name='通义千问 · 百炼新加坡',
        url='https://dashscope-intl.aliyuncs.com/compatible-mode/v1',
        region='ap-southeast-1',
        style='direct',
        models=['qwen-plus', 'qwen-vl-plus'],
    ),
    'siliconflow': dict(
        name='硅基流动 · SiliconFlow',
        url='https://api.siliconflow.cn/v1',
        style='direct',
        models=['Qwen/Qwen3-32B', 'deepseek-ai/DeepSeek-V3.2'],
    ),
    'moonshot': dict(
        name='月之暗面 · Kimi', url='https://api.moonshot.cn/v1', style='thinking', models=['kimi-k2.5']
    ),
    'zhipu': dict(
        name='智谱 · GLM',
        url='https://open.bigmodel.cn/api/paas/v4',
        style='thinking',
        models=['glm-4.6', 'glm-4.5'],
    ),
    'ark': dict(
        name='火山方舟 · 豆包', url='https://ark.cn-beijing.volces.com/api/v3', style='thinking', models=[]
    ),
    'openrouter': dict(name='OpenRouter', url='https://openrouter.ai/api/v1', style='reasoning', models=[]),
    'openai': dict(
        name='OpenAI', url='https://api.openai.com/v1', style='effort', models=['gpt-4.1', 'gpt-4o']
    ),
}


def endpoint(provider, url):
    if not isinstance(provider, str) or provider not in CATALOG:
        raise ValueError('未知模型供应商')
    url = str(url).strip().rstrip('/')
    p = urlsplit(url)
    if (
        p.scheme not in ('https', 'http')
        or not p.hostname
        or p.username is not None
        or p.password is not None
        or p.query
        or p.fragment
        or any(c.isspace() for c in url)
    ):
        raise ValueError('请输入有效的接口地址，不要包含凭据或查询参数')
    spec = CATALOG[provider]
    if provider != 'custom' and url != spec['url']:
        region = spec.get('region')
        if not region or not re.fullmatch(
            r'https://[a-zA-Z0-9-]{1,63}\.' + re.escape(region) + r'\.maas\.aliyuncs\.com/compatible-mode/v1',
            url,
        ):
            raise ValueError('地址与所选供应商不匹配，请选择正确的地域或使用自定义连接')
    return url


def options(model, mode):
    if mode == 'default':
        return {}
    style = CATALOG[model.get('provider', 'custom')]['style']
    on = mode == 'on'
    if style == 'thinking':
        return {'thinking': {'type': 'enabled' if on else 'disabled'}}
    if style == 'reasoning':
        return {'reasoning': {'enabled': on}}
    if style == 'effort':
        return {'reasoning_effort': 'medium' if on else 'none'}
    flag = {'enable_thinking': on}
    return {'chat_template_kwargs': flag} if style == 'template' else flag


class ProviderError(ValueError):
    def __init__(self, status):
        self.status = status
        reason = {
            400: '请检查模型、输入和参数',
            401: '请检查密钥和地域',
            403: '没有访问权限',
            404: '请检查模型 ID 或接口地址',
            429: '触发限流或额度不足',
        }.get(status, '请检查供应商服务状态')
        super().__init__(f'模型接口 HTTP {status}，{reason}')


@lru_cache(maxsize=1)
def _tls():
    import certifi

    return ssl.create_default_context(cafile=certifi.where())


def sdk_request(model, key, timeout, payload=None, *, on_delta=None):
    import httpx
    import openai

    url = endpoint(model['provider'], model['base_url'])
    try:
        with httpx.Client(verify=_tls(), trust_env=False, follow_redirects=False, timeout=timeout) as http:
            client = openai.OpenAI(
                api_key=key, base_url=url, http_client=http, timeout=timeout, max_retries=0
            )
            client.organization = client.project = None
            if payload is None:
                response = client.models.with_streaming_response.list()
            else:
                args = {
                    k: payload[k]
                    for k in (
                        'model',
                        'messages',
                        'stream',
                        'temperature',
                        'max_tokens',
                        'tools',
                        'tool_choice',
                    )
                    if k in payload
                }
                extra = {k: v for k, v in payload.items() if k not in args}
                if model['provider'] == 'openai' and re.match(r'^(gpt-5|o[134])', model['model']):
                    args['max_completion_tokens'] = args.pop('max_tokens')
                response = client.chat.completions.with_streaming_response.create(**args, extra_body=extra)
            with response as result:
                if on_delta is not None:
                    from . import streaming

                    return streaming.completion(result.iter_bytes(), on_delta)
                data = bytearray()
                for chunk in result.iter_bytes():
                    data.extend(chunk)
                    if len(data) > 8_000_000:
                        raise ValueError('模型响应过大')
                parsed = json.loads(data)
                if not isinstance(parsed, dict):
                    raise ValueError('模型响应格式错误')
                return parsed
    except openai.APIStatusError as exc:
        raise ProviderError(exc.status_code) from None
    except (openai.OpenAIError, httpx.HTTPError, UnicodeError, json.JSONDecodeError):
        raise ValueError('无法连接模型接口、请求超时或响应格式异常') from None


def model_ids(model, key):
    items = sdk_request(model, key, 20).get('data')
    if not isinstance(items, list):
        raise ValueError('未获得模型列表，请手动输入模型 ID')
    ids = sorted(
        {
            x['id']
            for x in items
            if isinstance(x, dict) and isinstance(x.get('id'), str) and 0 < len(x['id']) <= 200
        }
    )
    if not ids:
        raise ValueError('没有可用的模型，请手动输入模型 ID')
    return ids
