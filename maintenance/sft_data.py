"""Offline dialogue partition audit. Only emit counts and content fingerprints."""

import argparse
import hashlib
import json
import unicodedata
from pathlib import Path

PARTS = ('train', 'validation', 'test')
MAX_BYTES = 4 * 1024**2
MAX_TURNS = 64


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError('JSON 键重复')
    return data


def _norm(value):
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


def _row(line):
    doc = json.loads(line, object_pairs_hook=_unique)
    if not isinstance(doc, dict) or set(doc) != {'group_id', 'messages'}:
        raise ValueError
    group = doc['group_id']
    if not isinstance(group, str) or not _norm(group) or len(group) > 128 or '\x00' in group:
        raise ValueError
    group.encode('utf8')
    messages = doc['messages']
    if not isinstance(messages, list) or not 2 <= len(messages) <= MAX_TURNS:
        raise ValueError
    expected = 'user'
    for index, m in enumerate(messages):
        if not isinstance(m, dict) or set(m) != {'role', 'content'}:
            raise ValueError
        text = m['content']
        if not isinstance(text, str) or not text.strip() or len(text) > 4096 or '\x00' in text:
            raise ValueError
        text.encode('utf8')
        if not index and m['role'] == 'system':
            continue
        if m['role'] != expected:
            raise ValueError
        expected = 'assistant' if expected == 'user' else 'user'
    if messages[-1]['role'] != 'assistant':
        raise ValueError
    return _norm(group), messages


def _read(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError('请提供本地普通 JSONL 文件')
    with path.open('rb') as stream:
        raw = stream.read(MAX_BYTES + 1)
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError('每个分区须非空且不超过 4 MiB')
    return raw


def inspect(paths):
    """Check all three supplied splits before admitting any training row."""
    return read_splits(zip(PARTS, paths, strict=True))


def read_splits(parts):
    """Workers may only see the splits for their phase after full inspection at registration."""
    outputs, report, owners = {}, {}, {}
    for part, path in parts:
        raw = _read(path)
        try:
            # JSONL uses LF or CRLF. Unicode separators can be literal text within a message.
            lines = raw.decode('utf-8-sig').removesuffix('\n').split('\n')
        except UnicodeError:
            raise ValueError(f'{part} 需要 UTF-8 文件') from None
        if not 1 <= len(lines) <= 10000:
            raise ValueError(f'{part} 需要 1–10000 行对话')
        seen, responses, groups = set(), {}, set()
        examples = []
        targets = 0
        for n, line in enumerate(lines, 1):
            try:
                group, messages = _row(line)
            except (ValueError, RecursionError):
                raise ValueError(f'{part} 第 {n} 行格式无效，请检查分组、角色顺序和内容长度') from None
            groups.add(group)
            keys = [('group', group)] + [
                ('prompt', _norm(m['content'])) for m in messages if m['role'] == 'user'
            ]
            if any(owners.setdefault(key, part) != part for key in keys):
                raise ValueError(f'{part} 第 {n} 行存在跨分区的同源对话或重复题面')
            # Exact dialogue deduplication, without conflating code whitespace in answers.
            turns = tuple((m['role'], m['content']) for m in messages)
            if turns in seen:
                continue
            seen.add(turns)
            prefix = hashlib.sha256()
            for role, content in turns:
                if role == 'assistant':
                    targets += 1
                    if responses.setdefault(prefix.digest(), content) != content:
                        raise ValueError(f'{part} 第 {n} 行相同上下文的目标回答冲突')
                prefix.update(role.encode() + b'\0' + content.encode() + b'\0')
            examples.append(messages)
        outputs[part] = examples
        report[part] = dict(
            sha256=hashlib.sha256(raw).hexdigest(),
            groups=len(groups),
            examples=len(examples),
            targets=targets,
            duplicates=len(lines) - len(examples),
        )
    return outputs, report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='仅核对三个本地对话分区，不启动训练。')
    for part in PARTS:
        parser.add_argument('--' + part, type=Path, required=True)
    args = parser.parse_args()
    try:
        _, summary = inspect([getattr(args, key) for key in PARTS])
    except ValueError as exc:
        parser.error(str(exc))
    except OSError:
        parser.error('无法读取本地分区文件')
    print(json.dumps(summary, indent=2))
