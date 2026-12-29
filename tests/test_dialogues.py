"""Explicit one-turn execution, history-only recovery and shared budgets."""

import unittest
from unittest.mock import patch

from dataforge import storage as s
from dataforge.evaluation import dialogues, prompts
from dataforge.web.auth import Denied
from tests import test_prompt_versions


class Dialogues(unittest.TestCase):
    def setUp(self):
        test_prompt_versions.PromptVersions.setUp(self)
        template = prompts.save(self.admin, self.base)
        s.patch('models', 'm', dict(input_price=1, output_price=2, price_configured=True))
        self.plan = dict(
            model='m',
            prompt=template['id'],
            budget=0.05,
            turns=[
                dict(question='Remember plum', prefix='OK', memory='', goal='OK'),
                dict(question='What fruit?', prefix='Fruit:', memory='plum', goal='Fruit:plum'),
            ],
        )
        self.calls = []

        def local(model, messages, **kw):
            self.calls.append(messages)
            answer = 'OK' if len(messages) == 2 else 'Fruit:plum'
            return dict(content=answer), dict(prompt_tokens=10, completion_tokens=2)

        self.mock = self.enterContext(patch('dataforge.models.client.api_call', side_effect=local))

    def handle(self, action, body, ctx=None, current=lambda: True):
        return dialogues.handle(ctx or self.admin, action, body, current=current)

    def step(self, r, **kwargs):
        return self.handle(
            'next',
            dict(dict(id=r['id'], snapshot=r['snapshot'], turn=len(r['calls']), confirm=True), **kwargs),
        )

    def test_isolated_sessions_grades_and_idempotent_checkpoint(self):
        a, b = [self.handle('preview', self.plan) for _ in range(2)]
        self.assertNotEqual(a['id'], b['id'])
        self.assertFalse(self.calls)
        with self.assertRaises(ValueError):
            self.step(a, confirm=False)
        first = self.step(a)
        self.assertEqual(first['status'], 'ready')
        self.assertEqual(first, self.step(a))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.handle('read', dict(id=a['id'])), first)
        self.step(b)
        self.assertEqual(self.calls[0], self.calls[1])
        result = self.step(first)
        self.assertEqual(result['status'], 'done')
        self.assertEqual(result['scores'], dict(memory=1, instruction=1, completion=1))
        self.assertAlmostEqual(result['cost'], 0.000028)
        self.assertNotIn('synthetic', str(result))
        self.assertEqual([m['role'] for m in self.calls[-1]], ['system', 'user', 'assistant', 'user'])
        self.assertNotIn('plum', self.calls[-1][-1]['content'])
        self.assertNotIn('Fruit:plum', str(self.calls))
        self.assertEqual(len(self.handle('history', {})['items']), 2)
        self.assertEqual(self.step(first), result)
        self.assertEqual(len(self.calls), 3)

    def test_changed_protocol_blocks_resume(self):
        first = self.step(self.handle('preview', self.plan))
        with patch('dataforge.evaluation.engine.source_fingerprints', return_value={}):
            with self.assertRaises(ValueError):
                self.step(first)
            self.assertEqual(self.handle('read', dict(id=first['id'])), first)
        self.assertEqual(self.mock.call_count, 1)

    def test_unknown_call_never_replayed_and_lost_session(self):
        r = self.handle('preview', self.plan)
        with self.assertRaises(Denied):
            self.handle('read', dict(id=r['id']), ctx=self.member)
        with self.assertRaises(Denied):
            self.handle('history', {}, current=lambda: False)
        self.mock.side_effect = TimeoutError('sensitive')
        self.assertEqual(self.step(r)['status'], 'unknown')
        self.assertEqual(self.step(r)['status'], 'unknown')
        self.assertNotIn('sensitive', str(self.handle('history', {})))
        self.assertEqual(self.mock.call_count, 1)

    def test_model_change_over_budget_missing_usage_and_negative_grades(self):
        with self.assertRaises(ValueError):
            self.handle('preview', dict(self.plan, budget=0))
        stale = self.handle('preview', self.plan)
        s.patch('models', 'm', dict(version='v2'))
        with self.assertRaises(ValueError):
            self.step(stale)
        self.assertFalse(self.calls)
        self.mock.side_effect = None
        self.mock.return_value = (dict(content='wrong'), dict(prompt_tokens=50001, completion_tokens=1))
        capped = self.step(self.handle('preview', self.plan))
        self.assertEqual(capped['status'], 'budget')
        self.assertEqual(self.step(capped)['status'], 'budget')
        self.assertEqual(self.mock.call_count, 1)
        self.mock.return_value = (dict(content='wrong'), {})
        unknown = self.step(self.handle('preview', self.plan))
        self.assertIsNone(unknown['cost'])
        self.assertEqual(unknown['status'], 'unknown')
        self.mock.return_value = (dict(content='wrong'), dict(prompt_tokens=11, completion_tokens=2))
        wrong = self.step(self.step(self.handle('preview', self.plan)))
        self.assertEqual(wrong['scores'], dict(memory=0, instruction=0, completion=0))
