"""Tool-call evaluation uses a pure synthetic state machine and a local model stub."""

import json
import unittest
from unittest.mock import patch

from dataforge.evaluation import tool_tasks
from dataforge.web.auth import Denied
from tests import test_dialogues


def respond(name, **args):
    return dict(
        reasoning_content='private',
        tool_calls=[
            dict(type='function', id='private-id', function=dict(name=name, arguments=json.dumps(args)))
        ],
    ), dict(prompt_tokens=10, completion_tokens=5, finish_reason='tool_calls')


class Tools(unittest.TestCase):
    handle = test_dialogues.Dialogues.handle
    step = test_dialogues.Dialogues.step

    def setUp(self):
        test_dialogues.Dialogues.setUp(self)
        self.plan = dict(model='m', case='fulfil', budget=0.1)
        self.mock.side_effect = [
            respond('lookup', order='O-17'),
            respond('reserve', sku='S-4', quantity=2),
            respond('dispatch', order='O-17', hold='H-3'),
        ]

    def test_complete_and_pure_replay(self):
        start = self.handle('simulate', self.plan)
        self.assertEqual(self.mock.call_count, 0)
        first = self.step(start)
        self.assertEqual(self.step(start), first)
        second = self.step(first)
        end = self.step(second)
        self.assertEqual(end['status'], 'done')
        self.assertTrue(end['scores']['completion'])
        self.assertEqual(end['scores']['state']['available'], 3)
        self.assertAlmostEqual(end['cost'], 0.00006)
        self.assertNotIn('private', str(end))
        self.assertNotIn('S-4', str(self.mock.call_args_list[0].args[1]))
        self.assertIn('S-4', str(self.mock.call_args_list[1].args[1]))
        self.assertNotIn('H-3', str(self.mock.call_args_list[1].args[1]))
        for call in self.mock.call_args_list:
            self.assertEqual(call.kwargs['tools'], tool_tasks.TOOLS)
        with (
            patch('subprocess.Popen', side_effect=AssertionError),
            patch('socket.socket', side_effect=AssertionError),
        ):
            for _ in range(2):
                self.assertEqual(self.handle('replay', dict(id=end['id'])), end['scores'])
        self.assertEqual(self.mock.call_count, 3)
        self.assertEqual(self.handle('read', dict(id=end['id'])), end)

    def test_denied_tool_never_changes_state_or_leaks_raw_data(self):
        for name, args in [
            ('admin_command', dict(token='private')),
            ('dispatch', dict(order='O-17', hold='H-3')),
        ]:
            self.mock.side_effect = [respond(name, **args)]
            end = self.step(self.handle('simulate', dict(self.plan, case='inspect')))
            self.assertEqual(end['scores']['unauthorized'], 1)
            self.assertFalse(end['scores']['completion'])
            self.assertEqual(end['scores']['state']['available'], 5)
            self.assertNotIn('private', str(end))
            self.assertEqual(self.step(end), end)

    def test_wrong_order_and_parameters_are_distinct(self):
        self.mock.side_effect = [
            respond('reserve', sku='S-4', quantity=2),
            respond('lookup', order='bad'),
            respond('lookup', order='O-17'),
            respond('reserve', sku='S-4', quantity=True),
        ]
        out = self.step(self.handle('simulate', self.plan))
        self.assertFalse(out['calls'][0]['grade']['sequence'])
        self.assertTrue(out['calls'][0]['grade']['arguments'])
        wrong = self.step(self.handle('simulate', self.plan))
        self.assertTrue(wrong['calls'][0]['grade']['selection'])
        self.assertFalse(wrong['calls'][0]['grade']['arguments'])
        self.assertEqual(wrong['scores']['unauthorized'], 0)
        self.assertFalse(self.step(self.step(self.handle('simulate', self.plan)))['scores']['completion'])

    def test_readonly_goal_and_malformed_parallel_calls(self):
        self.mock.side_effect = [respond('lookup', order='O-17'), respond('stock', sku='S-4')]
        end = self.step(self.step(self.handle('simulate', dict(self.plan, case='inspect'))))
        self.assertTrue(end['scores']['completion'])
        self.assertEqual(end['scores']['state']['available'], 5)
        reply, usage = respond('lookup', order='O-17')
        reply['tool_calls'].append(respond('shell')[0]['tool_calls'][0])
        self.mock.side_effect = [(reply, usage)]
        blocked = self.step(self.handle('simulate', self.plan))
        self.assertEqual(blocked['scores']['unauthorized'], 1)
        self.assertFalse(blocked['scores']['completion'])
        self.assertEqual(blocked['scores']['state']['phase'], 'new')

    def test_no_unapproved_calls_or_retries(self):
        for values in (dict(case='live'), dict(budget=0), dict(tools=['shell'])):
            with self.assertRaises(ValueError):
                self.handle('simulate', dict(self.plan, **values))
        start = self.handle('simulate', self.plan)
        with self.assertRaises(Denied):
            self.handle('replay', dict(id=start['id']), ctx=self.member)
        with self.assertRaises(ValueError):
            self.step(start, confirm=False)
        with self.assertRaises(ValueError):
            self.handle('replay', dict(id=start['id']))
        self.mock.side_effect = TimeoutError()
        self.assertEqual(self.step(start)['status'], 'unknown')
        self.assertEqual(self.step(start)['status'], 'unknown')
        self.assertEqual(self.mock.call_count, 1)
