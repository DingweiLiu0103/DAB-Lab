"""Opt-in local DAB setup. Keep mutable data and credentials out of the source tree."""

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from dataforge import env as runtime_env

HERE = Path(__file__).resolve().parent
DB = {'postgres': ('postgres', 'DATAFORGE_POSTGRES_DSN'), 'mongodb': ('mongo', 'DATAFORGE_MONGO_URI')}


def configure(runtime, argv):
    flags = {flag for flag in ('--prepare-all', '--watch-import', '--qwen-baseline') if flag in argv}
    for flag in flags:
        argv.remove(flag)
    pointer = runtime / 'lab-home.txt'
    location = runtime_env.get('DATAFORGE_HOME')
    if not location and pointer.is_file():
        location = pointer.read_text(encoding='utf-8-sig').strip()
    if not location:
        if flags:
            raise SystemExit('请用 DATAFORGE_HOME 指定独立数据库目录。')
        return None
    home = Path(location).resolve()
    if not home.is_dir() and '--prepare-all' not in flags:
        raise SystemExit('评测数据盘未就绪，请检查 DATAFORGE_HOME 或 lab-home.txt。')
    home.mkdir(parents=True, exist_ok=True)
    os.environ['DATAFORGE_HOME'] = str(home)
    os.environ['DATAFORGE_OFFICIAL_DATA_DIR'] = str(home / 'data')
    if flags:
        runtime.mkdir(parents=True, exist_ok=True)
        pointer.write_text(str(home), encoding='utf-8')
    return home, flags


def command(script, *args):
    env = os.environ.copy()
    for prefix in ('DAB_', 'DATAFORGE_'):
        for suffix in ('API_KEY', 'MONGO_URI', 'POSTGRES_DSN'):
            env.pop(prefix + suffix, None)
    return (
        subprocess.run(
            [sys.executable, '-X', 'utf8', '-u', str(HERE / (script + '.py')), *args],
            stdin=subprocess.DEVNULL,
            env=env,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        ).returncode
        == 0
    )


def connect(home, kind, *, create=False):
    script, env = DB[kind]
    path = home / script / 'readonly.env'
    if not create and not path.is_file():
        return False
    if not command(script, 'start'):
        return False
    value = path.read_text(encoding='utf-8').strip()
    if not value:
        return False
    os.environ[env] = value
    return True


def transferred(spec):
    """Count downloaded bytes for display only. Checksums are verified on import."""
    from dataforge.datasets import official_dab as dab

    from .fetch import parts_dir

    total = 0
    for e in dab.data_entries(spec['name']):
        if dab._present(e):
            total += e['size']
        else:
            folder = parts_dir(e)
            try:
                total += sum(f.stat().st_size for f in folder.iterdir() if f.name.isdigit())
            except OSError:
                pass
    return min(total, spec['bytes'])


def update(name, message, status='running'):
    from dataforge.datasets import catalog

    with catalog.INSTALL_LOCK:
        prior = catalog.INSTALLS.get(name, {})
        if message != prior.get('message') or status != prior.get('status'):
            print(name, status, message, flush=True)
        catalog.INSTALLS[name] = {'dataset': name, 'status': status, 'message': message}


def install_one(spec, restored):
    from dataforge import storage as s
    from dataforge.datasets import databases
    from dataforge.datasets import official_dab as dab
    from dataforge.evaluation import engine

    name = spec['name']
    for kind in spec['external']:
        if (name, kind) in restored:
            continue
        update(name, '正在恢复 ' + kind)
        if not command(DB[kind][0], 'restore', name):
            raise ValueError('数据库恢复未通过')
        restored.add((name, kind))
    update(name, '正在校验数据和表结构')
    ds = dab.build_dataset(dataset=name)
    schema = databases.schema(ds['databases'])
    if not all(entry.get('rows') or entry.get('collections') for entry in schema.values()):
        raise ValueError('数据库没有可读表或集合')
    s.put('datasets', ds)
    engine.WAKE.set()
    update(name, '已校验并接入', 'completed')


def launch_baseline():
    """Only called on explicit CLI request. A normal restart never submits a new run."""
    from dataforge import storage as s
    from dataforge.datasets import official_dab as dab
    from dataforge.evaluation import experiments

    name = 'Qwen4 · DAB 全量基线 · 104 题'
    model = s.get('models', 'default')
    if model['model'] != 'Qwen4-35B-A3B' or not s.model_key(model):
        raise ValueError('请先检查 Qwen4 默认连接')
    for e in s.history():
        if e.get('provision_all') and e.get('batch_name') == name:
            print('Existing baseline', e['id'], e['status'], flush=True)
            return e['id']
    ids = [r['dataset_id'] for r in dab.catalog()]
    run = experiments.create_batch(
        {
            'name': name,
            'architectures': ['react'],
            'model_ids': ['default'],
            'dataset_ids': ids,
            'repeats': 1,
            'python_tool': True,
            'temperature': 0,
            'max_tokens': 4096,
            'max_steps': 20,
            'trial_timeout': 600,
        },
        provision_all=True,
    )
    ident = run['experiments'][0]['id']
    print('Baseline', ident, run['id'], flush=True)
    return ident


def monitor(home, flags, connected):
    from concurrent.futures import ThreadPoolExecutor

    from dataforge.datasets import official_dab as dab
    from dataforge.evaluation import engine

    new = '--prepare-all' in flags
    launch = '--qwen-baseline' in flags
    specs = dab.catalog()
    pending = {r['name']: r for r in specs}
    restored = set()
    errors = {}
    retry = {}
    with ThreadPoolExecutor(max_workers=3) as workers:
        downloads = workers.submit(command, 'fetch') if new else None
        starting = {}
        while pending or launch:
            for kind, (script, env) in DB.items():
                if kind in connected or time.monotonic() < retry.get(kind, 0):
                    continue
                if kind not in starting:
                    if new or (home / script / 'readonly.env').is_file():
                        starting[kind] = workers.submit(connect, home, kind, create=new)
                elif starting[kind].done():
                    if starting.pop(kind).result():
                        connected.add(kind)
                    else:
                        retry[kind] = time.monotonic() + 90
            for name, spec in list(pending.items()):
                if time.monotonic() < retry.get(name, 0):
                    continue
                available = transferred(spec)
                if available < spec['bytes'] or not all(dab._present(e) for e in dab.data_entries(name)):
                    if downloads and downloads.done() and not downloads.result():
                        update(name, '下载未完成，请重试', 'failed')
                    else:
                        update(name, '数据下载 ' + str(min(99, available * 100 // spec['bytes'])) + '%')
                    continue
                if set(spec['external']) - connected:
                    update(name, '等待数据库服务')
                    continue
                try:
                    install_one(spec, restored)
                    del pending[name]
                except Exception as exc:
                    errors[name] = errors.get(name, 0) + 1
                    retry[name] = time.monotonic() + min(600, 30 * errors[name])
                    update(name, '接入失败，将自动重试 · ' + type(exc).__name__, 'failed')
            if launch and any(r['name'] not in pending for r in specs):
                try:
                    launch_baseline()
                    launch = False
                except ValueError as exc:
                    if 'Git 数据文件' not in str(exc):
                        print('未启动基线：' + str(exc)[:120], flush=True)
                        launch = False
            if pending or launch:
                time.sleep(10)
        engine.WAKE.set()
        print('All datasets registered.', flush=True)


def begin(options):
    if not options:
        return
    home, flags = options
    connected = {kind for kind in DB if connect(home, kind)}
    if flags:
        threading.Thread(target=monitor, args=(home, flags, connected), daemon=True, name='DAB setup').start()
