"""Offline tests for the complete catalog, staged queue and resumable data transfer."""

import hashlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from dataforge import storage as s
from dataforge.datasets import official_dab as dab
from dataforge.evaluation import engine, experiments
from provision import fetch, managed
from provision.postgres import execute_dump


class Response(io.BytesIO):
    status = 206

    def __init__(self, data, range_value):
        super().__init__(data)
        self.headers = {'Content-Range': range_value}


class ProvisionTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.enterContext(patch.object(dab, 'DATA_ROOT', self.root))
        self.enterContext(patch.object(s, 'DATA', self.root))
        self.enterContext(patch.object(fetch, 'BLOCK', 4))
        self.enterContext(patch.object(fetch.time, 'sleep'))
        self.payload = b'abcdefgh'
        self.item = {
            'path': 'query_example/query_dataset/db.sqlite',
            'size': len(self.payload),
            'sha256': hashlib.sha256(self.payload).hexdigest(),
        }
        self.path = dab.data_path(self.item)
        self.folder = fetch.parts_dir(self.item)
        self.folder.mkdir(parents=True)

    def test_range_resume_and_file_integrity(self):
        (self.folder / '0.partial').write_bytes(self.payload[:2])
        with patch.object(
            fetch.urllib.request,
            'urlopen',
            side_effect=[Response(b'cd', 'bytes 2-3/8'), Response(b'efgh', 'bytes 4-7/8')],
        ) as opener:
            fetch.fetch_part(self.item, 0)
            fetch.fetch_part(self.item, 0)
            fetch.fetch_part(self.item, 4)
            self.assertEqual(opener.call_count, 2)
            self.assertEqual(opener.call_args_list[0].args[0].get_header('Range'), 'bytes=2-3')
        self.assertFalse(self.path.exists())
        fetch.assemble(self.item)
        self.assertTrue(dab._verify_file(self.path, self.item))
        self.assertFalse(self.folder.exists())

    def test_corrupt_data_cannot_replace_valid_file(self):
        self.path.write_bytes(self.payload)
        (self.folder / '0').write_bytes(b'bad!')
        (self.folder / '4').write_bytes(self.payload[4:])
        with self.assertRaises(ValueError):
            fetch.assemble(self.item)
        self.assertTrue(dab._verify_file(self.path, self.item))

    def test_range_mismatch_not_cached(self):
        with patch.object(
            fetch.urllib.request, 'urlopen', side_effect=lambda *a, **k: Response(b'abcd', 'bytes 4-7/8')
        ):
            with patch('builtins.print'), self.assertRaises(RuntimeError):
                fetch.fetch_part(self.item, 0)
        self.assertFalse((self.folder / '0').exists())

    def test_streams_imdb_csv_and_plain_text_copy_blocks(self):
        connection = MagicMock()
        stream = io.BytesIO(b"""SET client_encoding = 'UTF8';
COPY "title" ("id", "title") FROM stdin WITH (FORMAT CSV, DELIMITER E'\\t', NULL '\\N');
tt01\t"two
lines"
\\.
COPY public.t (x) FROM stdin;
row2
\\.
""")
        execute_dump(connection, stream)
        cursor = connection.cursor.return_value.__enter__.return_value
        streams = cursor.copy.return_value.__enter__.return_value.write.call_args_list
        self.assertEqual([c.args[0] for c in streams], [b'tt01\t"two\nlines"\n', b'row2\n'])
        self.assertEqual(connection.execute.call_count, 1)
        with self.assertRaisesRegex(RuntimeError, 'Unterminated'):
            execute_dump(connection, io.BytesIO(b'COPY t FROM stdin;\nmissing end\n'))

    def test_pinned_scope_matches_execution_and_detects_missing_git_file(self):
        with self.assertRaisesRegex(ValueError, 'Git'):
            dab.planned_catalog()
        with (
            patch.object(dab, '_verify_file', return_value=True),
            patch.object(dab, 'sha256', return_value='mock-digest'),
        ):
            ds, hashes = dab.planned_catalog()
        self.assertEqual(len(ds), 17)
        self.assertEqual(len({(d['id'], q['id']) for d in ds for q in d['tasks']}), 104)
        self.assertEqual(len(hashes), sum(len(d['databases']) for d in ds))
        exp = {
            'manifest': {'datasets': ds, 'database_fingerprints': hashes},
            'models': [{'id': 'model'}],
            'config': {'repeats': 1},
            'provision_all': True,
        }
        with patch.object(engine, 'ready_ids', return_value={ds[0]['id']}):
            with patch.object(engine, 'db_fingerprints', return_value={next(iter(hashes)): 'tampered'}):
                with self.assertRaisesRegex(ValueError, '指纹'):
                    engine.verified_block(exp, set())

    def test_recover_only_unfinished_groups(self):
        with patch.object(fetch, 'fetch', side_effect=[['PATENTS'], []]) as get, patch('builtins.print'):
            fetch.recover(['imdb', 'PATENTS'], 8)
        self.assertEqual([c.args for c in get.call_args_list], [(['imdb', 'PATENTS'], 8), (['PATENTS'], 4)])

    def test_no_implicit_model_calls_on_normal_start(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(managed.configure(self.root, ['start.py']))
            with (
                patch.object(managed, 'connect', return_value=True),
                patch.object(managed, 'monitor') as monitor,
            ):
                managed.begin((self.root, set()))
                monitor.assert_not_called()

    def test_repeated_launch_reuses_existing_batch(self):
        s.seed()
        name = 'Qwen4 · DAB 全量基线 · 104 题'
        s.put(
            'experiments',
            {'id': 'test', 'batch_name': name, 'models': [], 'status': 'running', 'provision_all': True},
        )
        with (
            patch.object(s, 'model_key', return_value='test-only'),
            patch.object(experiments, 'create_batch') as create,
        ):
            with patch('builtins.print'):
                self.assertEqual(managed.launch_baseline(), 'test')
                s.patch('experiments', 'test', {'status': 'cancelled'})
                self.assertEqual(managed.launch_baseline(), 'test')
            create.assert_not_called()


if __name__ == '__main__':
    unittest.main()
