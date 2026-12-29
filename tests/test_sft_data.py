"""Local dialogue split rehearsal with synthetic inputs only."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from maintenance import sft_data


class Splits(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.paths = [self.root / (key + '.jsonl') for key in sft_data.PARTS]
        for n in range(3):
            self.write(n, self.row(f'prompt-{n}', f'doc-{n}'))

    def row(self, prompt, group, answer='secret-answer'):
        return dict(
            group_id=group,
            messages=[dict(role='user', content=prompt), dict(role='assistant', content=answer)],
        )

    def write(self, index, *rows):
        self.paths[index].write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf8')

    def test_fingerprint_redaction_and_dedup(self):
        rows, report = sft_data.inspect(self.paths)
        self.assertEqual(len(rows['train']), 1)
        self.assertNotIn('prompt-', str(report))
        self.assertNotIn('secret-answer', str(report))
        self.assertNotIn(str(self.root), str(report))
        self.assertEqual(sft_data.inspect(self.paths)[1], report)
        example = self.row('昨天的订单', 'doc-1')
        self.write(1, example, example)
        changed = sft_data.inspect(self.paths)[1]
        self.assertEqual(changed['validation']['duplicates'], 1)
        self.assertEqual(changed['train'], report['train'])
        self.assertNotEqual(changed['validation']['sha256'], report['validation']['sha256'])

    def test_no_shared_origin_or_prompt_across_partitions(self):
        for row in (self.row('independent', 'doc-0'), self.row('  PROMPT-0  ', 'doc-x', 'different')):
            self.write(2, row)
            with self.assertRaisesRegex(ValueError, '跨分区'):
                sft_data.inspect(self.paths)
        self.write(0, self.row('one', 'doc-0'), self.row('one', 'doc-0', 'other'))
        with self.assertRaisesRegex(ValueError, '冲突'):
            sft_data.inspect(self.paths)

    def test_reject_partial_and_malformed_conversations_without_echo(self):
        good = self.row('x', 'doc')
        for row in [
            dict(good, code='x'),
            dict(good, messages=good['messages'][:1]),
            dict(good, group_id=''),
            dict(good, messages=good['messages'][::-1]),
            self.row('x', 'doc', '  '),
            self.row('x' * 5000, 'doc'),
        ]:
            self.write(0, row)
            with self.assertRaises(ValueError) as error:
                sft_data.inspect(self.paths)
            self.assertNotIn('secret-answer', str(error.exception))
        for raw in (b'', b'{"messages":[],"messages":[]}\n', b'\xff', b'[]\n'):
            self.paths[0].write_bytes(raw)
            with self.assertRaises(ValueError):
                sft_data.inspect(self.paths)

    def test_jsonl_preserves_unicode_separators_and_rejects_invalid_groups(self):
        sample = self.row('first\u2028second\u0085third\nfourth', 'doc')
        self.paths[0].write_bytes((json.dumps(sample, ensure_ascii=False) + '\r\n').encode())
        self.assertEqual(sft_data.inspect(self.paths)[0]['train'], [sample['messages']])
        for group in ('bad\ud800', 'bad\x00'):
            self.write(0, self.row('text', group))
            with self.assertRaisesRegex(ValueError, 'train 第 1 行'):
                sft_data.inspect(self.paths)

    def test_cli_exposes_only_summary_or_location(self):
        cmd = [sys.executable, '-m', 'maintenance.sft_data']
        for key, path in zip(sft_data.PARTS, self.paths, strict=True):
            cmd.extend(['--' + key, str(path)])
        for status in (0, 2):
            if status:
                self.write(2, self.row('ok', 'doc-2'), self.row('prompt-0', 'secret-group'))
            result = subprocess.run(cmd, capture_output=True, timeout=20)
            self.assertEqual(result.returncode, status)
            for secret in (b'prompt-', b'secret-', str(self.root).encode()):
                self.assertNotIn(secret, result.stdout + result.stderr)
            if status:
                self.assertFalse(result.stdout)
                self.assertIn(b'test ', result.stderr)
            else:
                self.assertEqual(json.loads(result.stdout), sft_data.inspect(self.paths)[1])

    def test_multiturn_targets_and_partial_prompt_overlap(self):
        row = self.row('hello', 'doc')
        row['messages'].insert(0, dict(role='system', content='Do not copy'))
        row['messages'].extend(self.row('next', 'doc', 'done')['messages'])
        self.write(0, row)
        rows, report = sft_data.inspect(self.paths)
        self.assertEqual(report['train']['targets'], 2)
        self.assertEqual(len(rows['train']), 1)
        self.write(2, self.row('next', 'holdout'))
        with self.assertRaisesRegex(ValueError, '跨分区'):
            sft_data.inspect(self.paths)
