"""Run with `python -m tests.test_trial_progress` to time per-result aggregation."""

import json
import random
import sqlite3
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from dataforge import storage as s
from dataforge.evaluation import engine, experiments
from dataforge.evaluation.grading import TrialProgress, stats
from dataforge.reports import trials
from tests.fixtures import experiment


def sample(count):
    rng = random.Random(417)
    for index in range(count):
        status = rng.choice(('completed', 'completed', 'failed', 'cancelled', 'budget_stop'))
        yield {
            'dataset_id': str(rng.randrange(5)),
            'task_id': str(rng.randrange(80)),
            'model_id': str(rng.randrange(3)),
            'repeat': index % 5,
            'passed': None if status in ('cancelled', 'budget_stop') else rng.choice((True, False)),
            'status': status,
            'official_passed': rng.choice((True, False, None)),
            'validation_error': 'invalid' if index % 13 == 0 else None,
            'tokens': rng.randrange(1000),
            'seconds': rng.random() * 100,
            'cost': None if index == count // 2 else rng.choice((0, rng.random() / 1000)),
            'usage_known': index != count // 3,
        }


def measure(count):
    rows = list(sample(count))
    start = time.perf_counter()
    history = []
    full = []
    for row in rows:
        history.append(row)
        full.append(stats(history))
    middle = time.perf_counter()
    progress = TrialProgress()
    incremental = [progress.add(row) for row in rows]
    end = time.perf_counter()
    if incremental != full:
        raise AssertionError('Incremental scores diverged from full statistics')
    print(f'{count:5d} rows   full {middle - start:.4f}s   incremental {end - middle:.4f}s')


def measure_reads(count=2000):
    # Count rows returned to Python by SELECTs on the trials table, not SQL
    # statements or disk pages. Use the same compact JSON encoding throughout.
    original = s.connect
    reads = []

    @contextmanager
    def counted():
        with original() as db:
            reading = False

            def query(sql):
                nonlocal reading
                reading = 'FROM trials' in sql

            def track(cursor, row):
                if reading:
                    reads.append(1)
                return sqlite3.Row(cursor, row)

            db.set_trace_callback(query)
            db.row_factory = track
            yield db

    def size(payload):
        return len(json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode())

    with tempfile.TemporaryDirectory() as tmp, patch.object(s, 'DATA', Path(tmp)):
        s.init()
        exp = experiment('bench', ('a',), (count // 2,), repeats=2)
        rows = exp.pop('results')
        exp['stats'] = stats(rows)
        s.put('experiments', exp)
        with s.connect() as db:
            for i, row in enumerate(rows):
                row.update(id=str(i), trace=[{'event': 'model', 'content': 'x' * 4096}])
                db.execute(
                    'INSERT INTO trials VALUES (?,?,?,?,?,?)',
                    (
                        exp['id'],
                        row['dataset_id'],
                        row['task_id'],
                        row['model_id'],
                        row['repeat'],
                        json.dumps(row),
                    ),
                )
        with patch.object(s, 'connect', counted):
            before = size(experiments.public_experiment(s.get('experiments', 'bench'), True))
            before += size(engine.compare(s.get('experiments', 'bench')))
            old_count = len(reads)
            reads.clear()
            first = size(trials.progress('bench'))
            first_count = len(reads)
            reads.clear()
            second = size(trials.progress('bench', count))
            return [(old_count, before), (first_count, first), (len(reads), second)]


class TrialProgressTest(unittest.TestCase):
    def test_reads_once_then_skips_unchanged_trials(self):
        old, first, same = measure_reads(40)
        self.assertEqual([old[0], first[0], same[0]], [80, 40, 0])
        self.assertLess(first[1], old[1])
        self.assertLess(same[1], first[1])

    def test_each_snapshot_and_resume(self):
        rows = list(sample(500))
        tracker = TrialProgress()
        self.assertEqual(tracker.snapshot(), stats([]))
        snapshots = []
        for i, row in enumerate(rows):
            if i in (1, 43, 134, 224, 270, 489):
                tracker = TrialProgress(rows[:i])
                self.assertEqual(tracker.snapshot(), stats(rows[:i]))
            snapshots.append(tracker.add(row))
        # A saved snapshot must not change on subsequent updates.
        for i, snapshot in enumerate(snapshots, 1):
            self.assertEqual(snapshot, stats(rows[:i]))

    def test_weighting_and_unknown_cost(self):
        tracker = TrialProgress()
        self.assertIsNone(tracker.add({'passed': None, 'status': 'cancelled', 'cost': 0})['pass1'])
        for value in [True, True, False]:
            tracker.add({'passed': value, 'dataset_id': 'd', 'task_id': 't', 'cost': 0})
        tracker.add({'passed': False, 'dataset_id': 'd', 'task_id': 'u', 'cost': 0})
        score = tracker.add({'passed': True, 'dataset_id': 'e', 'task_id': 't', 'cost': 0})
        self.assertEqual(score['pass1'], (1 / 3 + 1) / 2)
        self.assertEqual(score['cost'], 0)
        tracker.add({'budget_stop': 'batch_calls', 'cost': None, 'usage_known': False})
        final = tracker.add({'status': 'failed', 'seconds': 1, 'cost': 0.001})
        self.assertEqual(final['pass1'], score['pass1'])
        self.assertIsNone(final['cost'])
        self.assertFalse(final['usage_known'])


if __name__ == '__main__':
    for size in (500, 1000, 2000):
        measure(size)
    print('Rows and bytes (prior two endpoints, initial progress, unchanged progress)', measure_reads())
