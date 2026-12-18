"""Isolated entry point for the hash-pinned DAB validators. Standard library only."""

import hashlib
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

PINNED_COMMIT = 'bf0751f801daf90ccf8bcc2b7910313a5e66e4f6'
LOCK_SHA256 = '34daebd1494f42b296aa3e31b617ce6e346e69648501337419e73ab7f1ab0233'


def read_lock(root):
    payload = (root / 'lock.json').read_bytes()
    if hashlib.sha256(payload).hexdigest() != LOCK_SHA256:
        raise ValueError('官方锁文件完整性校验失败')
    lock = json.loads(payload)
    if lock['commit'] != PINNED_COMMIT:
        raise ValueError('官方版本未审核')
    return lock


def verified_source(source, entry):
    path = (source / entry['path']).resolve()
    if not path.is_relative_to(source.resolve()):
        raise ValueError('官方文件路径越界')
    content = path.read_bytes()
    if len(content) != entry['size'] or hashlib.sha256(content).hexdigest() != entry['sha256']:
        raise ValueError('官方文件完整性校验失败：' + entry['path'])
    blob = hashlib.sha1(b'blob %d\0' % len(content) + content).hexdigest()
    if blob != entry['git_blob_sha']:
        raise ValueError('Git blob 校验失败：' + entry['path'])
    return content


def check_task(lock, dataset, task):
    # Check both components individually, before constructing any filesystem path.
    if not any(item['path'].split('/')[:2] == ['query_' + dataset, task] for item in lock['catalog']):
        raise ValueError('验证器不在已审核的固定版本名单中')


def main():
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')
    # Runs with -I -S in an empty working directory, without the project on sys.path.
    root = Path(__file__).resolve().parents[2] / 'official'
    lock = read_lock(root)
    payload = json.load(sys.stdin)
    dataset, task = payload['dataset'], payload['task']
    check_task(lock, dataset, task)
    query_dir = f'query_{dataset}/{task}'
    entries = {entry['path']: entry for entry in lock['files']}
    wrapper = 'common_scaffold/validate/validate.py'
    paths = (
        wrapper,
        'common_scaffold/validate/levenshtein.py',
        query_dir + '/validate.py',
        query_dir + '/ground_truth.csv',
    )

    # Import from an empty private directory containing only the checked bytes.
    # Local __init__.py files and stale bytecode in the source tree are excluded.
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
        scratch = Path(directory)
        for relative in paths:
            dest = scratch / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(verified_source(root / 'source', entries[relative]))
        sys.path.insert(0, str(scratch))
        spec = importlib.util.spec_from_file_location('official_dab_wrapper', scratch / wrapper)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        result = module.validate(scratch / query_dir, payload['answer'], payload.get('reason'))
    result.pop('ground_truth', None)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
