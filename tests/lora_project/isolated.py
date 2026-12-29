"""Run an isolated two-process LoRA rehearsal against a local, already built image."""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from uuid import uuid4

from maintenance import sft_registry

LIMITS = [
    '--rm',
    '--pull=never',
    '--network=none',
    '--read-only',
    '--cap-drop=ALL',
    '--security-opt=no-new-privileges',
    '--user=10001:10001',
    '--pids-limit=96',
    '--cpus=2',
    '--memory=3g',
    '--memory-swap=3g',
    '--tmpfs=/tmp:rw,nosuid,noexec,size=256m',
]


def mount(path, dest, write=False):
    return ['--mount', f'type=bind,src={path},dst={dest}' + ('' if write else ',readonly')]


def put(path, obj):
    path.write_text(json.dumps(obj), encoding='utf8')
    return path


def check(ok):
    if not ok:
        raise AssertionError('Unexpected isolated SFT result')


def launch(cmd, code=0):
    proc = subprocess.run(cmd, capture_output=True, timeout=150)
    if proc.returncode != code:
        raise AssertionError((proc.returncode, proc.stdout[-300:], proc.stderr[-500:]))
    check(b'private rule' not in proc.stdout + proc.stderr)
    return proc.stdout


def generate(root, tag):
    endpoint = (
        os.environ.get('DOCKER_HOST')
        or launch(['docker', 'context', 'inspect', '--format', '{{.Endpoints.docker.Host}}']).decode().strip()
    )
    check(endpoint.startswith(('npipe://', 'unix://')))
    image = launch(['docker', 'image', 'inspect', tag, '--format', '{{.Id}}']).decode().strip()
    digest = image.removeprefix('sha256:')
    check(sft_registry.HASH.fullmatch(digest))
    fixture = Path(__file__).with_name('fixture.py').resolve()
    launch(
        [
            'docker',
            'run',
            *LIMITS,
            *mount(fixture, '/fixture.py'),
            *mount(root, '/out', True),
            '--entrypoint=python',
            image,
            '/fixture.py',
        ]
    )
    return image


