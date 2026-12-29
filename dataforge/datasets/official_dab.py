"""Reproducible installation and evaluation of the pinned DataAgentBench catalog."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import urllib.request
from functools import lru_cache
from pathlib import Path

from dataforge import env as runtime_env
from dataforge import storage as s
from dataforge.paths import OFFICIAL

from .databases import external_fingerprint
from .validator_runner import PINNED_COMMIT, check_task, read_lock, verified_source

OFFICIAL_ROOT = OFFICIAL
SOURCE_ROOT = OFFICIAL_ROOT / 'source'
DATA_ROOT = Path(runtime_env.get('DATAFORGE_OFFICIAL_DATA_DIR', s.DATA / 'official-data')).resolve() / PINNED_COMMIT
DEFAULT = 'stockindex'
REVIEWED_TASKS = ('query1', 'query2', 'query3')
DATASET_ID = 'dab-stockindex-' + PINNED_COMMIT[:12]
_INSTALL_LOCK = threading.Lock()
_ENV = {'postgres': 'DATAFORGE_POSTGRES_DSN', 'mongodb': 'DATAFORGE_MONGO_URI'}


def load_lock():
    return read_lock(OFFICIAL_ROOT)


def source_path(relative):
    path = (SOURCE_ROOT / relative).resolve()
    if not path.is_relative_to(SOURCE_ROOT.resolve()):
        raise ValueError('官方文件路径越界')
    return path


def data_path(entry):
    path = (DATA_ROOT / entry['path']).resolve()
    if not path.is_relative_to(DATA_ROOT.resolve()):
        raise ValueError('数据文件路径越界')
    return path


def _files(lock, dataset):
    return [
        e
        for e in lock['files']
        if not e['path'].startswith('query_') or e['path'].startswith(f'query_{dataset}/')
    ]


def verify_sources(dataset=None):
    lock = load_lock()
    entries = lock['files'] if dataset is None else _files(lock, _resolve(dataset)['name'])
    for entry in entries:
        verified_source(SOURCE_ROOT, entry)
    return lock


def _engine(cfg):
    typ = cfg['db_type'].lower()
    return {'postgresql': 'postgres', 'mongo': 'mongodb'}.get(typ, typ)


@lru_cache(maxsize=1)
def _index(official_root, source_root):
    """Cache only pinned metadata, never database availability or credentials."""
    import yaml

    lock = read_lock(official_root)
    files = {e['path']: e for e in lock['files']}
    manifest = verified_source(source_root, files['dataset_manifest.tsv'])
    data = list(lock['git_data'])
    for line in manifest.decode('utf-8').splitlines():
        path, digest, size = line.split('\t')
        data.append({'path': path, 'sha256': digest, 'size': int(size)})
    specs = {}
    for entry in lock['catalog']:
        folder, task, _ = entry['path'].split('/')
        name = folder.removeprefix('query_')
        spec = specs.setdefault(name.casefold(), {'name': name, 'task_ids': []})
        spec['task_ids'].append(task)
    for spec in specs.values():
        name = spec['name']
        folder = f'query_{name}/'
        spec['task_ids'].sort(key=lambda key: int(key.removeprefix('query')))
        config = verified_source(source_root, files[folder + 'db_config.yaml'])
        clients = yaml.safe_load(config)['db_clients']
        engines = sorted({_engine(c) for c in clients.values()})
        entries = [e for e in data if e['path'].startswith(folder + 'query_dataset/')]
        paths = {e['path'] for e in entries}
        prerequisites = []
        for cfg in clients.values():
            typ = _engine(cfg)
            if typ in ('sqlite', 'duckdb'):
                covered = folder + cfg['db_path'] in paths
            elif typ == 'postgres':
                covered = folder + cfg['sql_file'] in paths
                prerequisites.append(
                    f"将 {cfg['sql_file']} 导入 PostgreSQL 库 {cfg['db_name']}，设置只读连接 {_ENV[typ]}"
                )
            elif typ == 'mongodb':
                prefix = folder + cfg['dump_folder'] + '/' + cfg['db_name'] + '/'
                covered = any(p.startswith(prefix) and p.endswith('.bson') for p in paths)
                prerequisites.append(
                    f"将 {cfg['dump_folder']} 恢复至 MongoDB 库 {cfg['db_name']}，设置只读连接 {_ENV[typ]}"
                )
            else:
                raise ValueError('未知官方数据库类型：' + typ)
            if not covered:
                raise ValueError('官方数据清单缺项：' + name)
        spec.update(
            dataset_id=f'dab-{name}-{PINNED_COMMIT[:12]}',
            tasks=len(spec['task_ids']),
            engines=engines,
            external=[e for e in engines if e in _ENV],
            prerequisites=prerequisites,
            bytes=sum(e['size'] for e in entries),
            clients=clients,
            entries=entries,
        )
        # Provide verified public question text without requiring a local database.
        # Keep reference answers, validators and database configuration out of the picker.
        questions = []
        for ident in spec['task_ids']:
            raw = json.loads(verified_source(source_root, files[f'{folder}{ident}/query.json']))
            text = raw if isinstance(raw, str) else raw['query']
            questions.append({'id': ident, 'question': text, 'tags': _tags(spec, text)})
        spec['questions'] = questions
    return specs


def _resolve(dataset):
    if isinstance(dataset, str):
        spec = _index(OFFICIAL_ROOT, SOURCE_ROOT).get(dataset.casefold())
        if spec:
            return spec
    raise ValueError('未知官方数据集')


def data_entries(dataset=DEFAULT):
    return [dict(e) for e in _resolve(dataset)['entries']]


def _missing(spec):
    return [_ENV[typ] for typ in spec['external'] if not runtime_env.get(_ENV[typ], '').strip()]


def _present(entry):
    path = data_path(entry)
    return path.is_file() and path.stat().st_size == entry['size']


def catalog():
    load_lock()
    registered = {d['id'] for d in s.all_of('datasets')} if (s.DATA / 'state.sqlite').exists() else set()
    rows = []
    for spec in _index(OFFICIAL_ROOT, SOURCE_ROOT).values():
        missing = _missing(spec)
        present = all(_present(e) for e in spec['entries'])
        row = {
            k: list(v) if isinstance(v, list) else v
            for k, v in spec.items()
            if k not in ('entries', 'clients', 'questions')
        }
        row['questions'] = [{**q, 'tags': q['tags'][:]} for q in spec['questions']]
        row.update(
            downloaded=present,
            prepared=present and not missing,
            registered=spec['dataset_id'] in registered,
            missing_env=missing,
        )
        rows.append(row)
    return sorted(rows, key=lambda r: (r['name'] != DEFAULT, bool(r['external']), r['bytes']))


def status():
    try:
        lock = load_lock()
        rows = catalog()
        default = next(r for r in rows if r['name'] == DEFAULT)
        return {
            'commit': PINNED_COMMIT,
            'repository': lock['repository'],
            'subset': DEFAULT,
            'tasks': default['tasks'],
            'catalog_tasks': len(lock['catalog']),
            'datasets': rows,
            'dataset_id': DATASET_ID,
            'prepared': default['prepared'],
            'validator': 'official',
            'registered': default['registered'],
        }
    except Exception as exc:
        return {'commit': PINNED_COMMIT, 'prepared': False, 'datasets': [], 'error': str(exc)}


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _verify_file(path, entry):
    if not path.is_file() or path.stat().st_size != entry['size']:
        return False
    if 'sha256' in entry:
        return sha256(path) == entry['sha256']
    # Several small databases and dumps are ordinary Git blobs, absent from the LFS manifest.
    digest = hashlib.sha1(b'blob %d\0' % entry['size'])
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest() == entry['git_blob_sha']


def verify_data(dataset=DEFAULT):
    load_lock()
    for entry in data_entries(dataset):
        if not _verify_file(data_path(entry), entry):
            raise ValueError('官方数据库未准备好或校验不符：' + entry['path'])


def _urls(entry):
    rel = entry['path']
    if 'git_blob_sha' in entry:
        return [
            f'https://raw.githubusercontent.com/ucbepic/DataAgentBench/{PINNED_COMMIT}/{rel}',
            f'https://github.com/ucbepic/DataAgentBench/raw/{PINNED_COMMIT}/{rel}',
        ]
    return [
        f'https://huggingface.co/datasets/ruiyingm/DataAgentBench-data/resolve/main/{rel}',
        f'https://media.githubusercontent.com/media/ucbepic/DataAgentBench/{PINNED_COMMIT}/{rel}',
    ]


def _download(entry, progress):
    path = data_path(entry)
    if _verify_file(path, entry):
        progress('已校验 ' + entry['path'])
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    errors = []
    for url in _urls(entry):
        progress('下载 ' + entry['path'])
        try:
            request = urllib.request.Request(url, headers={'User-Agent': 'DataForge/0.3'})
            with tempfile.TemporaryDirectory(dir=path.parent) as staging:
                pending = Path(staging) / 'download.part'
                with urllib.request.urlopen(request, timeout=60) as response, pending.open('wb') as out:
                    received = 0
                    for chunk in iter(lambda: response.read(1024 * 1024), b''):
                        received += len(chunk)
                        if received > entry['size']:
                            raise ValueError('下载文件超过官方大小')
                        out.write(chunk)
                        if received % (32 * 1024 * 1024) == 0:
                            progress(f"{path.name} {received * 100 // entry['size']}%")
                if not _verify_file(pending, entry):
                    raise ValueError('文件与官方数据清单或 Git blob 不一致')
                pending.replace(path)
            return {
                **entry,
                'sha256': entry.get('sha256') or sha256(path),
                'url': url,
                'verified_at': s.now(),
            }
        except (OSError, ValueError) as exc:
            errors.append(type(exc).__name__ + ' ' + str(exc)[:160])
    raise ValueError('官方数据下载失败：' + entry['path'] + '，' + '，'.join(errors))


def _databases(spec):
    configs = {}
    for client, cfg in spec['clients'].items():
        typ = _engine(cfg)
        if typ in ('sqlite', 'duckdb'):
            path = data_path({'path': f"query_{spec['name']}/{cfg['db_path']}"})
            configs[client] = {'type': typ, 'path': str(path)}
        else:
            configs[client] = {'type': typ, 'db_name': cfg['db_name']}
    return configs


def _check_external(spec):
    if not spec['external']:
        return
    from . import databases

    if _missing(spec):
        raise ValueError('。'.join(spec['prerequisites']))
    for client, cfg in _databases(spec).items():
        if cfg['type'] not in _ENV:
            continue
        try:
            schema = databases.schema({client: cfg})[client]
        except Exception:
            # Connection exceptions may contain credentials. Keep them out of logs and UI.
            raise ValueError('外部库不可读。' + '。'.join(spec['prerequisites'])) from None
        if not (schema.get('collections') or schema.get('rows')):
            raise ValueError('外部库没有可读数据表或集合。' + '。'.join(spec['prerequisites']))


def prepare(progress=print, dataset=DEFAULT, hints=True, download_only=False):
    spec = _resolve(dataset)
    verify_sources(dataset)
    if _missing(spec) and not download_only:
        raise ValueError('。'.join(spec['prerequisites']))
    with _INSTALL_LOCK:
        receipts = DATA_ROOT / 'download-receipts.json'
        for entry in spec['entries']:
            receipt = _download(entry, progress)
            if receipt:
                previous = json.loads(receipts.read_bytes()) if receipts.exists() else []
                with tempfile.TemporaryDirectory(dir=DATA_ROOT) as scratch:
                    pending = Path(scratch) / 'receipts.json'
                    pending.write_text(
                        json.dumps(previous + [receipt], ensure_ascii=False, indent=2), encoding='utf-8'
                    )
                    pending.replace(receipts)
        if download_only:
            return {
                'name': spec['name'],
                'downloaded': True,
                'directory': str(DATA_ROOT / ('query_' + spec['name'])),
                'prerequisites': spec['prerequisites'][:],
            }
        ds = build_dataset(hints=hints, dataset=dataset)
        s.put('datasets', ds)
    progress('已注册 ' + ds['id'])
    return ds


def _tags(spec, question):
    """Local descriptive tags use only public questions and configured engines."""
    tags = ['official-dab', spec['name']]
    if len(spec['clients']) > 1:
        tags.append('多库查询')
    if len(spec['engines']) > 1:
        tags.append('异构数据')
    if 'mongodb' in spec['engines']:
        tags.append('文档查询')
    for tag, pattern in (
        (
            '时间分析',
            r'\b(?:(?:19|20)\d{2}|years?|months?|dates?|days?|weeks?|quarters?|daily|annual|period|before|after|during)\b',
        ),
        (
            '排序比较',
            r'\b(?:top|rank\w*|highest|lowest|largest|smallest|maximum|minimum|most|least|best|worst|greater|higher|lower)\b',
        ),
        ('聚合统计', r'\b(?:total|count|number of|how many|average|mean|median|sum|combined|aggregate)\b'),
        ('比率计算', r'\b(?:percent\w*|ratio|rate|proportion|fraction|share)\b|%'),
        (
            '文本匹配',
            r'\b(?:text|keywords?|mentions?|description|contains?|titles?|named|phrases?|matching)\b',
        ),
    ):
        if re.search(pattern, question, re.I):
            tags.append(tag)
    return tags


def build_dataset(hints=True, dataset=DEFAULT):
    spec = _resolve(dataset)
    verify_data(spec['name'])
    _check_external(spec)
    return _definition(hints, spec)


def _definition(hints, spec):
    """Immutable public definition. This alone never authorizes querying a database."""
    name = spec['name']
    lock = verify_sources(name)
    folder = f'query_{name}'
    base = source_path(folder + '/db_description.txt').read_text(encoding='utf-8')
    hint = source_path(folder + '/db_description_withhint.txt').read_text(encoding='utf-8') if hints else ''
    tasks = [
        {
            **q,
            'tags': q['tags'][:],
            'official_ref': {'commit': PINNED_COMMIT, 'dataset': name, 'task': q['id']},
        }
        for q in spec['questions']
    ]
    return {
        'id': spec['dataset_id'] + ('' if hints else '-nohint'),
        'name': f'DAB · {name}（官方 {len(tasks)} 题）',
        'source': 'dab-official',
        'revision': PINNED_COMMIT,
        'created_at': s.now(),
        'description': base + ('\n\n' + hint if hints else ''),
        'hints': hints,
        'prompt_inputs': {'db_description': base, 'db_description_withhint': hint},
        'tasks': tasks,
        'databases': _databases(spec),
        'official': {
            'repository': lock['repository'],
            'commit': PINNED_COMMIT,
            'commit_date': lock['commit_date'],
            'dataset': name,
            'task_ids': spec['task_ids'][:],
            'catalog_tasks': len(lock['catalog']),
            'source_files': _files(lock, name),
            'data_files': data_entries(name),
            'validator': 'unmodified official wrapper + per-task validators',
            'answer_serialization': 'strings unchanged; other JSON values encoded with ensure_ascii=False',
            'scope': f'official {name} subset; not full DAB leaderboard',
            'execution': 'hash-pinned validator in separate Python process; not an OS sandbox',
            'external': spec['external'][:],
        },
    }


def pinned_fingerprints(ds):
    """Expected local hashes from the trusted lock, never from a submitted manifest."""
    spec = _resolve(ds['official']['dataset'])
    fingerprints = {}
    entries = {data_path(e): e for e in spec['entries']}
    for name, cfg in ds['databases'].items():
        key = ds['id'] + '/' + name
        if cfg['type'] in _ENV:
            fingerprints[key] = external_fingerprint(ds, cfg)
        else:
            path = Path(cfg['path'])
            entry = entries[path]
            if 'sha256' not in entry and not _verify_file(path, entry):
                raise ValueError('需先校验 Git 数据文件：' + entry['path'])
            fingerprints[key] = entry.get('sha256') or sha256(path)
    return fingerprints


def planned_catalog():
    """Freeze all tasks and file digests for the local provisioning command.

    Git data not listed in the SHA-256 manifest must already be present to pin
    its SHA-256. The worker still verifies every selected dataset before it runs.
    """
    tasks = verify_sources()['catalog']
    datasets, fingerprints = [], {}
    for row in catalog():
        spec = _resolve(row['name'])
        ds = _definition(True, spec)
        fingerprints.update(pinned_fingerprints(ds))
        datasets.append(ds)
    if sum(len(ds['tasks']) for ds in datasets) != len(tasks):
        raise ValueError('官方任务清单不完整')
    return datasets, fingerprints


def check_submission(ds):
    """Validate metadata now. The worker verifies all bytes before executing."""
    spec = _resolve(ds['official']['dataset'])
    if _missing(spec):
        raise ValueError('。'.join(spec['prerequisites']))
    for entry in spec['entries']:
        if not _present(entry):
            raise ValueError('官方数据库未准备好或大小不符：' + entry['path'])
    _compare_definition(ds, _definition(ds.get('hints', True), spec))


def verify_dataset(ds):
    """Reject changed questions, hints, data files, metadata or validators."""
    if ds.get('source') != 'dab-official':
        raise ValueError('不是已校验的官方数据集')
    expected = build_dataset(ds.get('hints', True), ds.get('official', {}).get('dataset'))
    _compare_definition(ds, expected)


def _compare_definition(ds, expected):
    for key in ('id', 'revision', 'description', 'databases', 'official', 'prompt_inputs', 'hints'):
        if ds.get(key) != expected[key]:
            raise ValueError('官方数据集配置被修改：' + key)
    by_id = {t['id']: t for t in expected['tasks']}
    if not ds.get('tasks') or len({t['id'] for t in ds['tasks']}) != len(ds['tasks']):
        raise ValueError('官方题目选择无效')
    for task in ds['tasks']:
        if task != by_id.get(task['id']):
            raise ValueError('官方题目内容被修改：' + task['id'])


def answer_text(answer):
    return answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False, allow_nan=False)


def evaluate(task, answer, reason=None):
    ref = task.get('official_ref', {})
    dataset, task_id = ref.get('dataset'), ref.get('task')
    if ref.get('commit') != PINNED_COMMIT or not isinstance(dataset, str) or task_id != task.get('id'):
        raise ValueError('验证器不在已审核的固定版本名单中')
    lock = load_lock()
    check_task(lock, dataset, task_id)
    path = f'query_{dataset}/{task_id}/validate.py'
    entry = next(e for e in lock['files'] if e['path'] == path)
    verified_source(SOURCE_ROOT, entry)
    payload = {'dataset': dataset, 'task': task_id, 'answer': answer_text(answer), 'reason': reason}
    env = {k: os.environ[k] for k in ('SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP') if k in os.environ}
    with tempfile.TemporaryDirectory(prefix='dab-validator-', dir=s.DATA) as cwd:
        completed = subprocess.run(
            [
                sys.executable,
                '-I',
                '-S',
                '-B',
                '-X',
                'utf8',
                str(Path(__file__).resolve().with_name('validator_runner.py')),
            ],
            input=json.dumps(payload, ensure_ascii=False),
            text=True,
            encoding='utf-8',
            capture_output=True,
            timeout=10,
            cwd=cwd,
            env=env,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
    if completed.returncode:
        raise ValueError('官方验证器执行失败：' + completed.stderr[-400:])
    result = json.loads(completed.stdout)
    if not isinstance(result.get('is_valid'), bool):
        raise ValueError('官方验证器未返回布尔结果')
    result.pop('ground_truth', None)
    return {
        **result,
        'status': 'scored',
        'kind': 'official-dab',
        'commit': PINNED_COMMIT,
        'validator_path': path,
        'validator_sha256': entry['sha256'],
    }


def main():
    import argparse

    parser = argparse.ArgumentParser(description='准备固定版本的官方 DAB 数据集')
    parser.add_argument('dataset', nargs='?', default=DEFAULT)
    parser.add_argument('--no-hints', action='store_true')
    parser.add_argument('--download-only', action='store_true', help='仅校验并下载文件，外部库需单独恢复')
    args = parser.parse_args()
    s.init()
    result = prepare(dataset=args.dataset, hints=not args.no_hints, download_only=args.download_only)
    if args.download_only:
        print(result['directory'], *result['prerequisites'], sep='\n')


if __name__ == '__main__':
    main()
