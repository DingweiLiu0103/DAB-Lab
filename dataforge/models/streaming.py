"""Read OpenAI-compatible SSE for the assistant without streaming private fields.

One HTTP response produces one assistant message. Tool arguments are assembled
privately and handed to DSH only after the provider finishes. A JSON response
to the same request is supported without ever retrying a billable request.
"""

import io
import json
import re

LIMIT = 8_000_000
MAX_TEXT = 64_000


class PublicText:
    """Hide private spans even when the provider splits the delimiters."""

    def __init__(self):
        self.pending = ''
        self.depth = 0
        self.hidden = False
        self.strip = False

    def feed(self, piece, *, final=False):
        source = self.pending + piece
        self.pending = ''
        visible = []
        start = 0
        for tag in re.finditer(r'</?think>', source, re.I):
            if not self.depth:
                visible.append(source[start : tag.start()])
            self.depth = max(0, self.depth + (-1 if tag[0][1] == '/' else 1))
            self.hidden = True
            start = tag.end()
            if not self.depth:
                self.strip = True
        rest = source[start:]
        if not final and '<' in rest[-7:]:
            cut = rest.rfind('<')
            suffix = rest[cut:].lower()
            if any(marker.startswith(suffix) for marker in ('<think>', '</think>')):
                self.pending = rest[cut:]
                rest = rest[:cut]
        if not self.depth:
            if self.strip:
                rest = rest.lstrip()
                self.strip = not rest
            visible.append(rest)
        return ''.join(visible)


def _events(chunks):
    """Bound wire bytes and split SSE lines once, even across packet boundaries."""
    line = bytearray()
    event = bytearray()
    prefix = b''
    size = 0
    plain = None
    cr = False
    for chunk in chunks:
        size += len(chunk)
        if size > LIMIT:
            raise ValueError('模型响应过大')
        if not chunk:
            continue
        if plain is None:
            # Some proxies prepend a UTF-8 BOM, possibly split across reads.
            chunk = (prefix + chunk).lstrip()
            if chunk and len(chunk) < 3 and b'\xef\xbb\xbf'.startswith(chunk):
                prefix = chunk
                continue
            chunk = chunk.removeprefix(b'\xef\xbb\xbf').lstrip()
            prefix = b''
            if not chunk:
                continue
            plain = chunk.startswith(b'{')
        if plain:
            line.extend(chunk)
            continue
        if cr:
            chunk = chunk.removeprefix(b'\n')
        cr = chunk.endswith(b'\r')
        if b'\r' in chunk:
            chunk = chunk.replace(b'\r\n', b'\n').replace(b'\r', b'\n')
        start = 0
        while (end := chunk.find(b'\n', start)) != -1:
            line.extend(chunk[start:end])
            if line.startswith(b'data:'):
                event.extend(line[5:].lstrip())
                event.append(10)
            elif not line and event:
                yield bytes(event)
                event.clear()
            line.clear()
            start = end + 1
        line.extend(chunk[start:])
    if plain:
        yield bytes(line)
    else:
        if line.startswith(b'data:'):
            event.extend(line[5:].lstrip())
        if event:
            yield bytes(event)


def _append_tools(calls, pieces):
    if not isinstance(pieces, list):
        raise ValueError('模型工具调用格式异常')
    for i, item in enumerate(pieces):
        if not isinstance(item, dict):
            raise ValueError('模型工具调用格式异常')
        index = item.get('index', i)
        if type(index) is not int or not 0 <= index < 8:
            raise ValueError('模型工具调用序号异常')
        if index not in calls:
            calls[index] = {key: io.StringIO() for key in ('id', 'name', 'arguments')}
        call = calls[index]
        fn = item.get('function') or {}
        if not isinstance(fn, dict):
            raise ValueError('模型工具调用格式异常')
        for source, key, limit in (
            (item, 'id', 200),
            (fn, 'name', 128),
            (fn, 'arguments', 180000),
        ):
            value = source.get(key)
            if value is None:
                continue
            if not isinstance(value, str) or call[key].tell() + len(value) > limit:
                raise ValueError('工具调用参数过长或格式异常')
            call[key].write(value)


def completion(chunks, progress):
    """Collect a validated first choice, reporting only safe text and phase."""
    guard = PublicText()
    calls = {}
    content_text, private = io.StringIO(), io.StringIO()
    usage, reason = {}, None
    finished = False
    for raw in _events(chunks):
        raw = raw.strip()
        if not raw:
            continue
        if raw == b'[DONE]':
            finished = True
            break
        try:
            data = json.loads(raw)
        except (UnicodeError, json.JSONDecodeError, RecursionError):
            raise ValueError('模型流式响应格式异常，请检查接口或关闭流式回复') from None
        if not isinstance(data, dict) or data.get('error'):
            raise ValueError('模型流式响应出错，请检查接口或关闭流式回复')
        if isinstance(data.get('usage'), dict):
            usage.update(data['usage'])
        choices = data.get('choices')
        if not choices:
            continue
        if not isinstance(choices, list) or not isinstance(choices[0], dict):
            raise ValueError('模型响应格式异常')
        choice = choices[0]
        if choice.get('index', 0) != 0:
            continue
        delta = choice.get('delta')
        if 'message' in choice:
            delta = choice['message']
            finished = True
        if reason is not None and delta in (None, {}) and isinstance(data.get('usage'), dict):
            # Usage-only trailers occasionally repeat an empty first choice.
            if choice.get('finish_reason') in (None, reason):
                continue
        if delta is None and choice.get('finish_reason'):
            delta = {}
        if not isinstance(delta, dict) or reason is not None:
            raise ValueError('模型响应分段异常')
        reason = choice.get('finish_reason')
        if reason and reason not in ('stop', 'tool_calls', 'length'):
            raise ValueError('模型未正常完成回复，请调整输入后再试')
        if delta.get('tool_calls'):
            _append_tools(calls, delta['tool_calls'])
        thinking = delta.get('reasoning_content')
        if isinstance(thinking, str):
            private.write(thinking)
        if thinking or delta.get('reasoning'):
            guard.hidden = True
        content = delta.get('content') or ''
        if not isinstance(content, str):
            raise ValueError('模型回复不是文本')
        visible = guard.feed(content)
        if content_text.tell() + len(visible) > MAX_TEXT:
            raise ValueError('模型回复过长')
        content_text.write(visible)
        phase = (
            'tool' if calls else 'thinking' if thinking or delta.get('reasoning') or guard.depth else 'answer'
        )
        progress(visible, phase)
    if not finished and not reason:
        raise ValueError('流式回复意外中断，未执行未完成的工具调用。可关闭流式回复后重试')
    tail = guard.feed('', final=True)
    if content_text.tell() + len(tail) > MAX_TEXT:
        raise ValueError('模型回复过长')
    message = {'content': content_text.getvalue() + tail}
    if private.tell():
        message['reasoning_content'] = private.getvalue()
    if tail:
        progress(tail, 'answer')
    if guard.hidden:
        message['reasoning'] = True
    if calls:
        if sorted(calls) != list(range(len(calls))):
            raise ValueError('工具调用分段不完整')
        message['tool_calls'] = [
            {
                'id': call['id'].getvalue(),
                'function': {'name': call['name'].getvalue(), 'arguments': call['arguments'].getvalue()},
            }
            for _, call in sorted(calls.items())
        ]
    return {'choices': [{'message': message, 'finish_reason': reason}], 'usage': usage}
