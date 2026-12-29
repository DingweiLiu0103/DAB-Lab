"""Synthetic samples for tests. No developer runtime or model access required."""

import hashlib
import json
from unittest.mock import patch

from dataforge.datasets import invoice


def experiment(eid='e1', models=('a', 'b'), sizes=(10,), repeats=2, source='custom'):
    """Synthetic snapshots, independent of the current app state and saved credentials."""
    datasets = []
    results = []
    for index, size in enumerate(sizes):
        ds = 'db' + str(index)
        tasks = []
        for n in range(size):
            task = {
                'id': str(n),
                'question': 'question' + str(n),
                'expected': 'private-answer',
                'tags': ['SQL', 'SQL', 'joins'] if n == 0 else ['SQL'],
            }
            tasks.append(task)
            for mid in models:
                for repeat in range(repeats):
                    results.append(
                        {
                            'model_id': mid,
                            'dataset_id': ds,
                            'task_id': task['id'],
                            'repeat': repeat,
                            'question': task['question'],
                            'passed': mid == 'b',
                            'status': 'completed',
                            'official_passed': mid == 'b' if source == 'dab-official' else None,
                            'seconds': 2,
                            'tokens': 15,
                            'cost': 0.1,
                            'trace': [
                                {
                                    'event': 'model',
                                    'content': 'private-message',
                                    'usage': {'prompt_tokens': 10, 'completion_tokens': 5},
                                },
                                {'event': 'tool', 'name': 'query_db', 'result': {'rows': []}},
                            ],
                        }
                    )
        datasets.append(
            {'id': ds, 'name': ds, 'source': source, 'revision': 'r1', 'created_at': eid, 'tasks': tasks}
        )
    cfg = {
        'architecture': 'react',
        'repeats': repeats,
        'temperature': 0.2,
        'trial_timeout': 60,
        'max_steps': 10,
        'max_tokens': 2000,
    }
    return {
        'id': eid,
        'config': cfg,
        'protocol_hash': 'h1',
        'total': len(results),
        'manifest': {
            'datasets': datasets,
            'protocol': 'v1',
            'architecture': 'react',
            'database_fingerprints': {'data': 'dbhash'},
            'source_fingerprints': {'engine': 'hash'},
        },
        'models': [
            {
                'id': mid,
                'name': mid.upper(),
                'model': 'model',
                'version': mid,
                'base_url': 'private-url',
                'secret': 'private-key',
            }
            for mid in models
        ],
        'results': results,
        'status': 'completed',
        'grading_kind': source,
        'benchmark_commit': 'commit' if source == 'dab-official' else None,
    }


def make_invoices(test):
    root = invoice.root()
    root.mkdir()
    rows = []
    for n in range(1, 11):
        key = f'bill-{n:02}'
        pages = []
        for k in range(4 if n == 10 else 1):
            name = f'{key}-p{k + 1}'
            data = name.encode()
            (root / (name + '.png')).write_bytes(data)
            pages.append(dict(id=name, sha256=hashlib.sha256(data).hexdigest()))
        rows.append(
            dict(
                id=key,
                filename=f'{key}.pdf',
                pages=pages,
                expected=dict(发票类型='样例', 发票号码=f'000{n}', 发票金额='¥12.30', 发票日期='2024-01-01'),
            )
        )
    data = json.dumps(rows).encode()
    (root / 'labels.json').write_bytes(data)
    test.enterContext(patch.object(invoice, 'LOCK', hashlib.sha256(data).hexdigest()))
