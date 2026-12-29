"""Score a trial and aggregate scores, shared by live runs and offline verification."""

import json
import math
from fractions import Fraction

from dataforge.datasets import invoice, official_dab


def score(answer, task):
    if 'expected' not in task:
        return None
    expected = task['expected']
    kind = task.get(
        'validator',
        'numeric' if isinstance(expected, (int, float)) and not isinstance(expected, bool) else 'exact',
    )
    if kind == 'numeric':
        try:
            if isinstance(answer, bool):
                return False
            a = float(answer)
            b = float(expected)
            return (
                math.isfinite(a)
                and math.isfinite(b)
                and math.isclose(
                    a, b, rel_tol=float(task.get('rtol', 1e-6)), abs_tol=float(task.get('atol', 1e-8))
                )
            )
        except (ValueError, TypeError, OverflowError):
            return False
    if kind == 'json':
        # Canonical JSON also distinguishes booleans from the numbers 0 and 1.
        return json.dumps(answer, sort_keys=True, ensure_ascii=False) == json.dumps(
            expected, sort_keys=True, ensure_ascii=False
        )
    if kind == 'set':
        if not isinstance(answer, list) or not isinstance(expected, list):
            return False
        return {json.dumps(x, sort_keys=True, ensure_ascii=False) for x in answer} == {
            json.dumps(x, sort_keys=True, ensure_ascii=False) for x in expected
        }
    if isinstance(answer, str) and isinstance(expected, str):
        return answer.strip() == expected.strip()
    return type(answer) is type(expected) and answer == expected


def performance(results):
    """Use the same elapsed experiment time for models sharing a worker pool."""
    blocks = {}
    models = {}
    for row in results:
        if 'timing_block' not in row:
            return {}
        block = row['timing_block']
        blocks[block] = max(blocks.get(block, 0), row['block_elapsed'])
        models.setdefault(row['model_id'], []).append(row)
    elapsed = sum(blocks.values())
    if not elapsed:
        return {}
    summary = {}
    for ident, rows in models.items():
        events, delays = [], []
        failures = 0
        for row in rows:
            block = row['timing_block']
            for start, end, ok in row['request_intervals']:
                events.extend(((block, start, 1), (block, end, -1)))
                if ok:
                    delays.append(end - start)
                else:
                    failures += 1
        active = peak = 0
        for _, _, change in sorted(events):
            active += change
            peak = max(peak, active)
        delays.sort()
        n = len(delays)
        known = n and all(r.get('usage_known') for r in rows)
        inputs = sum(r['usage']['prompt_tokens'] for r in rows) if known else None
        outputs = sum(r['usage']['completion_tokens'] for r in rows) if known else None
        summary[ident] = {
            'input_tokens': inputs,
            'output_tokens': outputs,
            'output_tps': round(outputs / elapsed, 2) if known else None,
            'elapsed': round(elapsed, 3),
            'peak': peak,
            'success': n,
            'failed': failures,
            'rps': round(n / elapsed, 3),
            'trials_per_second': round(sum(r['status'] != 'cancelled' for r in rows) / elapsed, 3),
            'mean_ms': round(sum(delays) * 1000 / n, 1) if n else None,
            'p95_ms': round(delays[math.ceil(n * 0.95) - 1] * 1000, 1) if n else None,
        }
    return summary


def stats(results):
    scored = [r for r in results if r.get('passed') is not None]
    grouped = {}
    for r in scored:
        grouped.setdefault(r['dataset_id'], {}).setdefault(r['task_id'], []).append(int(r['passed']))
    dataset_scores = {
        d: sum(sum(v) / len(v) for v in tasks.values()) / len(tasks) for d, tasks in grouped.items()
    }
    return {
        'completed': len(results),
        'scored': len(scored),
        'passed': sum(int(r['passed']) for r in scored),
        'official_scored': sum(r.get('official_passed') is not None for r in results),
        'validation_errors': sum(bool(r.get('validation_error')) for r in results),
        'pass1': sum(dataset_scores.values()) / len(dataset_scores) if dataset_scores else None,
        'by_dataset': dataset_scores,
        'tokens': sum(r.get('tokens', 0) for r in results),
        'usage_known': all(r.get('usage_known', True) for r in results),
        'seconds': sum(r.get('seconds', 0) for r in results),
        'cost': sum(r.get('cost') or 0 for r in results)
        if results and all(r.get('cost') is not None for r in results)
        else None,
    }


