"""Trusted local operator bridge. The web process never sees a model directory or Docker socket."""

import argparse
import json
import queue
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from dataforge import env as runtime_env
from dataforge import storage
from dataforge.models import sft
from maintenance import sft_registry as registry


def docker(*args):
    return (
        subprocess.run(['docker', *args], check=True, capture_output=True, timeout=60).stdout.decode().strip()
    )


def local_image(tag):
    # Reject remote contexts before any engine access.
    context = docker('context', 'inspect', '--format', '{{.Endpoints.docker.Host}}')
    for endpoint in (context, runtime_env.get('DOCKER_HOST') or context):
        if not endpoint.startswith(('unix://', 'npipe://')):
            raise ValueError('只允许本机 Docker 引擎。')
    value = docker('image', 'inspect', '--format', '{{.Id}}', '--', tag)
    if not value.startswith('sha256:') or not registry.HASH.fullmatch(value[7:]):
        raise ValueError('需要已构建的本地训练镜像。')
    return value[7:]


def _mount(path, target, writable=False):
    if ',' in str(path) or '"' in str(path):
        raise ValueError('挂载目录不能包含逗号或引号。')
    return ['--mount', f'type=bind,src={path},dst=/{target}' + ('' if writable else ',readonly')]


def _create(job, base, inputs, output=None):
    args = [
        'create',
        '--pull=never',
        '--name',
        'dab-sft-' + job['token'],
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
        *_mount(base, 'base'),
        *_mount(inputs, 'input'),
        *(_mount(output, 'out', True) if output else ['--interactive', '--log-driver=none']),
        'sha256:' + job['image'],
        '--run',
        job['run'],
        '--image',
        job['image'],
    ]
    if job['phase'] == 'compare':
        args.extend(['--adapter', job['adapter']])
    if not output:
        args.append('--serve')
    ident = docker(*args)
    if not registry.HASH.fullmatch(ident):
        raise ValueError('创建作业容器失败。')
    return ident


def _run(job, base, inputs, output):
    ident = _create(job, base, inputs, output)
    try:
        if sft.stopping(job):
            return False
        docker('start', ident)
        with subprocess.Popen(
            ['docker', 'wait', ident], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        ) as proc:
            try:
                while proc.poll() is None:
                    if sft.stopping(job):
                        docker('stop', '--timeout', '15', ident)
                        proc.wait(timeout=30)
                        return False
                    try:
                        proc.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        continue
                if proc.returncode or proc.stdout.read().strip() != b'0':
                    raise ValueError('训练容器未正常完成。')
            finally:
                if proc.poll() is None:
                    proc.kill()
        return not sft.stopping(job)
    finally:
        # The full ID came from this invocation's successful create, never from a workspace row.
        docker('rm', '--force', ident)


def _copy(src, dest):
    registry._regular(src)
    shutil.copyfile(src, dest)


def _inputs(job, paths, workspace, *, serving=False):
    inputs = workspace / 'input'
    inputs.mkdir()
    for name in ('plan', 'grant'):
        _copy(paths[name], inputs / (name + '.json'))
    _copy(paths['registry'] / (job['run'] + '.json'), inputs / 'run.json')
    train = job['phase'] == 'train'
    for part in () if serving else ('train', 'validation') if train else ('test',):
        _copy(paths['data'] / (part + '.jsonl'), inputs / (part + '.jsonl'))
    if not train:
        if not registry.HASH.fullmatch(job['adapter']):
            raise ValueError('适配器编号无效。')
        saved = workspace.parent / job['adapter']
        _copy(saved / 'receipt.json', inputs / 'receipt.json')
        _copy(paths['registry'] / (job['adapter'] + '.json'), inputs / 'adapter.json')
        (inputs / 'adapter').mkdir()
        for name in ('adapter_config.json', 'adapter_model.safetensors'):
            _copy(saved / 'adapter' / name, inputs / 'adapter' / name)
    return inputs


def _execute(job, paths, workspace):
    inputs = _inputs(job, paths, workspace)
    output = workspace / 'output'
    output.mkdir()
    if not _run(job, paths['base'], inputs, output):
        return sft.finish(job, None)
    result = output / 'result'
    if job['phase'] == 'compare':
        raw = registry._json(registry._read(result / 'comparison.json', 8 * 1024**2))
        return sft.finish(job, raw)
    raw = registry._json(registry._read(result / 'training.json'))
    record = registry.register(**paths, adapter=result / 'adapter', receipt=result / 'receipt.json')
    if record['run'] != job['run']:
        raise ValueError('训练输入已变更。')
    adapter = record['adapter']
    receipt = registry._json(registry._read(result / 'receipt.json'))
    if receipt['image'] != job['image'] or receipt['steps'] != raw['steps']:
        raise ValueError('训练回执不匹配。')
    dest = workspace.parent / adapter
    if dest.exists():
        # A deterministic rerun can produce the same adapter. Verify it before reusing.
        known = registry.register(**paths, adapter=dest / 'adapter', receipt=dest / 'receipt.json')
        if known != record:
            raise ValueError('适配器与已有记录不一致。')
    else:
        result.rename(dest)
    return sft.finish(job, raw, adapter)


def _line(stream, job, proc, limit):
    """A stop must take effect even when stdin is idle or a generation is in flight."""
    result = queue.Queue(maxsize=1)

    def read():
        try:
            result.put(stream.readline(limit + 1))
        except OSError:
            result.put(b'')

    threading.Thread(target=read, daemon=True).start()
    while sft.service_route(job):
        if proc.poll() is not None:
            raise ValueError('本机试用进程已退出。')
        try:
            line = result.get(timeout=0.5)
        except queue.Empty:
            continue
        if not line:
            return None
        if len(line) > limit or not line.endswith(b'\n'):
            raise ValueError('试用消息超出长度限制。')
        return registry._json(line)
    return None


