import base64
import hashlib
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from dataforge import storage as s
from dataforge.datasets import catalog, invoice
from dataforge.evaluation import engine, experiments, grading
from dataforge.reports import analysis_report, offline_report
from tests.fixtures import make_invoices


class InvoiceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(s, 'DATA', Path(tmp.name)))
        self.enterContext(patch.dict(os.environ, {'DATAFORGE_API_KEY': 'local-stub-only'}))
        make_invoices(self)
        s.init()
        s.put('datasets', dict(id='invoice-zh-v1', source='invoice'))
        s.seed()
        s.seed()
        self.assertEqual(
            [d['id'] for d in s.all_of('datasets') if d['source'] == 'invoice'], [invoice.DATASET]
        )
        self.ds = s.get('datasets', invoice.DATASET)
        self.body = dict(
            model_ids=['default'],
            architectures=['vision'],
            dataset_ids=[invoice.DATASET],
            repeats=1,
            task_ids={invoice.DATASET: [t['id'] for t in self.ds['tasks']]},
        )

    def test_inventory_and_integrity(self):
        tasks = self.ds['tasks']
        self.assertEqual(len({t['id'] for t in tasks}), 10)
        self.assertEqual(len(invoice.fingerprints(self.ds)), 13)
        self.assertEqual([len(t['image_ids']) for t in tasks], [1] * 9 + [4])
        self.assertNotIn('expected', json.dumps(catalog.public_dataset(self.ds)))
        with self.assertRaises(ValueError):
            invoice.image('../labels')
        tasks[0]['expected'] = 'altered'
        with self.assertRaises(ValueError):
            invoice.fingerprints(self.ds)

    def test_normalized_grading(self):
        for value in ['￥1,200.50元', '1200.5', '１２００．５０']:
            self.assertTrue(invoice.matches(value, '¥1200.50', 'money'))
        for value in ['-1200.50', '1,20,0.5', '1200.501', '1200.05', None]:
            self.assertFalse(invoice.matches(value, '¥1200.50', 'money'))
        self.assertTrue(invoice.matches('2024年2月29日', '2024-02-29', 'date'))
        self.assertFalse(invoice.matches('2024/2/30', '2024-02-29', 'date'))
        self.assertFalse(invoice.matches('123', '0123', 'text'))
        t = self.ds['tasks'][0]
        self.assertIsNone(grading.grade_result(self.ds, t, None, 'failed')['passed'])
        answer = json.dumps({**t['expected'], '发票号码': 'wrong'})
        result = grading.grade_result(self.ds, t, answer, 'completed')
        self.assertFalse(result['passed'])
        self.assertEqual(sum(f['passed'] for f in result['grading']['fields'].values()), 3)
        for value in ['not json', '[]', 'null', '{}', '{"发票类型":[]}']:
            self.assertFalse(grading.grade_result(self.ds, t, value, 'completed')['passed'])

    def test_isolated_protocol(self):
        for changes in [
            dict(python_tool=True),
            dict(architectures=['react']),
            dict(dataset_ids=[invoice.DATASET, 'demo-retail']),
            dict(dataset_ids=['demo-retail'], task_ids={}),
        ]:
            with self.assertRaises(ValueError):
                experiments.create_batch({**self.body, **changes})

    def test_prompt_validation_snapshot_and_comparison(self):
        from dataforge.reports import history_report

        for p in [
            None,
            'extra',
            {},
            dict(system='x', user='  '),
            dict(user='x', system=17),
            dict(system='x', user='a' * (invoice.PROMPT_LIMIT + 1)),
            dict(system='x', user='abc', tools=[]),
        ]:
            with self.assertRaises(ValueError):
                experiments.create_batch({**self.body, 'ocr_prompt': p})
        with self.assertRaises(ValueError):
            experiments.create_batch(
                dict(
                    model_ids=['default'],
                    architectures=['react'],
                    dataset_ids=['demo-retail'],
                    ocr_prompt=invoice.default_prompt(),
                )
            )
        body = {**self.body, 'task_ids': {invoice.DATASET: ['bill-01']}}
        a = experiments.create_batch(body)['experiments'][0]
        prompt = dict(system=invoice.SYSTEM, user='保留连续 0，按完整名称填写。')
        b = experiments.create_batch({**body, 'ocr_prompt': prompt})['experiments'][0]
        a, b = [s.get('experiments', e['id']) for e in [a, b]]
        self.assertEqual(a['manifest']['user_prompt'], invoice.QUESTION)
        self.assertIn(
            '[收款收据，电子发票（普通发票），电子发票（增值税专用发票），电子发票（铁路电子客票），的士票，机票，高速票，其他]',
            a['manifest']['user_prompt'],
        )
        self.assertEqual(b['manifest']['user_prompt'], prompt['user'])
        self.assertEqual(a['manifest']['datasets'], b['manifest']['datasets'])
        self.assertNotEqual(a['protocol_hash'], b['protocol_hash'])
        self.assertIn('识别要求', history_report._differences(a, b))
        self.assertEqual(len(analysis_report.build_report([a, b])['groups']), 2)
        self.assertEqual(analysis_report.build_report([b])['groups'][0]['ocr_prompt'], prompt)
        self.assertEqual(
            invoice.messages(self.ds['tasks'][0], a['manifest'])[1]['content'][0]['text'], invoice.QUESTION
        )
        a['manifest'].pop('user_prompt')
        a['protocol_hash'] = s.digest(a['manifest'])
        self.assertEqual(
            analysis_report.build_report([a])['groups'][0]['ocr_prompt'],
            {'system': invoice.SYSTEM, 'user': invoice.TASK_QUESTION},
        )
        self.assertIn('识别要求', history_report._differences(a, b))

    def test_two_model_image_requests_and_report(self):
        requests = []
        answers = {
            hashlib.sha256(invoice.image(t['image_ids'][0])).digest(): json.dumps(t['expected'])
            for t in self.ds['tasks']
        }

        class Stub(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                requests.append(body)
                image = body['messages'][1]['content'][1]['image_url']['url']
                question = hashlib.sha256(base64.b64decode(image.split(',')[1])).digest()
                value = answers[question] if body['model'] == 'reader' else 'wrong'
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({'choices': [{'message': {'content': value}}]}).encode())

        server = self.enterContext(HTTPServer(('127.0.0.1', 0), Stub))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        for name in ['reader', 'other']:
            s.put(
                'models',
                {
                    **s.get('models', 'default'),
                    'id': name,
                    'model': name,
                    'name': name,
                    'base_url': 'http://127.0.0.1:%s/v1' % server.server_port,
                },
            )
        prompt = {'system': '只按要求读取票据。', 'user': '保留全部 0。\n以 JSON 输出。<test>'}
        batch = experiments.create_batch(
            {**self.body, 'model_ids': ['reader', 'other'], 'ocr_prompt': prompt}
        )
        ident = batch['experiments'][0]['id']
        # Run exactly one queued batch, without starting a persistent worker.
        with patch.object(engine, 'runnable_queue', side_effect=[engine.runnable_queue(), StopIteration]):
            with self.assertRaises(StopIteration):
                engine.work_loop()
        exp = s.get('experiments', ident)
        self.assertEqual(exp['status'], 'completed', exp.get('error'))
        self.assertEqual(exp['stats']['official_scored'], 0)
        self.assertEqual(exp['config']['max_steps'], 1)
        self.assertEqual(len(requests), 20)
        for task, req in zip(exp['manifest']['datasets'][0]['tasks'], requests[::2]):
            self.assertNotIn('tools', req)
            system, user = req['messages']
            question, *images = user['content']
            self.assertEqual(system, {'role': 'system', 'content': prompt['system']})
            self.assertEqual(question, {'type': 'text', 'text': prompt['user']})
            self.assertNotIn('tool_choice', req)
            self.assertNotIn(task['expected']['发票号码'], system['content'] + question['text'])
            self.assertEqual(len(images), len(task['image_ids']))
            for image, key in zip(images, task['image_ids']):
                self.assertEqual(image['type'], 'image_url')
                prefix, data = image['image_url']['url'].split(',', 1)
                self.assertEqual(prefix, 'data:image/png;base64')
                self.assertEqual(base64.b64decode(data), invoice.image(key))
        group = analysis_report.build_report([exp])['groups'][0]
        self.assertTrue(group['complete'])
        html = offline_report.render([exp], offline_report.build([exp]))
        self.assertIn('保留全部 0。', html)
        self.assertIn('&lt;test&gt;', html)
        self.assertIn('字段准确率', html)
        self.assertIn('Direct LLM', html)
        self.assertNotIn('base64,', html)
        self.assertEqual({m['model_id']: m['pass1'] for m in group['models']}, {'reader': 1, 'other': 0})
        self.assertFalse(any('合成发票' in w for w in group['warnings']))
        for m in group['models']:
            self.assertEqual(len(m['invoice_fields']), 4)
            self.assertTrue(
                all(
                    f == dict(scored=10, passed=10 if m['model_id'] == 'reader' else 0)
                    for f in m['invoice_fields'].values()
                )
            )