def exercise(root, tag):
    image = generate(root, tag)
    digest = image.removeprefix('sha256:')
    base, data, store = root / 'base', root / 'data', root / 'records'
    store.mkdir()
    plan = dict(
        target_modules=['q_proj', 'v_proj'],
        r=4,
        lora_alpha=8,
        lora_dropout=0.0,
        learning_rate=0.01,
        batch_size=4,
        seed=73,
        max_length=64,
        max_steps=16,
        gpu_mib=0,
    )

    def stage(name, params, parts):
        folder = root / name
        folder.mkdir()
        args = dict(base=base, data=data, plan=put(folder / 'plan.json', params))
        preview = sft_registry.register(**args)
        grant = dict(purpose='sft', inputs=preview['inputs'], expires='2099-01-01', reference='synthetic')
        args.update(registry=store, grant=put(folder / 'grant.json', grant))
        run = sft_registry.register(**args)['run']
        shutil.copyfile(store / (run + '.json'), folder / 'run.json')
        for part in parts:
            shutil.copyfile(data / (part + '.jsonl'), folder / (part + '.jsonl'))
        return args, folder, run

    def command(folder, out, run, adapter=None):
        out.mkdir()
        cmd = [
            'docker',
            'run',
            *LIMITS,
            *mount(base, '/base'),
            *mount(folder, '/input'),
            *mount(out, '/out', True),
            image,
            '--run',
            run,
            '--image',
            digest,
        ]
        if adapter:
            cmd += ['--adapter', adapter]
        return cmd

    args, train, run = stage('train', plan, ['train', 'validation'])
    output = root / 'trained'
    cmd = command(train, output, run)
    check(not (train / 'test.jsonl').exists())
    # A holdout accidentally mounted alongside training must fail before optimizer startup.
    extra = train / 'test.jsonl'
    shutil.copyfile(data / 'test.jsonl', extra)
    check(not launch(cmd, 2) and not list(output.iterdir()))
    extra.unlink()
    launch(cmd)
    job = output / 'result'
    metrics = json.loads((job / 'training.json').read_text('utf8'))
    check(all(metrics[k] is True for k in ('frozen', 'updated', 'reloaded', 'rollback')))
    check(metrics['steps'] == 16 and metrics['device'] == 'cpu' and metrics['validation']['samples'] == 4)
    check(metrics['train']['supervised_tokens'] == 34 and metrics['validation']['supervised_tokens'] == 8)
    check('private rule' not in json.dumps(metrics))
    check(metrics['first_loss'] > 0 and metrics['last_loss'] > 0 and metrics['validation']['loss'] > 0)
    print(
        'Training and validation losses',
        *(round(x, 5) for x in (metrics['first_loss'], metrics['last_loss'], metrics['validation']['loss'])),
        flush=True,
    )
    bound = sft_registry.register(**args, adapter=job / 'adapter', receipt=job / 'receipt.json')
    adapter = bound['adapter']
    record = store / (adapter + '.json')
    check(json.loads(record.read_text())['image'] == digest)
    launch(cmd, 2)
    check(json.loads((job / 'training.json').read_text()) == metrics)
    print('PASS fit, 17 assistant turns, reload, rollback, image receipt and no overwrite', flush=True)

    _, test, ident = stage('evaluate', plan, ['test'])
    check(run == ident and not (test / 'train.jsonl').exists())
    shutil.copyfile(record, test / 'adapter.json')
    shutil.copyfile(job / 'receipt.json', test / 'receipt.json')
    shutil.copytree(job / 'adapter', test / 'adapter')
    target = root / 'evaluated'
    launch(command(test, target, run, adapter))
    report = json.loads((target / 'result' / 'comparison.json').read_text('utf8'))
    check(
        report['run'] == run
        and report['adapter'] == adapter
        and report['test_sha256'] == bound['data']['test']['sha256']
    )
    check(len(report['trials']) == 4 and 'private rule' not in json.dumps(report))
    for role in ('base', 'adapted'):
        summary = report[role]
        check(summary['samples'] == 4 and summary['passed'] == sum(row[role] for row in report['trials']))
        check(summary['latency_ms'] > 0 and summary['cost'] is None and summary['gpu_bytes'] is None)
    print('PASS isolated comparison', report['base']['passed'], report['adapted']['passed'], flush=True)

    rejected = root / 'wrong-image'
    wrong = command(test, rejected, run, adapter)
    wrong[wrong.index('--image') + 1] = '0' * 64
    check(not launch(wrong, 2) and not list(rejected.iterdir()))
    config = base / 'config.json'
    before = config.read_bytes()
    config.write_bytes(before + b' ')
    rejected = root / 'wrong-base'
    check(not launch(command(test, rejected, run, adapter), 2) and not list(rejected.iterdir()))
    config.write_bytes(before)
    print('PASS unexpected split, changed image and different base rejected', flush=True)
    (test / 'test.jsonl').write_bytes((test / 'test.jsonl').read_bytes().replace(b'zone', b'other'))
    rejected = root / 'changed'
    launch(command(test, rejected, run, adapter), 2)
    check(not list(rejected.iterdir()))
    _, gpu, gpu_id = stage('gpu', dict(plan, gpu_mib=2048), ['train', 'validation'])
    rejected = root / 'gpu-failed'
    launch(command(gpu, rejected, gpu_id), 2)
    check(not list(rejected.iterdir()))
    print('PASS changed holdout rejected, no fallback on missing CUDA', flush=True)

    _, busy, busy_id = stage('long', dict(plan, max_steps=100000), ['train', 'validation'])
    aborted = root / 'cancelled'
    cmd = command(busy, aborted, busy_id)
    name = 'dab-sft-test-' + uuid4().hex
    cmd[2:2] = ['--name', name]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
        try:
            for line in proc.stdout:
                if line.strip() == b'training-started':
                    break
            else:
                raise AssertionError('training did not start')
            launch(['docker', 'stop', '--timeout', '15', name])
            check(proc.wait(timeout=30) == 130)
        finally:
            if proc.poll() is None:
                subprocess.run(['docker', 'stop', name], capture_output=True, timeout=30)
    check(not list(aborted.iterdir()))
    check(not launch(['docker', 'ps', '-aq', '--filter', f'name=^/{name}$']).strip())
    print('PASS cancelled real optimizer process, container released, no partial publication')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('image')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        exercise(Path(temp), args.image)
