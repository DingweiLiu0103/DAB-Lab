"""The private template is not an experiment export and cannot supply a hidden answer."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dataforge import storage as s
from dataforge.platform.access import ProjectContext
from dataforge.web.auth import Denied


class PromptVersions(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(s, 'DATA', Path(folder)))
        s.init()
        self.admin = ProjectContext('admin', True, False)
        self.base = dict(
            name='instructions',
            system='private-system-one',
            user='{{question}} / {{format}}',
            change='first',
            parent=None,
        )
        self.member = ProjectContext('alice', False, False)
        s.put('models', dict(id='m', name='mock', model='llm', version='v1', secret=s.protect('synthetic')))
        task = dict(id='q', question='number {{format}}?', validator='exact', expected='hidden-answer')
        s.put('datasets', dict(id='ds', name='dataset', source='scenario-text', tasks=[task], databases={}))

    def versions(self):
        from dataforge.evaluation import prompts

        a = prompts.save(self.admin, self.base)
        b = prompts.save(
            self.admin, dict(self.base, parent=a['id'], change='revise', system='private-system-two')
        )
        return dict(model='m', dataset='ds', versions=[a['id'], b['id']], max_tokens=256, max_batch_calls=2)

    def test_renderer_rejects_non_schema_and_does_not_reparse_values(self):
        from dataforge.evaluation import prompts

        for user in (
            '{{expected}}',
            '{{question}}',
            '{{question}} {{format}} {{format}}',
            '{{question.value}}{{format}}',
        ):
            with self.assertRaises(ValueError):
                prompts.save(self.admin, dict(self.base, user=user))
        with self.assertRaises(Denied):
            prompts.save(self.member, self.base)
        with self.assertRaises(Denied):
            prompts.listing(self.member)
        ids = self.versions()['versions']
        with self.assertRaises(ValueError):
            prompts.save(self.admin, dict(self.base, parent=ids[0], change='stale'))
        rows = prompts.listing(self.admin)['versions']
        self.assertEqual(rows[0]['parent'], ids[0])
        self.assertEqual(rows[1]['system'], 'private-system-one')
        with self.assertRaises(ValueError):
            prompts.render(rows[0], dict(question='missing format'))
        self.assertIn(
            '{{format}}', prompts.render(rows[0], dict(question='{{format}}', format='tokens'))[1]['content']
        )

    def test_frozen_single_model_paired_budget_and_private_export(self):
        from dataforge.evaluation import engine, experiments, prompts
        from dataforge.platform import commands

        body = self.versions()
        preview = prompts.preview(self.admin, body)
        self.assertFalse(s.history())
        self.assertNotIn('hidden-answer', json.dumps(preview))
        accepted = dict(body, snapshot=preview['snapshot'], confirm=True, submission_id='b' * 32)
        request = prompts.confirm(self.admin, accepted)
        result = commands.submit(self.admin, None, 'batch', request)
        self.assertEqual(commands.submit(self.admin, None, 'batch', request)['id'], result['id'])
        self.assertEqual(len(s.history()), 2)
        docs = []
        with patch(
            'dataforge.models.client.api_call',
            side_effect=[
                (dict(content=v), dict(prompt_tokens=6, completion_tokens=1))
                for v in ('bad', 'hidden-answer')
            ],
        ) as api:
            for entry in result['experiments']:
                exp = s.get('experiments', entry['id'])
                docs.append(exp)
                self.assertNotIn('private-system', json.dumps(experiments.public_experiment(exp, True)))
                self.assertEqual(exp['manifest']['protocol'], 'custom-text-prompt-v1')
                ds = exp['manifest']['datasets'][0]
                row = engine.run_trial(exp, exp['models'][0], ds, ds['tasks'][0], 0, lambda _: None)
                self.assertEqual(row['status'], 'completed', row.get('error'))
                s.patch('experiments', exp['id'], dict(status='completed', results=[row]))
            self.assertEqual(
                [c.args[1][0]['content'] for c in api.call_args_list],
                ['private-system-one', 'private-system-two'],
            )
            self.assertNotIn('hidden-answer', json.dumps([c.args[1] for c in api.call_args_list]))
        self.assertEqual(docs[0]['models'], docs[1]['models'])
        self.assertEqual(s.batch_calls(docs[0]), 2)
        self.assertNotEqual(docs[0]['protocol_hash'], docs[1]['protocol_hash'])
        report = prompts.compare(self.admin, docs[0]['id'])
        self.assertEqual(report['gains'], 1)
        self.assertEqual(report['losses'], 0)
        self.assertNotIn('private-system', json.dumps(report))

    def test_changed_source_or_missing_consent_cannot_enqueue(self):
        from dataforge.evaluation import prompts

        body = self.versions()
        with self.assertRaises(ValueError):
            prompts.preview(self.admin, dict(body, max_batch_calls=1))
        with self.assertRaises(ValueError):
            prompts.preview(self.admin, dict(body, versions=[body['versions'][0]] * 2))
        p = prompts.preview(self.admin, body)
        request = dict(body, snapshot=p['snapshot'], submission_id='c' * 32)
        with self.assertRaises(ValueError):
            prompts.confirm(self.admin, request)
        s.patch('models', 'm', dict(version='changed'))
        with self.assertRaises(ValueError):
            prompts.confirm(self.admin, dict(request, confirm=True))
        s.patch('datasets', 'ds', dict(source='dab-official'))
        with self.assertRaises(ValueError):
            prompts.preview(self.admin, body)
        self.assertEqual(s.history(), [])
