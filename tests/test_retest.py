"""Supplement reports must not treat unseen, edited or newly added tasks as improvements."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dataforge import storage as s
from dataforge.evaluation import experiments
from dataforge.reports import retest
from dataforge.scenarios import exchange, workshop
from tests.test_scenarios import COUNT, LABEL, TABLE, TEXT, key

SET = dict(question='选出符合的项目', validator='set', expected=['a', 'b'], tags=['选择', '多项'])
EXTRA = dict(question='额外的题目', expected='private-extra')


class RetestTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(s, 'DATA', Path(self.enterContext(tempfile.TemporaryDirectory()))))
        self.enterContext(patch.dict(os.environ, {'DATAFORGE_API_KEY': 'fixture-only'}))
        s.seed()

    def publish(self, tasks, doc=None):
        draft = workshop.edit(dict(**key(doc or workshop.create(TEXT)), tasks=tasks, retest_source='ignored'))
        return workshop.publish(dict(**key(draft), reviewed=True))['dataset']

    def finish(self, ds, passed, *, subset=None, **kwargs):
        arch = 'text' if ds['source'] == 'scenario-text' else 'single'
        body = dict(model_ids=['default'], dataset_ids=[ds['id']], architecture=arch, **kwargs)
        if subset:
            body['task_ids'] = {ds['id']: subset}
        eid = experiments.create_experiment(body)['id']
        exp = s.get('experiments', eid)
        exp.update(status='completed')
        s.put('experiments', exp)
        for i, t in enumerate(exp['manifest']['datasets'][0]['tasks']):
            for r in range(exp['config']['repeats']):
                s.save_trial(
                    eid,
                    dict(
                        model_id='default',
                        dataset_id=ds['id'],
                        task_id=t['id'],
                        repeat=r,
                        status='completed',
                        passed=passed[i * exp['config']['repeats'] + r],
                        question=t['question'],
                        answer='sensitive',
                    ),
                    {},
                )
        return s.get('experiments', eid)

    def fork(self, ds, old):
        return exchange.duplicate(
            dict(dataset_id=ds['id'], revision=ds['revision'], reference_experiment_id=old['id'])
        )

    def test_shifted_repeated_subset_and_new_answer(self):
        bank = self.publish([SET, LABEL, EXTRA])
        old = self.finish(
            bank, [True, False, True, True], subset=['case-01', 'case-02'], repeats=2, max_batch_calls=4
        )
        draft = self.fork(bank, old)
        self.assertNotIn('retest_source', exchange.package(key(draft)))
        self.assertNotIn('retest_source', exchange.duplicate(key(draft)))
        second = self.publish(
            [
                dict(question='新题', expected='unknown'),
                dict(SET, expected=['b', 'a'], tags=['多项', '选择']),
                dict(LABEL, expected='changed'),
                EXTRA,
            ],
            draft,
        )
        self.assertNotIn('retest_source', second)
        exp = self.finish(
            second, [False, False, True, True, True, False, False, False], repeats=2, max_batch_calls=8
        )
        (result,) = retest.build([old, exp])
        self.assertEqual(
            result['groups'],
            dict(
                same=dict(questions=2, scored=2, pass1=0.5),
                changed=dict(questions=1, scored=1, pass1=0.5),
                added=dict(questions=1, scored=1, pass1=0),
            ),
        )
        self.assertEqual(
            result['paired'], dict(questions=1, before=0.5, after=1, delta=0.5, budget_changed=True)
        )
        for word in ('sensitive', 'private', old['id'], SET['question']):
            self.assertNotIn(word, json.dumps(result, ensure_ascii=False))
        self.assertEqual(s.get('experiments', old['id']), old)
        # The first task of a selected subset is not necessarily a replacement.
        subset = self.finish(second, [True, True], subset=['case-01'], repeats=2)
        (item,) = retest.build([subset])
        self.assertEqual(item['groups']['added']['questions'], 1)
        self.assertIn('reason', item['paired'])

    def test_missing_duplicate_changed_conditions_and_deleted_reference(self):
        bank = self.publish([LABEL])
        old = self.finish(bank, [True])
        second = self.publish([LABEL, EXTRA], self.fork(bank, old))
        new = self.finish(second, [False, True])
        self.assertEqual(retest.build([new])[0]['paired']['delta'], -1)
        for trials in (new['results'][1:], new['results'] + new['results'][:1]):
            (result,) = retest.build([{**new, 'results': trials}])
            self.assertEqual(result['groups']['same'], dict(questions=1, scored=0, pass1=None))
            self.assertIn('reason', result['paired'])
        for change in (
            dict(status='running'),
            dict(config=dict(new['config'], temperature=0.75)),
            dict(models=[dict(new['models'][0], version='changed')]),
            dict(diagnostic=True),
        ):
            self.assertIn('reason', retest.build([{**new, **change}])[0]['paired'])
        with self.assertRaises(ValueError):
            self.fork(second, old)
        experiments.delete_experiments([old['id']])
        (row,) = retest.build([new])
        self.assertEqual(row['groups']['added']['pass1'], 1)
        self.assertIn('reason', row['paired'])

    def test_sql_table_and_answer_changes(self):
        bank = self.publish([COUNT], workshop.create(TABLE))
        old = self.finish(bank, [True])
        second = self.publish([dict(COUNT, sql='SELECT count("数量") FROM records')], self.fork(bank, old))
        exp = self.finish(second, [True])
        (row,) = retest.build([exp])
        self.assertEqual(row['groups']['changed']['questions'], 1)
        self.assertIn('reason', row['paired'])
        exp['manifest']['database_fingerprints'].clear()
        self.assertTrue(retest.build([exp])[0]['unavailable'])
        before = dict(tasks=[dict(COUNT, id='q')], table_sha256='first')
        self.assertEqual(retest._partition(before, dict(before, table_sha256='second'))['q'][0], 'changed')
        self.assertEqual(
            retest._partition(before, dict(before, tasks=[dict(COUNT, question='不同', id='q')]))['q'][0],
            'changed',
        )
