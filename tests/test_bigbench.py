"""Only synthetic lookalike JSON. Never fetch or execute benchmark content."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dataforge import storage
from dataforge.datasets import bigbench, catalog
from dataforge.evaluation import engine, experiments
from dataforge.models import client
from dataforge.reports import analysis_report, offline_report, summary_report

REVISION = 'b' * 40


class PublicTasks(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(storage, 'DATA', root))
        storage.seed()
        self.file = root / 'task.json'
        self.example = dict(input='print("dummy fixture")', target_scores={'yellow': 0, 'blue': 1})

    def prepare(self, name='code_line_description', **kw):
        raw = json.dumps(
            dict(dict(name=name, preferred_score='multiple_choice_grade', examples=[self.example]), **kw)
        ).encode()
        self.file.write_bytes(raw)
        return bigbench.read(self.file, REVISION, hashlib.sha256(raw).hexdigest())

    def test_projection_immutable_replay_and_labels(self):
        for name in ('code_line_description', 'general_knowledge', 'mathematical_induction'):
            bank = self.prepare(name)
            self.assertFalse(storage.get('datasets', bank['id'], missing_ok=True))
            view = bigbench.register(bank)
            self.assertEqual(view, bigbench.register(bank))
            self.assertEqual(view['benchmark']['commit'], REVISION)
            self.assertIn('自测', view['name'])
            self.assertNotIn('expected', str(view))
            self.assertEqual(view['task_count'], 1)
            with self.assertRaises(ValueError):
                catalog.save_answers(dict(id=view['id'], answers={'case-01': 'B'}))
            changed = self.prepare(name, examples=[dict(self.example, input='second example')])
            self.assertNotEqual(changed['id'], view['id'])

    def test_identical_rendered_prompts_cannot_have_two_answer_keys(self):
        other = dict(input='  ' + self.example['input'], target_scores={'blue': 0, 'yellow': 1})
        with self.assertRaisesRegex(ValueError, '第 2 题') as caught:
            self.prepare(examples=[self.example, other])
        self.assertNotIn('dummy fixture', str(caught.exception))
        self.assertFalse([x for x in storage.all_of('datasets') if x.get('benchmark')])

    def test_scores_must_be_exactly_binary_before_float_rounding(self):
        self.prepare()
        valid = self.file.read_bytes()
        for old, new in [
            (b'"yellow": 0', b'"yellow": 1e-400'),
            (b'"blue": 1', b'"blue": 0.99999999999999999'),
        ]:
            raw = valid.replace(old, new)
            self.assertNotEqual(raw, valid)
            self.file.write_bytes(raw)
            with self.subTest(new=new), self.assertRaises(ValueError):
                bigbench.read(self.file, REVISION, hashlib.sha256(raw).hexdigest())
        valid = valid.replace(b'"blue": 1', b'"blue": 1.0').replace(b'"yellow": 0', b'"yellow": 0e-5')
        self.file.write_bytes(valid)
        bank = bigbench.read(self.file, REVISION, hashlib.sha256(valid).hexdigest())
        self.assertEqual(bank['tasks'][0]['expected'], 'A')

    def test_unknown_program_ambiguity_and_pin_mismatch(self):
        self.prepare()
        for revision, digest in [
            (REVISION, '0' * 64),
            ('main', hashlib.sha256(self.file.read_bytes()).hexdigest()),
        ]:
            with self.assertRaises(ValueError):
                bigbench.read(self.file, revision, digest)
        for bad in [
            dict(name='python'),
            dict(preferred_score='exact_str_match'),
            dict(examples=[]),
            dict(examples=[dict(self.example, target_scores={'a': 1, 'b': 1})]),
            dict(examples=[dict(self.example, target_scores={'a': True, 'b': False})]),
            dict(examples=[dict(self.example, code='print(0)')]),
        ]:
            with self.assertRaises(ValueError):
                self.prepare(**bad)
        self.assertFalse([x for x in storage.all_of('datasets') if x.get('benchmark')])

    def test_cli_preview_registration_and_no_question_output(self):
        bank = self.prepare()
        env = {**os.environ, 'DATAFORGE_DATA_DIR': str(storage.DATA)}
        cmd = [
            sys.executable,
            '-B',
            '-m',
            'dataforge.datasets.bigbench',
            str(self.file),
            '--revision',
            REVISION,
            '--sha256',
            bank['benchmark']['sha256'],
        ]
        for flags in ([], ['--register-reviewed'], ['--register-reviewed']):
            result = subprocess.run(cmd + flags, capture_output=True, text=True, env=env, check=True)
            self.assertEqual(json.loads(result.stdout)['registered'], bool(flags))
            self.assertNotIn('dummy fixture', result.stdout)
            self.assertEqual(bool(storage.get('datasets', bank['id'], missing_ok=True)), bool(flags))

    def test_report_uses_frozen_self_test_source_and_redacts_summary(self):
        bank = self.prepare()
        ds = bigbench.register(bank)
        storage.patch(
            'models', 'default', dict(secret=storage.protect('synthetic'), base_url='http://127.0.0.1:1/v1')
        )
        batch = experiments.create_batch(
            dict(
                name='Example',
                dataset_ids=[ds['id']],
                model_ids=['default'],
                architectures=['text'],
                repeats=1,
            )
        )
        exp = storage.get('experiments', batch['experiments'][0]['id'])
        with patch.object(
            client,
            'api_call',
            return_value=(dict(role='assistant', content='A'), dict(prompt_tokens=2, completion_tokens=1)),
        ):
            engine.run_block(exp, exp['manifest']['datasets'], set(), exp['results'])
        exp['status'] = 'completed'
        storage.patch('datasets', ds['id'], dict(benchmark={}))
        report = offline_report.build([exp])
        proof = report['groups'][0]['scope'][0]['benchmark']
        for key in (
            'sha256',
            'commit',
            'task',
            'upstream',
            'repository_license',
            'attribution',
            'protocol',
            'execution',
            'official',
        ):
            self.assertEqual(proof[key], bank['benchmark'][key])
        html = offline_report.render([exp], report)
        self.assertIn(proof['sha256'], html)
        self.assertIn(proof['protocol'], html)
        summary = summary_report.build(report)
        self.assertEqual(summary['groups'][0]['scope'], '公共基准自测')
        self.assertNotIn(proof['sha256'], str(summary))
        exp['manifest']['datasets'][0]['benchmark']['extra'] = 'untrusted-secret'
        self.assertNotIn('untrusted-secret', str(analysis_report.build_report([exp])))

    def test_mock_text_only_no_official_score(self):
        ds = bigbench.register(self.prepare())
        storage.patch(
            'models', 'default', dict(secret=storage.protect('synthetic'), base_url='http://127.0.0.1:1/v1')
        )
        body = dict(
            name='Test', dataset_ids=[ds['id']], model_ids=['default'], architectures=['text'], repeats=1
        )
        with self.assertRaises(ValueError):
            experiments.create_batch(dict(body, python_tool=True))
        exp = storage.get('experiments', experiments.create_batch(body)['experiments'][0]['id'])
        manifest = exp['manifest']
        self.assertFalse(manifest['official_validator']['enabled'])
        self.assertEqual(manifest['benchmark_scope'][0]['benchmark'], ds['benchmark'])
        for choice, expected in [('A', True), ('B', False)]:
            if not expected:
                exp = storage.get('experiments', experiments.create_batch(body)['experiments'][0]['id'])
                manifest = exp['manifest']
            results = []
            answer = dict(role='assistant', content=choice)
            with patch.object(
                client, 'api_call', return_value=(answer, dict(prompt_tokens=5, completion_tokens=1))
            ) as call:
                engine.run_block(exp, manifest['datasets'], set(), results)
                self.assertEqual(call.call_count, 1)
                self.assertNotIn('target_scores', str(call.call_args))
            self.assertEqual(results[0]['passed'], expected)
