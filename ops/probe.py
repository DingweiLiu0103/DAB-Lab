"""Read-only Linux probes run as the configured SSH user, never with sudo."""

import json
import os
import platform
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path


def run(*args, timeout=2, report_failure=False):
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            timeout=timeout,
            text=True,
            errors='replace',
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1', LC_ALL='C'),
        )
        if not result.returncode:
            return result.stdout.strip()[:2048]
        if report_failure and result.stdout.strip():
            return '冲突 · ' + result.stdout.strip()[:512]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def sample(root):
    result = dict(
        time=time.time(),
        system=platform.system() + ' ' + platform.release(),
        cpu=None,
        memory=None,
        network=None,
        disk=None,
        gpus=[],
    )
    try:
        with open('/proc/stat') as f:
            values = list(map(int, f.readline().split()[1:9]))
        result['cpu'] = [sum(values), values[3] + values[4]]
        mem = {
            row.split(':')[0]: int(row.split()[1]) * 1024
            for row in Path('/proc/meminfo').read_text().splitlines()
        }
        result['memory'] = [mem['MemTotal'] - mem['MemAvailable'], mem['MemTotal']]
        rows = [
            row.split(':', 1)[1].split()
            for row in Path('/proc/net/dev').read_text().splitlines()[2:]
            if row.split(':')[0].strip() != 'lo'
        ]
        if rows:
            result['network'] = [sum(int(row[i]) for row in rows) for i in (0, 8)]
    except (OSError, ValueError, IndexError, KeyError):
        pass
    try:
        disk = shutil.disk_usage(root)
        result['disk'] = [disk.used, disk.total]
        result['free'] = disk.free
    except OSError:
        pass
    info = run(
        'nvidia-smi',
        '--query-gpu=index,uuid,name,driver_version,utilization.gpu,memory.used,memory.total',
        '--format=csv,noheader,nounits',
    )
    for line in (info or '').splitlines()[:32]:
        fields = [part.strip() for part in line.split(',')]
        if len(fields) == 7:
            i, device, name, driver, load, used, total = fields
            try:
                identity = 'GPU-' + str(uuid.UUID(device[4:])) if device.startswith('GPU-') else None
            except ValueError:
                identity = None
            result['gpus'].append(
                dict(
                    index=i,
                    uuid=identity,
                    name=name,
                    driver=driver,
                    load=int(load) if load.isdigit() and int(load) <= 100 else None,
                    memory=[int(used) * 1048576, int(total) * 1048576]
                    if used.isdigit() and total.isdigit() and 0 < int(total) >= int(used)
                    else None,
                )
            )
    return result


def diagnose(root, python):
    stats = sample(root)
    checks = []

    def add(label, ok, detail, advice):
        checks.append(dict(label=label, ok=bool(ok), detail=detail, advice='' if ok else advice))

    ver = run(python, '-I', '-B', '-V')
    add('Python', ver, (ver or '解释器不可用') + ' · ' + python, '检查预设的 Python 路径及执行权限。')
    writable = (
        os.path.isdir(root) and not os.path.islink(root) and os.access(root, os.R_OK | os.W_OK | os.X_OK)
    )
    add('工作目录', writable, root, '可能无法写入训练产物，请核对当前 SSH 账号和目录读写权限。')
    disk = stats['disk']
    free = stats.get('free')
    add(
        '磁盘余量',
        disk and free > disk[1] * 0.1 and free >= 1024**3,
        f'可用 {free / 1024**3:.2f} GiB' if disk else '无法读取',
        '剩余不足 1 GiB、10% 或无法读取，请检查挂载和容量。',
    )
    gpu = stats['gpus']
    add(
        'NVIDIA 驱动',
        gpu,
        '、'.join(g['name'] + ' · ' + g['driver'] for g in gpu) or '未检测到可用的 nvidia-smi 设备',
        '如需 GPU，请核对驱动和设备映射。',
    )
    docker = run('docker', 'version', '--format', '{{.Server.Version}}')
    add(
        'Docker 服务',
        docker,
        docker or '客户端缺失、无权限或服务不可达',
        '如依赖 Docker，请联系主机管理员核对服务。',
    )
    check = run(
        python,
        '-I',
        '-B',
        '-m',
        'pip',
        '--disable-pip-version-check',
        'check',
        timeout=5,
        report_failure=True,
    )
    add(
        '依赖一致性',
        check is not None and not check.startswith('冲突'),
        check or 'pip 不可用或检查超时',
        '在目标环境运行 python -m pip check 核对依赖。',
    )
    torch = run(
        python,
        '-I',
        '-B',
        '-c',
        'import torch;print(torch.__version__, torch.version.cuda,torch.cuda.is_available())',
        timeout=7,
    )
    add(
        'PyTorch',
        torch,
        torch.split()[0] if torch else '导入失败或超时',
        '深度学习任务可能无法启动，请确认此解释器已安装适用的 PyTorch。',
    )
    add(
        'CUDA 运行时',
        torch and torch.endswith(' True'),
        torch or '无法通过 PyTorch 验证',
        '使用 GPU 时请检查 PyTorch 构建、驱动和设备可见性。',
    )
    return dict(checks=checks)


if __name__ == '__main__':
    request = json.load(sys.stdin)
    print(
        json.dumps(
            sample(request['root'])
            if request['action'] == 'sample'
            else diagnose(request['root'], request['python'])
        )
    )
