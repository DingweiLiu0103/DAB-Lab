"""Isolate each training run in a short-lived child and supervise it from one worker."""

import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from dataforge import env as runtime_env

from . import automl, environments, node_logs, node_report
from . import resources as budgets
from .catalog import CATALOG
from .checks import PreviewRunner
from .devices import visible_uuid
from .queue import configured


class CpuSampler:
    """Measure container CPU time between heartbeats against the current cgroup quota."""

    def __init__(self, path=Path('/sys/fs/cgroup/cpu.stat')):
        self.path = path
        self.previous = None

    def percent(self, cores):
        previous, self.previous = self.previous, None
        if not cores or cores <= 0:
            return None
        try:
            fields = dict(line.split() for line in self.path.read_text().splitlines())
            usage = int(fields['usage_usec'])
        except (OSError, KeyError, ValueError):
            return None
        now = time.monotonic()
        self.previous = now, usage, cores
        if previous is None:
            return None
        stamp, start, quota = previous
        if quota != cores or usage < start or now <= stamp:
            return None
        return round(100 * (usage - start) / (1_000_000 * (now - stamp) * cores), 2)


def resources(info):
    """Report cgroup v2 limits and device readings. Absent counters stay unknown."""
    readings = dict(info, **budgets.limits())
    if info['gpu']:
        import torch

        try:
            free, total = torch.cuda.mem_get_info()
            readings.update(vram=total, vram_used=total - free)
        except RuntimeError:
            pass
        try:
            # Compose exposes one card. Never attribute a different card's load to this worker.
            output = subprocess.check_output(
                ['nvidia-smi', '--query-gpu=uuid,utilization.gpu', '--format=csv,noheader,nounits'],
                timeout=2,
                text=True,
                stderr=subprocess.DEVNULL,
            )
            # A device index can change between host and container. Reject ambiguous output.
            (line,) = output.strip().splitlines()
            device, load = (field.strip() for field in line.split(','))
            if not device.startswith('GPU-'):
                return readings
            identity = 'GPU-' + str(uuid.UUID(device[4:]))
            if identity != visible_uuid(torch.cuda):
                return readings
            readings['gpu_uuid'] = identity
            utilization = int(load)
            if 0 <= utilization <= 100:
                readings['utilization'] = utilization
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return readings


def probe():
    import catboost
    import lightgbm
    import sklearn
    import skops.io
    import torch
    import xgboost

    gpu = None
    if torch.cuda.is_available():
        # Verify kernel execution before advertising the device.
        torch.ones(1, device='cuda').sum().item()
        gpu = torch.cuda.get_device_name(0)
    if not gpu and runtime_env.get('DATAFORGE_REQUIRE_CUDA') == '1':
        raise SystemExit('CUDA 不可用，请检查主机驱动及容器 GPU 分配')
    weight = torch.nn.Parameter(torch.ones(1, device='cuda' if gpu else 'cpu'))
    optimizer = torch.optim.Adam([weight])
    weight.sum().backward()
    optimizer.step()
    if not weight.item() < 1:
        raise RuntimeError('优化器自检失败')
    from .provenance import source_hash

    return dict(
        training_code=source_hash(),
        gpu=gpu,
        torch=str(torch.__version__),
        sklearn=sklearn.__version__,
        xgboost=xgboost.__version__,
        lightgbm=lightgbm.__version__,
        catboost=catboost.__version__,
        skops=skops.__version__,
        custom_layers=True,
        extended_layers=True,
        branches=True,
        algorithms=list(CATALOG),
        previews=True,
        custom_split=True,
        cross_validation=True,
        epoch_control=True,
        batches=True,
        mixed_tables=True,
        workbench=True,
        automl_version=automl.VERSION,
        evaluation=True,
        assessment=True,
        serving=1,
        project_jobs=True,
    )


def launch(queue, ident, device=None):
    entry = queue.inputs(ident)
    if not entry:
        return
    config = entry[0]
    python = environments.executable(config)
    env = environments.isolated() if 'environment' in config else os.environ.copy()
    env.update(budgets.child_environment(config, budgets.limits()))
    if device is None and budgets.uses_gpu(config) and runtime_env.get('DATAFORGE_REQUIRE_CUDA') == '1':
        import torch

        device = visible_uuid(torch.cuda)
        if not device:
            raise ValueError('无法核对训练设备，请检查 CUDA 可见范围。')
    if device is not None:
        if bool(device) != budgets.uses_gpu(config):
            raise ValueError('分配设备与任务不一致')
        env.update(CUDA_VISIBLE_DEVICES=device, DATAFORGE_ASSIGNED_GPU=device)
    del entry
    if not queue.running(ident):
        return
    child = subprocess.Popen([python, '-m', 'dataforge.training.run', ident], env=env)
    child.memory_mib = config.get('resources', {}).get('memory_mib')
    return child