class TrialProgress:
    """One writer per run block. Rebuild once from saved rows on resume."""

    def __init__(self, results=()):
        self.totals = stats([])
        self.scores = self.totals.pop('by_dataset')
        self.tasks = {}
        self.sums = {}
        self.seconds = Fraction()
        self.cost = Fraction()
        for row in results:
            self._record(row)

    def _record(self, row):
        t = self.totals
        t['completed'] += 1
        t['official_scored'] += row.get('official_passed') is not None
        t['validation_errors'] += bool(row.get('validation_error'))
        t['tokens'] += row.get('tokens', 0)
        t['usage_known'] &= bool(row.get('usage_known', True))
        self.seconds += Fraction(row.get('seconds', 0))
        if row.get('cost') is None:
            self.cost = None
        elif self.cost is not None:
            self.cost += Fraction(row['cost'])
        if row.get('passed') is None:
            return
        passed = int(row['passed'])
        t['scored'] += 1
        t['passed'] += passed
        dataset, task = row['dataset_id'], row['task_id']
        tasks = self.tasks.setdefault(dataset, {})
        hits, count = tasks.get(task, (0, 0))
        # Replace just this task's contribution. Sum the same rounded rates as
        # stats(), avoiding drift from repeated floating point subtractions.
        total = self.sums.get(dataset, 0)
        if count:
            total -= Fraction(hits / count)
        hits, count = tasks[task] = (hits + passed, count + 1)
        total += Fraction(hits / count)
        self.sums[dataset] = total
        self.scores[dataset] = float(total) / len(tasks)

    def snapshot(self):
        return {
            **self.totals,
            'by_dataset': self.scores.copy(),
            'pass1': sum(self.scores.values()) / len(self.scores) if self.scores else None,
            'seconds': float(self.seconds),
            'cost': float(self.cost) if self.totals['completed'] and self.cost is not None else None,
        }

    def add(self, row):
        self._record(row)
        return self.snapshot()


def strict_official(task, answer, status):
    # Supplement only unambiguous scalar tasks. Never guess equivalence for
    # rankings, multiple accepted aliases or free-form answers.
    ref = task.get('official_ref', {})
    key = (ref.get('dataset'), ref.get('task'))
    if key not in {
        ('stockindex', 'query1'),
        ('stockindex', 'query2'),
        ('music_brainz_20k', 'query1'),
        ('music_brainz_20k', 'query2'),
    }:
        return None
    if status == 'cancelled':
        return None
    if status != 'completed':
        return False
    dataset, question = key
    target = (
        official_dab.source_path(f'query_{dataset}/{question}/ground_truth.csv')
        .read_text(encoding='utf-8-sig')
        .strip()
    )
    if key == ('music_brainz_20k', 'query1'):
        from decimal import Decimal, InvalidOperation

        try:
            number = Decimal(str(answer).strip())
            return number.is_finite() and abs(number - Decimal(target)) < Decimal('0.01')
        except (InvalidOperation, ValueError, OverflowError):
            return False
    return isinstance(answer, str) and answer.strip().casefold() == target.casefold()


def grade_result(ds, task, answer, status, error=None):
    if ds.get('source') == 'invoice':
        grading = invoice.grade(answer, task)
        passed = all(f['passed'] for f in grading['fields'].values()) if status == 'completed' else None
        return {
            'passed': passed,
            'strict_passed': None,
            'official_passed': None,
            'grading_kind': 'invoice',
            'grading': grading,
            'validation_error': None,
        }
    strict = (
        score(answer, task)
        if status == 'completed'
        else (False if 'expected' in task and status != 'cancelled' else None)
    )
    result = {
        'passed': strict,
        'strict_passed': strict,
        'official_passed': None,
        'grading_kind': 'strict' if 'expected' in task else 'unscored',
        'grading': None,
        'validation_error': None,
    }
    if ds.get('source') == 'dab-official':
        result.update(grading_kind='official-dab', passed=None)
        if status == 'cancelled':
            return result
        try:
            grading = official_dab.evaluate(task, answer if status == 'completed' else '', reason=error)
            result.update(passed=grading['is_valid'], official_passed=grading['is_valid'], grading=grading)
            result['strict_passed'] = strict_official(task, answer, status)
        except Exception as e:
            result.update(validation_error=str(e)[:500], grading={'status': 'error', 'kind': 'official-dab'})
    return result
