"""Synthetic two-page PDF and local image QA. No image egress."""

import base64
import io
import json
import unittest
from unittest.mock import patch

from PIL import Image

from dataforge import storage
from dataforge.datasets import catalog, invoice, visual_qa
from dataforge.evaluation import experiments, grading
from tests import test_invoice_import


class Visual(unittest.TestCase):
    def setUp(self):
        test_invoice_import.InvoiceImportTests.setUp(self)
        upload = self.body['files'][0]
        self.request = dict(file=upload)
        self.preview = visual_qa.preview(self.request)
        self.spec = dict(
            file=upload,
            title='Sample',
            question='What is the amount?',
            kind='money',
            answer='￥1,234.00',
            proof=self.preview['proof'],
            allow_images=True,
            reviewed=True,
            pages=[
                dict(page=1, crop=[5, 5, 120, 80], evidence=None),
                dict(page=2, crop=[10, 10, 110, 60], evidence=[12, 11, 35, 31]),
            ],
        )

    def batch(self, ds, **edits):
        body = dict(
            model_ids=['default'],
            dataset_ids=[ds['id']],
            architectures=['vision'],
            image_egress=ds['image_manifest_sha256'],
            max_batch_calls=1,
            snapshots=dict(
                models={'default': storage.digest(storage.get('models', 'default'))},
                datasets={ds['id']: storage.digest(ds)},
            ),
        )
        return experiments.create_batch(dict(body, **edits))

    def test_preview_crop_order_and_private_labels(self):
        self.assertEqual(len(self.preview['pages']), 2)
        ds = visual_qa.create(self.spec)
        self.assertEqual(visual_qa.create(self.spec), ds)
        self.assertEqual(len(invoice.fingerprints(ds)), 2)
        task = ds['tasks'][0]
        prompt = invoice.default_prompt(ds)
        content = invoice.messages(task, dict(system_prompt=prompt['system'], user_prompt=prompt['user']))[1][
            'content'
        ]
        self.assertEqual(len(content), 3)
        self.assertIn(self.spec['question'], content[0]['text'])
        for item, expected in zip(content[1:], [(115, 75), (100, 50)]):
            with Image.open(io.BytesIO(base64.b64decode(item['image_url']['url'].split(',')[1]))) as pic:
                self.assertEqual(pic.size, expected)
        for secret in ('1234.00', 'evidence', self.request['file']['name']):
            self.assertNotIn(secret, json.dumps(content, ensure_ascii=False))
        self.assertNotIn('1234.00', json.dumps(catalog.public_dataset(ds)))
        self.assertEqual(ds['visual']['pages'][1]['evidence'], [12, 11, 35, 31])
        corrected = visual_qa.create(dict(self.spec, answer='99'))
        self.assertNotEqual(ds['id'], corrected['id'])
        self.assertEqual(storage.get('datasets', ds['id']), ds)

    def test_kind_encoding_and_strict_json(self):
        for kind, answer, response in [
            ('money', '1234', '￥１，２３４．００'),
            ('date', '2024-02-29', '２０２４年２月２９日'),
            ('text', '0003', '０００３'),
        ]:
            ds = visual_qa.create(dict(self.spec, kind=kind, answer=answer))

            def check(value):
                return grading.grade_result(ds, ds['tasks'][0], value, 'completed')['passed']

            self.assertTrue(check(json.dumps({'答案': response})))
            for wrong in [
                'no JSON',
                '{"答案":3}',
                json.dumps(dict(答案=response, extra=1)),
                '{"答案":"0003","答案":"0003"}',
            ]:
                self.assertFalse(check(wrong))

    def test_egress_budget_and_protocol(self):
        with patch('dataforge.models.client.api_call', side_effect=AssertionError):
            local = visual_qa.create(dict(self.spec, allow_images=False))
            with self.assertRaises(ValueError):
                self.batch(local)
            ds = visual_qa.create(self.spec)
            for edit in [
                dict(image_egress=None),
                dict(snapshots={}),
                dict(repeats=2),
                dict(ocr_prompt=dict(system='new', user='changed')),
            ]:
                with self.assertRaises(ValueError):
                    self.batch(ds, **edit)
            batch = self.batch(ds)
            exp = storage.get('experiments', batch['experiments'][0]['id'])
            self.assertEqual(exp['manifest']['protocol'], visual_qa.PROTOCOL)
            self.assertEqual(exp['manifest']['visual'], ds['visual'])

    def test_missing_reordered_changed_or_unreviewed(self):
        a, b = self.spec['pages']
        for edit in [
            dict(pages=[a]),
            dict(pages=[b, a]),
            dict(pages=[a, a]),
            dict(pages=[a, dict(b, evidence=None)]),
            dict(pages=[a, dict(b, crop=[0, 0, 10, 10])]),
            dict(pages=[a, dict(b, crop=[0, 0, 9999, 90])]),
            dict(proof='x'),
            dict(file=self.body['files'][1]),
            dict(reviewed=False),
            dict(allow_images='true'),
        ]:
            with self.assertRaises(ValueError):
                visual_qa.create(dict(self.spec, **edit))
        for item in self.body['files'][1:]:
            meta = visual_qa.preview(dict(file=item))
            ds = visual_qa.create(dict(self.spec, file=item, proof=meta['proof'], pages=[dict(b, page=1)]))
            self.assertEqual(len(invoice.fingerprints(ds)), 1)
        with self.assertRaises(ValueError):
            visual_qa.preview(dict(file=dict(self.spec['file'], content='!')))
