"""Operator-only, offline Python releases. Workers only read the registry and immutable snapshots."""

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import sysconfig
import tempfile
import time
import uuid
from contextlib import closing
from pathlib import Path

from dataforge import env as runtime_env

from .provenance import digest

INSPECT = """
import importlib.metadata as metadata, json, platform, re, sys
from pathlib import Path
prefix = Path(sys.prefix)
packages = {}
for dist in metadata.distributions():
    packages.setdefault(re.sub('[-_.]+', '-', dist.name.lower()), dist.version)
conda = {}
for path in (prefix/'conda-meta').glob('*.json'):
    entry = json.loads(path.read_text(encoding='utf8'))
    conda[entry['name']] = entry['version']
kind = 'conda' if conda else 'venv' if sys.prefix != sys.base_prefix else 'system'
print(json.dumps(dict(python=platform.python_version(),packages=packages,conda=conda,kind=kind)))
"""


def directory():
    path = Path(runtime_env.get('DATAFORGE_ENV_DIRECTORY', ''))
    if not path.is_absolute() or not path.is_dir():
        raise ValueError('未配置环境目录')
    return path


def read(path):
    data = json.loads(path.read_text(encoding='utf8'))
    if not isinstance(data, dict):
        raise ValueError('环境记录无效')
    return data


def registered(name):
    if name == 'builtin':
        return dict(kind='builtin', python=sys.executable)
    if isinstance(name, str) and re.fullmatch('[a-z][a-z0-9_-]{0,39}', name):
        spec = read(directory() / 'registry.json').get(name)
        if isinstance(spec, dict):
            if spec.get('kind') == 'create' and isinstance(spec.get('wheels'), dict):
                return spec
            if spec.get('kind') in ('venv', 'conda') and Path(spec.get('python', '')).is_absolute():
                return spec
    raise ValueError('环境未登记或已撤销')


def isolated():
    # pip --python starts another process that would otherwise inherit host packages.
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith('PIP_') and k not in ('PYTHONPATH', 'PYTHONHOME', 'VIRTUAL_ENV')
    }
    return dict(env, PIP_CONFIG_FILE=os.devnull, PYTHONNOUSERSITE='1', PYTHONUTF8='1')


