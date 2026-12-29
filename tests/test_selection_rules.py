"""Offline checks on synthetic, paired scores and export boundaries."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from dataforge.paths import ROOT
from dataforge.reports import analysis_report, check_report, summary_report
from tests.fixtures import experiment


def document(repeats=5, reverse=False):
    e = experiment(repeats=repeats)
    return analysis_report.build_report([e], 'b' if reverse else 'a')


class RuleTests(unittest.TestCase):
    def test_success_confirmed_regression_and_review(self):
        self.assertEqual(check_report.check(document(), {})['status'], 'passed')
        self.assertEqual(check_report.check(document(reverse=True), {})['status'], 'failed')
        for doc in [
            document(repeats=2),
            analysis_report.build_report([]),
            analysis_report.build_report([experiment(models=['a'], repeats=5)]),
            analysis_report.build_report([experiment(source='demo', repeats=5)]),
        ]:
            self.assertEqual(check_report.check(doc, {})['status'], 'review')
        for rules in [
            dict(baseline_id='not-found'),
            dict(architecture='nonexistent'),
            dict(critical_questions={'db0': ['missing']}),
        ]:
            self.assertEqual(check_report.check(document(), rules)['status'], 'review')

    def test_critical_question_flips_despite_better_macro_average(self):
        e = experiment(repeats=5)
        for r in e['results']:
            if r['task_id'] == '0':
                r['passed'] = r['model_id'] == 'a'
        rules = dict(critical_questions={'db0': ['0']})
        doc = analysis_report.build_report([e])
        self.assertGreater(doc['groups'][0]['pairs'][0]['delta'], 0)
        self.assertEqual(check_report.check(doc, rules)['status'], 'failed')
        e['results'][0]['passed'] = False
        self.assertEqual(check_report.check(analysis_report.build_report([e]), rules)['status'], 'review')

    def test_missing_or_inconsistent_statistics_fail_closed(self):
        changes = [
            lambda g: g['models'][0]['questions'].pop(),
            lambda g: g['models'][0]['questions'].append(g['models'][0]['questions'][0]),
            lambda g: g['models'][1]['questions'][0].update(scores=[None] * 5),
            lambda g: g['models'][0]['questions'][0].update(errors={0: 'timeout'}),
            lambda g: g['pairs'][0].update(delta=0),
            lambda g: g['pairs'][0].update(losses=False),
            lambda g: g['pairs'][0].update(ci95=[True, True]),
            lambda g: g['models'][0].update(completed=1),
            lambda g: g['models'][1].update(total=1),
            lambda g: g['pairs'][0].update(ci95=[0.5, 1]),
            lambda g: g.update(complete=False),
            lambda g: g.update(diagnostic={'kind': 'wrong'}),
        ]
        for change in changes:
            doc = document()
            change(doc['groups'][0])
            self.assertEqual(check_report.check(doc, {})['status'], 'review')

    def test_incomplete_or_ambiguous_pairing_requires_review(self):
        for change in [
            lambda g: g['models'].append(g['models'][0]),
            lambda g: g['pairs'].append(g['pairs'][0]),
            lambda g: g['pairs'][0].update(baseline_id='b'),
            lambda g: g['pairs'][0].update(candidate_id='a'),
            lambda g: g['pairs'][0].pop('decision'),
            lambda g: g['pairs'][0].update(decision='unknown'),
            lambda g: g['scope'].append(g['scope'][0]),
            lambda g: g['scope'][0]['task_ids'].append('0'),
            lambda g: g.update(complete='false'),
            lambda g: g['models'][0].update(complete='false'),
        ]:
            doc = document()
            change(doc['groups'][0])
            with self.subTest(line=change.__code__.co_firstlineno):
                self.assertEqual(check_report.check(doc, {})['status'], 'review')

    def test_missing_candidate_pair_cannot_hide_regression(self):
        exp = experiment(models=('a', 'b', 'c'), repeats=5)
        for row in exp['results']:
            if row['model_id'] == 'a':
                row['passed'] = True
        doc = analysis_report.build_report([exp], 'a')
        self.assertEqual(check_report.check(doc, {})['status'], 'failed')
        self.assertEqual(check_report.check(doc, {'candidate_id': 'b'})['status'], 'passed')
        group = doc['groups'][0]
        group['pairs'] = [p for p in group['pairs'] if p['candidate_id'] == 'b']
        result = check_report.check(doc, {})
        self.assertEqual(result['status'], 'review')
        self.assertEqual([f['candidate_id'] for f in result['findings'] if f['review']], ['c'])
        self.assertEqual(check_report.check(doc, {'candidate_id': 'b'})['status'], 'passed')

    def test_cost_is_optional_and_unknown_is_not_free(self):
        rules = {'max_cost_increase_pct': 10}
        for cost, verdict in [(None, 'review'), (0.11, 'passed'), (0.12, 'failed')]:
            exp = experiment(repeats=5)
            for row in exp['results']:
                if row['model_id'] == 'b':
                    row['cost'] = cost
            doc = analysis_report.build_report([exp], 'a')
            self.assertEqual(check_report.check(doc, rules)['status'], verdict)
            self.assertEqual(check_report.check(doc, {})['status'], 'passed')
        for invalid in [
            {'unknown': 0},
            {'max_cost_increase_pct': -1},
            {'max_drop_pp': True},
            {'max_drop_pp': 101},
            {'critical_questions': {'db': '0'}},
        ]:
            with self.assertRaises(ValueError):
                check_report.check(document(), invalid)

    def test_cost_rule_requires_matching_totals_and_paired_delta(self):
        rules = {'max_cost_increase_pct': 10}
        for change in [
            lambda g: g['models'][1].update(avg_cost=0.11),
            lambda g: g['models'][0].update(cost=0),
            lambda g: g['models'][1].pop('cost'),
            lambda g: g['pairs'][0].update(avg_cost_delta=False),
            lambda g: g['pairs'][0].pop('avg_cost_delta'),
        ]:
            doc = document()
            change(doc['groups'][0])
            with self.subTest(line=change.__code__.co_firstlineno):
                self.assertEqual(check_report.check(doc, rules)['status'], 'review')
                self.assertEqual(check_report.check(doc, {})['status'], 'passed')

    def test_cli_exit_codes_from_another_directory_with_no_runtime(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        rules, saved = folder / 'rules.json', folder / 'run.json'
        rules.write_text('{}')
        incomplete = analysis_report.build_report([experiment(models=('a', 'b', 'c'), repeats=5)])
        incomplete['groups'][0]['pairs'].pop()
        for value, expected in [
            (incomplete, 2),
            (document(), 0),
            (document(reverse=True), 1),
            (document(1), 2),
            (summary_report.build(document()), 3),
        ]:
            saved.write_text(json.dumps(value))
            proc = subprocess.run(
                [sys.executable, str(ROOT / 'check_report.py'), str(saved), '--rules', str(rules)],
                capture_output=True,
                timeout=15,
                cwd=folder,
                env={**os.environ, 'DATAFORGE_DATA_DIR': str(folder)},
            )
            self.assertEqual(proc.returncode, expected, proc.stderr)
            self.assertFalse((folder / 'state.sqlite').exists())

    def test_share_is_allowlisted(self):
        doc = document()
        group = doc['groups'][0]
        group['ocr_prompt'] = {'user': 'private-instructions'}
        group['architecture'] = 'private-arch'
        group['scope'][0]['name'] = 'private-name'
        group['models'][0]['invoice_fields'] = {'private-key': {'passed': 1, 'scored': 2}}
        group['models'][1]['model_name'] = 'private-model'
        doc['official_trials'] = [dict(answer='private-answer')]
        doc['history'] = {'group': 'private-history'}
        share = summary_report.build(doc)
        html = summary_report.render(share)
        self.assertNotIn('private-', html + json.dumps(share))
        self.assertNotIn('<script', html)
        self.assertNotIn('questions": [', json.dumps(share))
        self.assertIn('M1', html)
        self.assertIn('M2', html)
