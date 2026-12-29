import json
import unittest

from dataforge.reports.analysis_report import build_report
from tests.fixtures import experiment


class AnalysisTests(unittest.TestCase):
    def test_text_failure_reasons_preserve_grades_and_wrong_question_scope(self):
        exp = experiment(models=('a',), sizes=(4,), repeats=1)
        exp['config']['architecture'] = 'text'
        for task, row, answer in zip(
            exp['manifest']['datasets'][0]['tasks'], exp['results'], ('答案是2', '3', '', '2')
        ):
            task.update(validator='numeric', expected=2)
            row.update(answer=answer, passed=answer == '2')
        exp['results'][2]['status'] = 'failed'
        for row in exp['results'][2:]:
            row['trace'][0]['usage']['finish_reason'] = 'length'
        model = build_report([exp])['groups'][0]['models'][0]
        self.assertEqual(model['failures'], {'输出截断': 1, '数值错误': 1, '格式不符': 1})
        self.assertEqual(model['pass1'], 0.25)
        first, second, third, last = model['questions']
        self.assertFalse(first['errors'] or second['errors'] or last['errors'])
        self.assertEqual(first['misses'][0], '格式不符')
        self.assertEqual(third['errors'][0], '输出截断')
        self.assertNotIn('答案是2', json.dumps(model, ensure_ascii=False))

    def test_empty_and_single(self):
        self.assertEqual(build_report([])['status'], 'empty')
        report = build_report([experiment(models=['a'], repeats=1)])
        self.assertEqual(report['status'], 'descriptive')
        group = report['groups'][0]
        self.assertTrue(group['complete'])
        self.assertIsNone(group['models'][0]['stability'])
        self.assertEqual(group['models'][0]['pass_at_k'], {'1': 0})
        self.assertFalse(group['pairs'])
        self.assertNotIn('private-', json.dumps(report, allow_nan=False))

    def test_pass_k_and_agreement_are_dataset_macro_averages(self):
        e = experiment(models=['a'], sizes=(2, 4), repeats=3)
        for row in e['results']:
            row['passed'] = row['dataset_id'] == 'db0' or row['repeat'] == 0
        model = build_report([e])['groups'][0]['models'][0]
        self.assertEqual((model['passed'], model['scored']), (10, 18))
        self.assertAlmostEqual(model['pass1'], (1 + 1 / 3) / 2)
        self.assertAlmostEqual(model['pass_at_k']['2'], (1 + 2 / 3) / 2)
        self.assertEqual(model['pass_at_k']['3'], 1)
        self.assertAlmostEqual(model['stability'], (1 + 1 / 3) / 2)
        self.assertEqual(model['repeated_questions'], 6)
        self.assertEqual(model['datasets'][0]['pass1'], 1)
        tags = {r['name']: r for r in model['tags']}
        self.assertEqual(tags['SQL']['scored'], 18)
        self.assertEqual(tags['joins']['question_count'], 2)
        self.assertAlmostEqual(tags['joins']['pass1'], model['pass1'])

    def test_baseline_direction_and_candidate(self):
        e = experiment(source='dab-official', repeats=5)
        report = build_report([e])
        self.assertEqual(report['status'], 'evidence')
        pair = report['groups'][0]['pairs'][0]
        self.assertEqual(pair['decision'], 'candidate')
        self.assertEqual(pair['delta'], 1)
        self.assertEqual(pair['ci95'], [1, 1])
        self.assertEqual((pair['paired_questions'], pair['paired_trials']), (10, 50))
        self.assertEqual((pair['baseline'], pair['candidate']), ('A · a', 'B · b'))
        reverse = build_report([e], 'b')['groups'][0]['pairs'][0]
        self.assertEqual(reverse['decision'], 'retain')
        self.assertEqual(reverse['delta'], -1)
        self.assertFalse(build_report([e], 'missing')['groups'][0]['pairs'])

    def test_pair_by_task_and_repeat_order_independent(self):
        e = experiment(sizes=(3, 9), repeats=5)
        for row in e['results']:
            row['passed'] = (row['dataset_id'] == 'db0') == (row['model_id'] == 'a')
        pair = build_report([e])['groups'][0]['pairs'][0]
        self.assertEqual(pair['delta'], 0)
        self.assertEqual((pair['wins'], pair['losses'], pair['ties']), (9, 3, 0))
        self.assertEqual(pair['decision'], 'inconclusive')
        e['results'].reverse()
        self.assertEqual(pair, build_report([e])['groups'][0]['pairs'][0])

    def test_bootstrap_resamples_questions_not_repeats(self):
        intervals = []
        for repeats in (5, 20):
            e = experiment(repeats=repeats)
            for row in e['results']:
                row['passed'] = row['model_id'] == 'b' and int(row['task_id']) < 8
            pair = build_report([e])['groups'][0]['pairs'][0]
            self.assertEqual(pair['delta'], 0.8)
            intervals.append(pair['ci95'])
        self.assertEqual(*intervals)
        lower, upper = intervals[0]
        self.assertLess(lower, 0.8)
        self.assertGreater(upper, 0.8)

    def test_small_samples_demo_and_identical_connections(self):
        identical = experiment(repeats=5)
        identical['models'][0]['version'] = 'b'
        service = experiment(repeats=5)
        service['results'][0].update(status='failed', error='模型接口 HTTP 503')
        for e in (
            experiment(sizes=(5,), repeats=5),
            experiment(repeats=4),
            experiment(sizes=(1, 9), repeats=5),
            experiment(source='demo', repeats=5),
            identical,
            service,
        ):
            with self.subTest(source=e['grading_kind'], total=e['total']):
                report = build_report([e])
                self.assertEqual(report['status'], 'inconclusive')
                self.assertEqual(report['groups'][0]['pairs'][0]['decision'], 'insufficient')

    def test_unfinished_missing_ambiguous_and_validator_errors(self):
        for kind in (
            'cancelled',
            'failed',
            'running',
            'validation',
            'official_missing',
            'duplicate',
            'wrong_snapshot',
            'missing',
            'mismatched_total',
            'unknown_model',
            'version',
        ):
            with self.subTest(kind=kind):
                e = experiment(source='dab-official')
                row = e['results'][0]
                if kind == 'validation':
                    row['validation_error'] = 'private-error'
                elif kind == 'official_missing':
                    row['official_passed'] = None
                elif kind == 'duplicate':
                    e['results'][1] = row
                elif kind == 'wrong_snapshot':
                    row['question'] = 'different'
                elif kind == 'version':
                    row['model_version'] = 'different'
                elif kind == 'missing':
                    e['results'].pop()
                elif kind == 'mismatched_total':
                    e['total'] += 1
                elif kind == 'unknown_model':
                    e['results'].append(dict(row, model_id='other'))
                else:
                    e['status'] = kind
                report = build_report([e])
                self.assertEqual(report['status'], 'incomplete')
                group = report['groups'][0]
                self.assertFalse(group['complete'])
                self.assertIsNone(group['pairs'][0]['ci95'])
                self.assertEqual(group['pairs'][0]['decision'], 'insufficient')
                self.assertIsNone(group['models'][1]['ci95'])
                if kind == 'validation':
                    self.assertEqual(group['models'][0]['validation_errors'], 1)
                    self.assertEqual(group['models'][0]['scored'], 19)
                    self.assertEqual(group['pairs'][0]['paired_trials'], 19)
                    self.assertNotIn('private-', json.dumps(report))

    def test_strict_cross_check_does_not_replace_official_grading(self):
        e = experiment(source='dab-official', models=['b'])
        e['results'][0]['strict_passed'] = False
        e['results'][1]['strict_passed'] = True
        group = build_report([e])['groups'][0]
        model = group['models'][0]
        self.assertEqual((model['official_scored'], model['pass1']), (20, 1))
        self.assertEqual((model['strict_scored'], model['strict_pass1']), (2, 0.5))
        self.assertEqual(model['strict_disagreements'], 1)
        self.assertTrue(any('严格复核' in w for w in group['warnings']))

    def test_history_compares_only_equivalent_snapshots(self):
        first = experiment('old', ['a'], sizes=(1,))
        second = experiment('new', ['b'], sizes=(1,))
        group = build_report([first, second])['groups'][0]
        self.assertEqual(group['experiment_ids'], ['old', 'new'])
        self.assertEqual(group['pairs'][0]['delta'], 1)
        for field in (
            'protocol_hash',
            'protocol',
            'question',
            'expected',
            'revision',
            'architecture',
            'database_fingerprints',
            'source_fingerprints',
            'grading_kind',
            'benchmark_commit',
            'max_steps',
            'max_tokens',
            'temperature',
            'trial_timeout',
            'repeats',
        ):
            with self.subTest(field=field):
                e = experiment('new', ['b'], sizes=(1,))
                dataset = e['manifest']['datasets'][0]
                if field in e:
                    e[field] = 'different'
                elif field in ('question', 'expected'):
                    dataset['tasks'][0][field] = 'different'
                elif field == 'revision':
                    dataset[field] = 'different'
                elif field in e['config']:
                    e['config'][field] = 'plan' if field == 'architecture' else 3
                else:
                    e['manifest'][field] = 'different'
                report = build_report([first, e])
                self.assertEqual(len(report['groups']), 2)
                self.assertFalse(any(g['pairs'] for g in report['groups']))
        for e in (first, second):
            e.pop('protocol_hash')
        self.assertEqual(len(build_report([first, second])['groups']), 2)

    def test_connection_version_snapshots_never_merge(self):
        first = experiment('old', ['a'])
        second = experiment('new', ['a'])
        second['models'][0].update(version='v2', base_url='different')
        report = build_report([first, second])
        self.assertEqual([g['models'][0]['version'] for g in report['groups']], ['a', 'v2'])
        self.assertEqual(report['status'], 'descriptive')
        with self.assertRaises(ValueError):
            build_report([first, first])

    def test_architecture_pairs_match_full_model_and_task_snapshot(self):
        first = experiment('react-run', ['a'], sizes=(2, 4))
        second = experiment('plan-run', ['a'], sizes=(2, 4))
        second['config']['architecture'] = 'plan'
        second['config']['python_tool'] = True
        second['manifest'].update(
            architecture='plan',
            tools=['another-tool'],
            python_tool=True,
            python_limits={'seconds': 10},
            python_runtime='runtime',
        )
        second['protocol_hash'] = 'plan-hash'
        for row in second['results']:
            row['passed'] = row['dataset_id'] == 'db0'
        report = build_report([second, first])
        self.assertEqual(report['status'], 'descriptive')
        self.assertEqual(len(report['groups']), 2)
        self.assertEqual(len(report['architecture_pairs']), 1)
        pair = report['architecture_pairs'][0]
        self.assertEqual((pair['baseline_architecture'], pair['candidate_architecture']), ('react', 'plan'))
        self.assertEqual((pair['wins'], pair['losses'], pair['ties']), (2, 0, 4))
        self.assertEqual(pair['delta'], 0.5)
        self.assertTrue(pair['tools_changed'])
        self.assertTrue(pair['candidate_python_tool'])
        self.assertNotIn('private-', json.dumps(report))
        for source, field in [
            (second['models'][0], 'version'),
            (second['models'][0], 'base_url'),
            (second['models'][0], 'secret'),
            (second['config'], 'max_steps'),
            (second['manifest']['datasets'][0]['tasks'][0], 'expected'),
            (second['manifest'], 'protocol'),
            (second['manifest'], 'source_fingerprints'),
            (second, 'status'),
        ]:
            with self.subTest(field=field):
                original = source[field]
                source[field] = 'different'
                self.assertFalse(build_report([first, second])['architecture_pairs'])
                source[field] = original
        first['config']['python_tool'] = True
        first['manifest'].update(python_tool=True, python_limits={'seconds': 20}, python_runtime='runtime')
        self.assertFalse(build_report([first, second])['architecture_pairs'])

    def test_three_architectures_separate_histories(self):
        exps = []
        for i, arch in enumerate(('react', 'plan', 'single', 'react')):
            e = experiment(str(i), models=['a'])
            e['config']['architecture'] = e['manifest']['architecture'] = arch
            e['protocol_hash'] = arch
            exps.append(e)
        report = build_report(exps)
        self.assertEqual(len(report['groups']), 4)
        self.assertEqual(len(report['architecture_pairs']), 3)
        self.assertTrue(
            all(
                '3' not in (p['baseline_experiment_id'], p['candidate_experiment_id'])
                for p in report['architecture_pairs']
            )
        )

    def test_tool_metrics_performance_unknown_price_and_failure_categories(self):
        e = experiment(repeats=5)
        e['results'][0].update(status='failed', error='单题达到时间上限')
        e['results'][1].update(status='failed', error='已达到迭代上限，模型未提交答案')
        e['results'][5]['trace'][1]['result'] = {'error': 'private-error'}
        e['results'][5].update(cost=None, seconds=30)
        e['results'][6].update(seconds=4)
        e['results'][7].update(seconds=4)
        report = build_report([e])
        group = report['groups'][0]
        a, b = group['models']
        self.assertEqual(a['failures'], {'超时': 1, '迭代上限': 1, '答案未通过': 48})
        self.assertEqual((b['tool_calls'], b['tool_errors'], b['tool_error_rate']), (50, 1, 0.02))
        self.assertEqual(b['tools'], [{'name': 'query_db', 'calls': 50, 'errors': 1}])
        self.assertEqual((b['model_calls'], b['tokens'], b['avg_tokens']), (50, 750, 15))
        self.assertEqual((b['avg_seconds'], b['p95_seconds']), (2.64, 4))
        self.assertIsNone(b['avg_cost'])
        self.assertIsNone(b['cost'])
        self.assertEqual(group['pairs'][0]['decision'], 'tradeoff')
        self.assertNotIn('private-', json.dumps(report))

    def test_absent_usage_does_not_become_free_or_zero(self):
        e = experiment(repeats=5)
        e['results'][0]['trace'][0]['usage'] = {}
        e['results'][0].update(tokens=0, cost=0)
        group = build_report([e])['groups'][0]
        for k in ('tokens', 'avg_tokens', 'cost', 'avg_cost'):
            self.assertIsNone(group['models'][0][k])
        self.assertEqual(group['pairs'][0]['decision'], 'tradeoff')

    def test_unconfigured_prices_override_placeholder_zero(self):
        e = experiment(models=['a'])
        e['models'][0]['price_configured'] = False
        for row in e['results']:
            row['cost'] = 0
        m = build_report([e])['groups'][0]['models'][0]
        self.assertEqual(m['tokens'], 300)
        self.assertIsNone(m['cost'])


if __name__ == '__main__':
    unittest.main()