def supervise(queue, ident, beat, token):
    node_logs.record(queue, token, ident, 'started')
    next_log = time.monotonic() + 3
    deadline = time.monotonic() + 1800
    try:
        child = launch(queue, ident)
        if child is None:
            return
    except (OSError, ValueError, KeyError, TypeError):
        queue.finish(ident, '任务绑定的训练环境或设备不可用，请核对登记、版本和设备')
        node_logs.record(queue, token, ident)
        return
    with child:
        try:
            while child.poll() is None:
                beat()
                if not queue.running(ident):
                    break
                if budgets.exceeded(child):
                    queue.finish(ident, '训练进程常驻内存超过任务配额，请增加内存或减少样本')
                    break
                if time.monotonic() >= next_log:
                    node_logs.record(queue, token, ident)
                    next_log = time.monotonic() + 3
                if time.monotonic() >= deadline:
                    queue.finish(ident, '超过 30 分钟上限，请减少轮数或样本量')
                    break
                time.sleep(0.5)
        finally:
            if child.poll() is None:
                child.kill()
    # No-op when the child committed a result or the user cancelled.
    queue.finish(ident, '训练进程异常退出，请检查内存、驱动和容器日志')
    node_logs.record(queue, token, ident)


def healthy(queue, marker):
    # A restored database can still hold the *previous* trainer's unexpired heartbeat.
    # Only the container that acquired the lease has a matching marker on its private tmpfs.
    try:
        token = marker.read_text(encoding='ascii')
    except (OSError, UnicodeError):
        return False
    with queue.open() as db:
        return queue.owns_lease(db, token)


def main():
    os.umask(0o077)
    queue = configured()
    if not queue:
        raise SystemExit('请设置 DATAFORGE_TRAINING_DIR')
    marker = Path(tempfile.gettempdir()) / 'dab-trainer.lease'
    if sys.argv[1:] == ['--health']:
        raise SystemExit(0 if healthy(queue, marker) else 1)
    marker.unlink(missing_ok=True)
    info = probe()
    # A recently stopped container can leave a valid lease for up to 20 seconds.
    with queue.open() as db:
        while queue.online(db):
            time.sleep(1)
    token = uuid.uuid4().hex
    last = 0
    cpu = CpuSampler()
    host = budgets.HostSampler()
    previews = PreviewRunner(queue)
    pool = None
    if runtime_env.get('DATAFORGE_GPU_POOL'):
        from . import gpu_pool

        ids = gpu_pool.devices(runtime_env.required('DATAFORGE_GPU_POOL'))
        if not info['gpu']:
            raise SystemExit('多卡模式需要 CUDA 训练环境')
        pool = gpu_pool.Pool(queue, token, ids, int(runtime_env.get('DATAFORGE_GPU_MIN_FREE_MIB', '2048')))

    def beat():
        nonlocal last
        if time.monotonic() - last >= 3 or not last:
            readings = resources(dict(info, gpu=None) if pool else info)
            readings['cpu_percent'] = cpu.percent(readings.get('cpus'))
            readings['host'] = host.read()
            if pool:
                readings['gpu'] = 'CUDA · ' + str(len(pool.ids))
                raw = gpu_pool.readings()
                if not last:
                    cards = list(gpu_pool.inventory(raw, pool.ids).values())
                    readings['resource_limits'] = budgets.capacity(dict(readings, cards=cards))
                    queue.heartbeat(token, readings)
                readings['cards'] = pool.refresh(raw)
                if not any(x['healthy'] for x in readings['cards']):
                    readings['gpu'] = None
            readings['resource_limits'] = budgets.capacity(readings)
            try:
                current = environments.active()
                if current:
                    readings['environment'] = current
            except (OSError, ValueError, KeyError, TypeError):
                readings['environment_error'] = True
            queue.heartbeat(token, readings)
            node_report.heartbeat(token, readings)
            last = time.monotonic()
        previews.tick()

    try:
        beat()
        with marker.open('x', encoding='ascii') as f:
            f.write(token)
        while True:
            beat()
            if pool:
                pool.tick()
                time.sleep(0.5)
                continue
            ident = queue.claim(token)
            if ident:
                supervise(queue, ident, beat, token)
            else:
                time.sleep(1)
    finally:
        if pool:
            pool.close()


if __name__ == '__main__':
    main()
