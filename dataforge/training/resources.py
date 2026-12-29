"""Read-only Linux counters and per-run budgets. No Docker socket or host mounts."""

import math
import os
from pathlib import Path

from dataforge import env as runtime_env

MIB = 1024**2
CGROUP = Path('/sys/fs/cgroup')


class HostSampler:
    def __init__(self, proc=Path('/proc')):
        self.proc = proc
        self.previous = None

    def read(self):
        result = {}
        before, self.previous = self.previous, None
        try:
            rows = (self.proc / 'stat').read_text().splitlines()
            # guest and guest_nice are already included in user and nice.
            counters = tuple(map(int, rows[0].split()[1:9]))
            if len(counters) == 8:
                self.previous = counters
                result['cpus'] = sum(row.startswith('cpu') for row in rows[1:])
                if before:
                    delta = [a - b for a, b in zip(counters, before)]
                    if min(delta) >= 0 and sum(delta):
                        result['cpu_percent'] = round(100 * (1 - sum(delta[3:5]) / sum(delta)), 2)
        except (OSError, ValueError, IndexError):
            pass
        try:
            values = {
                k: int(v) * 1024
                for k, v, *rest in (line.split() for line in (self.proc / 'meminfo').read_text().splitlines())
            }
            for label, total, available in [
                ('memory', 'MemTotal:', 'MemAvailable:'),
                ('swap', 'SwapTotal:', 'SwapFree:'),
            ]:
                if 0 <= values.get(available, -1) <= values.get(total, -1):
                    result[label] = values[total]
                    result[label + '_used'] = values[total] - values[available]
        except (OSError, ValueError):
            pass
        return result


def limits(root=CGROUP):
    result = {}
    try:
        quota, period = (root / 'cpu.max').read_text().split()
        available = len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else os.cpu_count()
        result['cpus'] = available if quota == 'max' else min(available, int(quota) / int(period))
    except (OSError, TypeError, ValueError, ZeroDivisionError):
        pass
    try:
        value = (root / 'memory.max').read_text().strip()
        if value == 'max':
            result['memory'] = HostSampler().read()['memory']
        else:
            result['memory'] = int(value)
        result['memory_used'] = int((root / 'memory.current').read_text())
    except (OSError, ValueError, KeyError):
        pass
    return result


def threads(cpus=None):
    setting = runtime_env.get('DATAFORGE_TRAINER_THREADS', '2')
    maximum = max(1, math.floor(cpus or 2))
    if setting == 'auto':
        return maximum
    if int(setting) < 1:
        raise ValueError('训练线程数必须为正整数或 auto')
    return min(maximum, int(setting))


def gpu_budget():
    value = int(runtime_env.get('DATAFORGE_GPU_MEMORY_MIB', '0'))
    if value and value < 256:
        raise ValueError('显存上限至少为 256 MiB')
    return value


def capacity(readings):
    if not readings.get('cpus') or not readings.get('memory'):
        return None
    vram = readings.get('vram', 0) // MIB
    if readings.get('cards'):
        vram = max((card.get('total', 0) for card in readings['cards']), default=0)
    return dict(
        cpus=threads(readings['cpus']),
        memory_mib=readings['memory'] // MIB,
        vram_mib=min(vram, gpu_budget() or vram),
    )


def uses_gpu(config):
    return config.get('device') == 'cuda' or config.get('automl', {}).get('neural_device') == 'cuda'


def validate(request, gpu):
    keys = {'cpus', 'memory_mib', 'vram_mib'}
    if (
        not isinstance(request, dict)
        or set(request) != keys
        or any(type(v) is not int for v in request.values())
        or request['cpus'] < 1
        or request['memory_mib'] < 512
        or (request['vram_mib'] < 256 if gpu else request['vram_mib'] != 0)
    ):
        raise ValueError('请检查任务 CPU、内存和显存配额')


def check(config, maximum):
    if 'resources' not in config:
        return
    request = config['resources']
    validate(request, uses_gpu(config))
    if not maximum or any(v > maximum.get(k, 0) for k, v in request.items()):
        raise ValueError('资源申请超过训练节点上限，请降低配额或刷新节点状态')


def defaults(config, maximum):
    return dict(
        cpus=min(4, maximum['cpus']),
        memory_mib=min(4096, maximum['memory_mib']),
        vram_mib=min(2048, maximum['vram_mib']) if uses_gpu(config) else 0,
    )


def waiting(request, info, free_vram=None):
    host = info.get('host', {})
    if 'memory_used' not in host:
        return '等待内存读数'
    # memory.max includes the supervisor and page cache. Charging memory.current here
    # would leave a full-size request permanently queued even on an idle trainer.
    available = host['memory'] - host['memory_used']
    missing = request['memory_mib'] - available // MIB
    if missing > 0:
        return f'等待可用内存，还差 {missing} MiB'
    if request['vram_mib']:
        if free_vram is None:
            if 'vram_used' not in info:
                return '等待显存读数'
            free_vram = (info['vram'] - info['vram_used']) // MIB
        missing = request['vram_mib'] - free_vram
        if missing > 0:
            return f'等待可用显存，还差 {missing} MiB'
    return ''


def child_environment(config, readings):
    # The child checks the assigned card again after CUDA visibility has been restricted.
    maximum = capacity(readings)
    if maximum and uses_gpu(config):
        maximum['vram_mib'] = gpu_budget() or config.get('resources', {}).get('vram_mib', 0)
    check(config, maximum)
    count = config.get('resources', {}).get('cpus') or min(4, threads(readings.get('cpus')))
    return {
        key: str(count)
        for key in ('DATAFORGE_TRAINER_THREADS', 'OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS')
    }


def run_threads():
    return threads(limits().get('cpus'))


def restrict_cpu():
    # Called before importing numerical libraries so their native threads inherit the mask.
    if hasattr(os, 'sched_getaffinity'):
        allowed = sorted(os.sched_getaffinity(0))
        os.sched_setaffinity(0, allowed[: run_threads()])


def restrict_cuda(cuda, config):
    requested = config.get('resources', {}).get('vram_mib', 0)
    ceiling = gpu_budget()
    if ceiling and requested > ceiling:
        raise ValueError('申请显存超过训练节点上限')
    budget = (requested or ceiling) * MIB
    if budget:
        free, total = cuda.mem_get_info()
        if free < budget:
            raise ValueError('当前空闲显存不足，请降低显存配额或稍后重试')
        cuda.set_per_process_memory_fraction(budget / total)


def exceeded(child, proc=Path('/proc')):
    limit = getattr(child, 'memory_mib', None)
    if not limit:
        return False
    try:
        for line in (proc / str(child.pid) / 'status').read_text().splitlines():
            if line.startswith('VmRSS:'):
                return int(line.split()[1]) > limit * 1024
    except (OSError, ValueError, IndexError):
        pass
    return False
