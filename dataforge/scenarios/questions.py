"""Checked question formats and the direct text evaluation protocol."""

import json
import math
import re
import unicodedata
from contextlib import closing, nullcontext

from . import tables

MAX_TASKS = 100
MAX_PER_TURN = 20
TEXT_SYSTEM = (
    "DAB_TEXT_V1\n独立完成用户给出的题目。只输出指定格式的最终答案，不加解释、引号包装或 Markdown 围栏。"
)
FORMATS = {
    'exact': '仅输出答案原文，保留大小写和前导零。',
    'numeric': '仅输出一个十进制数，不加单位或千位分隔符。',
    'set': '仅输出 JSON 字符串数组，元素顺序不限。',
    'json': '仅输出一个 JSON 对象，严格遵循题目要求的字段和类型。',
}


def field(value, label, limit, *, optional=False):
    if not isinstance(value, str) or '\x00' in value or re.search(r'[\ud800-\udfff]', value):
        raise ValueError(label + '需要填写有效的文本')
    value = value.strip()
    if not value and not optional:
        raise ValueError(label + '不能为空')
    if len(value) > limit:
        raise ValueError(f'{label}最多 {limit} 个字符')
    return value


def _text_answer(task):
    validator = task.get('validator', 'exact')
    expected = task.get('expected')
    if not isinstance(validator, str) or validator not in FORMATS:
        raise ValueError('请选择文本、数值、集合或 JSON 评分')
    if validator == 'exact':
        expected = field(expected, '文本答案', 2000)
    elif validator == 'numeric':
        if type(expected) not in (float, int, str):
            raise ValueError('需要数值答案')
        try:
            if isinstance(expected, str):
                expected = float(expected)
            if not math.isfinite(expected):
                raise ValueError()
        except (ValueError, OverflowError):
            raise ValueError('数值答案必须是有限数字') from None
    elif validator == 'set':
        if not isinstance(expected, list) or not 1 <= len(expected) <= 100:
            raise ValueError('集合答案需要 1–100 项的 JSON 字符串数组')
        expected = [field(v, '集合元素', 200) for v in expected]
        if len(set(expected)) != len(expected):
            raise ValueError('集合答案不能包含重复项')
    elif not isinstance(expected, dict) or not expected:
        raise ValueError('JSON 答案需要非空对象')
    try:
        field(json.dumps(expected, ensure_ascii=False, allow_nan=False), '答案', 4096)
    except (TypeError, ValueError, RecursionError):
        raise ValueError('答案需为不超过 4096 字的有效 JSON') from None
    return dict(expected=expected, validator=validator)


def validate(draft, tasks, *, required_count=None, staged_path=None):
    if not isinstance(tasks, list) or len(tasks) > MAX_TASKS:
        raise ValueError(f'tasks 需要是最多 {MAX_TASKS} 道题的数组')
    if required_count is not None and len(tasks) != required_count:
        raise ValueError(f'需要一次返回完整的 {required_count} 道题')
    seen = set()
    result = []
    table = draft['kind'] == 'table'
    if table and 'table' not in draft:
        if not tasks:
            return []
        raise ValueError('请先用智能体生成表格')
    checker = closing(tables.Reference(draft['table'], staged_path=staged_path)) if table else nullcontext()
    with checker as reference:
        for index, item in enumerate(tasks, 1):
            try:
                if not isinstance(item, dict):
                    raise ValueError('题目应为对象')
                question = field(item.get('question'), '问题', 2000)
                key = ''.join(unicodedata.normalize('NFKC', question).casefold().split()).rstrip('?。.!')
                if not key or key in seen:
                    raise ValueError('请删除重复题或补全问题')
                seen.add(key)
                tags = item.get('tags', [])
                if not isinstance(tags, list) or len(tags) > 5:
                    raise ValueError('每题最多 5 个标签')
                tags = list(dict.fromkeys(field(tag, '标签', 24) for tag in tags))
                task = dict(id=f'case-{index:02}', question=question, tags=tags)
                if reference:
                    sql = field(item.get('sql'), '参考 SQL', 4000)
                    expected = reference.value(sql)
                    task.update(
                        sql=sql,
                        expected=expected,
                        validator='exact' if isinstance(expected, str) else 'numeric',
                    )
                else:
                    task.update(_text_answer(item))
                result.append(task)
            except ValueError as exc:
                raise ValueError(f'第 {index} 题 · {exc}') from exc
    return result


def messages(task, manifest):
    """Allowlist inputs. Teacher answers, instructions and provenance never reach test models."""
    if 'prompt_version' in manifest:
        from dataforge.evaluation import prompts

        if (
            manifest.get('protocol') != 'custom-text-prompt-v1'
            or manifest.get('renderer') != prompts.RENDERER
        ):
            raise ValueError('提示词协议或渲染器不匹配')
        return prompts.messages(manifest['prompt_version'], task, manifest['answer_formats'])
    return [
        {'role': 'system', 'content': manifest['system_prompt']},
        {
            'role': 'user',
            'content': task['question'] + '\n\n' + manifest['answer_formats'][task['validator']],
        },
    ]


def invalid_format(answer, validator):
    if validator == 'numeric':
        try:
            return isinstance(answer, bool) or not math.isfinite(float(answer))
        except (ValueError, TypeError, OverflowError):
            return True
    if validator == 'json':
        return not isinstance(answer, dict)
    if validator == 'set':
        return not isinstance(answer, list) or any(not isinstance(x, str) for x in answer)
    return False


def parse_answer(raw, validator):
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError('模型未输出可评分的答案')
    answer = raw.strip()
    if validator in ('json', 'set'):
        try:
            parsed = json.loads(answer)
            json.dumps(parsed, allow_nan=False)
            if validator == 'set' and isinstance(parsed, list) and all(isinstance(x, str) for x in parsed):
                return parsed
            if validator == 'json' and isinstance(parsed, dict):
                return parsed
        except (ValueError, RecursionError):
            pass
        # Malformed output is a scored miss. Keep the original for trial inspection.
    return answer
