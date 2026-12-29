"""Offline export checks using an isolated synthetic history and the pinned task IDs."""

import copy
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from dataforge.paths import ROOT
from dataforge.reports import offline_report as report


def digest(manifest):
    return hashlib.sha256(json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def fixture():
    lock = json.loads((ROOT / 'official' / 'lock.json').read_bytes())
    commit = lock['commit']
    validators = {e['path']: e['sha256'] for e in lock['files']}
    datasets = {}
    results = []
    for item in lock['catalog']:
        directory, task, _ = item['path'].split('/')
        name = directory.removeprefix('query_')
        ident = f'dab-{name}-{commit[:12]}'
        ds = datasets.setdefault(
            name,
            dict(
                id=ident,
                name=name,
                source='dab-official',
                revision=commit,
                official={'dataset': name},
                tasks=[],
            ),
        )
        task_ref = {'commit': commit, 'dataset': name, 'task': task}
        ds['tasks'].append(dict(id=task, question='Synthetic ' + task, official_ref=task_ref))
        # Unequal dataset sizes distinguish the two averaging conventions.
        passed = len(datasets) == 1
        results.append(
            dict(
                model_id='base',
                model_name='Example',
                dataset_id=ident,
                task_id=task,
                repeat=0,
                status='completed',
                passed=passed,
                official_passed=passed,
                strict_passed=None,
                answer='example',
                seconds=1.5,
                tokens=12,
                usage_known=True,
                trace=[],
                grading=dict(
                    is_valid=passed,
                    status='scored',
                    validator_sha256=validators[f'{directory}/{task}/validate.py'],
                ),
            )
        )
    config = dict(
        architecture='react',
        repeats=1,
        temperature=0,
        max_steps=20,
        max_tokens=4096,
        trial_timeout=600,
        python_tool=True,
    )
    manifest = dict(protocol='unit-test', datasets=list(datasets.values()), **config)
    return dict(
        id='experiment',
        batch_id='test-batch',
        batch_name='Example <script>demo</script>',
        created_at='2026-12-12T10:00:00+00:00',
        grading_kind='official-dab',
        benchmark_commit=commit,
        config=config,
        manifest=manifest,
        protocol_hash=digest(manifest),
        models=[
            dict(
                id='base',
                name='Example',
                version='1',
                model='test',
                base_url='https://private.invalid',
                secret='private-model-value',
                api_key='unpublished-token',
            )
        ],
        results=results,
        total=len(results),
        status='completed',
        provision_all=True,
    )


class FullExportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.output = self.home / 'test'
        self.exp = fixture()

    def store(self, exps):
        db = sqlite3.connect(self.home / 'state.sqlite')
        try:
            db.executescript(
                'CREATE TABLE objects(kind,id,payload); CREATE TABLE trials(experiment,payload);'
            )
            for exp in exps:
                header = {k: v for k, v in exp.items() if k != 'results'}
                db.execute(
                    'INSERT INTO objects VALUES (?,?,?)', ('experiments', exp['id'], json.dumps(header))
                )
                db.executemany(
                    'INSERT INTO trials VALUES (?,?)', [(exp['id'], json.dumps(t)) for t in exp['results']]
                )
            db.commit()
        finally:
            db.close()

    def export(self):
        return report.export('test-batch', self.output, self.home)

    def test_share_uses_separate_files_and_keeps_original(self):
        self.exp['results'][0]['answer'] = 'private-sample'
        self.store([self.exp])
        original = self.export()
        self.assertIn('official_trials', original)
        before = self.output.with_suffix('.json').read_bytes()
        result = report.export('test-batch', self.output, self.home, share=True)
        self.assertNotIn('official_trials', result)
        for suffix in ('.summary.json', '.summary.html'):
            raw = self.output.with_suffix(suffix).read_text(encoding='utf-8')
            self.assertIn('仓库全题集', raw)
            self.assertNotIn('private-sample', raw)
            self.assertNotIn('Example', raw)
        self.assertEqual(self.output.with_suffix('.json').read_bytes(), before)

    def test_full_react_coverage_weighting_bounded_preview_and_privacy(self):
        row = self.exp['results'][0]
        row['answer'] = '<script>' + 'a' * 50000 + 'tail'
        row['trace'] = [
            {
                'event': 'tool',
                'name': 'execute_python',
                'arguments': {'code': 'print(1)'},
                'result': {'output': 'private-python-result' * 20000},
            },
            {
                'event': 'tool',
                'name': 'query_db',
                'arguments': {'query': 'SELECT 1'},
                'result': {'rows': [['private-row-value']]},
            },
            {'event': 'model', 'content': 'private-model-thought'},
        ]
        self.exp['results'][-1].update(
            status='failed',
            usage_known=False,
            tokens=0,
            error='https://private.invalid password=private-text',
        )
        self.store([self.exp])
        self.export()
        html = self.output.with_suffix('.html').read_text(encoding='utf-8')
        raw = self.output.with_suffix('.json').read_text(encoding='utf-8')
        doc = json.loads(raw)
        self.assertEqual(
            doc['coverage'],
            dict(full_catalog=True, catalog_tasks=104, datasets=17, questions=104, trials=104),
        )
        self.assertEqual(len(doc['official_trials']), 104)
        self.assertEqual(doc['official_trials'][0]['answer'], row['answer'])
        self.assertIn('DAB · 仓库全题集', html)
        self.assertIn('上游榜单覆盖 54 题', html)
        self.assertIn('ReAct + Python', html)
        self.assertIn('已评分 104 次', html)
        self.assertIn('预览已截断', html)
        self.assertIn('无法估计重复一致率', html)
        self.assertEqual(html.count('<article>'), 104)
        self.assertEqual(html.count('href="#set-'), 17)
        self.assertLess(len(html), 150000)
        self.assertNotIn('<script>', html)
        self.assertNotIn('private-', html + raw)
        self.assertNotIn('private.invalid', html + raw)
        self.assertNotIn('unpublished-token', html + raw)
        model = doc['groups'][0]['models'][0]
        self.assertAlmostEqual(model['pass1'], 1 / 17)
        self.assertAlmostEqual(model['trial_pass_rate'], model['passed'] / 104)
        self.assertNotEqual(model['pass1'], model['trial_pass_rate'])
        self.assertIsNone(model['stability'])
        self.assertIsNone(model['tokens'])

    def test_incomplete_does_not_overwrite_a_previous_report(self):
        self.exp['status'] = 'interrupted'
        self.store([self.exp])
        self.output.with_suffix('.html').write_text('prior', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.export()
        self.assertEqual(self.output.with_suffix('.html').read_text(encoding='utf-8'), 'prior')
        self.assertFalse(self.output.with_suffix('.json').exists())

    def test_reject_incomplete_or_corrupted_trials(self):
        for status in ('queued', 'running', 'pending', 'cancelled', 'failed', 'interrupted'):
            with self.subTest(status=status), self.assertRaises(ValueError):
                report.build([{**self.exp, 'status': status}])
        exp = self.exp
        for change in (
            {'validation_error': 'error'},
            {'repeat': 1},
            {'passed': None},
            {'status': 'cancelled'},
            {'grading': {'validator_sha256': 'wrong'}},
            exp['results'][1],
        ):
            altered = copy.deepcopy(exp)
            altered['results'][0].update(change)
            with self.assertRaises(ValueError):
                report.build([altered])
        exp['results'].pop()
        with self.assertRaises(ValueError):
            report.build([exp])

    def test_two_question_three_architectures_and_repetitions(self):
        exp = self.exp
        group = exp['manifest']['datasets'][0]
        group['tasks'] = group['tasks'][:2]
        exp['manifest']['datasets'] = [group]
        exp['total'] = 4
        exp['results'] = [dict(row, repeat=i) for row in exp['results'][:2] for i in range(2)]
        exp['manifest']['repeats'] = exp['config']['repeats'] = 2
        exp['protocol_hash'] = digest(exp['manifest'])
        with self.assertRaises(ValueError):
            report.build([exp])  # A managed full run must never silently become a subset.
        exps = []
        for key in ('single', 'react', 'plan'):
            item = copy.deepcopy(exp)
            item.update(id=key, provision_all=False)
            item['manifest']['architecture'] = item['config']['architecture'] = key
            item['manifest']['python_tool'] = item['config']['python_tool'] = key != 'single'
            item['protocol_hash'] = digest(item['manifest'])
            exps.append(item)
        self.store(exps)
        result = self.export()
        self.assertFalse(result['coverage']['full_catalog'])
        self.assertEqual(len(result['official_trials']), 12)
        self.assertEqual(len(result['groups']), 3)
        html = self.output.with_suffix('.html').read_text(encoding='utf-8')
        self.assertIn('DAB · 自选子集', html)
        self.assertEqual(html.count('<article>'), 2)
        self.assertEqual(html.count('第 2 次'), 6)


if __name__ == '__main__':
    unittest.main()
