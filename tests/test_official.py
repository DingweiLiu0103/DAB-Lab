"""Official source integrity, validator parity, and grading failure semantics."""

import copy
import hashlib
import io
import json
import os
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from dataforge import storage as s
from dataforge.datasets import official_dab as official
from dataforge.evaluation import engine, grading
from dataforge.models import client


def task(task_id, dataset='stockindex'):
    return {
        'id': task_id,
        'question': json.loads(
            official.source_path(f'query_{dataset}/{task_id}/query.json').read_text(encoding='utf-8')
        ),
        'official_ref': {'commit': official.PINNED_COMMIT, 'dataset': dataset, 'task': task_id},
    }


class OfficialTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(s, "DATA", root))
        self.enterContext(patch.object(official, "DATA_ROOT", root / "data"))
        s.seed()

    def test_all_pinned_files_match_git_blobs(self):
        lock = official.verify_sources()
        self.assertEqual(lock['commit'], official.PINNED_COMMIT)
        self.assertEqual(len(lock['catalog']), 104)
        self.assertEqual(len({x['path'].split('/')[0] for x in lock['catalog']}), 17)
        self.assertEqual(len(official.data_entries()), 2)

    def test_catalog_covers_all_tasks_and_data_files(self):
        rows = official.catalog()
        self.assertEqual(len(rows), 17)
        self.assertEqual(sum(r['tasks'] for r in rows), 104)
        self.assertEqual(
            {r['name'] for r in rows if not r['external']},
            {'stockindex', 'DEPS_DEV_V1', 'GITHUB_REPOS', 'stockmarket', 'music_brainz_20k'},
        )
        files = [e for r in rows for e in official.data_entries(r['name'])]
        self.assertEqual(len({e['path'] for e in files}), 46)
        self.assertEqual(sum('sha256' in e for e in files), 36)
        self.assertEqual(sum('git_blob_sha' in e for e in files), 10)
        for r in rows:
            self.assertEqual(r['tasks'], len(r['task_ids']))
            self.assertEqual(r['bytes'], sum(e['size'] for e in official.data_entries(r['name'])))
            self.assertEqual(bool(r['external']), bool(r['prerequisites']))
        with self.assertRaises(ValueError):
            official.data_entries('../stockindex')

    def test_picker_includes_all_public_questions_without_downloads(self):
        with tempfile.TemporaryDirectory() as td, patch.object(official, 'DATA_ROOT', Path(td)):
            rows = official.status()['datasets']
            self.assertFalse(any(d['prepared'] for d in rows))
            self.assertEqual(sum(len(d['questions']) for d in rows), 104)
            for dataset in rows:
                self.assertEqual([q['id'] for q in dataset['questions']], dataset['task_ids'])
                for q in dataset['questions']:
                    self.assertEqual(set(q), {'id', 'question', 'tags'})
                    self.assertTrue(q['question'].strip())
                    self.assertIn(dataset['name'], q['tags'])
            rows[0]['questions'][0]['tags'].clear()
            self.assertTrue(official.catalog()[0]['questions'][0]['tags'])

    def test_every_official_validator_runs_with_an_unrelated_answer(self):
        def check(entry):
            dataset, ident, _ = entry['path'].split('/')
            result = official.evaluate(task(ident, dataset.removeprefix('query_')), 'unrelated placeholder')
            return entry['path'], result

        with ThreadPoolExecutor(max_workers=3) as pool:
            for path, result in pool.map(check, official.load_lock()['catalog']):
                with self.subTest(path=path):
                    self.assertFalse(result['is_valid'])
                    self.assertNotIn('ground_truth', result)
                    self.assertEqual(result['validator_path'], path.replace('query.json', 'validate.py'))

    def test_music_numeric_and_text_variants(self):
        for i, answer in enumerate(['USD 1,059.46', 'Amazon   Music', 'Zo gaat het leven aan je voor'], 1):
            with self.subTest(task=i):
                self.assertTrue(
                    official.evaluate(task('query' + str(i), 'music_brainz_20k'), answer)['is_valid']
                )

    def test_multiple_dataset_specs_preserve_prompts_and_reject_swapped_tasks(self):
        with (
            tempfile.TemporaryDirectory() as td,
            patch.object(official, 'DATA_ROOT', Path(td)),
            patch.object(official, 'verify_data'),
        ):
            music = official.build_dataset(dataset='music_brainz_20k')
            stock = official.build_dataset()
            self.assertEqual(set(music['databases']), {'tracks_database', 'sales_database'})
            self.assertIn('多库查询', music['tasks'][0]['tags'])
            self.assertNotIn('expected', music['tasks'][0])
            self.assertIn('HINTS:', music['description'])
            no_hints = official.build_dataset(dataset='music_brainz_20k', hints=False)
            self.assertNotIn('HINTS:', no_hints['description'])
            self.assertNotEqual(no_hints['id'], music['id'])
            selected = copy.deepcopy(music)
            selected['tasks'] = selected['tasks'][:1]
            official.verify_dataset(selected)
            selected['tasks'][0] = stock['tasks'][0]
            with self.assertRaises(ValueError):
                official.verify_dataset(selected)

    def test_external_database_checks_and_download_only(self):
        env = {'DATAFORGE_POSTGRES_DSN': '', 'DATAFORGE_MONGO_URI': ''}
        with (
            patch.dict(os.environ, env),
            patch.object(official, '_download', return_value=None) as download,
            patch.object(s, 'put') as put,
        ):
            with self.assertRaisesRegex(ValueError, 'DATAFORGE_POSTGRES_DSN'):
                official.prepare(dataset='bookreview')
            with self.assertRaisesRegex(ValueError, 'DATAFORGE_MONGO_URI'):
                official.prepare(dataset='agnews')
            download.assert_not_called()
            info = official.prepare(dataset='bookreview', download_only=True)
            self.assertIn('bookreview_db', info['prerequisites'][0])
            self.assertEqual(download.call_count, 2)
            put.assert_not_called()
        with (
            patch.dict(os.environ, {'DATAFORGE_POSTGRES_DSN': 'test-placeholder'}),
            patch.object(official, 'verify_data'),
        ):
            with patch('dataforge.datasets.databases.schema', return_value={'books_database': {'rows': []}}):
                with self.assertRaisesRegex(ValueError, 'bookreview_db'):
                    official.build_dataset(dataset='bookreview')
            with patch(
                'dataforge.datasets.databases.schema',
                return_value={'books_database': {'rows': [['public', 'books']]}},
            ):
                spec = official.build_dataset(dataset='bookreview')
            self.assertEqual(
                spec['databases']['books_database'], {'type': 'postgres', 'db_name': 'bookreview_db'}
            )
            self.assertNotIn('test-placeholder', json.dumps(spec))

    def test_download_verifies_both_official_channels_before_replacing(self):
        blob = b'fixture'
        checks = [
            {'sha256': hashlib.sha256(blob).hexdigest()},
            {'git_blob_sha': hashlib.sha1(b'blob 7\0' + blob).hexdigest()},
        ]
        for checksum in checks:
            with (
                self.subTest(checksum=checksum),
                tempfile.TemporaryDirectory() as td,
                patch.object(official, 'DATA_ROOT', Path(td)),
            ):
                entry = {'path': 'query_example/query_dataset/demo.db', 'size': len(blob), **checksum}
                target = official.data_path(entry)
                target.parent.mkdir(parents=True)
                target.write_bytes(b'old')
                with patch(
                    'urllib.request.urlopen', side_effect=[io.BytesIO(b'changed'), io.BytesIO(blob + b'!')]
                ):
                    with self.assertRaises(ValueError):
                        official._download(entry, lambda _: None)
                self.assertEqual(target.read_bytes(), b'old')
                with patch('urllib.request.urlopen', return_value=io.BytesIO(blob)) as fetch:
                    receipt = official._download(entry, lambda _: None)
                    self.assertEqual(receipt['sha256'], hashlib.sha256(blob).hexdigest())
                    self.assertIsNone(official._download(entry, lambda _: None))
                    fetch.assert_called_once()
                self.assertEqual(target.read_bytes(), blob)

    def test_lock_change_fails_even_if_pinned_commit_matches(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lock = official.load_lock()
            lock['files'][0]['sha256'] = '0' * 64
            (root / 'lock.json').write_text(json.dumps(lock), encoding='utf-8')
            with patch.object(official, 'OFFICIAL_ROOT', root):
                with self.assertRaises(ValueError):
                    official.load_lock()

    def test_actual_official_validators_positive_negative_and_empty(self):
        positive = {
            'query1': '399001.SZ',
            'query2': 'IXIC',
            'query3': 'IXIC: United States; NSEI: India; 399001.SZ: China; GDAXI: Germany; TWII: Taiwan',
        }
        for ident, answer in positive.items():
            with self.subTest(task=ident):
                yes = official.evaluate(task(ident), answer)
                no = official.evaluate(task(ident), 'No relevant answer.')
                empty = official.evaluate(task(ident), '', reason='timeout')
                self.assertTrue(yes['is_valid'])
                self.assertFalse(no['is_valid'])
                self.assertFalse(empty['is_valid'])
                self.assertNotIn('ground_truth', yes)
                self.assertEqual(empty['reason'], 'timeout')

    def test_official_first_200_char_rule_is_preserved(self):
        self.assertFalse(official.evaluate(task('query1'), 'x' * 201 + '399001.SZ')['is_valid'])

    def test_json_answer_serialization_is_explicit(self):
        value = [{'index': 'IXIC', 'country': 'United States'}]
        self.assertEqual(official.answer_text(value), json.dumps(value, ensure_ascii=False))
        self.assertEqual(official.answer_text('IXIC'), 'IXIC')

    def test_unreviewed_validator_rejected(self):
        modified = task('query1')
        modified['official_ref']['task'] = '../../other'
        with self.assertRaises(ValueError):
            official.evaluate(modified, 'anything')

    def test_tampered_source_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            shutil.copytree(official.OFFICIAL_ROOT, root / 'official')
            target = root / 'official' / 'source' / 'query_stockindex' / 'query1' / 'validate.py'
            target.write_text('def validate(x): return True, "changed"', encoding='utf-8')
            with (
                patch.object(official, 'OFFICIAL_ROOT', root / 'official'),
                patch.object(official, 'SOURCE_ROOT', root / 'official' / 'source'),
            ):
                with self.assertRaises(ValueError):
                    official.verify_sources()

    def test_validation_failure_not_counted_as_model_failure(self):
        with patch.object(official, 'evaluate', side_effect=TimeoutError('validator timeout')):
            result = grading.grade_result(
                {'source': 'dab-official'}, task('query1'), '399001.SZ', 'completed'
            )
        self.assertIsNone(result['passed'])
        self.assertIsNone(result['official_passed'])
        self.assertIn('validator timeout', result['validation_error'])
        self.assertEqual(
            grading.stats([{'dataset_id': 'd', 'task_id': 'q', **result}])['validation_errors'], 1
        )

    def test_failed_model_is_official_nonpass_cancel_is_unscored(self):
        failed = grading.grade_result(
            {'source': 'dab-official'}, task('query1'), None, 'failed', 'model timeout'
        )
        cancelled = grading.grade_result({'source': 'dab-official'}, task('query1'), None, 'cancelled')
        self.assertFalse(failed['passed'])
        self.assertFalse(failed['official_passed'])
        self.assertIsNone(cancelled['passed'])

    def test_gold_and_validator_content_do_not_enter_model_prompt(self):
        ds = s.get('datasets', 'demo-retail')
        ds['source'] = 'dab-official'
        t = task('query1')
        model = s.get('models', 'default')
        model['secret'] = s.protect('test-key')
        exp = {
            'id': s.uid(),
            'cancel_requested': False,
            'config': {
                'architecture': 'react',
                'max_steps': 2,
                'temperature': 0,
                'max_tokens': 128,
                'trial_timeout': 30,
            },
        }
        s.put('experiments', exp)
        captured = []

        def fake(model, messages, *args, **kwargs):
            captured.append(json.dumps(messages))
            return {
                'role': 'assistant',
                'content': None,
                'tool_calls': [
                    {
                        'id': 'c1',
                        'type': 'function',
                        'function': {
                            'name': 'return_answer',
                            'arguments': json.dumps({'answer': '399001.SZ'}),
                        },
                    }
                ],
            }, {}

        try:
            with patch.object(client, 'api_call', side_effect=fake):
                result = engine.run_trial(exp, model, ds, t, 0, lambda trace: None)
        finally:
            with s.connect() as db:
                db.execute('DELETE FROM objects WHERE kind=? AND id=?', ('experiments', exp['id']))
        self.assertTrue(result['official_passed'])
        self.assertTrue(result['strict_passed'])
        self.assertNotIn('399001.SZ', captured[0])
        self.assertNotIn('ground_truth', captured[0])
        self.assertNotIn('validate.py', captured[0])


if __name__ == '__main__':
    unittest.main()