def _reply(proc, job, request):
    if (
        set(request) != {'message'}
        or not isinstance(request['message'], str)
        or not request['message'].strip()
        or len(request['message'].encode()) > 4096
    ):
        raise ValueError('请提供单条试用消息。')
    route = sft.service_route(job)
    if not route:
        return None
    mode, revision = route
    proc.stdin.write(registry._encode(dict(role=mode, message=request['message'])) + b'\n')
    proc.stdin.flush()
    answer = _line(proc.stdout, job, proc, 65536)
    if answer is None:
        return None
    if sft.service_route(job) != route:
        return dict(status='discarded')
    if (
        answer.get('role') != mode
        or not isinstance(answer.get('text'), str)
        or type(answer.get('tokens')) is not int
        or not 1 <= answer['tokens'] <= 32
    ):
        raise ValueError('试用结果不匹配。')
    return dict(role=mode, revision=revision, text=answer['text'], tokens=answer['tokens'])


def _serve(job, paths, workspace):
    inputs = _inputs(job, paths, workspace, serving=True)
    ident = _create(job, paths['base'], inputs)
    proc = None
    try:
        if not sft.service_route(job):
            return
        proc = subprocess.Popen(
            ['docker', 'start', '-ai', ident],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        if _line(proc.stdout, job, proc, 128) != {'status': 'ready'}:
            raise ValueError('本机试用启动失败。')
        sft.ready_service(job)
        print('{"status":"ready","role":"base"}', flush=True)
        # Use unbuffered input so a pending read cannot hold the interpreter's stdin lock during shutdown.
        source = open(0, 'rb', buffering=0, closefd=False)
        while request := _line(source, job, proc, 32768):
            answer = _reply(proc, job, request)
            if answer is None:
                break
            print(registry._encode(answer).decode('ascii'), flush=True)
    finally:
        try:
            docker('rm', '--force', ident)
        finally:
            if proc is not None:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=15)
                proc.stdin.close()
                proc.stdout.close()


def reconcile(run, image):
    job = sft.cancellation(run, image)
    if docker('ps', '-aq', '--filter', 'name=^/dab-sft-' + job['token'] + '$'):
        raise ValueError('原作业容器仍存在，请先核对执行器和容器状态。')
    return sft.finish(job, None)


def operate(action, root, image, run):
    if action == 'reconcile':
        return reconcile(run, image)
    registry._regular(root, True)
    root = root.resolve()
    if storage.DATA.is_relative_to(root) or root.is_relative_to(storage.DATA):
        raise ValueError('训练文件必须独立于工作台数据目录。')
    paths = dict(
        base=root / 'base',
        data=root / 'data',
        registry=root / 'records',
        plan=root / 'plan.json',
        grant=root / 'grant.json',
    )
    expected = {}
    if action in ('verify', 'compare', 'serve'):
        snapshot = sft.adapter_snapshot(run, image)
        saved = root / 'artifacts' / snapshot['adapter']
        expected = dict(adapter=saved / 'adapter', receipt=saved / 'receipt.json')
    record = registry.register(**paths, **expected, existing_only=True)
    if record['run'] != run or record['plan']['gpu_mib'] != 0:
        raise ValueError('请核对 CPU 训练登记编号。')
    if expected:
        if record['adapter'] != snapshot['adapter'] or record['inputs'] != snapshot['inputs']:
            raise ValueError('请核对原始适配器登记。')
        receipt = registry._json(registry._read(expected['receipt']))
        if receipt['image'] != image or receipt['steps'] != snapshot['training']['steps']:
            raise ValueError('训练回执不匹配。')
        if action == 'verify':
            return dict(run=run, status='verified', adapter=record['adapter'])
    if action == 'stage':
        expires = registry._authorize(paths['grant'], record['inputs'])['expires']
        return sft.stage(record, image, expires)
    artifacts = root / 'artifacts'
    artifacts.mkdir(exist_ok=True)
    registry._regular(artifacts, True)
    if action == 'serve':
        job = sft.claim_service(run, image, snapshot['revision'])
        try:
            with tempfile.TemporaryDirectory(dir=artifacts) as tmp:
                _serve(job, paths, Path(tmp))
            return dict(run=run, status='stopped')
        finally:
            sft.close_service(job)
    job = sft.claim(run, image, action)
    try:
        with tempfile.TemporaryDirectory(dir=artifacts) as tmp:
            return _execute(job, paths, Path(tmp))
    except (Exception, KeyboardInterrupt):
        # A stale claim must not change a later attempt, even after a control-plane error.
        if sft.finish(job, None)['status'] == 'cancelled':
            return dict(run=run, status='cancelled')
        raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='登记或领取一次管理员已确认的本机 CPU 微调作业。')
    parser.add_argument('action', choices=['stage', 'train', 'compare', 'verify', 'serve', 'reconcile'])
    parser.add_argument('--root', required=True, type=Path)
    parser.add_argument('--image', required=True)
    parser.add_argument('--run', required=True)
    args = parser.parse_args()
    if not runtime_env.get('DATAFORGE_DATA_DIR') or not (storage.DATA / 'state.sqlite').is_file():
        parser.error('请显式指定已初始化的 DATAFORGE_DATA_DIR。')
    try:
        info = operate(args.action, args.root, local_image(args.image), args.run)
    except Exception as exc:
        parser.error('请检查工作区、训练授权、审批状态与本机镜像。' + type(exc).__name__)
    print(json.dumps({k: info[k] for k in ('run', 'status', 'adapter') if k in info}))
