"""Chat completions, vendor dispatch and transient reasoning fields."""

import http.client
import json
import re
import urllib.error
import urllib.request

from dataforge import storage as s

from . import endpoints, providers, streaming, thinking_levels

THINKING_MODES = {'default': '接口默认', 'off': '关闭思考', 'on': '开启思考', 'level': '思考等级'}


def thinking_options(mode, adapter, param=None):
    if mode == 'level' and adapter == 'level':
        return thinking_levels.fragment(param)
    if mode == 'default':
        return {}
    if mode not in ('on', 'off') or adapter not in ('template', 'direct'):
        raise ValueError('无效的思考模式或接口参数')
    flag = {'enable_thinking': mode == 'on'}
    return {'chat_template_kwargs': flag} if adapter == 'template' else flag


class ThinkingRejected(ValueError):
    pass


def _rejected_options(status, thinking_mode, streaming_enabled):
    if status not in (400, 422):
        return
    if thinking_mode != 'default':
        raise ThinkingRejected(
            f'模型接口 HTTP {status}，请检查思考参数及请求格式。未回退到默认模式。'
        ) from None
    if streaming_enabled:
        raise ValueError(
            f'模型接口 HTTP {status}，请检查模型与工具参数。如果接口不支持流式请求，可以关闭「流式回复」后手动重试。'
        ) from None


def api_call(
    model,
    messages,
    tools=None,
    temperature=0,
    max_tokens=2048,
    timeout=60,
    *,
    thinking_mode='default',
    thinking_api='template',
    thinking_param=None,
    on_delta=None,
):
    if model.get('private_endpoint'):
        image = any(
            isinstance(part, dict) and part.get('type') == 'image_url'
            for msg in messages
            if isinstance(msg.get('content'), list)
            for part in msg['content']
        )
        endpoints.check(model, limit=max_tokens, tools=bool(tools), vision=image, stream=on_delta is not None)
    key = s.model_key(model)
    if not key:
        raise ValueError('请先配置 API Key')
    payload = {
        'model': model['model'],
        'messages': messages,
        'temperature': temperature,
        'max_tokens': max_tokens,
        'stream': on_delta is not None,
    }
    if on_delta is not None:
        if model.get('private_endpoint', {}).get('usage', True):
            payload['stream_options'] = {'include_usage': True}
    payload.update(
        providers.options(model, thinking_mode)
        if thinking_api == 'auto'
        else thinking_options(thinking_mode, thinking_api, thinking_param)
    )
    if tools:
        payload.update(tools=tools, tool_choice='auto')
    if model.get('provider', 'custom') != 'custom':
        try:
            if on_delta is None:
                result = providers.sdk_request(model, key, timeout, payload)
            else:
                result = providers.sdk_request(model, key, timeout, payload, on_delta=on_delta)
        except providers.ProviderError as exc:
            _rejected_options(exc.status, thinking_mode, on_delta is not None)
            raise
    else:
        req = urllib.request.Request(
            model['base_url'].rstrip('/') + '/chat/completions',
            data=json.dumps(payload).encode(),
            headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'},
        )
        try:
            # No redirects: authorization must remain on the configured endpoint.
            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, *args, **kwargs):
                    return None

            with urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect()).open(
                req, timeout=timeout
            ) as response:
                if on_delta is not None:
                    chunks = iter(lambda: response.read1(32_768), b'')
                    result = streaming.completion(chunks, on_delta)
                else:
                    raw = response.read(8_000_001)
                    if len(raw) > 8_000_000:
                        raise ValueError('模型响应过大')
                    result = json.loads(raw)
        except urllib.error.HTTPError as e:
            _rejected_options(e.code, thinking_mode, on_delta is not None)
            raise ValueError('模型接口 HTTP ' + str(e.code)) from None
        except (urllib.error.URLError, TimeoutError, http.client.HTTPException, ConnectionError):
            raise ValueError('无法连接模型接口或请求超时') from None
    if not result.get('choices'):
        raise ValueError('模型接口未返回 choices')
    msg = result['choices'][0].get('message', {})
    usage = result.get('usage') or {}
    details = usage.get('completion_tokens_details')
    count = details.get('reasoning_tokens') if isinstance(details, dict) else None
    if count is None:
        count = usage.get('reasoning_tokens')
    usage['reasoning_tokens'] = count if type(count) is int and count >= 0 else None
    # Keep only evidence and counts. Never persist the provider's reasoning text.
    signal = any(bool(msg.get(k)) for k in ('reasoning_content', 'reasoning'))
    content = msg.get('content')
    if isinstance(content, str) and re.match(r'^\s*<think>', content):
        hidden, sep, tail = content.split('<think>', 1)[1].partition('</think>')
        signal = signal or bool(hidden.strip())
        msg['content'] = tail.lstrip() if sep else ''
    usage['reasoning_detected'] = bool(signal or usage['reasoning_tokens'])
    usage['finish_reason'] = result['choices'][0].get('finish_reason')
    reply = {'role': 'assistant', 'content': msg.get('content')}
    if msg.get('tool_calls'):
        reply['tool_calls'] = msg['tool_calls']
    # Some thinking APIs require the prior assistant reasoning in later tool turns.
    # Only the transient conversation receives this field. Never copy it to traces.
    if model.get('provider', 'custom') != 'custom' and isinstance(msg.get('reasoning_content'), str):
        reply['reasoning_content'] = msg['reasoning_content']
    return reply, usage
