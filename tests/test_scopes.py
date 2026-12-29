"""Match the pinned identities, not just the number of selected questions."""

import unittest

from dataforge.datasets import official_dab, scopes
from dataforge.reports.analysis_report import build_report
from tests.test_full_export import fixture


class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.entries = list(
            official_dab._index(official_dab.OFFICIAL_ROOT, official_dab.SOURCE_ROOT).values()
        )
        self.exp = fixture()
        self.datasets = self.exp['manifest']['datasets']
        self.commit = self.exp['benchmark_commit']

    def test_presets_match_downloads_and_question_ids(self):
        presets = scopes.presets(self.entries)
        self.assertEqual(
            [(p['key'], p['questions'], p['bytes']) for p in presets],
            [
                ('starter', 6, 7573504),
                ('files', 17, 2451644416),
                ('leaderboard', 54, 8388884249),
                ('catalog', 104, 13589805564),
            ],
        )
        mongo = {r['name'] for r in self.entries if 'mongodb' in r['engines']}
        for preset in presets:
            group = [d for d in self.datasets if d['official']['dataset'] in preset['datasets']]
            sql = [d for d in group if d['official']['dataset'] not in mongo]
            self.assertEqual(scopes.describe(group, self.commit)['key'], preset['key'])
            self.assertEqual(
                scopes.describe(sql, self.commit)['questions'],
                min(preset['questions'], 43 if preset['key'] == 'leaderboard' else 53),
            )
            for ds in group:
                ds['id'] = ds['id'].removesuffix('-nohint') + '-nohint'
                ds['hints'] = False
            self.assertEqual(scopes.describe(group[::-1], self.commit)['key'], preset['key'])
            self.assertEqual(scopes.describe(group, self.commit)['hints'], '无提示')

    def test_lookalikes_do_not_match(self):
        leader = [d for d in self.datasets if d['official']['dataset'] in scopes.LEADERBOARD]
        self.assertEqual(scopes.describe(leader, 'another')['key'], 'subset')
        self.assertEqual(scopes.describe(leader + [leader[0]], self.commit)['key'], 'subset')
        self.assertTrue(scopes.describe(leader, self.commit)['leaderboard_scope'])
        leader[0]['tasks'][0] = leader[0]['tasks'][1]
        self.assertEqual(scopes.describe(leader, self.commit)['key'], 'subset')

    def test_coverage_is_not_grading_completion(self):
        self.exp['results'].pop()
        group = build_report([self.exp])['groups'][0]
        self.assertEqual(group['question_scope']['key'], 'catalog')
        self.assertFalse(group['complete'])
        self.assertFalse(group['question_scope']['leaderboard_scope'])
