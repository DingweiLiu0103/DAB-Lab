"""Build the request-body fragment for a named, per-model reasoning level."""

import math
import re

RESERVED = set(
    """model messages tools tool_choice functions function_call stream stream_options
temperature max_tokens max_completion_tokens max_output_tokens top_p top_k stop seed n
response_format modalities audio metadata store user service_tier logprobs logit_bias
frequency_penalty presence_penalty parallel_tool_calls extra_body extra_headers extra_query
headers api_key authorization base_url url timeout proxy constructor prototype""".split()
)


def path_ok(key):
    return (
        isinstance(key, str)
        and re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', key)
        and key.lower() not in RESERVED
        and not re.search(r'api[_-]?key|secret|password|credential|access[_-]?token|cookie', key, re.I)
    )


def fragment(param):
    if not isinstance(param, dict) or set(param) != {'path', 'value'} or not isinstance(param['path'], str):
        raise ValueError('每个模型都需要思考等级参数名和值')
    parts = param['path'].split('.')
    if not 1 <= len(parts) <= 5 or not all(map(path_ok, parts)):
        raise ValueError('等级参数名无效或与系统字段冲突，请用点号分隔嵌套字段')
    value = param['value']
    if isinstance(value, str):
        if not re.fullmatch(r'[\w.:-]{1,64}', value) or value.lower().startswith('sk-'):
            raise ValueError('等级值仅支持简短的等级名称或数字，请勿填写密钥')
    elif type(value) not in (int, float) or not -1 <= value <= 10**9 or not math.isfinite(value):
        raise ValueError('等级值须为字符串或有效数字')
    for part in reversed(parts):
        value = {part: value}
    return value


def compile_level(level, params, model_ids):
    if (
        not isinstance(level, str)
        or not re.fullmatch(r'[\w.-]{1,32}', level)
        or level.lower().startswith('sk-')
    ):
        raise ValueError('请填写 1–32 位等级名称，可用中英文、数字、点、横线和下划线')
    if not isinstance(params, dict) or not params or set(params) != set(model_ids):
        raise ValueError('请为每一个所选模型设置思考等级参数')
    return {mid: fragment(param) for mid, param in params.items()}
