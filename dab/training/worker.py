"""Isolate each training run in a short-lived child and supervise it from one worker."""

import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from . import automl
from .catalog import CATALOG
from .checks import PreviewRunner
from .queue import configured


def resources(info):
    """Report cgroup v2 limits and device readings. Absent counters stay unknown."""
    readings = dict(info)
    root = Path('/sys/fs/cgroup')
    try:
        quota, period = (root / 'cpu.max').read_text().split()
        if quota != 'max':
            readings['cpus'] = int(quota) / int(period)
        limit = (root / 'memory.max').read_text()
        if limit.strip() != 'max':
            readings['memory'] = int(limit)
            readings['memory_used'] = int((root / 'memory.current').read_text())
    except (OSError, ValueError, ZeroDivisionError):
        pass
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
            if device.startswith('GPU-'):
                readings['gpu_uuid'] = 'GPU-' + str(uuid.UUID(device[4:]))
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
    if not gpu and os.getenv('DAB_REQUIRE_CUDA') == '1':
        raise SystemExit('CUDA 不可用，请检查主机驱动及容器 GPU 分配')
    weight = torch.nn.Parameter(torch.ones(1, device='cuda' if gpu else 'cpu'))
    optimizer = torch.optim.Adam([weight])
    weight.sum().backward()
    optimizer.step()
    if not weight.item() < 1:
        raise RuntimeError('优化器自检失败')
    return dict(
        gpu=gpu,
        torch=str(torch.__version__),
        sklearn=sklearn.__version__,
        xgboost=xgboost.__version__,
        lightgbm=lightgbm.__version__,
        catboost=catboost.__version__,
        skops=skops.__version__,
        custom_layers=True,
        branches=True,
        algorithms=list(CATALOG),
        previews=True,
        custom_split=True,
        cross_validation=True,
        batches=True,
        mixed_tables=True,
        workbench=True,
        automl_version=automl.VERSION,
        evaluation=True,
        assessment=True,
    )


def supervise(queue, ident, beat):
    deadline = time.monotonic() + 1800
    with subprocess.Popen([sys.executable, '-m', 'dab.training.run', ident]) as child:
        try:
            while child.poll() is None:
                beat()
                if not queue.running(ident):
                    break
                if time.monotonic() >= deadline:
                    queue.finish(ident, '超过 30 分钟上限，请减少轮数或样本量')
                    break
                time.sleep(0.5)
        finally:
            if child.poll() is None:
                child.kill()
    # No-op when the child committed a result or the user cancelled.
    queue.finish(ident, '训练进程异常退出，请检查内存、驱动和容器日志')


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
        raise SystemExit('请设置 DAB_TRAINING_DIR')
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
    previews = PreviewRunner(queue)

    def beat():
        nonlocal last
        if time.monotonic() - last >= 3 or not last:
            queue.heartbeat(token, resources(info))
            last = time.monotonic()
        previews.tick()

    beat()
    with marker.open('x', encoding='ascii') as f:
        f.write(token)
    while True:
        beat()
        ident = queue.claim(token)
        if ident:
            supervise(queue, ident, beat)
        else:
            time.sleep(1)


if __name__ == '__main__':
    main()
