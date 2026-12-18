"""Re-grade the recorded answers in an official offline report without using the model."""

import argparse
import json
import os
import tempfile
from pathlib import Path


def verify(doc):
    from dab.datasets import official_dab
    from dab.evaluation import grading

    official_dab.verify_sources()
    rows = doc.get('official_trials', [])
    if not rows:
        raise ValueError('报告缺少可复核的官方题目记录')
    expected = {}
    for group in doc['groups']:
        if not group['complete']:
            raise ValueError('当前仅支持完整判分的批次')
        for model in group['models']:
            key = model['experiment_id'], model['model_id']
            expected[key] = (group, model)
    scopes = {}
    for key, (group, model) in expected.items():
        scopes[key] = {
            (d['id'], t, i) for d in group['scope'] for t in d['task_ids'] for i in range(group['repeats'])
        }
    if sum(map(len, scopes.values())) != len(rows):
        raise ValueError('明细总量与评测范围不匹配')
    replayed = {key: [] for key in expected}
    errors = []
    for row in rows:
        key = row['experiment_id'], row['model_id']
        trial = row['dataset_id'], row['task_id'], row['repeat']
        if trial not in scopes.get(key, set()):
            raise ValueError('发现重复或超出评测范围的记录')
        scopes[key].remove(trial)
        ref = row['official_ref']
        if (
            ref['commit'] != official_dab.PINNED_COMMIT
            or ref['task'] != row['task_id']
            or row['dataset_id']
            not in {f"dab-{ref['dataset']}-{ref['commit'][:12]}" + suffix for suffix in ('', '-nohint')}
        ):
            raise ValueError('题目与固定版本不符')
        if row['status'] not in ('completed', 'failed'):
            raise ValueError('只支持已完成或执行失败的试验')
        graded = grading.grade_result(
            {'source': 'dab-official'},
            {'id': row['task_id'], 'official_ref': ref},
            row['answer'],
            row['status'],
        )
        if graded.get('validation_error'):
            raise ValueError(graded['validation_error'])
        if (
            graded['official_passed'] is not row['official_passed']
            or graded['strict_passed'] is not row['strict_passed']
            or graded['grading']['validator_sha256'] != row['validator_sha256']
        ):
            errors.append((*key, *trial))
        replayed[key].append({'dataset_id': row['dataset_id'], 'task_id': row['task_id'], **graded})
    for key, results in replayed.items():
        stats = grading.stats(results)
        model = expected[key][1]
        if (
            any(stats[k] != model[k] for k in ('scored', 'passed', 'official_scored'))
            or abs(stats['pass1'] - model['pass1']) > 1e-12
            or sum(r['strict_passed'] is True for r in results) != model['strict_passed']
            or sum(r['strict_passed'] is not None for r in results) != model['strict_scored']
        ):
            errors.append(key)
    if errors:
        raise ValueError('判分或汇总不一致，请检查 ' + str(errors[:5]))
    return len(rows)


def main():
    parser = argparse.ArgumentParser(description='复核本地导出的官方 DAB 成绩')
    parser.add_argument('report', type=Path)
    with tempfile.TemporaryDirectory() as scratch:
        os.environ['DAB_DATA_DIR'] = scratch
        count = verify(json.loads(parser.parse_args().report.read_bytes()))
    print(f'已复核 {count} 次官方试验，逐题判分与主分汇总均一致。')


if __name__ == '__main__':
    main()
