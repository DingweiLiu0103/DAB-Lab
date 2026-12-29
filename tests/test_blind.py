"""Reviewer identities, the source record and unblinded labels stay out of open ballots."""

import json
import unittest
from unittest.mock import patch

from dataforge import storage as s
from dataforge.web.auth import Denied
from tests import test_projects as fixtures
from tests.test_judge import pair


class Blind(unittest.TestCase):
    write = fixtures.ProjectTests.write
    edit = fixtures.ProjectTests.edit
    view = fixtures.ProjectTests.view

    def setUp(self):
        fixtures.ProjectTests.setUp(self)
        self.edit('grant', username='alice', permissions=['evaluate'])
        self.edit('grant', username='bob', permissions=['evaluate'])
        self.original = pair()
        self.original['results'][0]['answer'] = 'alpha abc@example.com 13812345678'
        s.put('experiments', self.original)
        self.selection = dict(
            experiment='ex', first='trial-alpha', second='trial-beta', reviewers=['alice', 'bob']
        )

    def call(self, ctx, action, **kwargs):
        from dataforge.reports import blind

        scope = self.view(self.admin)['project']
        return blind.handle(
            ctx, dict(project_id=scope['id'], revision=scope['revision'], action=action, **kwargs)
        )

    def create(self):
        preview = self.call(self.admin, 'preview', **self.selection)
        with patch('dataforge.reports.blind.secrets.randbits', side_effect=[0, 1]):
            return self.call(self.admin, 'open', **self.selection, snapshot=preview['snapshot'])['id']

    def ballot(self, ctx):
        return self.call(ctx, 'list')['items'][0]

    def test_independent_order_no_identity_locked_and_revealed(self):
        key = self.create()
        a, b = self.ballot(self.alice), self.ballot(self.bob)
        self.assertEqual(a, self.ballot(self.alice))
        self.assertEqual(a['answers'], b['answers'][::-1])
        for text in (
            'alpha',
            'beta',
            'example.com',
            '13812345678',
            'private',
            'hidden-reference',
            'bob',
            'alice',
            'trial-',
        ):
            self.assertNotIn(text, json.dumps([a, b]))
        with self.assertRaises(Denied):
            self.call(self.admin, 'vote', id=key, choice='a')
        self.call(self.alice, 'vote', id=key, choice='a')
        self.assertTrue(self.ballot(self.alice)['locked'])
        self.assertEqual(self.ballot(self.bob), b)
        with self.assertRaises(ValueError):
            self.call(self.alice, 'vote', id=key, choice='b')
        with self.assertRaises(ValueError):
            self.call(self.admin, 'reveal', id=key)
        self.call(self.bob, 'vote', id=key, choice='b')
        self.assertNotIn('result', self.ballot(self.bob))
        self.call(self.admin, 'reveal', id=key)
        result = self.ballot(self.bob)['result']
        self.assertEqual(result['counts'], dict(a=0, b=2, tie=0, unknown=0))
        self.assertEqual(result['agreement'], 1)
        self.assertEqual(result['models'][1]['name'], 'alpha')
        self.assertEqual(s.get('experiments', 'ex'), self.original)

    def test_permissions_recheck_even_after_regrant(self):
        key = self.create()
        self.edit('revoke', username='bob')
        with self.assertRaises(Denied):
            self.ballot(self.bob)
        self.edit('grant', username='bob', permissions=['evaluate'])
        self.assertFalse(self.call(self.bob, 'list')['items'])
        with self.assertRaises(Denied):
            self.call(self.bob, 'vote', id=key, choice='b')
        self.call(self.alice, 'vote', id=key, choice='recuse')
        self.assertNotIn('answers', self.ballot(self.alice))
        with self.assertRaises(ValueError):
            self.call(self.admin, 'reveal', id=key)
        self.call(self.admin, 'remove', id=key)
        self.assertFalse(self.call(self.admin, 'list')['items'])

    def test_racing_ballots_have_one_effect(self):
        from concurrent.futures import ThreadPoolExecutor

        key = self.create()

        def cast(choice):
            try:
                self.call(self.alice, 'vote', id=key, choice=choice)
                return True
            except ValueError:
                return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(cast, ['a', 'b'])), 1)
        self.assertEqual(self.ballot(self.admin)['answered'], 1)

    def test_tie_abstention_and_cleanup(self):
        from dataforge.evaluation.experiments import delete_experiments

        key = self.create()
        self.call(self.alice, 'vote', id=key, choice='tie')
        self.call(self.bob, 'vote', id=key, choice='unknown')
        self.call(self.admin, 'reveal', id=key)
        result = self.ballot(self.admin)['result']
        self.assertIsNone(result['agreement'])
        self.assertEqual(result['counts']['unknown'], 1)
        delete_experiments(['ex'])
        self.assertFalse(self.call(self.alice, 'list')['items'])

    def test_owner_cannot_review_and_content_must_be_frozen(self):
        with self.assertRaises(Denied):
            self.call(self.bob, 'preview', **self.selection)
        preview = self.call(self.admin, 'preview', **self.selection)
        rows = self.original['results']
        rows[1]['answer'] = 'new'
        s.patch('experiments', 'ex', dict(results=rows))
        with self.assertRaises(ValueError):
            self.call(self.admin, 'open', snapshot=preview['snapshot'], **self.selection)
        rows[0]['owner'] = 'bob'
        s.patch('experiments', 'ex', dict(results=rows))
        with self.assertRaises(ValueError):
            self.call(self.admin, 'preview', **self.selection)
