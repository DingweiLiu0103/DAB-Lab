"""Boundary tests for private provider chunks and the public chat stream."""

import json
import unittest
from unittest.mock import patch

from dataforge.models import streaming


def event(delta, reason=None):
    value = {'choices': [{'index': 0, 'delta': delta, 'finish_reason': reason}]}
    return b'data: ' + json.dumps(value, ensure_ascii=False).encode() + b'\r\n\r\n'


DONE = b'data: [DONE]\n\n'


class StreamTests(unittest.TestCase):
    def test_private_thought_and_utf8_do_not_leak_across_arbitrary_packet_boundaries(self):
        raw = b': connected\r\n\r\n' + event({'role': 'assistant', 'reasoning_content': 'private'})
        for letter in '<think>不能显示</think>\n你好！<THINK>秘密</THINK>下一步 1 < 2':
            raw += event({'content': letter})
        raw += event({}, 'stop')
        raw += b'data: {"choices":[],\r\ndata: "usage":{"completion_tokens": 25}}\r\n\r\n' + DONE
        visible = []
        result = streaming.completion((bytes([n]) for n in raw), lambda text, phase: visible.append(text))
        self.assertEqual(''.join(visible), '你好！下一步 1 < 2')
        msg = result['choices'][0]['message']
        self.assertEqual(msg['content'], ''.join(visible))
        self.assertEqual(msg['reasoning_content'], 'private')
        self.assertEqual(result['usage']['completion_tokens'], 25)

    def test_interleaved_tool_arguments_stay_private_and_assemble_by_index(self):
        def part(index, ident, name, args):
            return dict(index=index, id=ident, function=dict(name=name, arguments=args))

        chunks = [
            event({'content': '校验中'}),
            event({'tool_calls': [part(0, 'a', 'write_', '{"title":"'), part(1, 'b', 'get_', '{"id":')]}),
            event({'tool_calls': [part(1, None, 'draft', '1}'), part(0, None, 'questions', '内部数据"}')]}),
            event({}, 'tool_calls'),
            DONE,
        ]
        progress = []
        value = streaming.completion(chunks, lambda text, phase: progress.append((text, phase)))
        calls = value['choices'][0]['message']['tool_calls']
        self.assertEqual([c['id'] for c in calls], ['a', 'b'])
        self.assertEqual(calls[0]['function']['name'], 'write_questions')
        self.assertEqual(json.loads(calls[0]['function']['arguments']), {'title': '内部数据'})
        self.assertEqual(json.loads(calls[1]['function']['arguments']), {'id': 1})
        self.assertEqual(progress[0], ('校验中', 'answer'))
        self.assertEqual(progress[-1], ('', 'tool'))
        self.assertNotIn('内部数据', repr(progress))

    def test_plain_json_fallback_uses_the_same_response(self):
        msg = {'content': '结果<think>private</think>已就绪', 'role': 'assistant'}
        raw = json.dumps({'choices': [{'message': msg}]}).encode()
        text = []
        value = streaming.completion([b' \r\n', raw[:1], raw[1:]], lambda part, phase: text.append(part))
        self.assertEqual(''.join(text), '结果已就绪')
        self.assertEqual(value['choices'][0]['message']['content'], '结果已就绪')

    def test_bom_cr_only_lines_and_usage_trailer_with_empty_choice(self):
        stream = b'\xef\xbb\xbf' + event({'content': '已完成'}, 'stop').replace(b'\r\n', b'\r')
        stream += b'data: {"choices":[{"delta":{}}],"usage":{"completion_tokens":5}}\r\r' + DONE
        result = streaming.completion((bytes([n]) for n in stream), lambda *_: None)
        self.assertEqual(result['choices'][0]['message']['content'], '已完成')
        self.assertEqual(result['usage']['completion_tokens'], 5)
        raw = b'\xef\xbb\xbf \r\n{"choices":[{"message":{"content":"ok"}}]}'
        result = streaming.completion([raw[:2], raw[2:]], lambda *_: None)
        self.assertEqual(result['choices'][0]['message']['content'], 'ok')

    def test_long_single_line_and_final_delimiter_respect_text_limit(self):
        raw = event({'content': 'x' * streaming.MAX_TEXT}, 'stop')
        result = streaming.completion((raw[i : i + 11] for i in range(0, len(raw), 11)), lambda *_: None)
        self.assertEqual(len(result['choices'][0]['message']['content']), streaming.MAX_TEXT)
        with patch.object(streaming, 'MAX_TEXT', 3), self.assertRaisesRegex(ValueError, '回复过长'):
            streaming.completion([event({'content': 'abc<th'}, 'stop')], lambda *_: None)

    def test_missing_finish_and_bad_provider_frames_fail_closed(self):
        for frame in (
            b'data: {"error": {"message":"private"}}\n\n',
            b'data: private\n\n',
            event({'tool_calls': [{'index': 0, 'id': 'id', 'function': {'arguments': '{}'}}]}),
            event({'tool_calls': [{'index': 9}]}) + DONE,
            event({'tool_calls': [{'index': -1}]}) + DONE,
            event({'tool_calls': [{'index': 2}]}) + DONE,
            event({'content': 'ok'}, 'stop') + event({'content': 'late'}),
            event({'content': 'filtered'}, 'content_filter'),
            event({'content': 'x' * (streaming.MAX_TEXT + 1)}) + DONE,
        ):
            with self.subTest(frame=frame[:45]):
                with self.assertRaises(ValueError) as exc:
                    streaming.completion([frame], lambda *_: None)
                self.assertNotIn('private', str(exc.exception))
        with patch.object(streaming, 'LIMIT', 50), self.assertRaisesRegex(ValueError, '过大'):
            streaming.completion([b':' + b'.' * 100], lambda *_: None)

    def test_final_partial_tag_and_unclosed_private_span(self):
        for text, expected in [('一项 <th', '一项 <th'), ('正常<think>后续未闭合', '正常')]:
            result = streaming.completion([event({'content': text}, 'stop')], lambda *_: None)
            self.assertEqual(result['choices'][0]['message']['content'], expected)
