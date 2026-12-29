"""Exercise OpenAI SDK serialization with no outbound requests."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from dataforge import storage as s
from dataforge.evaluation import engine, experiments
from dataforge.models import client, providers
from dataforge.reports import analysis_report
from dataforge.scenarios import agent, workshop


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(s, 'DATA', Path(self.enterContext(tempfile.TemporaryDirectory()))))
        s.seed()
        self.requests = []
        self.status = 200

        def send(transport, request):
            self.requests.append(request)
            if self.status != 200:
                return httpx.Response(
                    self.status,
                    headers={'location': 'https://invalid.example'},
                    json={'error': 'do-not-echo'},
                )
            if request.method == 'GET':
                return httpx.Response(200, json={'data': [{'id': 'a'}, {'id': 'a'}, {'id': 'b'}]})
            body = json.loads(request.content)
            msg = {'content': 'OK', 'reasoning_content': 'private-reasoning'}
            if any('DAB_SCENARIO_AUTHOR' in m.get('content', '') for m in body.get('messages', [])):
                msg['content'] = json.dumps({'tasks': [{'question': '选出工单类别', 'expected': '退款'}]})
            if 'tools' in body:
                args = json.dumps({'answer': 470})
                msg['tool_calls'] = [
                    dict(id='id', type='function', function=dict(name='return_answer', arguments=args))
                ]
            return httpx.Response(
                200,
                json={'choices': [{'message': msg}], 'usage': {'prompt_tokens': 2, 'completion_tokens': 1}},
            )

        self.enterContext(patch.object(httpx.HTTPTransport, 'handle_request', send))
        self.key = s.protect('test-local')

    def model(self, name):
        return dict(
            id=name,
            name=name,
            model='example',
            provider=name,
            base_url=providers.CATALOG[name]['url'],
            secret=self.key,
        )

    def test_endpoints_and_sdk(self):
        for name in providers.CATALOG:
            if name == 'custom':
                continue
            model = self.model(name)
            self.assertEqual(providers.model_ids(model, 'test-local'), ['a', 'b'])
            msg, u = client.api_call(
                model, [dict(role='user', content='OK')], thinking_mode='off', thinking_api='auto'
            )
            self.assertEqual(msg['content'], 'OK')
            self.assertEqual(u['prompt_tokens'], 2)
            req = self.requests[-1]
            self.assertEqual(str(req.url), model['base_url'] + '/chat/completions')
            self.assertEqual(req.headers['authorization'], 'Bearer test-local')
            body = json.loads(req.content)
            if name == 'deepseek':
                self.assertEqual(body['thinking'], {'type': 'disabled'})
            if name in ('qwen', 'siliconflow'):
                self.assertIs(body['enable_thinking'], False)
        self.assertEqual(len(self.requests), 2 * (len(providers.CATALOG) - 1))

    def test_assistant_sdk_stream_uses_the_configured_provider_once(self):
        from tests.test_streaming import DONE, event

        seen = []

        def send(transport, request):
            self.requests.append(request)
            return httpx.Response(
                200,
                headers={'Content-Type': 'text/event-stream'},
                content=event({'reasoning_content': 'private'})
                + event({'content': '工作'})
                + event({'content': '台'}, 'stop')
                + b'data: {"choices":[],"usage":{"completion_tokens":3}}\n\n'
                + DONE,
            )

        with patch.object(httpx.HTTPTransport, 'handle_request', send):
            msg, usage = client.api_call(
                self.model('deepseek'),
                [{'role': 'user', 'content': 'hi'}],
                on_delta=lambda s, _: seen.append(s),
            )
        self.assertEqual(len(self.requests), 1)
        body = json.loads(self.requests[0].content)
        self.assertTrue(body['stream'])
        self.assertTrue(body['stream_options']['include_usage'])
        self.assertEqual(''.join(seen), '工作台')
        self.assertEqual(msg['content'], '工作台')
        self.assertTrue(usage['reasoning_detected'])
        self.assertEqual(usage['completion_tokens'], 3)

    def test_rejected_stream_options_give_a_manual_next_step_without_retry(self):
        for code in [400, 422]:
            self.status = code
            with self.assertRaisesRegex(ValueError, '关闭「流式回复」后手动重试') as exc:
                client.api_call(self.model('deepseek'), [], on_delta=lambda *_: None)
            self.assertNotIn('do-not-echo', str(exc.exception))
        self.assertEqual(len(self.requests), 2)

    def test_secrets_and_no_retries(self):
        m = self.model('deepseek')
        with patch.dict(os.environ, {'DATAFORGE_API_KEY': 'unrelated'}):
            self.assertFalse(s.model_key({**m, 'secret': ''}))
        with self.assertRaises(ValueError):
            providers.endpoint('qwen', 'https://evil.example')
        for code in [302, 401, 429, 500]:
            self.status = code
            with self.assertRaises(ValueError) as exc:
                client.api_call(m, [])
            self.assertNotIn('do-not-echo', str(exc.exception))
        self.assertEqual(len(self.requests), 4)

    def test_deepseek_author_sdk_uses_explicit_model_and_no_retry(self):
        m = dict(self.model('deepseek'), model='deepseek-v4-pro')
        s.put('models', m)
        doc = workshop.create(dict(title='工单', brief='识别意图', quantity=1, kind='text'))
        args = dict(id=doc['id'], version=1, model_id=m['id'])
        doc = agent.generate(args)
        self.assertEqual(doc['tasks'][0]['expected'], '退款')
        self.assertNotIn('private-reasoning', str(doc))
        self.assertNotIn('test-local', str(doc))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(str(self.requests[0].url), m['base_url'] + '/chat/completions')
        body = json.loads(self.requests[0].content)
        self.assertEqual(body['model'], m['model'])
        self.assertEqual(body['max_tokens'], 8192)
        self.assertNotIn('tools', body)
        self.status = 429
        with self.assertRaisesRegex(ValueError, '429'):
            agent.generate(dict(args, version=doc['version'], repair=True))
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(doc, workshop.get(doc['id']))

    def test_auto_mixed_batch(self):
        for name in ('qwen', 'deepseek'):
            s.put('models', self.model(name))
        batch = experiments.create_batch(
            dict(
                model_ids=['qwen', 'deepseek'],
                architectures=['react'],
                dataset_ids=['demo-retail'],
                task_ids={'demo-retail': ['revenue']},
                thinking_mode='compare',
            )
        )
        with patch.object(engine.WAKE, 'wait', side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                engine.work_loop()
        exp = s.get('experiments', batch['experiments'][0]['id'])
        self.assertEqual(exp['status'], 'completed', exp.get('error'))
        self.assertEqual(exp['manifest']['thinking_options']['deepseek'], {'thinking': {'type': 'disabled'}})
        self.assertEqual(exp['manifest']['thinking_options']['qwen'], {'enable_thinking': False})
        self.assertNotIn('private-reasoning', json.dumps(exp))
        self.assertTrue(analysis_report.build_report([exp])['groups'][0]['complete'])
