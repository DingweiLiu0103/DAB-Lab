"""One fixed operation per interpreter. No evaluation of expressions or executable input."""

import json
import sys
from pathlib import Path

MEMORY = 384 * 1024**2


def _limits():
    if sys.platform != 'win32':
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        return

    import ctypes as c
    from ctypes import wintypes as w

    class Basic(c.Structure):
        _fields_ = [
            ('process_time', c.c_longlong),
            ('job_time', c.c_longlong),
            ('flags', w.DWORD),
            ('min', c.c_size_t),
            ('max', c.c_size_t),
            ('active', w.DWORD),
            ('affinity', c.c_size_t),
            ('priority', w.DWORD),
            ('scheduling', w.DWORD),
        ]

    class Extended(c.Structure):
        _fields_ = [
            ('basic', Basic),
            ('io', c.c_ulonglong * 6),
            ('memory', c.c_size_t),
            ('job_memory', c.c_size_t),
            ('peak', c.c_size_t),
            ('job_peak', c.c_size_t),
        ]

    kernel = c.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.SetInformationJobObject.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    handle = kernel.CreateJobObjectW(None, None)
    limits = Extended()
    limits.basic.flags = 0x100 | 0x8  # PROCESS_MEMORY | ACTIVE_PROCESS
    limits.basic.active = 1
    limits.memory = MEMORY
    if not (
        handle
        and kernel.SetInformationJobObject(handle, 9, c.byref(limits), c.sizeof(limits))
        and kernel.AssignProcessToJobObject(handle, kernel.GetCurrentProcess())
    ):
        raise OSError('Job limit unavailable')


def _guard(event, args):
    # Defense in depth for trusted declarative functions. No user code is loaded.
    if event == 'open' or event.startswith(
        ('socket.', 'subprocess.', 'os.exec', 'os.spawn', 'os.system', 'os.mkdir', 'os.remove', 'os.rename')
    ):
        raise PermissionError


def main():
    _limits()
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    name = sys.argv[1]
    from dataforge.ingestion import (
        forecast,
        graph_v1,
        graph_v2,
        incremental,
        objects,
        operations,
        retrieval,
        sqlite_upload,
    )

    connector = name in ('metadata', 'extract', 'http-page', 'object-list', 'object-get')
    if name in ('object-list', 'object-get'):
        operation = objects.listing if name == 'object-list' else objects.download
    elif name == 'http-page':
        from dataforge.ingestion.http_source import page as operation
    elif connector:
        from dataforge.ingestion import postgres

        operation = getattr(postgres, name)
    else:
        operation = {
            'object-parquet': objects.parquet,
            'sqlite-upload': sqlite_upload.extract,
            'project': operations.project,
            'forecast': forecast.run,
            'knowledge-build': retrieval.build,
            'knowledge-search': retrieval.retrieve,
            'knowledge-evaluate': retrieval.evaluate,
            'graph-v1': graph_v1.execute,
            'graph-v2': graph_v2.execute,
            'read_csv': operations.read_csv,
            'csv_columns': operations.csv_columns,
            'combine': operations.combine,
            'sync-merge': incremental.merge,
        }[name]
    limit, args = json.loads(sys.stdin.buffer.read())
    if not connector:
        if name == 'object-parquet' or (
            name == 'graph-v2' and any(n.get('op') in ('join', 'union') for n in args[1])
        ):
            # DuckDB lazily imports these when binding the first Python list.
            import decimal  # noqa: F401
            import uuid  # noqa: F401

            import duckdb  # noqa: F401
        sys.addaudithook(_guard)
    try:
        result = [True, operation(*args)]
    except ValueError as exc:
        if connector:
            raise
        result = [False, str(exc)]
    data = json.dumps(result, ensure_ascii=False, allow_nan=False).encode()
    if len(data) <= limit:
        sys.stdout.buffer.write(data)


if __name__ == '__main__':
    main()
