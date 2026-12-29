"""Disposable OCR imports, immutable snapshots and same-model prompt comparisons."""

import base64
import copy
import io
import json
import os
import tempfile
import unittest
import zipfile
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
from PIL import Image

from dataforge import storage as s
from dataforge.datasets import catalog, custom_invoices, invoice, invoice_labels
from dataforge.evaluation import experiments, grading
from dataforge.reports import history_report
from provision import invoice_import
from tests import test_auth
from tests.fixtures import make_invoices


def upload(name, raw):
    return {'name': name, 'content': base64.b64encode(raw).decode()}


def sample():
    pic = Image.new('RGB', (160, 90), 'white')
    entries = []
    for fmt in ('PDF', 'PNG', 'JPEG'):
        buf = io.BytesIO()
        options = dict(save_all=True, append_images=[pic]) if fmt == 'PDF' else {}
        pic.save(buf, fmt, **options)
        entries.append(upload('本地-' + fmt + '.' + fmt.lower(), buf.getvalue()))
    fields = [
        dict(name=name, kind=kind) for name, kind in [('票号', 'text'), ('总额', 'money'), ('日期', 'date')]
    ]
    return dict(
        name='差旅样本',
        fields=fields,
        files=entries,
        answers={
            e['name']: {'票号': '000048', '总额': '￥1,123.5元', '日期': '2024年2月29日'} for e in entries
        },
    )


class InvoiceImportTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(s, 'DATA', Path(self.enterContext(tempfile.TemporaryDirectory()))))
        self.enterContext(patch.dict(os.environ, {'DATAFORGE_API_KEY': 'test-only'}))
        s.seed()
        self.body = sample()

    def test_immutable_private_data_and_dynamic_grading(self):
        ds = custom_invoices.create(self.body)
        self.body['files'].reverse()
        self.assertEqual(custom_invoices.create(self.body), ds)
        self.assertEqual(len(invoice.fingerprints(ds)), 4)
        self.assertNotIn('000048', json.dumps(catalog.public_dataset(ds)))
        pdf = next(t for t in ds['tasks'] if t['filename'].endswith('.pdf'))
        self.assertEqual(len(pdf['image_ids']), 2)
        self.assertEqual(pdf['expected'], {'票号': '000048', '总额': '1123.50', '日期': '2024-02-29'})
        prompt = invoice.default_prompt(ds)
        messages = invoice.messages(pdf, {'system_prompt': prompt['system'], 'user_prompt': prompt['user']})
        self.assertEqual(len(messages[1]['content']), 3)
        for secret in [pdf['filename'], '000048', '1123.50', '发票号码']:
            self.assertNotIn(secret, json.dumps(messages, ensure_ascii=False))
        actual = {'票号': '000048', '总额': '1123.5', '日期': '2024/2/29'}
        self.assertTrue(grading.grade_result(ds, pdf, json.dumps(actual), 'completed')['passed'])
        actual['票号'] = 48
        self.assertFalse(grading.grade_result(ds, pdf, json.dumps(actual), 'completed')['passed'])
        self.body['answers'][pdf['filename']]['票号'] = '480'
        new = custom_invoices.create(self.body)
        self.assertNotEqual(ds['id'], new['id'])
        self.assertEqual(s.get('datasets', ds['id']), ds)
        with self.assertRaises(ValueError):
            catalog.save_answers({'id': ds['id'], 'answers': {}})
        modified = copy.deepcopy(ds)
        modified['tasks'][0]['expected']['票号'] = 'x'
        with self.assertRaises(ValueError):
            invoice.fingerprints(modified)
        key = pdf['image_ids'][0]
        for bad in [key + '/..', key[:-1] + '0', 'user-xyz-1-1', '../labels']:
            with self.assertRaises(ValueError):
                invoice.image(bad)
        root = s.DATA / 'invoice-sets' / ds['image_manifest_sha256']
        (root / ('-'.join(key.split('-')[-2:]) + '.png')).write_bytes(b'bad')
        with self.assertRaisesRegex(ValueError, '图片校验'):
            invoice.image(key)
        (root / 'labels.json').write_bytes(b'{}')
        with self.assertRaisesRegex(ValueError, '清单校验'):
            invoice.fingerprints(ds)

    def test_revise_multiple_pages_atomic_and_idempotent(self):
        bank = custom_invoices.create(self.body)
        pdf = next(t for t in bank['tasks'] if len(t['image_ids']) == 2)
        single = next(t for t in bank['tasks'] if len(t['image_ids']) == 1)
        values = {'票号': '000012', '总额': '￥1,235.4元', '日期': '2025年2月28日'}
        edits = {pdf['id']: values, single['id']: dict(values, 票号='000013')}
        body = dict(dataset_id=bank['id'], revision=bank['revision'], reviewed=True, answers=edits)
        old_hashes = invoice.fingerprints(bank)
        for change in (
            dict(revision='stale'),
            dict(reviewed=False),
            dict(dataset_id=invoice.DATASET),
            dict(answers={}),
            dict(answers={'../bad': values}),
            dict(answers={pdf['id']: pdf['expected']}),
            dict(answers={**edits, pdf['id']: dict(values, 日期='2025-02-29')}),
            dict(answers={**edits, pdf['id']: dict(values, 总额='3.123')}),
            dict(answers={pdf['id']: {'票号': '0002'}}),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                custom_invoices.revise({**body, **change})
        self.assertEqual(len(list(custom_invoices._store().iterdir())), 1)
        saved = custom_invoices.revise(body)
        self.assertEqual(custom_invoices.revise(body), saved)
        self.assertNotEqual(saved['id'], bank['id'])
        self.assertEqual(s.get('datasets', bank['id']), bank)
        self.assertEqual(list(invoice.fingerprints(saved).values()), list(old_hashes.values()))
        revised = {t['id']: t['expected'] for t in saved['tasks']}
        self.assertEqual(revised[pdf['id']], {'票号': '000012', '总额': '1235.40', '日期': '2025-02-28'})
        self.assertEqual(revised[single['id']]['票号'], '000013')
        for t in bank['tasks']:
            if t['id'] not in edits:
                self.assertEqual(revised[t['id']], t['expected'])
        for item in self.body['files']:
            if item['name'] == pdf['filename']:
                self.body['answers'][item['name']] = values
            if item['name'] == single['filename']:
                self.body['answers'][item['name']] = edits[single['id']]
        self.assertEqual(custom_invoices.create(self.body), saved)
        # Even an unedited page must verify before publishing a correction.
        path = custom_invoices._store() / bank['image_manifest_sha256'] / '1-1.png'
        path.write_bytes(b'broken')
        with self.assertRaisesRegex(ValueError, '图片校验失败'):
            custom_invoices.revise(body)
        self.assertEqual(len(list(custom_invoices._store().iterdir())), 2)
        self.assertEqual(list(invoice.fingerprints(saved).values()), list(old_hashes.values()))

    def test_validation_does_not_publish_partial_sets(self):
        invalid = copy.deepcopy(self.body['files'])
        invalid[-1]['content'] = 'bm90LWEtcGljdHVyZQ=='
        bad = [
            dict(files=invalid),
            dict(files=[]),
            dict(name=' '),
            dict(answers={}),
            dict(files=self.body['files'] * 2),
            dict(files=[upload('../a.pdf', b'a')]),
            dict(fields=self.body['fields'] * 2),
            dict(fields=[{'name': 'x', 'kind': 'invalid'}]),
            dict(fields=[{'name': '__proto__', 'kind': 'text'}]),
        ]
        for key, val in [('日期', '2025-02-29'), ('总额', '1,20'), ('票号', '')]:
            answers = copy.deepcopy(self.body['answers'])
            next(iter(answers.values()))[key] = val
            bad.append(dict(answers=answers))
        for args in bad:
            with self.subTest(keys=list(args)), self.assertRaises(ValueError):
                custom_invoices.create({**self.body, **args})
        self.assertFalse(any(ds['source'] == 'invoice' for ds in s.all_of('datasets')))
        self.assertEqual(list((s.DATA / 'invoice-sets').glob('*')), [])

    def test_failed_commit_rolls_back_only_newly_published_pages(self):
        saved = custom_invoices.create(self.body)
        before = list((s.DATA / 'invoice-sets').iterdir())
        connect = s.connect

        @contextmanager
        def broken_commit():
            with connect() as db:
                yield db
                raise OSError('cannot commit')

        with patch.object(s, 'connect', broken_commit):
            for title in ['新的版本', self.body['name']]:
                with self.assertRaisesRegex(OSError, 'cannot commit'):
                    custom_invoices.create({**self.body, 'name': title})
        self.assertEqual(list((s.DATA / 'invoice-sets').iterdir()), before)
        self.assertEqual([d for d in s.all_of('datasets') if d['source'] == 'invoice'], [saved])
        self.assertEqual(len(invoice.fingerprints(saved)), 4)

    def test_wrong_fixed_archive_never_publishes_or_replaces_content(self):
        root = invoice.root()
        self.enterContext(patch.object(invoice_import, 'ROOT', root))
        self.enterContext(redirect_stdout(io.StringIO()))
        archive = s.DATA / 'bundle.zip'
        with zipfile.ZipFile(archive, 'w') as z:
            z.writestr('a.jpg', b'not a fixed package')
        with self.assertRaisesRegex(ValueError, '缺少固定票据文件'):
            invoice_import.prepare(archive)
        self.assertFalse(root.exists())
        pic = Image.new('RGB', (230, 42), 'white')
        with zipfile.ZipFile(archive, 'w') as z:
            text = []
            for i in range(1, 11):
                text.append(
                    f'#发票{i}：发票类型：样例\n发票号码：0{i}\n发票金额：32.00\n发票日期：2026-01-02\n'
                )
                ext = 'jpg' if i in (7, 8) else 'pdf'
                buf = io.BytesIO()
                options = dict(save_all=True, append_images=[pic] * 3) if i == 10 else {}
                pic.save(buf, 'JPEG' if ext == 'jpg' else 'PDF', **options)
                z.writestr(f'发票{i}.{ext}', buf.getvalue())
            z.writestr('正确答案.txt', ''.join(text).encode('utf-8'))
        with self.assertRaisesRegex(ValueError, '固定票据包不一致'):
            invoice_import.prepare(archive)
        self.assertFalse(root.exists())
        make_invoices(self)
        previous = {p.name: p.read_bytes() for p in root.iterdir()}
        with self.assertRaisesRegex(ValueError, '固定票据包不一致'):
            invoice_import.prepare(archive)
        self.assertEqual(previous, {p.name: p.read_bytes() for p in root.iterdir()})

    def test_answer_formats(self):
        raw = json.dumps(self.body['answers']).encode()
        self.assertEqual(invoice_labels.read(upload('a.json', raw))['answers'], self.body['answers'])
        for raw in [
            b'{"f.jpg":{"k":1,"k":2}}',
            b'[]',
            b'{"f.png":null}',
            b'{"a.jpg":{"bad":{}}}',
            b'{"a.png":{"k":NaN}}',
            b'{"a.png":{"k":Infinity}}',
        ]:
            with self.assertRaises(ValueError):
                invoice_labels.read(upload('a.json', raw))
        template = invoice_labels.template({**self.body, 'filenames': ['=a.pdf', 'b.png']})
        book = load_workbook(io.BytesIO(base64.b64decode(template['content'])))
        self.assertEqual(book.active['A2'].data_type, 's')
        self.assertEqual(book.active['B2'].number_format, '@')
        self.assertEqual(
            invoice_labels.read(dict(name='a.xlsx', **template))['columns'], ['票号', '总额', '日期']
        )
        book = Workbook()
        sheet = book.active
        sheet.append(['文件名', '票号', '总额', '日期'])
        sheet.append(['a.jpg', 42, 3.5, invoice_labels.date(2024, 2, 29)])
        sheet['B2'].number_format = '000000'
        buf = io.BytesIO()
        book.save(buf)
        self.assertEqual(
            invoice_labels.read(upload('a.xlsx', buf.getvalue()))['answers']['a.jpg'],
            {'票号': '000042', '总额': '3.5', '日期': '2024-02-29'},
        )
        sheet['B2'] = '=SUM(2,3)'
        buf = io.BytesIO()
        book.save(buf)
        with self.assertRaisesRegex(ValueError, '公式'):
            invoice_labels.read(upload('b.xlsx', buf.getvalue()))

    def test_bad_fixed_package_does_not_prevent_use(self):
        invoice.root().mkdir()
        (invoice.root() / 'labels.json').write_text('{}')
        s.seed()
        self.assertIn('校验失败', s.fixed_invoice_warning())
        self.assertTrue(custom_invoices.create(self.body))

    def test_lost_or_damaged_fixed_pages_hide_only_that_package(self):
        from dataforge.web.server import state

        make_invoices(self)
        custom = custom_invoices.create(self.body)
        s.seed()

        def active():
            view = state()
            self.assertIn(custom['id'], {d['id'] for d in view['datasets']})
            return invoice.DATASET in {d['id'] for d in view['datasets']}

        self.assertTrue(active())
        page = invoice.root() / 'bill-10-p4.png'
        original = page.read_bytes()
        page.write_bytes(b'damaged')
        s.seed()
        self.assertFalse(active())
        page.unlink()
        self.assertFalse(active())
        page.write_bytes(original)
        self.assertTrue(active())
        (invoice.root() / 'labels.json').unlink()
        self.assertFalse(active())
        invoice.root().rename(s.DATA / 'moved')
        s.seed()
        self.assertFalse(active())
        self.assertIn('缺失', s.fixed_invoice_warning())
        self.assertEqual(len(s.get('datasets', invoice.DATASET)['tasks']), 10)

    def test_only_prompt_changes_on_same_connection_are_eligible(self):
        ds = custom_invoices.create(self.body)
        config = dict(model_ids=['default'], dataset_ids=[ds['id']], architectures=['vision'], repeats=2)

        def run(name, suffix, **overrides):
            prompt = invoice.default_prompt(ds)
            prompt['user'] += suffix
            spec = experiments.create_batch(dict(name=name, ocr_prompt=prompt, **config, **overrides))
            exp = s.get('experiments', spec['experiments'][0]['id'])
            self.assertEqual(exp['manifest']['protocol'], 'invoice-custom-v1')
            self.assertEqual(exp['manifest']['image_manifest_sha256'], ds['image_manifest_sha256'])
            exp['status'] = 'completed'
            for task in ds['tasks']:
                for i in range(2):
                    answer = dict(task['expected'])
                    if i == 1 and suffix == 'A':
                        answer['票号'] = '48'
                    if i == 0 and suffix == 'B':
                        answer['总额'] = '1'
                    result = grading.grade_result(ds, task, json.dumps(answer), 'completed')
                    exp['results'].append(
                        dict(
                            model_id='default',
                            dataset_id=ds['id'],
                            task_id=task['id'],
                            repeat=i,
                            question=task['question'],
                            status='completed',
                            **result,
                        )
                    )
            return s.put('experiments', exp)

        old = run('历史', 'A')
        current = run('本次', 'B')
        run('相同', 'B')
        run('并发不同', 'C', concurrency=3)
        wrong = run('其他模型', 'D')
        wrong['models'][0]['base_url'] += '/other'
        s.put('experiments', wrong)
        altered = run('旧快照变动', 'E')
        altered['manifest']['user_prompt'] += 'modified'
        s.put('experiments', altered)
        self.assertFalse(history_report.build([current], {})['candidates'])
        body = dict(prompt_model_id='default')
        options = history_report.build([current], body)
        self.assertEqual([r['experiment_id'] for r in options['candidates']], [old['id']])
        body['selections'] = [dict(model_id='default', experiment_id=old['id'])]
        result = history_report.build([current], body)
        self.assertEqual(result['common_count'], 3)
        self.assertFalse(result['group']['pairs'])
        first, second = result['group']['models']
        self.assertTrue(first['ocr_prompt']['user'].endswith('A'))
        self.assertTrue(second['ocr_prompt']['user'].endswith('B'))
        self.assertEqual(first['questions'][0]['wrong_fields'], {'票号': [1]})
        self.assertEqual(second['questions'][0]['wrong_fields'], {'总额': [0]})
        self.assertNotIn('000048', json.dumps(result))
        for options in [
            dict(prompt_model_id='bad'),
            dict(selections=[dict(model_id='default', experiment_id=wrong['id'])]),
        ]:
            with self.assertRaises(ValueError):
                history_report.build([current], {**body, **options})
        original = ds
        changed = ds['tasks'][0]
        ds = custom_invoices.revise(
            dict(
                dataset_id=ds['id'],
                revision=ds['revision'],
                reviewed=True,
                answers={changed['id']: dict(changed['expected'], 票号='000005')},
            )
        )
        config['dataset_ids'] = [ds['id']]
        updated = run('新版', 'B')
        revised = history_report.build([updated], {**body, 'dataset_id': ds['id']})
        self.assertEqual(revised['common_count'], 2)
        self.assertEqual(revised['group']['models'][0]['invoice_dataset_id'], original['id'])
        self.assertTrue(any('跨版本' in note for note in revised['warnings']))
        for model in revised['group']['models']:
            self.assertTrue(
                all(q['task_id'] != changed['id'] and q['dataset_id'] == ds['id'] for q in model['questions'])
            )
        self.assertEqual(s.get('experiments', old['id']), old)
        other_task = ds['tasks'][1]
        updated['manifest']['database_fingerprints'][ds['id'] + '/' + other_task['image_ids'][0]] = '0' * 64
        updated['protocol_hash'] = s.digest(updated['manifest'])
        self.assertEqual(history_report.build([updated], body)['common_count'], 1)
        old['results'][0]['grading']['fields']['票号']['expected'] = 'different'
        old['results'][-1]['status'] = 'failed'
        s.put('experiments', old)
        self.assertEqual(history_report.build([current], body)['common_count'], 1)


class InvoiceEndpoints(unittest.TestCase):
    setUp = test_auth.LoginTests.setUp
    request = test_auth.LoginTests.request
    create = test_auth.LoginTests.create

    def test_private_import_and_image(self):
        body = sample()
        sheet = upload('answers.json', json.dumps(body['answers']).encode())
        for path in ['labels', 'template', 'import', 'revise']:
            self.request('/api/invoices/' + path, {}, status=401)
        cookie = self.create()
        labels = json.loads(self.request('/api/invoices/labels', sheet, cookie)[0])
        self.assertEqual(labels['columns'], ['票号', '总额', '日期'])
        self.request('/api/invoices/template', dict(fields=body['fields'], filenames=[]), cookie)
        ds = json.loads(self.request('/api/invoices/import', body, cookie, status=201)[0])
        self.assertEqual(ds['task_count'], 3)
        self.assertNotIn('000048', json.dumps(ds))
        url = '/api/invoices/' + ds['questions'][0]['image_ids'][0]
        self.request(url, status=401)
        self.assertTrue(self.request(url, cookie=cookie)[0].startswith(b'\x89PNG'))
        self.request('/api/invoices/import', {**body, 'files': []}, cookie, status=400)
        payload = dict(
            dataset_id=ds['id'],
            revision=ds['revision'],
            reviewed=True,
            answers={'doc-01': {'票号': '0000008', '总额': '3.10', '日期': '2020-04-01'}},
        )
        self.request('/api/invoices/revise', dict(payload, reviewed=False), cookie, status=400)
        reply = json.loads(self.request('/api/invoices/revise', payload, cookie, status=201)[0])
        self.assertNotEqual(reply['id'], ds['id'])
        self.assertNotIn('0000008', json.dumps(reply))