def run(python, *args, timeout=8):
    try:
        return subprocess.check_output(
            [str(python), '-I', '-B', *args],
            timeout=timeout,
            stderr=subprocess.DEVNULL,
            env=isolated(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError('解释器或依赖校验失败') from exc


def inspect(python, kind):
    data = json.loads(run(python, '-c', INSPECT))
    if kind != 'builtin' and data['kind'] != kind:
        raise ValueError('登记的环境类型与实际不符')
    return data


def wheels(spec):
    for filename, sha in spec['wheels'].items():
        match = re.fullmatch(r'([A-Za-z0-9_.]+)-([A-Za-z0-9_.!+]+)-[A-Za-z0-9_.-]+\.whl', filename)
        path = directory() / filename
        if not match or path.resolve().parent != directory().resolve() or path.is_symlink():
            raise ValueError('仅支持登记的本地 wheel')
        with path.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != sha:
                raise ValueError('依赖文件指纹不同')
        yield path, re.sub('[-_.]+', '-', match[1].lower()), match[2]


def inventory(name):
    spec = registered(name)
    if spec['kind'] != 'create':
        return inspect(spec['python'], spec['kind'])
    base = inventory('builtin')
    base.update(kind='venv', conda={})
    seen = set()
    for _, package, version in wheels(spec):
        if package in seen:
            raise ValueError('同一包指定了多个版本')
        seen.add(package)
        base['packages'][package] = version
    return base


def revision():
    path = directory() / 'active.json'
    return read(path) if path.exists() else {'environment': None}


def active():
    if runtime_env.get('DATAFORGE_ENV_DIRECTORY'):
        current = revision()['environment']
        if current is None:
            return None
        record = snapshot(current)
        inventory = record['inventory']
        if digest(registered(record['name'])) != record['spec']:
            raise ValueError('当前环境登记已撤销')
        return dict(name=record['name'], id=current['id'], kind=inventory['kind'], python=inventory['python'])


def snapshot(environment):
    ident = environment['id']
    if not re.fullmatch('[0-9a-f]{64}', ident):
        raise ValueError('环境版本无效')
    data = read(directory() / (ident + '.json'))
    if digest(data) != ident or data['name'] != environment['name']:
        raise ValueError('环境版本指纹不同')
    return data


def preview(name):
    previous = revision()
    current = previous['environment']
    before = snapshot(current)['inventory'] if current else inventory('builtin')
    target = inventory(name)
    record = dict(name=name, spec=digest(registered(name)), inventory=target)

    def diff(key):
        a, b = before[key], target[key]
        return {k: [a.get(k), b.get(k)] for k in sorted(a.keys() | b.keys()) if a.get(k) != b.get(k)}

    return dict(
        previous=previous,
        target=record,
        changes=diff('packages'),
        conda_changes=diff('conda'),
        python=[before['python'], target['python']],
        confirm=digest([previous, before, record]),
    )


def binary(spec, ident):
    if spec['kind'] == 'create':
        return directory() / ident / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    return Path(spec['python'])


def pip(python, *args):
    run(
        sys.executable,
        '-m',
        'pip',
        '--isolated',
        '--disable-pip-version-check',
        '--python',
        str(python),
        *args,
        timeout=180,
    )


def build(folder, python, spec):
    run(sys.executable, '-m', 'venv', '--without-pip', str(folder), timeout=60)
    # Inherit the approved trainer libraries without ever installing into their directory.
    site = Path(run(python, '-c', "import sysconfig;print(sysconfig.get_path('purelib'))").decode().strip())
    if not site.resolve().is_relative_to(folder.resolve()):
        raise ValueError('新环境路径不匹配')
    inherited = dict.fromkeys(sysconfig.get_path(k) for k in ('purelib', 'platlib'))
    (site / 'dab_base.pth').write_text('\n'.join(inherited) + '\n', encoding='utf8')
    if spec['wheels']:
        with tempfile.TemporaryDirectory(dir=directory()) as tmp:
            lines = [f'{p.as_uri()} --hash=sha256:{spec["wheels"][p.name]}' for p, _, _ in wheels(spec)]
            lock = Path(tmp) / 'requirements.txt'
            lock.write_text('\n'.join(lines), encoding='utf8')
            pip(
                python,
                'install',
                '--require-hashes',
                '--no-deps',
                '--no-cache-dir',
                '--no-index',
                '--only-binary=:all:',
                '--ignore-installed',
                '--no-compile',
                '-r',
                str(lock),
            )


def verify(record, ident):
    spec = registered(record['name'])
    if digest(spec) != record['spec']:
        raise ValueError('环境登记已改变')
    python = binary(spec, ident)
    if inspect(python, record['inventory']['kind']) != record['inventory']:
        raise ValueError('环境版本已改变')
    return str(python)


def publish(path, content):
    with tempfile.NamedTemporaryFile(dir=directory(), delete=False) as stream:
        stream.write(json.dumps(content).encode())
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stream.name, path)


def activate(name, confirm):
    root = directory()
    with closing(sqlite3.connect(root / 'writer.sqlite', timeout=1)) as db:
        db.execute('BEGIN IMMEDIATE')
        plan = preview(name)
        if confirm != plan['confirm']:
            raise ValueError('请重新核对环境与依赖差异')
        spec = registered(name)
        record = plan['target']
        ident = digest(record)
        folder = root / ident
        manifest = root / (ident + '.json')
        info = record['inventory']
        public = (
            dict(name=name, id=ident, kind=info['kind'], python=info['python']) if name != 'builtin' else None
        )

        def audit(status):
            with (root / 'changes.jsonl').open('a', encoding='utf8') as stream:
                stream.write(
                    json.dumps(
                        dict(at=time.time(), target=name, version=ident, confirm=confirm, status=status)
                    )
                    + '\n'
                )

        audit('requested')
        created = False
        try:
            if spec['kind'] == 'create' and not manifest.exists():
                folder.mkdir()
                created = True
                build(folder, binary(spec, ident), spec)
            python = verify(record, ident)
            if public:
                pip(python, 'check')
                if runtime_env.get('DATAFORGE_TRAINER_BUILD'):
                    run(
                        python,
                        '-c',
                        'import torch,sklearn,skops.io,xgboost,catboost,lightgbm,numpy,PIL',
                        timeout=90,
                    )
                publish(manifest, record)
            publish(root / 'active.json', dict(environment=public, revision=uuid.uuid4().hex))
        except Exception:
            if created and not manifest.exists():
                shutil.rmtree(folder)
            audit('failed')
            raise
        audit('activated')
        return public


def pin(config, worker):
    config.pop('environment', None)
    if worker.get('environment_error'):
        raise ValueError('训练环境配置无效，请联系部署管理员')
    if worker.get('environment'):
        config['environment'] = worker['environment']


def executable(config):
    if 'environment' not in config:
        return sys.executable
    ref = config['environment']
    return verify(snapshot(ref), ref['id'])


def main():
    parser = argparse.ArgumentParser(description='训练环境管理')
    parser.add_argument('action', choices=('list', 'preview', 'activate'))
    parser.add_argument('name', nargs='?')
    parser.add_argument('--confirm')
    args = parser.parse_args()
    if args.action == 'list':
        result = dict(
            active=active(),
            environments={
                name: inventory(name) for name in ['builtin', *read(directory() / 'registry.json')]
            },
        )
    elif args.action == 'preview':
        result = preview(args.name)
    else:
        result = activate(args.name, args.confirm)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
