"""Worker checks that run with just the standard library."""

import unittest
from types import SimpleNamespace

from maintenance import sft_worker as worker


class Encoding(unittest.TestCase):
    def setUp(self):
        self.rows = [
            dict(role='system', content=10),
            dict(role='user', content=11),
            dict(role='assistant', content=12),
            dict(role='user', content=13),
            dict(role='assistant', content=14),
        ]

    @staticmethod
    def tokenizer(*, marker=True, drift=False):
        def render(rows, tokenize, add_generation_prompt):
            ids = []
            for row in rows:
                ids.extend([{'user': 1, 'assistant': 2, 'system': 3}[row['role']], row['content'], 4])
            if add_generation_prompt and marker:
                ids.append(2)
            if drift and add_generation_prompt:
                ids[1] += 1
            return ids

        return SimpleNamespace(
            apply_chat_template=render, all_special_ids=[1, 2, 3, 4, 5], eos_token_id=4, unk_token_id=5
        )

    def test_two_turns_only_learn_answers_and_end_tokens(self):
        ids, labels, prefix, gold = worker.encode(self.tokenizer(), self.rows, 15)
        self.assertEqual(len(ids), 15)
        self.assertEqual([v for v in labels if v != worker.IGNORE], [12, 4, 14, 4])
        self.assertEqual(prefix, ids[:-2])
        self.assertNotIn(14, prefix)
        self.assertEqual(gold, [14, 4])

    def test_prompt_without_assistant_boundary_or_mismatched_prefix(self):
        for tok in (self.tokenizer(marker=False), self.tokenizer(drift=True)):
            with self.assertRaises(ValueError):
                worker.encode(tok, self.rows, 64)

    def test_inference_requires_exact_route_and_bounded_single_turn(self):
        tok = self.tokenizer()
        data = dict(role='base', message='probe')
        self.assertEqual(worker.prompt(tok, data, 64), [1, 'probe', 4, 2])
        for item in [
            dict(data, role='candidate'),
            dict(data, command='train'),
            dict(data, message=' '),
            dict(data, message=4),
            dict(data, message='a' * 4097),
        ]:
            self.assertRaises(ValueError, worker.prompt, tok, item, 64)
        self.assertRaises(ValueError, worker.prompt, tok, data, 35)
        self.assertRaises(ValueError, worker.prompt, self.tokenizer(marker=False), data, 64)

    def test_overflow_or_missing_target_rejected(self):
        with self.assertRaises(ValueError):
            worker.encode(self.tokenizer(), self.rows, 14)
        self.rows[-1]['content'] = 5
        with self.assertRaises(ValueError):
            worker.encode(self.tokenizer(), self.rows, 64)
