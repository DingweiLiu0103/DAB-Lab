"""Advisory judging only. No real requests or external identities."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dataforge import storage as s
from dataforge.platform.access import ProjectContext
from dataforge.web.auth import Denied


def pair():
    models = [
        dict(id=name, name=name, version='v1', secret='private-' + name, model=name)
        for name in ('alpha', 'beta')
    ]
    task = dict(id='q', question='What is the total?', expected='hidden-reference')
    dataset = dict(id='d', source='scenario-text', tasks=[task])
    rows = [
        dict(
            id='trial-' + m['id'],
            dataset_id='d',
            task_id='q',
            repeat=0,
            model_id=m['id'],
            model_version='v1',
            question=task['question'],
            status='completed',
            answer=str(i + 7),
            passed=bool(i),
            tokens=21,
            cost=0.1,
            trace=[dict(event='model', content='private-trace')],
        )
        for i, m in enumerate(models)
    ]
    return dict(
        id='ex',
        models=models,
        config=dict(architecture='text', repeats=1),
        manifest=dict(datasets=[dataset]),
        status='completed',
        results=rows,
    )


def reply(messages):
    order = json.loads(messages[1]['content'])['answers']
    return dict(
        content=json.dumps(
            [[dict(score=4 if a == '8' else 2, reason='checked'), dict(score=5, reason='ok')] for a in order]
        ),
        reasoning_content='never-show',
    ), dict(prompt_tokens=100, completion_tokens=50)


class Judge(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(s, 'DATA', Path(temp)))
        s.init()
        self.original = pair()
        s.put('experiments', self.original)
        s.put(
            'models',
            dict(
                id='ref',
                name='reviewer',
                model='judge',
                version='v3',
                secret='private',
                price_configured=True,
                input_price=1,
                output_price=2,
                base_url='http://127.0.0.1:1',
            ),
        )
        self.ctx = ProjectContext('admin', True, False)
        self.selection = dict(experiment='ex', first='trial-alpha', second='trial-beta')
        self.form = dict(
            **self.selection,
            judge='ref',
            dimensions=[dict(rule='correct', weight=75), dict(rule='clear', weight=25)],
            human=[50, 80],
        )
        self.auth = lambda: True
        self.api = self.enterContext(
            patch('dataforge.models.client.api_call', side_effect=lambda model, messages, **kw: reply(messages))
        )

    def preview(self):
        from dataforge.reports import judge

        return judge.review(self.ctx, 'preview', self.form, current=self.auth)

    def run_review(self, review, **fields):
        from dataforge.reports import judge

        body = dict(id=review['id'], confirm=True, budget=review['estimate'], snapshot=review['snapshot'])
        return judge.review(self.ctx, 'confirm', {**body, **fields}, current=self.auth)

    def test_order_and_human_calibration_are_separate_from_grading(self):
        from dataforge.reports import judge

        preview = self.preview()
        self.assertFalse(self.api.called)
        result = self.run_review(preview)
        self.assertEqual(result['status'], 'done')
        self.assertEqual(result['scores'], [55, 85])
        self.assertEqual(result['bias'], [5, 5])
        self.assertEqual(result['order_delta'], [0, 0])
        self.assertEqual(result['calls'][0]['usage']['completion_tokens'], 50)
        self.assertEqual(result['calls'][1]['scores'], [55, 85])
        self.assertEqual(result['judge']['version'], 'v3')
        self.assertEqual(result['answers'][0]['tokens'], 21)
        prompts = [json.loads(c.args[1][1]['content']) for c in self.api.call_args_list]
        self.assertEqual([p['answers'] for p in prompts], [['7', '8'], ['8', '7']])
        for text in ('private', 'hidden-reference', 'alpha', 'beta', 'human'):
            self.assertNotIn(text, json.dumps(prompts))
        self.assertEqual(s.get('experiments', 'ex'), self.original)
        self.assertEqual(self.run_review(preview), result)
        self.assertEqual(self.api.call_count, 2)
        history = judge.review(self.ctx, 'history', dict(experiment='ex'), current=self.auth)
        self.assertEqual(history['reviews'][0], result)
        for text in ('never-show', 'private', 'hidden-reference', 'private-trace'):
            self.assertNotIn(text, json.dumps([preview, history]))

    def test_explicit_confirmation_snapshot_price_and_auth(self):
        from dataforge.reports import judge

        for ctx in (ProjectContext('a', False, False), ProjectContext('b', True, True)):
            with self.assertRaises(Denied):
                judge.review(ctx, 'preview', self.form, current=self.auth)
        p = self.preview()
        for patch_ in (
            dict(confirm=False),
            dict(budget=0),
            dict(snapshot='forged'),
            dict(budget=float('nan')),
        ):
            with self.assertRaises(ValueError):
                self.run_review(p, **patch_)
        s.patch('models', 'ref', dict(version='v4'))
        with self.assertRaises(ValueError):
            self.run_review(p)
        s.patch('models', 'ref', dict(price_configured=False))
        with self.assertRaises(ValueError):
            self.preview()
        self.assertFalse(self.api.called)

    def test_denial_before_second_call_and_unsafe_errors(self):
        self.auth = lambda: not self.api.called
        result = self.run_review(self.preview())
        self.assertEqual(self.api.call_count, 1)
        self.assertEqual(result['status'], 'stopped')
        self.assertNotIn('scores', result)
        self.auth = lambda: True
        self.api.side_effect = TimeoutError('private-trace')
        p = self.preview()
        result = self.run_review(p)
        self.assertEqual(result['status'], 'unknown')
        self.assertNotIn('private-trace', str(result))
        self.run_review(p)
        self.assertEqual(self.api.call_count, 2)

    def test_invalid_response_and_unknown_usage_never_retry(self):
        self.api.side_effect = [(dict(content='invalid'), dict(prompt_tokens=20, completion_tokens=4))]
        result = self.run_review(self.preview())
        self.assertEqual(result['status'], 'error')
        self.assertEqual(result['calls'][0]['usage']['prompt_tokens'], 20)
        self.api.side_effect = [(dict(content='[]'), {})]
        result = self.run_review(self.preview())
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(self.api.call_count, 2)

    def test_order_difference_concurrent_confirmation_and_cleanup(self):
        from dataforge.evaluation.experiments import delete_experiments
        from dataforge.reports import judge

        preview = self.preview()

        def order(model, messages, **kwargs):
            self.assertEqual(self.run_review(preview)['status'], 'running')
            msg, usage = reply(messages)
            values = json.loads(msg['content'])
            values[0][0]['score'] += 1
            return dict(content=json.dumps(values)), usage

        self.api.side_effect = order
        result = self.run_review(preview)
        self.assertEqual(result['order_delta'], [15, -15])
        self.assertEqual(self.api.call_count, 2)
        delete_experiments(['ex'])
        self.assertEqual(
            judge.review(self.ctx, 'history', dict(experiment='ex'), current=self.auth)['reviews'], []
        )

    def test_excess_usage_stops_second_request(self):
        def high_cost(model, messages, **kwargs):
            msg, usage = reply(messages)
            return msg, dict(usage, prompt_tokens=50000)

        self.api.side_effect = high_cost
        result = self.run_review(self.preview())
        self.assertEqual(result['status'], 'budget')
        self.assertEqual(self.api.call_count, 1)

    def test_stale_answer_and_mismatched_question(self):
        p = self.preview()
        rows = self.original['results']
        rows[1]['answer'] = 'changed'
        s.patch('experiments', 'ex', dict(results=rows))
        with self.assertRaises(ValueError):
            self.run_review(p)
        rows[1]['question'] = 'different'
        s.patch('experiments', 'ex', dict(results=rows))
        with self.assertRaises(ValueError):
            self.preview()
        self.assertFalse(self.api.called)
