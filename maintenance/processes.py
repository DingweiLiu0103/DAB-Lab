"""Host-local supervisor. A PID alone is never a termination capability."""

import argparse
import json
import os
import platform
import re
import signal
import sqlite3
import subprocess
from contextlib import closing, contextmanager
from pathlib import Path

import psutil

from . import review


def host():
    if os.name == 'nt':
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Cryptography') as key:
            identity = winreg.QueryValueEx(key, 'MachineGuid')[0]
    else:
        identity = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    return review.fingerprint(platform.node() + '\0' + identity)


def owner():
    return psutil.Process().username()


def gpu_memory(pid):
    try:
        rows = subprocess.check_output(
            ['nvidia-smi', '--query-compute-apps=pid,used_gpu_memory', '--format=csv,noheader,nounits'],
            timeout=2,
            text=True,
            stderr=subprocess.DEVNULL,
        )
        values = [
            int(mib)
            for process, mib in (line.split(',') for line in rows.splitlines())
            if int(process) == pid
        ]
        return sum(values) if values else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


@contextmanager
def windows_handle(pid, terminate):
    import ctypes as c
    from ctypes import wintypes as w

    kernel = c.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.GetProcessTimes.argtypes = [w.HANDLE] + [c.POINTER(w.FILETIME)] * 4
    kernel.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
    handle = kernel.OpenProcess(0x1000 | int(terminate), False, pid)
    if not handle:
        raise ValueError('无法打开进程或权限不足')
    try:
        times = [w.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(c.byref(t) for t in times)):
            raise ValueError('无法核对进程创建时间')

        def stop():
            if not terminate or not kernel.TerminateProcess(handle, 1):
                raise ValueError('进程已退出或没有终止权限')

        yield str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime), stop
    finally:
        kernel.CloseHandle(handle)


@contextmanager
def linux_handle(pid, terminate):
    import select

    if not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
        raise ValueError('此系统不支持进程句柄')
    with_fd = os.pidfd_open(pid)
    try:
        fields = Path(f'/proc/{pid}/stat').read_bytes().rsplit(b')', 1)[1].split()
        if select.select([with_fd], [], [], 0)[0]:
            raise ValueError('目标进程已退出')

        def stop():
            if not terminate:
                raise ValueError('未授权终止')
            signal.pidfd_send_signal(with_fd, signal.SIGTERM)

        yield fields[19].decode('ascii'), stop
    finally:
        os.close(with_fd)


@contextmanager
def target(pid, terminate=False):
    if type(pid) is not int or not 1 < pid < 2**31 or pid in (os.getpid(), os.getppid()):
        raise ValueError('无效或保留的进程号')
    handle = windows_handle if os.name == 'nt' else linux_handle
    try:
        with handle(pid, terminate) as (started, stop):
            process = psutil.Process(pid)
            identity = dict(
                host=host(), pid=pid, started=started, owner=process.username(), name=process.name()
            )
            if not process.is_running():
                raise ValueError('进程已退出')
            yield process, identity, stop
    except (OSError, psutil.Error) as exc:
        raise ValueError('进程已退出或权限不足') from exc


def inspect(pid):
    with target(pid) as (process, identity, _):
        cpu = process.cpu_percent(interval=0.15)
        times = process.cpu_times()
        info = dict(
            identity=identity,
            cpu_percent=cpu,
            cpu_seconds=round(times.user + times.system, 3),
            memory=process.memory_info().rss,
            gpu_mib=gpu_memory(pid),
        )
        if not process.is_running():
            raise ValueError('进程已退出')
        return info


class Managed:
    def __init__(self, path):
        self.path = path.resolve(strict=True)

    @contextmanager
    def prepare(self):
        cfg = json.loads(self.path.read_text(encoding='utf8'))
        kind = cfg['kind']
        if kind not in ('training', 'other'):
            raise ValueError('未登记的进程类别')
        with target(cfg['identity']['pid'], terminate=kind == 'other') as (process, identity, stop):
            if identity != cfg['identity'] or identity['owner'] != owner():
                raise ValueError('主机、进程身份或权限已改变')
            args = process.cmdline()
            plan = dict(identity=identity, action='terminate')
            if kind == 'other':
                if 'job' in cfg or any(arg.startswith(('dataforge.training.', 'dab.training.')) for arg in args):
                    raise ValueError('训练进程只能通过任务队列操作')
            else:
                from dataforge.training import project_jobs
                from dataforge.training.queue import Queue

                job = cfg['job']
                folder = Path(cfg['queue'])
                if not re.fullmatch('(?:team-)?[a-f0-9]{32}', job) or args[-3:] != [
                    '-m',
                    'dataforge.training.run',
                    job,
                ]:
                    raise ValueError('训练进程和任务不匹配')
                if not folder.is_absolute() or not (folder / 'jobs.sqlite').is_file():
                    raise ValueError('未登记训练队列')
                table = project_jobs.table(job)
                with closing(sqlite3.connect((folder / 'jobs.sqlite').as_uri() + '?mode=ro', uri=True)) as db:
                    row = db.execute(
                        f"SELECT started,owner FROM {table} WHERE id=? AND status='running'", (job,)
                    ).fetchone()
                if not row:
                    raise ValueError('训练任务已结束')
                plan.update(
                    action='cancel',
                    job=job,
                    queue=review.fingerprint(str(folder.resolve())),
                    started=row[0],
                    member=row[1],
                )

                def stop():
                    queue = Queue(folder)
                    if table == 'jobs':
                        queue.change(job, 'cancel', row[1])
                    else:
                        with queue.open(True) as db:
                            if not project_jobs.stop(db, ident=job):
                                raise ValueError('项目任务已结束')

            yield plan, stop

    def preview(self):
        with self.prepare() as (plan, _):
            return review.issue(self.path, plan)

    def execute(self, confirm):
        with self.prepare() as (plan, stop), review.reviewed(self.path, plan, confirm):
            stop()
            return dict(action=plan['action'], requested=True)


def main():
    parser = argparse.ArgumentParser(description='登记的计算进程')
    parser.add_argument('--pid', type=int, help='只读采样并显示登记身份')
    parser.add_argument('--registry', type=Path, help='预览登记进程的取消或终止操作')
    parser.add_argument('--confirm')
    args = parser.parse_args()
    if args.pid is not None and not args.registry and not args.confirm:
        result = inspect(args.pid)
    elif args.registry and args.pid is None:
        managed = Managed(args.registry)
        result = managed.execute(args.confirm) if args.confirm else managed.preview()
    else:
        parser.error('指定进程采样或登记文件')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
