"""Import a pinned local BIG-bench JSON task as a DataForge multiple-choice self-test."""

import argparse
import hashlib
import json
import re
import string
from decimal import Decimal, InvalidOperation
from pathlib import Path

from dataforge import storage
from dataforge.scenarios import questions

from .catalog import public_dataset

TASKS = {
    'general_knowledge': ('通用知识', 'Choose the correct answer.'),
    'mathematical_induction': ('数学归纳', 'Is the induction argument valid, assuming its premises?'),
    'code_line_description': ('代码阅读', 'Select the description of the Python code. Do not run it.'),
}
LIMIT = 4 * 1024**2


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('JSON 含重复键。')
    return obj


def _question(name, item, index):
    if not isinstance(item, dict) or set(item) != {'input', 'target_scores'}:
        raise ValueError('仅支持 input 和 target_scores 两个字段。')
    prompt = questions.field(item['input'], '题面', 8000)
    choices = item['target_scores']
    if (
        not isinstance(choices, dict)
        or not 2 <= len(choices) <= 26
        or any(type(v) not in (int, Decimal) or v not in (0, 1) for v in choices.values())
        or sum(v == 1 for v in choices.values()) != 1
    ):
        raise ValueError('需要 2–26 个选项，且只有一个得分为 1，其他均为 0。')
    answers = sorted(choices)
    if len({questions.field(v, '选项', 2000) for v in answers}) != len(answers):
        raise ValueError('选项重复。')
    letters = string.ascii_uppercase[: len(answers)]
    options = [f'{key}. {value}' for key, value in zip(letters, answers, strict=True)]
    text = '\n'.join([TASKS[name][1], prompt, *options, 'Answer with the single uppercase option letter.'])
    return dict(
        id=f'item-{index:04}',
        question=questions.field(text, '问题', 12000),
        tags=['BIG-bench', TASKS[name][0]],
        validator='exact',
        expected=letters[next(i for i, v in enumerate(answers) if choices[v] == 1)],
    )


def read(path, revision, sha256):
    if not re.fullmatch('[a-f0-9]{40}', revision) or not re.fullmatch('[a-f0-9]{64}', sha256):
        raise ValueError('需要完整小写提交号和 SHA256。')
    if not path.is_file() or path.is_symlink():
        raise ValueError('请提供本地普通 JSON 文件。')
    with path.open('rb') as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT or hashlib.sha256(raw).hexdigest() != sha256:
        raise ValueError('文件超过 4 MiB 或与核准的 SHA256 不同。')
    try:
        # A fractional score must not round to a binary label during JSON decoding.
        doc = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique, parse_float=Decimal)
    except (UnicodeError, json.JSONDecodeError, InvalidOperation, RecursionError):
        raise ValueError('无效的 UTF-8 JSON。') from None
    name = doc.get('name') if isinstance(doc, dict) else None
    if (
        not isinstance(name, str)
        or name not in TASKS
        or doc.get('preferred_score') != 'multiple_choice_grade'
    ):
        raise ValueError('只支持已登记的三个 BIG-bench 选择题任务。')
    examples = doc.get('examples')
    if not isinstance(examples, list) or not 1 <= len(examples) <= 1000:
        raise ValueError('每份文件须含 1–1000 道题。')
    tasks = []
    answers = {}
    for i, item in enumerate(examples, 1):
        try:
            task = _question(name, item, i)
            first, answer = answers.setdefault(task['question'], (i, task['expected']))
            if answer != task['expected']:
                raise ValueError(f'与第 {first} 题的题面及选项相同，但答案不同。')
            tasks.append(task)
        except ValueError as error:
            raise ValueError(f'第 {i} 题 · {error}') from None
    evidence = dict(
        upstream='google/BIG-bench',
        task=name,
        commit=revision,
        sha256=sha256,
        path=f'bigbench/benchmark_tasks/{name}/task.json',
        attribution='BIG-bench authors',
        repository_license='Apache-2.0',
        license_url=f'https://github.com/google/BIG-bench/blob/{revision}/LICENSE',
        protocol='dab-choice-letter-v1',
        official=False,
        execution='text-only',
    )
    fingerprint = storage.digest([evidence, tasks])
    return dict(
        id='bigbench-' + fingerprint[:24],
        name=f'BIG-bench 自测 · {TASKS[name][0]} · {revision[:8]}',
        ability=TASKS[name][0],
        ability_note=f'自测 · 选项字母精确匹配 · SHA256 {sha256[:12]} · 无代码执行',
        revision=fingerprint[:12],
        source='scenario-text',
        benchmark=evidence,
        databases={},
        tasks=tasks,
        authors=[],
        description='本地选择题改编，非官方成绩。',
    )


def register(bank):
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute(
            "SELECT payload FROM objects WHERE kind='datasets' AND id=?", (bank['id'],)
        ).fetchone()
        if row:
            saved = json.loads(row[0])
            if {k: v for k, v in saved.items() if k != 'created_at'} != bank:
                raise ValueError('登记编号冲突，保留已有题集。')
        else:
            saved = dict(bank, created_at=storage.now())
            db.execute("INSERT INTO objects VALUES('datasets',?,?)", (bank['id'], json.dumps(saved)))
    return public_dataset(saved)


def main():
    parser = argparse.ArgumentParser(description='离线核对 BIG-bench 选择题，默认只预览，不启动评测。')
    parser.add_argument('file', type=Path)
    parser.add_argument('--revision', required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument(
        '--register-reviewed', action='store_true', help='确认版本、许可与改编内容后登记到已有工作区'
    )
    args = parser.parse_args()
    try:
        bank = read(args.file, args.revision, args.sha256)
        if args.register_reviewed:
            if not (storage.DATA / 'state.sqlite').is_file():
                raise ValueError('请先初始化并选定工作区。')
            register(bank)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(
        json.dumps(
            dict(
                id=bank['id'],
                count=len(bank['tasks']),
                registered=args.register_reviewed,
                benchmark=bank['benchmark'],
            ),
            ensure_ascii=False,
        )
    )


if __name__ == '__main__':
    main()
